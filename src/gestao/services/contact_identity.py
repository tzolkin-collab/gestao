"""Um contato por pessoa: a regra contra contatos repetidos.

Os cenários, iguais em todo lugar onde um contato nasce (à mão no app, importado do
Google, convidado ou participante de uma reunião):

- **Mesmo e-mail ou mesmo telefone** de outro contato: é a mesma conta, então não
  entra de novo. No app, o app recusa e diz de quem é; nas importações, o que chega
  completa o contato que já existe.
- **Mesmo nome, outro e-mail ou telefone**: é a mesma pessoa com outra conta ou outro
  número. Vira subcontato do contato que já existe, que fica sendo o principal.
- **Mesmo nome, e um deles sem e-mail nem telefone** (a ficha que a call do Meet criou,
  onde você talvez escreveu papel e projetos): é a mesma pessoa, então os dois viram um
  contato só. O que cada um tinha fica no contato que sobra; o outro vai para a lixeira.
- **Contato sem nome cujo e-mail é o nome de alguém** ("helena.costa@…" e "Helena
  Maia"): é a conta daquela pessoa, então vira subcontato dela, com o nome dela.
- **Empresa**: cada pessoa da empresa é um subcontato dela (feito à mão, arrastando).

Telefones valem pelos últimos 10 dígitos ("+55 31 9200-0001" e "31 9200-0001" são o
mesmo); e-mails e nomes sem contar maiúsculas e acentos.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.models import Contact
from gestao.models.base import utcnow

_BLANK_NAMES = {"", "sem titulo", "sem nome"}


def name_key(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def email_key(text: str | None) -> str:
    return (text or "").strip().lower()


def phone_key(text: str | None) -> str:
    digits = re.sub(r"\D", "", text or "")
    return digits[-10:] if len(digits) >= 8 else ""


def email_name(email: str | None) -> str:
    """O nome escrito no e-mail: "helena.costa@x.com" vira "helena costa"."""
    local = email_key(email).split("@")[0]
    return name_key(re.sub(r"[\d]+", " ", re.sub(r"[._\-+]+", " ", local)))


def alive(session: Session) -> list[Contact]:
    return list(session.scalars(select(Contact).where(Contact.deleted_at.is_(None))))


class Removed:
    """Quem você apagou, para a sincronização não criar de novo: os nomes, e-mails,
    telefones e ids do Google dos contatos na lixeira. Os que o app juntou em outro
    (mesma pessoa) também entram: são a pessoa que já existe."""

    def __init__(self, session: Session) -> None:
        gone = list(session.scalars(select(Contact).where(Contact.deleted_at.is_not(None))))
        self.names = {name_key(c.name) for c in gone} - _BLANK_NAMES
        self.emails = {email_key(c.email) for c in gone if c.email}
        self.phones = {phone_key(c.phone) for c in gone if c.phone}
        self.google = {c.external_id for c in gone if c.external_id}

    def has(self, name: str = "", email: str = "", phone: str = "", external_id: str = "") -> bool:
        return bool(
            (external_id and external_id in self.google)
            or (email and email_key(email) in self.emails)
            or (phone and phone_key(phone) in self.phones)
            or (not email and not phone and name_key(name) in self.names)
        )


def longer_name(contacts: list[Contact], name: str, skip=None) -> Contact | None:
    """O contato cujo nome completo começa com este nome ("Nelson de Azevedo" é
    "Nelson de Azevedo Lopes"). Só com duas palavras ou mais e um único candidato;
    na dúvida, nenhum."""
    key = name_key(name)
    if key in _BLANK_NAMES or " " not in key:
        return None
    hits = [
        c
        for c in contacts
        if c is not skip and c.deleted_at is None and name_key(c.name).startswith(key + " ")
    ]
    return hits[0] if len(hits) == 1 else None


def same_account(contacts: list[Contact], email: str = "", phone: str = "", skip=None):
    """O contato que já tem este e-mail ou este telefone (ou None)."""
    mail, tel = email_key(email), phone_key(phone)
    for contact in contacts:
        if contact is skip:
            continue
        if (mail and email_key(contact.email) == mail) or (tel and phone_key(contact.phone) == tel):
            return contact
    return None


def principal(contacts: list[Contact], name: str, skip=None) -> Contact | None:
    """O contato principal de um nome: o de mesmo nome que não é subcontato de outro
    de mesmo nome (a pessoa, não uma das contas dela)."""
    key = name_key(name)
    if key in _BLANK_NAMES:
        return None
    by_id = {c.id: c for c in contacts if c.id}
    same = [c for c in contacts if c is not skip and name_key(c.name) == key]
    tops = [c for c in same if name_key(getattr(by_id.get(c.parent_id), "name", "")) != key]
    return (tops or same or [None])[0]


def _inside(contacts: list[Contact], record: Contact, other: Contact) -> bool:
    """`other` está dentro de `record` (é ele ou um subcontato dele)?"""
    by_id = {c.id: c for c in contacts if c.id}
    seen, current = set(), other
    while current is not None and current.id not in seen:
        if current is record:
            return True
        seen.add(current.id)
        current = by_id.get(current.parent_id)
    return False


def attach(contacts: list[Contact], record: Contact, parent: Contact) -> bool:
    """Coloca `record` como subcontato de `parent` (com os projetos dele, se não tem
    nenhum). Não faz nada se isso o colocaria dentro dele mesmo."""
    if parent is record or record.parent_id or _inside(contacts, record, parent):
        return False
    record.parent_id = parent.id
    if not record.project_ids and parent.project_ids:
        record.project_ids = list(parent.project_ids)
    return True


def guard(session: Session, record: Contact, changed: set[str]) -> str | None:
    """Confere um contato criado ou editado no app. Recusa (ValueError) e-mail ou
    telefone que já são de outro contato; mesmo nome vira subcontato. Devolve o aviso
    para a tela, ou None."""
    contacts = [c for c in alive(session) if c is not record]
    for field, label in (("email", "Esse e-mail"), ("phone", "Esse telefone")):
        value = getattr(record, field)
        if field in changed and value:
            other = same_account(contacts, **{field: value})
            if other is not None:
                raise ValueError(
                    f"{label} já é de “{other.name or 'um contato sem nome'}”. "
                    "Para outra conta da mesma pessoa, crie um subcontato dela."
                )
    if "name" in changed and not record.parent_id:
        parent = principal(contacts, record.name)
        if parent is not None and record.id is not None and record.id == parent.parent_id:
            return None
        if parent is not None and attach(contacts + [record], record, parent):
            return f"Já existia “{parent.name}”: este virou subcontato dele."
    return None


_AUTOMATIC = ("meet", "agenda")  # contatos que o app criou sozinho


def is_placeholder(contact: Contact) -> bool:
    """Ficha sem conta: sem e-mail nem telefone. Pode ter o que você escreveu (papel,
    projetos, anotações), mas não é uma conta, então é a mesma pessoa que o contato de
    mesmo nome que tem a conta."""
    return not (contact.email or contact.phone)


def placeholder_for(contacts: list[Contact], name: str) -> Contact | None:
    """A ficha sem conta desta pessoa, para receber a conta que chegou."""
    key = name_key(name)
    if key in _BLANK_NAMES:
        return None
    same = [c for c in contacts if name_key(c.name) == key and c.deleted_at is None]
    if any(not is_placeholder(c) for c in same):
        return None  # a pessoa já tem uma conta: a nova é outra conta (subcontato)
    return same[0] if same else None


def _absorb(contacts: list[Contact], empty: Contact, survivor: Contact) -> None:
    """Junta a ficha sem conta no contato de mesmo nome: o que só ela tinha (papel,
    foto, anotações, projetos, subcontatos) passa para o outro, e ela vai para a
    lixeira (dá para recuperar). Nada que você escreveu se perde."""
    for field in ("role", "icon", "company"):
        if not getattr(survivor, field) and getattr(empty, field):
            setattr(survivor, field, getattr(empty, field))
    if empty.notes and empty.notes.strip() not in (survivor.notes or ""):
        survivor.notes = "\n\n".join(filter(None, [survivor.notes, empty.notes]))
    projects = list(survivor.project_ids or [])
    projects += [p for p in empty.project_ids or [] if p not in projects]
    survivor.project_ids = projects
    for other in contacts:
        if other.parent_id == empty.id and other is not survivor:
            other.parent_id = survivor.id
    if survivor.parent_id == empty.id:
        survivor.parent_id = empty.parent_id
    empty.deleted_at = utcnow()


def tidy(session: Session) -> int:
    """Arruma os repetidos que já existem. Mesmo nome e uma das fichas sem conta (sem
    e-mail nem telefone): as duas viram um contato só. Mesmo nome com contas
    diferentes (ou a conta sem nome com o nome da pessoa no e-mail): subcontato do
    principal. Devolve quantos foram arrumados."""
    contacts = alive(session)
    groups: dict[str, list[Contact]] = defaultdict(list)
    for contact in contacts:
        key = name_key(contact.name)
        if key not in _BLANK_NAMES:
            groups[key].append(contact)
    moved = 0
    for same in groups.values():
        if len(same) < 2:
            continue

        # Principal: quem não é subcontato, quem tem subcontatos, mais dados, mais antigo.
        def weight(c: Contact) -> tuple:
            kids = any(o.parent_id == c.id for o in contacts)
            data = sum(bool(v) for v in (c.email, c.phone, c.icon, c.role, c.notes))
            return (c.parent_id is not None, not kids, -data, c.created_at or 0)

        same.sort(key=weight)
        accounts = [c for c in same if not is_placeholder(c)]
        survivor = (accounts or same)[0]
        for empty in [c for c in same if is_placeholder(c) and c is not survivor]:
            # Subcontato sem conta que você criou à mão fica: você pode estar preenchendo.
            if empty.parent_id == survivor.id and empty.source not in _AUTOMATIC:
                continue
            _absorb(contacts, empty, survivor)
            moved += 1
        for other in accounts:
            if other is not survivor:
                moved += attach(contacts, other, survivor)
    contacts = [c for c in contacts if c.deleted_at is None]
    # Ficha automática (veio de uma call) com o nome curto de quem já tem o nome
    # completo: "Nelson de Azevedo" e "Nelson de Azevedo Lopes" viram um contato só.
    for contact in list(contacts):
        if contact.source not in _AUTOMATIC or not is_placeholder(contact):
            continue
        full = longer_name(contacts, contact.name, skip=contact)
        if full is not None and not _inside(contacts, contact, full):
            _absorb(contacts, contact, full)
            moved += 1
    contacts = [c for c in contacts if c.deleted_at is None]
    # Subcontato preso a um contato que foi para a lixeira: sobe para o de cima.
    by_id = {c.id: c for c in session.scalars(select(Contact))}
    for contact in contacts:
        parent = by_id.get(contact.parent_id) if contact.parent_id else None
        seen = set()
        while parent is not None and parent.deleted_at is not None and parent.id not in seen:
            seen.add(parent.id)
            parent = by_id.get(parent.parent_id) if parent.parent_id else None
        if contact.parent_id and (parent is None or parent.id != contact.parent_id):
            contact.parent_id = parent.id if parent is not None else None
            moved += 1
    for contact in contacts:  # conta sem nome com o nome da pessoa no e-mail
        if name_key(contact.name) in _BLANK_NAMES and contact.email:
            spelled = email_name(contact.email)
            if spelled in groups:
                parent = principal(contacts, spelled, skip=contact)
                if parent is None:
                    continue
                contact.name = parent.name
                if is_placeholder(parent):  # a pessoa não tinha conta: as duas viram uma
                    _absorb(contacts, parent, contact)
                    moved += 1
                elif attach(contacts, contact, parent):
                    moved += 1
    session.flush()
    return moved
