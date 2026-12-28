from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from gestao.models.base import Record

if TYPE_CHECKING:
    from gestao.models.project import Project


class Transaction(Record):
    """Um lançamento: receita ou despesa. Valores sempre em centavos, positivos."""

    __tablename__ = "transactions"

    description: Mapped[str] = mapped_column(default="")
    kind: Mapped[str] = mapped_column(default="receita")
    status: Mapped[str] = mapped_column(default="pendente")
    amount_cents: Mapped[int] = mapped_column(default=0)
    due_on: Mapped[date | None] = mapped_column(default=None, index=True)
    category: Mapped[str | None] = mapped_column(default=None)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str | None] = mapped_column(default=None)

    # Repetição: "mensal" ou nada. Todas as cópias de uma conta que se repete
    # compartilham `series_id`, o que permite estender ou cortar a série.
    recurrence: Mapped[str | None] = mapped_column(default=None)
    series_id: Mapped[str | None] = mapped_column(String(36), index=True, default=None)

    # Origem do lançamento: "manual" ou o nome de um conector. `external_id`
    # impede que a mesma cobrança seja importada duas vezes.
    source: Mapped[str] = mapped_column(default="manual")
    external_id: Mapped[str | None] = mapped_column(unique=True, default=None)

    project: Mapped[Project | None] = relationship(back_populates="transactions", lazy="joined")

    def __str__(self) -> str:
        return self.description or "Sem título"
