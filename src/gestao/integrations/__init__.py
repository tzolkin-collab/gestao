"""Conectores com APIs externas. Registre um conector novo em `build_connectors`."""

from gestao.config import Settings
from gestao.integrations.base import Connector, RunResult, run_connector
from gestao.integrations.evolution import Evolution
from gestao.integrations.google import GoogleConnector
from gestao.integrations.stripe import StripeConnector

__all__ = [
    "Connector",
    "GoogleConnector",
    "RunResult",
    "build_connectors",
    "build_evolution",
    "build_google",
    "run_connector",
]


def build_connectors(settings: Settings) -> dict[str, Connector]:
    connectors: list[Connector] = [build_google(settings), StripeConnector(settings.stripe_api_key)]
    return {connector.name: connector for connector in connectors}


def build_google(settings: Settings) -> GoogleConnector:
    return GoogleConnector(settings.google_client_id, settings.google_client_secret)


def build_evolution(settings: Settings, account: str = "pessoal") -> Evolution:
    """A Evolution de uma conta da central: "pessoal" (QR code) ou "oficial" (Meta)."""
    key = settings.evolution_api_key
    token = settings.whatsapp_official_token
    official = account == "oficial"
    return Evolution(
        settings.evolution_url,
        key.get_secret_value() if key else None,
        settings.evolution_official_instance if official else settings.evolution_instance,
        "oficial" if official else "baileys",
        meta={
            "token": token.get_secret_value() if token else "",
            "number": settings.whatsapp_official_number_id or "",
            "businessId": settings.whatsapp_official_business_id or "",
        }
        if official
        else None,
    )
