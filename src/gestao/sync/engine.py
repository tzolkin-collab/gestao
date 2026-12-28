"""Envio das mudanças locais para um armazenamento remoto."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

from sqlalchemy import Date, DateTime, func, select
from sqlalchemy.orm import Session

from gestao.models import Change, SyncState
from gestao.models.base import utcnow


class RemoteStore(Protocol):
    def push(self, changes: Sequence[Change]) -> Sequence[int] | None:
        """Aplica as mudanças na nuvem, em ordem de `seq`, e devolve os `seq`
        recusados (ou nada, se aceitou tudo). Falha de rede ou de login é exceção.

        Cada `payload` é o registro inteiro, então o adaptador pode fazer
        upsert por id e resolver conflitos por `updated_at` (vence o mais novo).
        Deve ser idempotente: o mesmo lote pode chegar duas vezes.
        """
        ...


@dataclass(frozen=True, slots=True)
class SyncStatus:
    remote_configured: bool
    pending: int
    last_synced_at: datetime | None


class SyncEngine:
    def __init__(self, session: Session, remote: RemoteStore | None) -> None:
        self.session = session
        self.remote = remote

    def status(self) -> SyncStatus:
        pending = self.session.scalar(
            select(func.count()).select_from(Change).where(Change.synced_at.is_(None))
        )
        last = self.session.scalar(select(func.max(Change.synced_at)))
        return SyncStatus(self.remote is not None, pending or 0, last)

    def push_pending(self, batch_size: int = 500) -> int:
        """Envia um lote. Só marca como sincronizado o que o remoto aceitou."""
        if self.remote is None:
            return 0
        changes = list(
            self.session.scalars(
                select(Change)
                .where(Change.synced_at.is_(None))
                .order_by(Change.seq)
                .limit(batch_size)
            )
        )
        if not changes:
            return 0
        refused = set(self.remote.push(changes) or ())
        now = utcnow()
        accepted = [change for change in changes if change.seq not in refused]
        for change in accepted:
            change.synced_at = now
        self.session.commit()
        return len(accepted)

    def enqueue_unlogged(self) -> int:
        """Põe na fila o que mudou sem passar pelo `RecordService` (a arrumação de
        contatos repetidos, por exemplo, junta e apaga fichas direto no banco).
        Compara cada registro com o último retrato dele no log; os carimbos de
        hora ficam de fora, porque voltam do SQLite sem fuso."""
        from gestao.domain.collections import CORE, get_collection

        added = 0
        for slug in CORE:  # as listas dos pacotes ficam só neste PC
            last_seq = (
                select(func.max(Change.seq)).where(Change.entity == slug).group_by(Change.entity_id)
            )
            logged = {
                change.entity_id: change.payload
                for change in self.session.scalars(select(Change).where(Change.seq.in_(last_seq)))
            }
            for record in self.session.scalars(select(get_collection(slug).model)):
                now = record.to_dict()
                if _content(now) == _content(logged.get(record.id)):
                    continue
                op = (
                    "delete" if record.deleted_at else "update" if record.id in logged else "create"
                )
                self.session.add(
                    Change(entity=slug, entity_id=record.id, op=op, payload=now, author="sync")
                )
                added += 1
        if added:
            self.session.commit()
        return added

    def pull_all(self) -> int:
        """Traz o que outros aparelhos mudaram e aplica aqui. Devolve quantas
        mudanças entraram. O cursor só anda depois que a página foi gravada."""
        pull = getattr(self.remote, "pull", None)
        if pull is None:
            return 0
        state = self.session.get(SyncState, _CURSOR)
        if state is None:
            state = SyncState(key=_CURSOR, value="0")
            self.session.add(state)
        applied = 0
        while True:
            page = pull(int(state.value or 0))
            applied += sum(self.apply_remote(change) for change in page["changes"])
            state.value = str(page["cursor"])
            self.session.commit()
            if not page.get("more"):
                return applied

    def apply_remote(self, change: dict[str, Any]) -> bool:
        """Grava aqui uma mudança vinda da nuvem, se for mais nova que a daqui.

        Não passa pelo `RecordService`: o registro já foi validado onde nasceu, e
        gravar por lá poria a mudança de novo na fila de envio. Ela entra no log
        já marcada como sincronizada, para aparecer na linha do tempo e a tela
        se redesenhar."""
        from gestao.domain.collections import COLLECTIONS

        collection = COLLECTIONS.get(change.get("entity", ""))
        payload = change.get("payload")
        if collection is None or not isinstance(payload, dict):
            return False
        model = collection.model
        incoming = _moment(payload.get("updated_at"))
        record = self.session.get(model, change["entity_id"])
        if record is not None and incoming is not None and _naive(record.updated_at) > incoming:
            return False  # a versão daqui é mais nova e já está (ou vai) na nuvem
        created = record is None
        if created:
            record = model(id=change["entity_id"])
            self.session.add(record)
        for column in model.__table__.columns:
            if column.key == "id" or column.key not in payload:
                continue
            value = payload[column.key]
            if value is None and not column.nullable:
                continue
            if value is not None and isinstance(column.type, DateTime):
                value = _moment(value)
                value = value.replace(tzinfo=UTC) if value else None
            elif value is not None and isinstance(column.type, Date):
                value = date.fromisoformat(str(value)[:10])
            setattr(record, column.key, value)
        self.session.flush()
        if created:
            # Na criação, o SQLAlchemy troca um None pelo valor padrão da coluna.
            # O vazio que veio da nuvem é o dado: devolve o None e grava de novo.
            for column in model.__table__.columns:
                if column.nullable and column.key in payload and payload[column.key] is None:
                    setattr(record, column.key, None)
            self.session.flush()
        self.session.add(
            Change(
                entity=collection.slug,
                entity_id=record.id,
                op=change.get("op") or "update",
                payload=record.to_dict(),
                author="nuvem",
                synced_at=utcnow(),
            )
        )
        return True

    def push_all(self, batch_size: int = 500) -> int:
        """Esvazia a fila, lote a lote. Para quando um lote não anda (só recusadas)."""
        if self.remote is not None:
            self.enqueue_unlogged()
        total = 0
        while sent := self.push_pending(batch_size):
            total += sent
        return total


_STAMPS = ("created_at", "updated_at")
_CURSOR = "pull_cursor"


def _moment(text: Any) -> datetime | None:
    """Data e hora ISO, com ou sem fuso, como UTC sem fuso (para comparar)."""
    try:
        return _naive(datetime.fromisoformat(str(text)))
    except ValueError:
        return None


def _naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _content(payload: dict | None) -> dict | None:
    """O retrato sem os carimbos; da exclusão, só se aconteceu."""
    if payload is None:
        return None
    content = {key: value for key, value in payload.items() if key not in _STAMPS}
    content["deleted_at"] = content.get("deleted_at") is not None
    return content
