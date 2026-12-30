"""O mês em grade: tarefas, lançamentos, eventos da agenda e agendados dos agentes, dia a dia."""

from calendar import Calendar
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, TRANSACTIONS, Collection
from gestao.domain.formats import format_brl, month_name
from gestao.domain.properties import Kind
from gestao.i18n import current, t, ui
from gestao.models import Event, Meeting, Task, Transaction
from gestao.models.project import family_ids
from gestao.services import packages
from gestao.services.records import RecordService

_WEEK = Calendar(firstweekday=6)  # semana começa no domingo
WEEKDAYS = ui(("dom", "seg", "ter", "qua", "qui", "sex", "sáb"))
WEEKDAYS_LONG = ui(("domingo", "segunda", "terça", "quarta", "quinta", "sexta", "sábado"))
_MEETING_MINUTES = 60  # reunião não guarda o fim: conta uma hora
_EVENT_MINUTES = 30
# Cor quando o item não tem projeto nem categoria. Com projeto, tarefas e
# recebimentos levam a cor dele; contas levam a cor da categoria.
KIND_COLORS = {
    "task": "gray",
    "meeting": "purple",
    "income": "blue",
    "expense": "orange",
    "event": "green",
    "schedule": "pink",
    "app": "brown",
}
KIND_LABELS = ui(
    {
        "task": "Tarefas",
        "meeting": "Reuniões",
        "income": "Recebimentos",
        "expense": "Contas",
        "event": "Google Agenda",
        "schedule": "Agendados",
        "app": "Apps",
    }
)


@dataclass(frozen=True, slots=True)
class Item:
    """Uma linha dentro de um dia. `kind` decide a cor da marca."""

    kind: str  # task | meeting | income | expense | event | schedule | app
    title: str
    color: str = "gray"  # cor de etiqueta: projeto da tarefa, tipo do lançamento
    detail: str = ""  # hora do evento ou valor do lançamento
    done: bool = False
    late: bool = False
    collection: str = ""  # quando abre no painel lateral
    record_id: str = ""
    tip: dict = field(default_factory=dict)
    start: str = ""  # "14:30": com hora, entra na grade de horas da visão de dia
    end: str = ""
    href: str = ""  # quando abre uma página em vez da ficha (agendado)
    date_field: str = ""  # nas listas de apps, o campo que muda ao arrastar para outro dia
    time_field: str = ""


@dataclass(frozen=True, slots=True)
class Day:
    date: date
    in_month: bool
    is_today: bool
    items: list[Item]


@dataclass(frozen=True, slots=True)
class Month:
    first: date
    weeks: list[list[Day]]
    counts: dict[str, int]
    projects: bool = False  # algum item do mês leva a cor do projeto ou da categoria
    week: date | None = None  # domingo da semana, na visão semanal
    day: date | None = None  # o dia, na visão de dia

    @property
    def title(self) -> str:
        if current() != "pt":
            return self._title_abroad()
        if self.day:
            return (
                f"{WEEKDAYS_LONG[(self.day.weekday() + 1) % 7]}, {self.day.day} de "
                f"{month_name(self.day)} de {self.day.year}"
            )
        if self.week:
            last = self.week + timedelta(days=6)
            if last.month == self.week.month:
                return f"{self.week.day} a {last.day} de {month_name(last)} de {last.year}"
            return f"{self.week.day} de {month_name(self.week)} a {last.day} de {month_name(last)}"
        return f"{month_name(self.first)} de {self.first.year}"

    def _title_abroad(self) -> str:
        """Como nas línguas sem o "de": "Monday, 28 December 2026"."""
        whole = lambda day: f"{day.day} {month_name(day)} {day.year}"  # noqa: E731
        if self.day:
            return f"{t(WEEKDAYS_LONG[(self.day.weekday() + 1) % 7])}, {whole(self.day)}"
        if self.week:
            last = self.week + timedelta(days=6)
            start = str(self.week.day)
            if last.month != self.week.month:
                start = f"{start} {month_name(self.week)}"
            return f"{start} – {whole(last)}"
        return f"{month_name(self.first)} {self.first.year}"

    @property
    def previous(self) -> str:
        if self.day:
            return f"visao=dia&dia={self.day - timedelta(days=1)}"
        if self.week:
            return f"visao=semana&dia={self.week - timedelta(days=7)}"
        return f"mes={self.first - timedelta(days=1):%Y-%m}"

    @property
    def next(self) -> str:
        if self.day:
            return f"visao=dia&dia={self.day + timedelta(days=1)}"
        if self.week:
            return f"visao=semana&dia={self.week + timedelta(days=7)}"
        return f"mes={self.first + timedelta(days=32):%Y-%m}"


def app_lists() -> list[Collection]:
    """As listas dos apps do Marketplace que têm data. As de um app com tela própria ficam
    fora: são o registro interno dele (cada dia marcado de um hábito), não um compromisso."""
    return [
        c
        for c in COLLECTIONS.values()
        if c.package and c.date_field and packages.screen_of(c.slug) is None
    ]


def parse_month(raw: str | None, today: date) -> date:
    """`2026-12` vira o primeiro dia do mês; qualquer outra coisa, o mês atual."""
    try:
        year, month = (raw or "").split("-")
        return date(int(year), int(month), 1)
    except ValueError:
        return today.replace(day=1)


def parse_day(raw: str | None, today: date) -> date:
    try:
        return date.fromisoformat(raw or "")
    except ValueError:
        return today


def month(
    session: Session,
    first: date,
    today: date,
    *,
    week: date | None = None,
    day: date | None = None,
    project_id: str | None = None,
    schedules: Iterable[dict[str, Any]] = (),
) -> Month:
    """O mês em grade; com `week`, só a semana (de domingo a sábado) desse dia.
    Com `project_id`, só o que é do projeto, sem os eventos soltos da agenda.
    `schedules` são os agendados dos agentes (ScheduleStore.list), que moram no cofre."""
    if day:
        sunday = None
        weeks = [[day]]
        first = day.replace(day=1)
    elif week:
        sunday = week - timedelta(days=(week.weekday() + 1) % 7)
        weeks = [[sunday + timedelta(days=i) for i in range(7)]]
        first = (sunday + timedelta(days=3)).replace(day=1)  # o mês da quarta-feira
    else:
        sunday = None
        weeks = _WEEK.monthdatescalendar(first.year, first.month)
    days = between(
        session, weeks[0][0], weeks[-1][-1], today, project_id=project_id, schedules=schedules
    )
    shown = [
        i
        for when, items in days.items()
        if sunday or day or when.month == first.month
        for i in items
    ]
    return Month(
        first=first,
        weeks=[
            [
                Day(
                    when,
                    bool(sunday or day) or when.month == first.month,
                    when == today,
                    days[when],
                )
                for when in week
            ]
            for week in weeks
        ],
        counts={kind: sum(1 for i in shown if i.kind == kind) for kind in KIND_COLORS},
        projects=any(i.color != KIND_COLORS.get(i.kind) for i in shown),
        week=sunday,
        day=day,
    )


def between(
    session: Session,
    start: date,
    end: date,
    today: date,
    *,
    project_id: str | None = None,
    schedules: Iterable[dict[str, Any]] = (),
) -> dict[date, list[Item]]:
    """Os itens de cada dia, de `start` a `end`, já na ordem em que aparecem."""
    days: dict[date, list[Item]] = {
        start + timedelta(days=i): [] for i in range((end - start).days + 1)
    }
    family = family_ids(session, project_id) if project_id else []
    of_project = (lambda model: model.project_id.in_(family)) if project_id else (lambda _: True)

    meetings = session.scalars(
        select(Meeting)
        .where(Meeting.deleted_at.is_(None), Meeting.day.between(start, end), of_project(Meeting))
        .order_by(Meeting.time, Meeting.created_at)
    ).unique()
    linked = set()
    for meeting in meetings:
        if meeting.external_id:
            linked.add(meeting.external_id)
        days[meeting.day].append(
            Item(
                "meeting",
                str(meeting),
                meeting.project.tone if meeting.project else KIND_COLORS["meeting"],
                meeting.time,
                done=meeting.status == "realizada",
                collection="reunioes",
                record_id=meeting.id,
                start=meeting.time,
                end=_plus(meeting.time, _MEETING_MINUTES),
            )
        )

    events = session.scalars(
        select(Event)
        .where(Event.day <= end, Event.end_day >= start)
        .order_by(Event.time, Event.title)
    )
    for event in [] if project_id else events:
        if event.external_id in linked:  # já aparece como reunião
            continue
        item = Item(
            "event",
            str(event),
            KIND_COLORS["event"],
            event.time,
            tip=_tip(
                str(event),
                [
                    [t("Horário"), event.time or t("Dia inteiro")],
                    [t("Agenda"), event.calendar],
                    [t("Local"), event.location],
                ],
            ),
        )
        for offset in range((min(event.end_day, end) - max(event.day, start)).days + 1):
            when = max(event.day, start) + timedelta(days=offset)
            # Com hora, só o primeiro dia vai para a grade de horas; os outros ficam no topo.
            timed = event.time and when == event.day
            days[when].append(
                replace(
                    item,
                    start=event.time if timed else "",
                    end=(event.end_time or _plus(event.time, _EVENT_MINUTES)) if timed else "",
                )
            )

    tasks = session.scalars(
        select(Task)
        .where(Task.deleted_at.is_(None), Task.due_on.between(start, end), of_project(Task))
        .order_by(Task.created_at)
    ).unique()
    for task in tasks:
        done = task.status == "concluida"
        days[task.due_on].append(
            Item(
                "task",
                str(task),
                task.project.tone if task.project else KIND_COLORS["task"],
                done=done,
                late=not done and task.due_on < today,
                collection="tarefas",
                record_id=task.id,
                # Com hora, a tarefa vai para a grade do dia (meia hora de bloco).
                start=task.due_time or "",
                end=_plus(task.due_time, _EVENT_MINUTES) if task.due_time else "",
            )
        )

    entries = session.scalars(
        select(Transaction)
        .where(
            Transaction.deleted_at.is_(None),
            Transaction.due_on.between(start, end),
            of_project(Transaction),
        )
        .order_by(Transaction.created_at)
    ).unique()
    for entry in entries:
        paid = entry.status == "pago"
        days[entry.due_on].append(
            Item(
                kind := "income" if entry.kind == "receita" else "expense",
                str(entry),
                _entry_color(entry, kind),
                ("+" if kind == "income" else "") + format_brl(entry.amount_cents),
                done=paid,
                late=not paid and entry.due_on < today,
                collection="lancamentos",
                record_id=entry.id,
            )
        )

    for collection in app_lists():
        clock = next((p.name for p in collection.properties if p.kind is Kind.TIME), "")
        for record in RecordService(session).find(
            collection, between=(collection.date_field, start, end)
        ):
            project = record.project
            if project_id and (project is None or project.id not in family):
                continue
            hour = (getattr(record, clock) or "") if clock else ""
            days[getattr(record, collection.date_field)].append(
                Item(
                    "app",
                    str(record),
                    project.tone if project else KIND_COLORS["app"],
                    hour,
                    done=bool(collection.done)
                    and all(getattr(record, k) == v for k, v in collection.done.items()),
                    collection=collection.slug,
                    record_id=record.id,
                    start=hour,
                    end=_plus(hour, _EVENT_MINUTES),
                    date_field=collection.date_field,
                    time_field=clock,
                )
            )

    for schedule in schedules:
        if project_id and (schedule.get("options") or {}).get("project") not in family:
            continue
        for when in days:
            if item := _scheduled(schedule, when, today):
                days[when].append(item)

    # Compromissos primeiro, na ordem do dia; os agendados por último: um que roda todo
    # dia não pode tirar uma tarefa das linhas que cabem no mês.
    rank = {"meeting": 0, "event": 0, "schedule": 2}
    for items in days.values():
        items.sort(
            key=lambda i: (rank.get(i.kind, 1), i.detail if rank.get(i.kind, 1) != 1 else "")
        )
    return days


def _scheduled(schedule: dict[str, Any], when: date, today: date) -> Item | None:
    """O agendado neste dia. Para a frente, os dias em que ele vai rodar; para trás, só o
    da última vez, que é o que fica gravado."""
    ran = str(schedule.get("last_run") or "").startswith(when.isoformat())
    comes = when >= today and schedule.get("enabled") and when.weekday() in schedule["days"]
    if not ran and not comes:
        return None
    clock = schedule["time"]
    return Item(
        "schedule",
        schedule["title"],
        KIND_COLORS["schedule"],
        clock,
        done=ran,
        start=clock,
        end=_plus(clock, _EVENT_MINUTES),
        href=f"/ia/agendados#agendada-{schedule['id']}",
    )


def _minutes(clock: str) -> int | None:
    try:
        hours, minutes = clock.split(":")
        return int(hours) * 60 + int(minutes)
    except ValueError:
        return None


def _plus(clock: str, minutes: int) -> str:
    start = _minutes(clock)
    if start is None:
        return ""
    end = min(start + minutes, 23 * 60 + 59)
    return f"{end // 60:02d}:{end % 60:02d}"


@dataclass(frozen=True, slots=True)
class Slot:
    """Um item com hora na grade do dia: posição em minutos e coluna (quando há
    itens ao mesmo tempo, eles dividem a largura)."""

    item: Item
    top: int  # minutos desde a meia-noite
    height: int  # minutos
    lane: int
    lanes: int


def day_grid(items: list[Item]) -> tuple[list[Slot], list[Item]]:
    """Separa os itens do dia: com hora (posicionados na grade) e sem hora (no topo)."""
    timed, loose = [], []
    for item in items:
        top = _minutes(item.start)
        if top is None:
            loose.append(item)
            continue
        bottom = _minutes(item.end) or top + _EVENT_MINUTES
        timed.append((top, max(bottom - top, 20), item))
    timed.sort(key=lambda t: (t[0], -t[1]))
    slots: list[Slot] = []
    group: list[tuple[int, int, int, Item]] = []  # itens que se sobrepõem entre si
    group_end = -1

    def close() -> None:
        lanes = max((lane for *_, lane, _ in group), default=-1) + 1
        slots.extend(Slot(item, top, height, lane, lanes) for top, height, lane, item in group)

    for top, height, item in timed:
        if top >= group_end and group:
            close()
            group, group_end = [], -1
        busy = {lane for t, h, lane, _ in group if t + h > top}
        lane = next(i for i in range(len(group) + 1) if i not in busy)
        group.append((top, height, lane, item))
        group_end = max(group_end, top + height)
    if group:
        close()
    return slots, loose


def _entry_color(entry: Transaction, kind: str) -> str:
    if kind == "income" and entry.project:
        return entry.project.tone
    option = TRANSACTIONS.prop("category").option(entry.category)
    if kind == "expense" and option:
        return option.color
    return KIND_COLORS[kind]


def _tip(title: str, rows: list[list[str]]) -> dict:
    return {"title": title, "rows": [[label, value, ""] for label, value in rows if value]}
