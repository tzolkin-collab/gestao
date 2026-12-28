"""Lançamentos que se repetem todo mês.

Ligar a repetição num lançamento cria as cópias dos próximos meses, pendentes,
no mesmo dia (ou no último dia, em meses mais curtos). Desligar apaga as cópias
posteriores a ele; ele e as anteriores ficam como estão. Ao abrir o app, as
séries ativas são estendidas para manter sempre um ano à frente.
"""

from calendar import monthrange
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import TRANSACTIONS
from gestao.models import Transaction
from gestao.models.base import new_id
from gestao.services.records import RecordError, RecordService

MONTHLY = "mensal"
AHEAD_MONTHS = 12  # o lançamento e mais 11 meses
_COPIED = ("description", "kind", "amount_cents", "category", "project_id", "tags", "notes")


def changed(service: RecordService, record: Transaction) -> None:
    """Chamado pelo RecordService quando a repetição de um lançamento muda."""
    if record.recurrence == MONTHLY:
        if record.due_on is None:
            raise RecordError("Defina a data antes de repetir todo mês.")
        record.series_id = record.series_id or new_id()
        _fill(service, record, record.due_on)
    elif record.series_id:
        for later in _members(service.session, record.series_id):
            if (
                later.id != record.id
                and later.due_on
                and later.due_on > (record.due_on or date.min)
            ):
                service.delete(TRANSACTIONS, later.id)


def extend(session: Session, today: date) -> int:
    """Estende as séries ativas até um ano à frente de hoje. Devolve quantos criou."""
    service = RecordService(session)
    latest: dict[str, Transaction] = {}
    for item in session.scalars(
        select(Transaction).where(
            Transaction.deleted_at.is_(None), Transaction.series_id.is_not(None)
        )
    ).unique():
        current = latest.get(item.series_id)
        if item.due_on and (current is None or item.due_on > current.due_on):
            latest[item.series_id] = item
    return sum(
        _fill(service, last, today) for last in latest.values() if last.recurrence == MONTHLY
    )


def _fill(service: RecordService, source: Transaction, start: date) -> int:
    """Garante uma cópia por mês, de `start` até AHEAD_MONTHS meses depois."""
    created = 0
    taken = {
        (t.due_on.year, t.due_on.month)
        for t in _members(service.session, source.series_id)
        if t.due_on
    }
    taken.add((source.due_on.year, source.due_on.month))
    for offset in range(AHEAD_MONTHS):
        month = _shift(start, offset)
        if (month.year, month.month) in taken or month < _shift(source.due_on, 0):
            continue
        day = min(source.due_on.day, monthrange(month.year, month.month)[1])
        # Os campos copiados já foram validados no original: vão direto, sem
        # passar de novo pela leitura de valores digitados (R$ 195 viraria 19.500).
        service.create(
            TRANSACTIONS,
            {"status": "pendente", "due_on": month.replace(day=day), "recurrence": MONTHLY},
            internal={name: getattr(source, name) for name in _COPIED}
            | {"series_id": source.series_id},
        )
        created += 1
    return created


def _members(session: Session, series_id: str) -> list[Transaction]:
    session.flush()
    return list(
        session.scalars(
            select(Transaction).where(
                Transaction.series_id == series_id, Transaction.deleted_at.is_(None)
            )
        ).unique()
    )


def _shift(day: date, offset: int) -> date:
    index = day.year * 12 + (day.month - 1) + offset
    return date(index // 12, index % 12 + 1, 1)
