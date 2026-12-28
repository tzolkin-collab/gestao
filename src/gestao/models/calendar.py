"""Espelho local da agenda externa e as credenciais das contas conectadas.

Eventos não são registros editáveis: a origem é a agenda do Google, e cada
sincronização refaz o espelho. Por isso não passam pelo log de mudanças.
"""

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Base, new_id, utcnow


class Event(Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(20), index=True)
    external_id: Mapped[str] = mapped_column(String(200), index=True)
    calendar: Mapped[str] = mapped_column(default="")
    title: Mapped[str] = mapped_column(default="")
    day: Mapped[date] = mapped_column(index=True)
    end_day: Mapped[date]  # último dia em que o evento aparece (inclusive)
    time: Mapped[str] = mapped_column(String(5), default="")  # "14:30"; vazio = dia inteiro
    end_time: Mapped[str | None] = mapped_column(String(5), default="")  # fim, no mesmo dia
    location: Mapped[str] = mapped_column(default="")
    url: Mapped[str] = mapped_column(default="")

    def __str__(self) -> str:
        return self.title or "Sem título"


class Credential(Base):
    """Tokens de uma conta externa. Ficam só nesta máquina, no banco local."""

    __tablename__ = "credentials"

    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
