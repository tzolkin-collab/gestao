"""O e-mail de um contato, procurado no Gmail quando o cadastro não tem.

O Valdemir pediu acesso a um documento em maio: o endereço dele estava na caixa de
entrada e o contato ficou meses sem e-mail, porque nada lia isso. A agenda e os
"Outros contatos" só conhecem quem foi convidado ou quem escreveu direto.

A busca é pelo nome entre aspas. Só vale o endereço que carrega o nome da pessoa (no
remetente, no destinatário ou no próprio endereço) e só quando sobra um: na dúvida
entre dois, o app não escolhe.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from email.utils import getaddresses
from typing import Any

from sqlalchemy.orm import Session

from gestao.domain.collections import get_collection
from gestao.integrations.google import GoogleConnector, MailNotAllowed, NotConnected
from gestao.services import contact_identity as identity
from gestao.services.records import RecordService

log = logging.getLogger(__name__)

AUTHOR = "gmail"
RETRY_SECONDS = 24 * 3600  # quem não foi achado só é procurado de novo no dia seguinte
_MESSAGES = 15
_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# Endereços de máquina: quem avisa em nome de alguém não é esse alguém.
_ROBOT = re.compile(r"no-?reply|do-?not-?reply|notifica|mailer-daemon|bounce|postmaster")
_MIN_COMPACT = 10  # "valdemirmartins": nome colado no endereço só conta se for longo
_tried: dict[str, float] = {}


@dataclass
class Measure:
    """O que a rodada encontrou, para dizer em números."""

    missing: int = 0  # contatos sem e-mail
    found: list[str] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)  # mais de um endereço possível
    nothing: list[str] = field(default_factory=list)
    short: list[str] = field(default_factory=list)  # só o primeiro nome: busca arriscada
    waiting: int = 0  # já procurados hoje

    def sentence(self) -> str:
        if not self.missing:
            return "E-mails no Gmail: nenhum contato sem e-mail."
        parts = [f"{len(self.found)} achado(s)"]
        if self.unsure:
            parts.append(f"{len(self.unsure)} em dúvida ({', '.join(self.unsure)})")
        if self.nothing:
            parts.append(f"{len(self.nothing)} sem resultado ({', '.join(self.nothing)})")
        if self.short:
            parts.append(f"{len(self.short)} só com o primeiro nome ({', '.join(self.short)})")
        if self.waiting:
            parts.append(f"{self.waiting} já procurado(s) hoje")
        return f"E-mails no Gmail: {self.missing} contato(s) sem e-mail; {', '.join(parts)}."


def _tokens(name: str | None) -> list[str]:
    return identity.name_key(name).split()


def searchable(name: str | None) -> bool:
    """Nome e sobrenome, pelo menos: "Rafael" sozinho acha qualquer Rafael."""
    return len(_tokens(name)) >= 2


def _same_person(shown: str, name: str) -> bool:
    """O nome que veio no e-mail é o do contato: um contém todas as palavras do outro."""
    a, b = set(_tokens(shown)), set(_tokens(name))
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return len(small) >= 2 and small <= big


def _in_address(address: str, name: str) -> bool:
    compact = "".join(_tokens(name))
    local = re.sub(r"[^a-z0-9]", "", identity.email_key(address).split("@")[0])
    if len(compact) >= _MIN_COMPACT and compact in local:
        return True
    return _same_person(identity.email_name(address), name)


def pick(name: str, messages: list[dict[str, Any]], own: str = "") -> tuple[str, list[str]]:
    """O endereço da pessoa nas mensagens achadas, e todos os possíveis. Devolve ""
    quando não há nenhum ou quando há mais de um."""
    mine = identity.email_key(own)
    seen: dict[str, str] = {}

    def consider(address: str, shown: str = "") -> None:
        key = identity.email_key(address)
        if not key or key == mine or _ROBOT.search(key):
            return
        if (shown and _same_person(shown, name)) or _in_address(key, name):
            seen.setdefault(key, address.strip())

    for message in messages:
        for shown, address in getaddresses(message.get("headers") or []):
            consider(address, shown)
        for address in _ADDRESS.findall(message.get("snippet") or ""):
            consider(address.rstrip("."))
    options = list(seen.values())
    return (options[0] if len(options) == 1 else ""), options


def run(google: GoogleConnector, session: Session, now: float | None = None) -> str:
    """Procura o e-mail de cada contato que não tem e grava o que achou com certeza.
    Devolve a frase com a medição da rodada."""
    now = time.time() if now is None else now
    contacts = identity.alive(session)
    own = google.account(session) or ""
    measure = Measure()
    service = RecordService(session, author=AUTHOR)
    collection = get_collection("contatos")
    for contact in [c for c in contacts if not identity.email_key(c.email)]:
        if contact.parent_id:  # outra conta da mesma pessoa: o e-mail é do principal
            continue
        measure.missing += 1
        if not searchable(contact.name):
            measure.short.append(contact.name)
            continue
        if now - _tried.get(contact.id, 0) < RETRY_SECONDS:
            measure.waiting += 1
            continue
        try:
            messages = google.mail_search(session, f'"{contact.name}"', _MESSAGES)
        except NotConnected:
            return "E-mails no Gmail: conecte a conta Google."
        except MailNotAllowed:
            return (
                "E-mails no Gmail: reconecte o Google em Integrações para o app procurar "
                f"o e-mail de {measure.missing} contato(s) que estão sem."
            )
        _tried[contact.id] = now
        address, options = pick(contact.name, messages, own)
        if address and identity.same_account(contacts, email=address, skip=contact) is None:
            service.update(collection, contact.id, {"email": address})
            measure.found.append(contact.name)
            _tried.pop(contact.id, None)
        elif len(options) > 1:
            measure.unsure.append(contact.name)
        else:
            measure.nothing.append(contact.name)
    log.info("%s", measure.sentence())
    return measure.sentence()


def forget() -> None:
    """Testes: esquece quem já foi procurado."""
    _tried.clear()


__all__ = ["AUTHOR", "Measure", "forget", "pick", "run", "searchable"]
