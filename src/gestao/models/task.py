from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from gestao.models.base import Record

if TYPE_CHECKING:
    from gestao.models.project import Project


class Task(Record):
    __tablename__ = "tasks"

    title: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="a_fazer", index=True)
    priority: Mapped[str | None] = mapped_column(default=None)
    assignee: Mapped[str | None] = mapped_column(default=None)
    due_on: Mapped[date | None] = mapped_column(default=None, index=True)
    due_time: Mapped[str | None] = mapped_column(default=None)  # "HH:MM"; sem hora, o dia todo
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )
    icon: Mapped[str | None] = mapped_column(default=None)
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    # Subtarefa: mora dentro de outra tarefa, como os sub-itens do Notion.
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), default=None, index=True)

    project: Mapped[Project | None] = relationship(lazy="joined")
    parent: Mapped[Task | None] = relationship(remote_side="Task.id", lazy="joined", join_depth=1)

    def __str__(self) -> str:
        return self.title or "Sem título"
