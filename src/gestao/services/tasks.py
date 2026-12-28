"""Resumo das tarefas: o que está aberto, atrasado, para hoje e concluído na semana."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.i18n import Ui, ui
from gestao.models import Task

_DONE = "concluida"


@dataclass(frozen=True, slots=True)
class TaskSummary:
    open: int
    overdue: int
    today: int
    unassigned: int
    done_week: int


def summary(session: Session, today: date) -> TaskSummary:
    tasks = list(session.scalars(select(Task).where(Task.deleted_at.is_(None))).unique())
    pending = [t for t in tasks if t.status != _DONE]
    since = datetime.now(UTC) - timedelta(days=7)
    return TaskSummary(
        open=len(pending),
        overdue=sum(1 for t in pending if t.due_on and t.due_on < today),
        today=sum(1 for t in pending if t.due_on == today),
        unassigned=sum(1 for t in pending if not t.assignee),
        done_week=sum(1 for t in tasks if t.status == _DONE and _aware(t.updated_at) >= since),
    )


_PRIORITY = {"urgente": 0, "alta": 1, "media": 2, "média": 2, "baixa": 3}


def due_by(session: Session, today: date) -> list[Task]:
    """O que pede atenção hoje (widget Hoje): em aberto, com prazo até hoje. As atrasadas
    vêm antes, da mais antiga à mais nova; no mesmo dia, a hora marcada e depois a
    prioridade."""
    found = session.scalars(
        select(Task).where(
            Task.deleted_at.is_(None),
            Task.status != _DONE,
            Task.due_on.is_not(None),
            Task.due_on <= today,
        )
    ).unique()
    return sorted(
        found,
        key=lambda t: (
            t.due_on,
            t.due_time or "99:99",
            _PRIORITY.get((t.priority or "").lower(), 9),
            t.title.lower(),
        ),
    )


def coming(session: Session, today: date, days: int = 7) -> list[Task]:
    """Em aberto e com prazo nos próximos `days` dias (sem hoje), na mesma ordem."""
    found = session.scalars(
        select(Task).where(
            Task.deleted_at.is_(None),
            Task.status != _DONE,
            Task.due_on > today,
            Task.due_on <= today + timedelta(days=days),
        )
    ).unique()
    return sorted(
        found,
        key=lambda t: (
            t.due_on,
            t.due_time or "99:99",
            _PRIORITY.get((t.priority or "").lower(), 9),
            t.title.lower(),
        ),
    )


def open_groups(
    session: Session, today: date, project_ids: list[str] | None = None
) -> list[tuple[str, list[Task]]]:
    """Tudo o que está em aberto, por prazo (aba Tarefas da sessão). Com `project_ids`, só
    as desses projetos. Só vêm os grupos que têm tarefa."""
    query = select(Task).where(Task.deleted_at.is_(None), Task.status != _DONE)
    if project_ids is not None:
        query = query.where(Task.project_id.in_(project_ids))
    week = today + timedelta(days=7)
    groups: dict[str, list[Task]] = {
        name: [] for name in ui(("Atrasadas", "Hoje", "Próximos 7 dias", "Mais para a frente"))
    }
    groups[Ui("Sem prazo")] = []
    found = sorted(
        session.scalars(query).unique(),
        key=lambda t: (
            t.due_on or date.max,
            t.due_time or "99:99",
            _PRIORITY.get((t.priority or "").lower(), 9),
            t.title.lower(),
        ),
    )
    for task in found:
        if task.due_on is None:
            name = "Sem prazo"
        elif task.due_on < today:
            name = "Atrasadas"
        elif task.due_on == today:
            name = "Hoje"
        else:
            name = "Próximos 7 dias" if task.due_on <= week else "Mais para a frente"
        groups[name].append(task)
    return [(name, items) for name, items in groups.items() if items]


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
