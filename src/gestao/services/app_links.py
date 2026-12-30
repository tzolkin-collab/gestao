"""O que liga os apps do Marketplace ao resto do gestão: os hábitos no Início e o passo
seguinte de um registro (o preço que vira proposta, a proposta aceita que vira lançamento).

As datas dos apps no Calendário ficam em `calendar.py`. Aqui cada ligação só existe com os
dois apps ligados e com os campos que ela usa: um pacote de outra pessoa pode ter uma lista
com o mesmo nome. Nada acontece sozinho; é sempre um toque da pessoa na tela.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, TRANSACTIONS, Collection
from gestao.i18n import Ui
from gestao.models import Record, Transaction
from gestao.services.records import RecordError, RecordService


def _list(slug: str, *fields: str) -> Collection | None:
    found = COLLECTIONS.get(slug)
    return found if found and set(fields) <= {p.name for p in found.properties} else None


# -- hábitos no Início -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Habit:
    id: str
    title: str
    done: bool
    streak: int  # dias seguidos; hoje ainda por fazer não quebra a conta


def _marks(session: Session) -> tuple[Collection, Collection] | None:
    habits, marks = _list("habitos"), _list("habitos-marcas", "dia", "feito")
    return (habits, marks) if habits and marks else None


def _is_of(mark: Record, habit: Record) -> bool:
    """A marca guarda o id do hábito; as antigas e as da IA podem ter só o nome."""
    code = (mark.stored or {}).get("codigo")
    return code == habit.id if code else str(mark) == str(habit)


def habits(session: Session, today: date) -> list[Habit]:
    lists = _marks(session)
    if lists is None:
        return []
    service = RecordService(session)
    marks = [m for m in service.find(lists[1]) if m.feito == "sim" and m.dia]
    found = []
    for habit in service.find(lists[0]):
        days = {m.dia for m in marks if _is_of(m, habit)}
        done = today in days
        day = today if done else today - timedelta(days=1)
        streak = 0
        while day in days:
            streak, day = streak + 1, day - timedelta(days=1)
        found.append(Habit(habit.id, str(habit), done, streak))
    return found


def mark_habit(session: Session, habit_id: str, today: date, done: bool) -> None:
    """Marca ou desmarca o hábito hoje. Repetir o pedido não cria outra marca."""
    lists = _marks(session)
    if lists is None:
        raise RecordError("O app Hábitos não está ligado.")
    service = RecordService(session)
    habit = service.get(lists[0], habit_id)
    fields: dict[str, Any] = {"feito": "sim" if done else "nao"}
    if _list("habitos-marcas", "codigo"):  # as versões antigas do app não têm o campo
        fields["codigo"] = habit.id
    today_marks = [
        m for m in service.find(lists[1], filters={"dia": today.isoformat()}) if _is_of(m, habit)
    ]
    for mark in today_marks:
        service.update(lists[1], mark.id, fields)
    if done and not today_marks:
        service.create(lists[1], {"title": str(habit), "dia": today.isoformat(), **fields})


# -- o passo seguinte de um registro ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class Step:
    label: str
    again: str  # o botão quando já foi feito: abre o que existe
    hint: str
    done: str  # o aviso depois de criar
    target: Callable[[], Collection | None]
    ready: Callable[[Record], bool]
    find: Callable[[Session, Record], Record | None]
    make: Callable[[Session, Collection, Record], Record]


def _entry_key(record: Record) -> str:
    return f"proposta:{record.id}"


def _entry_of(session: Session, record: Record) -> Record | None:
    return session.scalars(
        select(Transaction).where(
            Transaction.external_id == _entry_key(record), Transaction.deleted_at.is_(None)
        )
    ).first()


def _make_entry(session: Session, target: Collection, record: Record) -> Record:
    # O lançamento que foi para a lixeira deixa a chave livre para o novo.
    for gone in session.scalars(
        select(Transaction).where(Transaction.external_id == _entry_key(record))
    ):
        gone.external_id = None
    session.flush()
    return RecordService(session).create(
        target,
        {
            "description": str(record),
            "kind": "receita",
            "status": "pendente",
            "due_on": date.today().isoformat(),
            "project_id": (record.stored or {}).get("project_id"),
        },
        internal={"amount_cents": record.valor, "external_id": _entry_key(record)},
    )


def _proposal_of(session: Session, record: Record) -> Record | None:
    model = COLLECTIONS["propostas"].model
    return session.scalars(
        select(model).where(
            model.deleted_at.is_(None),
            func.json_extract(model.stored, "$.preco_id") == record.id,
        )
    ).first()


def _make_proposal(session: Session, target: Collection, record: Record) -> Record:
    return RecordService(session).create(
        target,
        {"title": str(record), "valor": (record.valor or 0) / 100},
        internal={"stored": {"preco_id": record.id}},
    )


# lista de onde sai → (campos que ela precisa ter, o passo)
_STEPS: dict[str, tuple[tuple[str, ...], Step]] = {
    "propostas": (
        ("status", "valor"),
        Step(
            label=Ui("Lançar a receber"),
            again=Ui("Ver o lançamento"),
            hint=Ui("Cria uma receita pendente no Financeiro com este valor."),
            done=Ui("Lançamento criado. Confira a data do recebimento."),
            target=lambda: TRANSACTIONS,
            ready=lambda record: record.status == "aceita" and bool(record.valor),
            find=_entry_of,
            make=_make_entry,
        ),
    ),
    "precos": (
        ("valor",),
        Step(
            label=Ui("Criar proposta"),
            again=Ui("Ver a proposta"),
            hint=Ui("Cria uma proposta no app Propostas com este nome e este valor."),
            done=Ui("Proposta criada. Escolha o cliente."),
            target=lambda: _list("propostas", "valor"),
            ready=lambda record: bool(record.valor),
            find=_proposal_of,
            make=_make_proposal,
        ),
    ),
}


def _step(record: Record, slug: str) -> tuple[Step, Collection] | None:
    fields, step = _STEPS.get(slug, ((), None))
    if step is None or not _list(slug, *fields) or not step.ready(record):
        return None
    target = step.target()
    return (step, target) if target else None


def next_step(session: Session, slug: str, record: Record) -> dict[str, str] | None:
    """O botão da ficha: o que falta fazer com este registro, ou o que já foi feito."""
    found = _step(record, slug)
    if found is None:
        return None
    step, _ = found
    made = step.find(session, record) is not None
    return {"label": step.again if made else step.label, "hint": "" if made else step.hint}


def take_step(session: Session, slug: str, record_id: str) -> dict[str, str]:
    """Dá o passo e devolve o registro criado; se já existe, devolve o que existe."""
    if slug not in COLLECTIONS:
        raise RecordError("Lista desconhecida.")
    record = RecordService(session).get(COLLECTIONS[slug], record_id)
    found = _step(record, slug)
    if found is None:
        raise RecordError("Este registro ainda não tem um próximo passo.")
    step, target = found
    made = step.find(session, record)
    said = "" if made else step.done
    made = made or step.make(session, target, record)
    session.flush()
    return {"collection": target.slug, "id": made.id, "aviso": said}
