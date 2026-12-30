"""As contas de cada rede: acesso, última leitura e a limpeza do que elas guardaram.

Cada conta tem um código: a primeira é o nome da rede (`instagram`), as outras levam um número
(`instagram:2`). Ele está na coluna `network` de tudo o que é da conta, então vídeos,
comentários, regras e agenda de uma nunca se misturam com os da outra.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from gestao.models import Credential, SocialComment, SocialMedia, SocialPost, SocialRule
from gestao.services import app_keys

_ALL = (SocialMedia, SocialRule, SocialComment, SocialPost)


def kind(network: str) -> str:
    """A rede de uma conta: `instagram:2` é do Instagram."""
    return network.partition(":")[0]


def number(network: str) -> int:
    return int(network.partition(":")[2] or 1)


def slots(session: Session, network: str) -> list[str]:
    """Os códigos das contas guardadas nesta rede, na ordem em que entraram."""
    start = f"rede:{network}"
    found = session.scalars(
        select(Credential.provider).where(
            or_(Credential.provider == start, Credential.provider.startswith(f"{start}:"))
        )
    )
    codes = {provider.removeprefix("rede:") for provider in found}
    if app_keys.values(session, network).get("token"):  # colado, ainda sem a primeira leitura
        codes.add(network)
    return sorted(codes, key=number)


def new_slot(session: Session, network: str) -> str:
    used = {number(code) for code in slots(session, network)}
    free = next(n for n in range(1, len(used) + 2) if n not in used)
    return network if free == 1 else f"{network}:{free}"


def slot_of(session: Session, network: str, account_id: str) -> str | None:
    """A conta já guardada com este id da rede."""
    for code in slots(session, network):
        if (state(session, code).get("account") or {}).get("id") == account_id:
            return code
    return None


def state(session: Session, network: str) -> dict[str, Any]:
    row = session.get(Credential, f"rede:{network}")
    return dict(row.data) if row else {}


def keep(session: Session, network: str, data: dict[str, Any]) -> None:
    row = session.get(Credential, f"rede:{network}")
    if row is None:
        session.add(Credential(provider=f"rede:{network}", data=dict(data)))
    else:
        row.data = dict(data)
    session.commit()


def disconnect(session: Session, network: str) -> None:
    """Tira o acesso. Fica só de quem é a conta: ao voltar, ela acha as regras e a agenda."""
    if row := session.get(Credential, f"rede:{network}"):
        account = row.data.get("account")
        if account:
            row.data = {"account": account}
        else:
            session.delete(row)


def forget_readings(session: Session, network: str) -> None:
    """Outra conta entrou no lugar: o que era da anterior sai. Regras e agenda ficam."""
    for model in (SocialMedia, SocialComment):
        session.execute(delete(model).where(model.network == network))


def wipe(session: Session, network: str) -> None:
    """Apaga uma conta: o acesso, os comentários, as regras e a agenda."""
    if row := session.get(Credential, f"rede:{network}"):
        session.delete(row)
    if kind(network) == "instagram":  # no YouTube a chave é do projeto, e serve a todas
        app_keys.forget(session, network)
    for model in _ALL:
        session.execute(delete(model).where(model.network == network))


def wipe_app(session: Session, network: str) -> None:
    """Remover o app apaga todas as contas dele."""
    for code in {network, *slots(session, network)}:
        wipe(session, code)
