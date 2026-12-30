"""Avisos do app: o que o usuário precisa saber antes de dar errado.

O app já tinha a informação (o limite da conta vem a cada turno do Claude, o Google recusa
renovar o acesso) e não dizia nada: a cota acabava no meio do trabalho e a agenda ficava dias
sem sincronizar. Aqui ela vira uma lista curta, que a faixa do topo de toda página mostra.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.integrations import google
from gestao.models import AgentRequest, Contact, Credential
from gestao.models.system import Change
from gestao.services import quota

# A partir de quanto uso a janela conta como perto do fim, mesmo sem o Claude avisar.
NEAR_PERCENT = 80


def _hour(iso: str) -> str:
    if not iso:
        return ""
    local = datetime.fromisoformat(iso).astimezone()
    day = "" if local.date() == datetime.now().astimezone().date() else f"{local:%d/%m} "
    return f" Renova {day}às {local:%H:%M}."


# Dado de contato que um agente ou uma integração preencheu: o usuário só ficava sabendo
# se abrisse o contato. O aviso dura estes dias ou até ele dispensar.
FOUND_DAYS = 3
_FOUND = {"email": "E-mail", "phone": "Telefone"}
_AUTHORS = {
    "claude": "pelo Claude",
    "antigravity": "pelo Antigravity",
    "sync": "pela sincronização",
    "gmail": "no seu Gmail",
}


def found_contacts(session: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """E-mail ou telefone que passou de vazio a preenchido sem ser pela mão do usuário."""
    since = (now or datetime.now(UTC)) - timedelta(days=FOUND_DAYS)
    rows = session.scalars(
        select(Change)
        .where(
            Change.entity == "contatos",
            Change.author.is_not(None),
            Change.op.in_(("create", "update")),
            Change.created_at >= since,
        )
        .order_by(Change.seq.desc())
        .limit(40)
    ).all()
    notices: list[dict[str, Any]] = []
    for change in rows:
        before = session.scalars(
            select(Change)
            .where(Change.entity == "contatos", Change.entity_id == change.entity_id)
            .where(Change.seq < change.seq)
            .order_by(Change.seq.desc())
            .limit(1)
        ).first()
        old = before.payload if before else {}
        new = change.payload or {}
        fields = tuple(_FOUND)
        if before is None and change.op == "update":
            # Contato que nasceu sem registro (veio do Google): não dá para saber o que já
            # estava preenchido. Só a busca no Gmail diz o que gravou: o e-mail.
            fields = ("email",) if change.author == "gmail" else ()
        for field in fields:
            label = _FOUND[field]
            value = str(new.get(field) or "").strip()
            if not value or str(old.get(field) or "").strip():
                continue
            who = _AUTHORS.get(change.author or "", f"por {change.author}")
            notices.append(
                {
                    "key": f"contato:{change.entity_id}:{field}:{change.seq}",
                    "level": "info",
                    "keep": True,
                    "text": f"{label} de {new.get('name') or 'um contato'} identificado "
                    f"{who}: {value}.",
                    "href": f"/c/contatos?open={change.entity_id}",
                    "action": "Ver contato",
                }
            )
    return notices


def mail_permission(session: Session) -> list[dict[str, Any]]:
    """A conta Google foi conectada antes de o app pedir a leitura do Gmail, e há contato
    sem e-mail: sem reconectar, a busca do endereço não roda e ninguém fica sabendo."""
    credential = session.get(Credential, "google")
    granted = credential.data.get("scope") if credential else None
    if not granted or google.MAIL_SCOPE in granted:
        return []
    missing = session.scalars(
        select(Contact).where(Contact.deleted_at.is_(None), Contact.parent_id.is_(None))
    ).all()
    count = sum(1 for c in missing if not (c.email or "").strip())
    if not count:
        return []
    return [
        {
            "key": "gmail:permissao",
            "level": "warn",
            "text": f"{count} contato(s) sem e-mail: reconecte o Google para o app procurar o "
            "endereço no seu Gmail.",
            "href": "/integracoes",
            "action": "Reconectar",
        }
    ]


def agent_requests(session: Session) -> list[dict[str, Any]]:
    """O que as IAs pediram e espera o sim do dono."""
    waiting = select(AgentRequest).where(AgentRequest.state == "pending")
    rows = session.scalars(waiting.order_by(AgentRequest.id.desc())).all()
    if not rows:
        return []
    many = "1 pedido da IA espera" if len(rows) == 1 else f"{len(rows)} pedidos da IA esperam"
    return [
        {
            "key": f"pedidos:{rows[0].id}",
            "level": "info",
            "text": f"{many} o seu sim.",
            "href": "/aprovacoes",
            "action": "Ver",
        }
    ]


def current(now: datetime | None = None, session: Session | None = None) -> list[dict[str, Any]]:
    notices: list[dict[str, Any]] = []
    for row in quota.claude(now or datetime.now(UTC))["rows"]:
        used = row["used_percent"]
        if row["state"] == "bloqueado":
            text = f"Claude sem cota no limite {row['window']}."
            level = "stop"
        elif used is not None and used >= NEAR_PERCENT:
            text = f"Claude perto do fim da cota no limite {row['window']} ({used}% usado)."
            level = "warn"
        elif row["state"] == "perto":
            # O Claude marca o aviso por conta própria, às vezes com pouco mais da metade
            # gasta: dizer "perto do fim" aí seria exagero.
            share = f" ({used}% usado)" if used is not None else ""
            text = f"O Claude marcou aviso no limite {row['window']}{share}."
            level = "warn"
        else:
            continue
        notices.append(
            {
                "key": f"cota:{row['window']}:{level}",
                "level": level,
                "text": text + _hour(row["resets_at"]),
            }
        )
    since = google.expired_since()
    if since is not None:
        when = datetime.fromtimestamp(since).astimezone()
        notices.append(
            {
                "key": "google:expirou",
                "level": "stop",
                "text": f"Google desconectado desde {when:%d/%m %H:%M}: agenda, e-mail e Meet "
                "não sincronizam.",
                "href": "/integracoes",
                "action": "Reconectar",
            }
        )
    if session is not None:
        notices.extend(agent_requests(session))
        notices.extend(found_contacts(session, now))
        notices.extend(mail_permission(session))
    return notices
