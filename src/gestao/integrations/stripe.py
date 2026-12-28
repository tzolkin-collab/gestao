"""Stripe: importa cobranças pagas como receitas. Só leitura na Stripe."""

from datetime import UTC, datetime

import httpx
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import TRANSACTIONS
from gestao.i18n import Ui
from gestao.integrations.base import RunResult
from gestao.models import Transaction
from gestao.services.records import RecordService

_CHARGES_URL = "https://api.stripe.com/v1/charges"


class StripeConnector:
    name = "stripe"
    label = "Stripe"
    description = Ui("Importa as cobranças pagas como receitas, sem duplicar.")
    env_var = "GESTAO_STRIPE_API_KEY"

    def __init__(
        self, api_key: SecretStr | None, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._api_key = api_key
        self._transport = transport

    @property
    def configured(self) -> bool:
        return self._api_key is not None

    def run(self, session: Session) -> RunResult:
        charges = self._fetch_charges()
        known = set(
            session.scalars(select(Transaction.external_id).where(Transaction.source == self.name))
        )
        records = RecordService(session, author="stripe")
        imported = 0
        for charge in charges:
            external_id = f"stripe:{charge['id']}"
            if external_id in known or not _is_settled(charge):
                continue
            paid_on = datetime.fromtimestamp(charge["created"], UTC).date()
            records.create(
                TRANSACTIONS,
                {
                    "description": charge.get("description") or f"Cobrança Stripe {charge['id']}",
                    "kind": "receita",
                    "status": "pago",
                    "amount_cents": charge["amount"] / 100,
                    "due_on": paid_on.isoformat(),
                    "category": "projeto",
                },
                internal={"source": self.name, "external_id": external_id},
            )
            imported += 1
        return RunResult(True, f"{imported} cobrança(s) importada(s) de {len(charges)} lida(s).")

    def _fetch_charges(self) -> list[dict]:
        """Lê as 100 cobranças mais recentes (uma página)."""
        assert self._api_key is not None
        with httpx.Client(transport=self._transport, timeout=20) as client:
            response = client.get(
                _CHARGES_URL,
                params={"limit": 100},
                headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
            )
            response.raise_for_status()
            return response.json()["data"]


def _is_settled(charge: dict) -> bool:
    return (
        bool(charge.get("paid"))
        and charge.get("status") == "succeeded"
        and not charge.get("refunded")
    )
