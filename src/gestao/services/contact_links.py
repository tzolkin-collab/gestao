"""Pessoas e reuniões ligadas: quem esteve em cada reunião e o que cada pessoa já
conversou com a Tzolkin.

A ligação é pelo e-mail dos convidados da agenda (`Meeting.people`). Uma call do Meet
fora da agenda só traz o nome de quem entrou; aí a ligação é pelo nome inteiro. Um
convidado sem cadastro vira contato (origem "agenda"), que você pode editar à vontade.

A página de cada contato no cofre ganha a seção "Reuniões e chamadas", com um link
para a página de cada reunião: o grafo das notas, a busca e os agentes enxergam a
ligação dos dois lados.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from gestao.domain.formats import format_date
from gestao.i18n import original
from gestao.models import Contact, Meeting
from gestao.services import contact_identity, record_pages
from gestao.services.vault import Vault, VaultError

HEADING = "## Reuniões e chamadas"
END = "<!-- reunioes:fim -->"  # invisível no app e no Obsidian
_SECTION = re.compile(
    r"^## Reuniões e chamadas[ \t]*\n.*?<!-- reunioes:fim -->[ \t]*\n?", re.S | re.M
)
_LIMIT = 50  # reuniões listadas na página de uma pessoa


def _key(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _alive_contacts(session: Session) -> list[Contact]:
    return list(session.scalars(select(Contact).where(Contact.deleted_at.is_(None))))


def match(contacts: list[Contact], name: str) -> Contact | None:
    """O contato de um nome que apareceu numa reunião: o de nome igual (sem contar
    acento e maiúscula) ou, se não há, o único cadastrado só com o primeiro nome
    ("Carol" vale para "Carol Dias"). Na dúvida entre dois, nenhum."""
    key = _key(name)
    if not key:
        return None
    if (main := contact_identity.principal(contacts, name)) is not None:
        return main  # a pessoa, não uma das contas dela
    short = [c for c in contacts if _key(c.name) and key.startswith(_key(c.name) + " ")]
    short = [c for c in short if " " not in _key(c.name)]
    if len(short) == 1:
        return short[0]
    # O contrário: na call a pessoa entrou com parte do nome ("Nelson de Azevedo").
    return contact_identity.longer_name(contacts, name)


def _names(meeting: Meeting) -> list[str]:
    return [part.strip() for part in (meeting.attendees or "").split(",") if part.strip()]


def owner(name: str, account: str) -> bool:
    """O dono da conta aparece nas calls com o nome da conta ("tzolkin")."""
    mine = account.split("@")[0].lower()
    low = name.strip().lower()
    return bool(mine and low and (low in mine or mine in low))


# -- convidados viram contatos ---------------------------------------------------------


def link(session: Session, account: str = "") -> int:
    """Cria um contato para quem esteve nas reuniões e ainda não tem cadastro: o
    convidado da agenda pelo e-mail, quem entrou numa call do Meet pelo nome.
    Devolve quantos foram criados. O dono da conta nunca vira contato."""
    contacts = _alive_contacts(session)
    known = {c.email.strip().lower() for c in contacts if c.email}
    known.add(account.strip().lower())
    removed = contact_identity.Removed(session)  # quem você apagou não volta
    created = 0
    for meeting in session.scalars(select(Meeting).where(Meeting.deleted_at.is_(None))):
        for guest in meeting.people or []:
            email = (guest.get("email") or "").strip().lower()
            if not email or email in known or _robot(email) or removed.has(email=email):
                continue
            name = (guest.get("name") or "").strip() or email.split("@")[0]
            empty = contact_identity.placeholder_for(contacts, name)
            if empty is not None:  # quem já entrou numa call só pelo nome ganha o e-mail
                empty.email = email
                known.add(email)
                continue
            contact = Contact(name=name, email=email, source="agenda")
            session.add(contact)
            parent = contact_identity.principal(contacts, name)
            if parent is not None:  # a mesma pessoa com outro e-mail: subcontato dela
                session.flush()
                contact_identity.attach(contacts, contact, parent)
            contacts.append(contact)
            known.add(email)
            created += 1
        if meeting.source != "meet":
            continue  # na agenda, quem não tem e-mail não vira contato
        for name in _names(meeting):
            if name == "Sem nome" or owner(name, account) or match(contacts, name):
                continue
            if removed.has(name=name):
                continue
            contact = Contact(name=name, source="meet")
            session.add(contact)
            contacts.append(contact)
            created += 1
    session.flush()
    return created


def _robot(email: str) -> bool:
    """Endereços que não são pessoas (salas, grupos, avisos automáticos)."""
    local = email.split("@")[0]
    return (
        email.endswith("resource.calendar.google.com")
        or email.endswith("group.calendar.google.com")
        or local.startswith(("noreply", "no-reply", "naoresponda", "nao-responda"))
    )


# -- as reuniões de uma pessoa ---------------------------------------------------------


def meetings_of(session: Session, contact: Contact, limit: int = _LIMIT) -> list[Meeting]:
    """As reuniões da pessoa, da mais recente para a mais antiga: convidada pelo e-mail
    ou presente pelo nome (a mesma regra de `match`)."""
    found: dict[str, Meeting] = {}
    email = (contact.email or "").strip().lower()
    if email:
        for meeting in session.scalars(
            select(Meeting).where(
                Meeting.deleted_at.is_(None),
                cast(Meeting.people, String).icontains(f'"{email}"'),
            )
        ):
            found[meeting.id] = meeting
    first = contact.name.strip().split(" ")[0] if contact.name.strip() else ""
    if first:
        contacts = _alive_contacts(session)
        for meeting in session.scalars(
            select(Meeting).where(Meeting.deleted_at.is_(None), Meeting.attendees.icontains(first))
        ):
            if any(match(contacts, name) is contact for name in _names(meeting)):
                found.setdefault(meeting.id, meeting)
    dated = sorted(
        (m for m in found.values() if m.day), key=lambda m: (m.day, m.time or ""), reverse=True
    )
    return (dated + [m for m in found.values() if not m.day])[:limit]


def badges(meeting: Meeting) -> str:
    """ "gravada, com transcrição" — o que a reunião guardou da call."""
    parts = []
    if meeting.recording_url:
        parts.append("gravada")
    if meeting.transcript_url:
        parts.append("com transcrição")
    return ", ".join(parts)


# -- páginas no cofre ------------------------------------------------------------------


def stems(session: Session, vault: Vault, names: Iterable[str]) -> dict[str, str]:
    """Para cada nome que é um contato: o nome da página dele (para virar [[link]])."""
    contacts = _alive_contacts(session)
    index = record_pages.page_index(vault)
    out: dict[str, str] = {}
    for name in names:
        contact = match(contacts, name)
        if contact is None or name in out:
            continue
        try:
            path = record_pages.ensure_page(session, vault, "contatos", contact.id, index)
        except VaultError:
            continue
        out[name] = path.rpartition("/")[2].removesuffix(".md")
    return out


def wikilink(stem: str, label: str) -> str:
    return f"[[{stem}]]" if stem == label else f"[[{stem}|{label}]]"


def section(session: Session, vault: Vault, contact: Contact, index: dict) -> str | None:
    meetings = meetings_of(session, contact)
    if not meetings:
        return None
    lines = [HEADING, ""]
    for meeting in meetings:
        try:
            path = record_pages.ensure_page(session, vault, "reunioes", meeting.id, index)
        except VaultError:
            continue
        stem = path.rpartition("/")[2].removesuffix(".md")
        when = format_date(meeting.day) if meeting.day else "Sem data"
        line = f"- {when} · {wikilink(stem, str(meeting))}"
        if extra := badges(meeting):
            line += f" · {extra}"
        lines.append(line)
    lines.append(END)
    return "\n".join(lines) + "\n"


@original()
def refresh_pages(session: Session, vault: Vault) -> int:
    """Escreve (ou atualiza) a seção "Reuniões e chamadas" na página de cada contato
    que esteve em alguma reunião. Só grava o que mudou; devolve quantas páginas."""
    index = record_pages.page_index(vault)
    changed = 0
    for contact in _alive_contacts(session):
        block = section(session, vault, contact, index)
        if block is None:
            continue
        try:
            path = record_pages.ensure_page(session, vault, "contatos", contact.id, index)
        except VaultError:
            continue
        front, body = record_pages.split_front(vault.read(path))
        found = _SECTION.search(body)
        if found and found.group(0) == block:
            continue
        if found:
            body = body[: found.start()] + block + body[found.end() :]
        else:
            body = f"{body.rstrip()}\n\n{block}" if body.strip() else block
        vault.write(path, record_pages.join_front(front, body))
        changed += 1
    return changed
