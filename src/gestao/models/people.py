"""Contatos, reuniões e o cadastro de opções."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, object_session, relationship

from gestao.models.base import Base, Record, new_id

if TYPE_CHECKING:
    from gestao.models.project import Project


class Contact(Record):
    __tablename__ = "contacts"

    name: Mapped[str] = mapped_column(default="")
    role: Mapped[str] = mapped_column(default="")
    company: Mapped[str] = mapped_column(default="")
    email: Mapped[str] = mapped_column(default="")
    phone: Mapped[str] = mapped_column(default="")
    icon: Mapped[str | None] = mapped_column(default=None)  # foto
    # Antigo: um projeto só. Hoje vale `project_ids` (a migração copia este para lá).
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )
    project_ids: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    # Subcontato: a pessoa de uma empresa, o sócio de um cliente (como os subprojetos).
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("contacts.id"), default=None, index=True
    )
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    # Origem: "google" quando veio da lista de contatos; `external_id` evita duplicar.
    source: Mapped[str] = mapped_column(default="manual")
    external_id: Mapped[str | None] = mapped_column(String(200), unique=True, default=None)
    # O que o Google mandou da última vez. Um campo igual a isto ainda é do Google e
    # acompanha as mudanças de lá; editado no app, passa a ser seu e o Google não mexe.
    google_seen: Mapped[dict | None] = mapped_column(JSON, default=None)

    project: Mapped[Project | None] = relationship(lazy="joined")
    parent: Mapped[Contact | None] = relationship(
        remote_side="Contact.id", lazy="joined", join_depth=1
    )

    def __str__(self) -> str:
        return self.name or self.email or "Sem nome"

    @property
    def is_company(self) -> bool:
        """Tem subcontatos: é uma empresa (ganha o ícone de fábrica)."""
        session = object_session(self)
        if session is None or self.id is None:
            return False
        return (
            session.query(Contact.id)
            .filter(Contact.parent_id == self.id, Contact.deleted_at.is_(None))
            .first()
            is not None
        )

    @property
    def projects(self) -> list[Project]:
        """Os projetos em que a pessoa está, na ordem em que foram ligados."""
        from gestao.models.project import Project

        session = object_session(self)
        if session is None or not self.project_ids:
            return []
        found = {p.id: p for p in session.query(Project).filter(Project.id.in_(self.project_ids))}
        return [found[i] for i in self.project_ids if i in found and found[i].deleted_at is None]


class Meeting(Record):
    __tablename__ = "meetings"

    title: Mapped[str] = mapped_column(default="")
    day: Mapped[date | None] = mapped_column(default=None, index=True)
    time: Mapped[str] = mapped_column(String(5), default="")
    status: Mapped[str] = mapped_column(default="agendada")
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )
    attendees: Mapped[str] = mapped_column(default="")
    link: Mapped[str] = mapped_column(default="")  # sala do Meet
    notes_url: Mapped[str] = mapped_column(default="")  # anotações do Gemini, gravação
    # Convidados da agenda com nome e e-mail ([{"name", "email"}]): é pelo e-mail que a
    # reunião se liga aos contatos. `attendees` continua sendo o texto que aparece.
    people: Mapped[list | None] = mapped_column(JSON, default=None)
    # A chamada do Meet que aconteceu nesta reunião (guardada pela sincronização):
    # o registro da chamada no Google, a gravação no Drive e a transcrição no Docs.
    call_id: Mapped[str | None] = mapped_column(String(80), default=None, index=True)
    recording_url: Mapped[str | None] = mapped_column(default="")
    transcript_url: Mapped[str | None] = mapped_column(default="")
    icon: Mapped[str | None] = mapped_column(default=None)
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")  # ata
    source: Mapped[str] = mapped_column(default="manual")
    external_id: Mapped[str | None] = mapped_column(String(200), unique=True, default=None)

    project: Mapped[Project | None] = relationship(lazy="joined")

    def __str__(self) -> str:
        return self.title or "Sem título"


class Choice(Base):
    """Uma opção cadastrada: categoria, etiqueta, área da vida, responsável."""

    __tablename__ = "choices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    catalog: Mapped[str] = mapped_column(String(40), index=True)
    value: Mapped[str] = mapped_column(String(80))
    label: Mapped[str] = mapped_column(default="")
    color: Mapped[str] = mapped_column(String(20), default="gray")
    position: Mapped[int] = mapped_column(default=0)
    archived: Mapped[bool] = mapped_column(default=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "catalog": self.catalog,
            "value": self.value,
            "label": self.label,
            "color": self.color,
            "position": self.position,
            "archived": self.archived,
        }
