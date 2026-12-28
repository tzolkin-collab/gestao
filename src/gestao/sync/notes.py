"""Sincronização do cofre (as notas em Markdown) com a nuvem, nos dois sentidos.

As coleções vão pelo log de mudanças; as notas não têm log, porque as IAs e o
próprio usuário escrevem nos arquivos direto. Então cada volta compara o cofre
com o que este PC viu por último (`vault_notes`): o que mudou aqui sobe, e o que
mudou na nuvem desce.

Cada nota sobe com a `base`: o estado que este PC conhecia. A nuvem só aceita se
a nota de lá ainda está nesse estado. Se as duas pontas mexeram na mesma nota, a
versão da nuvem fica no caminho e a daqui vira uma cópia "(conflito ...)" ao lado,
que sobe como nota nova. Nada é perdido, e apagar nunca vence uma edição.

Estado de uma nota: o SHA-256 do texto, ou "" se foi apagada.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.models import SyncState, VaultNote
from gestao.services.vault import Vault, VaultError

log = logging.getLogger("gestao.sync")

# A nuvem recusa nota maior que isto; aqui ela só é pulada e avisada.
NOTE_MAX_BYTES = 1_000_000
_BATCH_BYTES = 800_000
_BATCH_NOTES = 50
# Muitas notas sumindo de uma vez é pasta fora do ar ou movida, não faxina.
_MASS_DELETE = 20
_CURSOR = "notes_cursor"
_GONE = ""


class NotesRemote(Protocol):
    def notes_push(self, notes: list[dict[str, Any]]) -> dict[str, Any]: ...

    def notes_pull(self, since: int) -> dict[str, Any]: ...


@dataclass(slots=True)
class NotesReport:
    sent: int = 0
    received: int = 0
    conflicts: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    held_deletions: int = 0


def state_of(body: bytes | None) -> str:
    return _GONE if body is None else hashlib.sha256(body).hexdigest()


class NotesSync:
    def __init__(self, session: Session, vault: Vault, remote: NotesRemote) -> None:
        self.session = session
        self.vault = vault
        self.remote = remote
        self.report = NotesReport()

    def run(self) -> NotesReport:
        """Uma volta: primeiro desce (para subir já com a base certa), depois sobe."""
        if not self.vault.root.is_dir():
            return self.report  # sem a pasta, nada sobe: não é para apagar a nuvem
        self.pull()
        self.push()
        if self.report.conflicts:
            log.warning("cofre: conflito guardado em %s", ", ".join(self.report.conflicts))
        if self.report.held_deletions:
            log.warning(
                "cofre: %d notas sumiram de uma vez; não apaguei na nuvem",
                self.report.held_deletions,
            )
        for message in self.report.errors:
            log.warning("cofre: %s", message)
        return self.report

    # -- descer --------------------------------------------------------------

    def pull(self) -> None:
        cursor = self.session.get(SyncState, _CURSOR)
        if cursor is None:
            cursor = SyncState(key=_CURSOR, value="0")
            self.session.add(cursor)
        while True:
            page = self.remote.notes_pull(int(cursor.value or 0))
            for note in page.get("notes", []):
                if self._take(note):
                    self.report.received += 1
            cursor.value = str(page["cursor"])
            self.session.commit()  # o cursor só anda com a página gravada
            if not page.get("more"):
                return

    def _take(self, note: dict[str, Any]) -> bool:
        """Põe aqui a versão da nuvem de uma nota. Devolve se o cofre mudou."""
        path = str(note.get("path") or "")
        try:
            target = self.vault.resolve(path)
            path = self.vault.relative(target)
        except (VaultError, ValueError, OSError):
            path = ""
        if not path or any(part.startswith((".", "_")) for part in path.split("/")):
            # Pasta de sistema não aparece na listagem: a nota pareceria apagada.
            self.report.errors.append(f"caminho recusado: {str(note.get('path'))[:80]}")
            return False
        deleted = bool(note.get("deleted"))
        body = None if deleted else str(note.get("body") or "").encode("utf-8")
        cloud = state_of(body)
        local = _read(target)
        here = state_of(local)
        row = self.session.get(VaultNote, path)
        known = row.state if row else None
        changed_here = local is not None and here != known

        if here == cloud:
            self._record(path, target, cloud)
            return False
        if deleted:
            if changed_here:
                # Editada aqui depois de apagada lá: a edição fica e sobe na volta.
                self._record(path, target, cloud, stamp=False)
                return False
            self.vault.trash(path)  # vai para a lixeira do cofre, dá para recuperar
            self._record(path, target, cloud)
            return True
        if changed_here:
            self.report.conflicts.append(self._keep_aside(target, local))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        self._record(path, target, cloud)
        return True

    def _keep_aside(self, target: Path, body: bytes) -> str:
        """Guarda a versão daqui numa nota ao lado. Sem linha em `vault_notes`,
        ela sobe como nota nova."""
        stamp = datetime.now().strftime("%Y-%m-%d %H%M")
        copy, n = target.with_name(f"{target.stem} (conflito {stamp}).md"), 2
        while copy.exists():
            copy = target.with_name(f"{target.stem} (conflito {stamp} {n}).md")
            n += 1
        copy.write_bytes(body)
        return self.vault.relative(copy)

    def _record(self, path: str, target: Path, state: str, *, stamp: bool = True) -> None:
        """Anota o estado que a nuvem tem. Com `stamp`, o arquivo daqui está igual
        a ele, e a data e o tamanho evitam reler o arquivo na próxima volta."""
        row = self.session.get(VaultNote, path)
        if row is None:
            row = VaultNote(path=path)
            self.session.add(row)
        row.state = state
        row.mtime, row.size = _stat(target) if stamp else (0.0, -1)

    # -- subir ---------------------------------------------------------------

    def push(self) -> None:
        rows = {row.path: row for row in self.session.scalars(select(VaultNote))}
        on_disk = {note.path for note in self.vault.notes()}
        outgoing: list[dict[str, Any]] = []
        for path in sorted(on_disk):
            target = self.vault.root / path
            row = rows.get(path)
            stat = _stat(target)
            if row is not None and row.state and (row.mtime, row.size) == stat:
                continue
            body = _read(target)
            if body is None:
                continue  # sumiu entre listar e ler; a próxima volta resolve
            if row is not None and row.state == state_of(body):
                row.mtime, row.size = stat
                continue
            if len(body) > NOTE_MAX_BYTES:
                self.report.skipped.append(path)
                continue
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                self.report.skipped.append(path)
                continue
            outgoing.append(
                {
                    "path": path,
                    "body": text,
                    "base": row.state if row else None,
                    "deleted": False,
                    "_stat": stat,
                    "_state": state_of(body),
                }
            )
        gone = [row for path, row in rows.items() if path not in on_disk and row.state]
        alive = sum(1 for row in rows.values() if row.state)
        if len(gone) > _MASS_DELETE and len(gone) * 2 > alive:
            self.report.held_deletions = len(gone)
            gone = []
        outgoing += [
            {"path": row.path, "body": "", "base": row.state, "deleted": True, "_state": _GONE}
            for row in gone
        ]
        self.session.commit()
        for batch in _batches(outgoing):
            self._send(batch)

    def _send(self, batch: list[dict[str, Any]]) -> None:
        sent = {note["path"]: note for note in batch}
        wire = [{k: v for k, v in note.items() if not k.startswith("_")} for note in batch]
        answer = self.remote.notes_push(wire)
        for done in answer.get("applied", []):
            note = sent.get(done.get("path"))
            if note is None:
                continue
            row = self.session.get(VaultNote, note["path"])
            if row is None:
                row = VaultNote(path=note["path"])
                self.session.add(row)
            row.state = note["_state"]
            row.mtime, row.size = note.get("_stat", (0.0, -1))
            self.report.sent += 1
        for theirs in answer.get("conflicts", []):
            if self._take(theirs):
                self.report.received += 1
        for error in answer.get("errors", []):
            self.report.errors.append(f"{error.get('path')}: {error.get('message')}")
        self.session.commit()


def _read(target: Path) -> bytes | None:
    try:
        return target.read_bytes()
    except OSError:
        return None


def _stat(target: Path) -> tuple[float, int]:
    try:
        stat = target.stat()
    except OSError:
        return (0.0, -1)
    return (stat.st_mtime, stat.st_size)


def _batches(notes: list[dict[str, Any]]):
    batch: list[dict[str, Any]] = []
    size = 0
    for note in notes:
        weight = len(note["body"].encode("utf-8"))
        if batch and (size + weight > _BATCH_BYTES or len(batch) >= _BATCH_NOTES):
            yield batch
            batch, size = [], 0
        batch.append(note)
        size += weight
    if batch:
        yield batch
