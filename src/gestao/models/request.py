"""O que uma IA pediu para fazer no gestão, e no que deu (services/agent_actions.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Base, utcnow


class AgentRequest(Base):
    __tablename__ = "agent_requests"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(60))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # O que a pessoa leu ao decidir, [[nome, valor]]. Se mudou até a hora do sim, não roda.
    shown: Mapped[list[list[str]]] = mapped_column(JSON, default=list)
    why: Mapped[str] = mapped_column(String(300), default="")
    author: Mapped[str] = mapped_column(String(60), default="")
    # pending, running, done, failed, refused, expired
    state: Mapped[str] = mapped_column(String(20), index=True, default="pending")
    asked: Mapped[bool] = mapped_column(default=True)  # falso: rodou direto, sem perguntar
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
