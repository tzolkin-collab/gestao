"""Base dos registros sincronizáveis.

Todo registro tem id UUID gerado no cliente, carimbos de tempo e exclusão
lógica. É isso que permite, depois, mesclar a máquina com um banco em nuvem
sem colisão de ids e sem perder exclusões.
"""

from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class Record(Base):
    __abstract__ = True

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, index=True
    )

    def to_dict(self) -> dict[str, Any]:
        """Retrato do registro em tipos JSON; é o que vai para o log de mudanças."""
        return {
            column.key: _jsonable(getattr(self, column.key)) for column in self.__table__.columns
        }


def _jsonable(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date | datetime) else value
