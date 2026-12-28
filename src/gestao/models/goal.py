from datetime import date

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Record


class Goal(Record):
    """Uma meta de vida, dentro de uma área (saúde, trabalho, aprendizado…).

    `kind` e `category` são do tempo em que metas eram tetos de despesa; ficam
    na tabela para não quebrar bancos antigos, mas a interface não usa mais.
    """

    __tablename__ = "goals"

    name: Mapped[str] = mapped_column(default="")
    area: Mapped[str | None] = mapped_column(default=None)
    status: Mapped[str | None] = mapped_column(default="nao_iniciada")
    progress: Mapped[int | None] = mapped_column(default=None)  # 0 a 100
    target_on: Mapped[date | None] = mapped_column(default=None)
    icon: Mapped[str | None] = mapped_column(default=None)
    amount_cents: Mapped[int] = mapped_column(default=0)  # custo ou alvo, se houver
    notes: Mapped[str] = mapped_column(Text, default="")

    kind: Mapped[str] = mapped_column(default="vida")
    category: Mapped[str | None] = mapped_column(default=None)

    def __str__(self) -> str:
        return self.name or "Sem título"
