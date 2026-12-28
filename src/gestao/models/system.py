"""Tabelas de infraestrutura: log de mudanças e histórico de integrações."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Base, utcnow


class Change(Base):
    """Fila de saída da sincronização: uma linha por escrita feita localmente."""

    __tablename__ = "changes"

    seq: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    op: Mapped[str] = mapped_column(String(10))  # create | update | delete | restore
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    # Quem gravou: vazio é a pessoa na tela; "claude", "antigravity" ou o nome da integração.
    author: Mapped[str | None] = mapped_column(String(40), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, index=True
    )


class IntegrationRun(Base):
    __tablename__ = "integration_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    connector: Mapped[str] = mapped_column(String(40), index=True)
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ok: Mapped[bool] = mapped_column(default=True)
    message: Mapped[str] = mapped_column(default="")


class SyncState(Base):
    """O que a sincronização precisa lembrar entre uma volta e outra (o cursor do
    que já foi recebido da nuvem)."""

    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), default="")


class VaultNote(Base):
    """O que este PC sabe da cópia de cada nota do cofre na nuvem (`sync/notes.py`)."""

    __tablename__ = "vault_notes"

    path: Mapped[str] = mapped_column(String(700), primary_key=True)
    # SHA-256 do texto que a nuvem tem; "" se lá a nota está apagada.
    state: Mapped[str] = mapped_column(String(64), default="")
    # Data e tamanho do arquivo quando ele estava igual à nuvem: sem mudar, não é relido.
    mtime: Mapped[float] = mapped_column(default=0.0)
    size: Mapped[int] = mapped_column(default=-1)
