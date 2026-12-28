"""O turno como coisa gravada: cada rodada dos agentes numa conversa tem uma ficha (quem,
quando, como terminou) e um arquivo só de acréscimo com os eventos que foram à tela, um
por linha e numerados.

Fica ao lado do JSON da conversa:

    Chats/.dados/<conversa>/turnos/<turno>.json     a ficha
    Chats/.dados/<conversa>/turnos/<turno>.ndjson   os eventos

Com isso o que antes vivia só na memória do app passa a sobreviver a ele: reabrir a
tela, reconectar ou reiniciar o app lê a mesma história, a partir do número que já tem.

Estados: `running`, `done`, `stopped`, `failed` e `interrupted` (o app caiu ou foi
fechado no meio). Os nomes são os que a tela já usa para o fim de uma sessão.
"""

from __future__ import annotations  # `list` também é um método do TurnLog

import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

log = logging.getLogger("gestao.turns")

_DATA = "Chats/.dados"
_CHAT = re.compile(r"[0-9a-f]{32}")
_TURN = re.compile(r"\d{8}T\d{6}-\d{6}")
RUNNING = "running"
INTERRUPTED = "interrupted"
KEEP = 20  # turnos guardados por conversa; os eventos dos mais antigos são apagados
_POLL = 0.2  # de quanto em quanto quem acompanha ao vivo olha o arquivo


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def alive(pid: int) -> bool:
    """O processo ainda existe? (No Windows, `os.kill(pid, 0)` mataria o processo.)"""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)


def _write(file: Path, data: dict[str, Any]) -> None:
    """Troca o arquivo de uma vez: ninguém lê uma ficha pela metade."""
    draft = file.with_name(f"{file.name}.{uuid4().hex[:8]}.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(20):
        try:
            draft.replace(file)
            return
        except PermissionError:  # no Windows, alguém está lendo neste instante
            if attempt == 19:
                draft.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


class Turn:
    """Um turno em andamento: recebe os eventos e, no fim, o estado."""

    def __init__(self, folder: Path, meta: dict[str, Any]) -> None:
        self.id: str = meta["id"]
        self.chat: str = meta["chat"]
        self._meta = meta
        self._file = folder / f"{self.id}.json"
        self._lock = threading.Lock()
        self._seq = 0
        self._closed = False
        # Uma linha por evento, sem guardar na memória: se o app cair, o que saiu fica.
        self._log = (folder / f"{self.id}.ndjson").open("a", encoding="utf-8", buffering=1)

    def append(self, event: dict[str, Any]) -> int:
        """Grava o evento e devolve o número dele (1, 2, 3…)."""
        with self._lock:
            if self._closed:
                return self._seq
            self._seq += 1
            self._log.write(json.dumps({"seq": self._seq, **event}, ensure_ascii=False) + "\n")
            return self._seq

    def finish(self, state: str, error: str = "") -> None:
        """O último evento é o fim: quem acompanha sabe que não vem mais nada."""
        with self._lock:
            if self._closed:
                return
            self._seq += 1
            end: dict[str, Any] = {"seq": self._seq, "agent": "", "end": state}
            if error:
                end["error"] = error
            self._log.write(json.dumps(end, ensure_ascii=False) + "\n")
            self._log.close()
            self._closed = True
            self._meta.update(state=state, ended=_now(), events=self._seq)
            if error:
                self._meta["error"] = error
        try:
            _write(self._file, self._meta)
        except OSError:
            # O fim já está no arquivo de eventos; a ficha é corrigida na próxima subida.
            log.exception("turno %s: não consegui gravar a ficha", self.id)


class TurnLog:
    def __init__(self, vault_root: Path) -> None:
        self.root = vault_root

    def _folder(self, chat_id: str) -> Path:
        if not _CHAT.fullmatch(chat_id):
            raise ValueError("Conversa inválida.")
        return self.root / _DATA / chat_id / "turnos"

    def _events_file(self, chat_id: str, turn_id: str) -> Path:
        if not _TURN.fullmatch(turn_id):
            raise ValueError("Turno inválido.")
        return self._folder(chat_id) / f"{turn_id}.ndjson"

    # -- abrir ---------------------------------------------------------------------------

    def open(self, chat_id: str, agents: list[str], origin: str = "user") -> Turn:
        folder = self._folder(chat_id)
        folder.mkdir(parents=True, exist_ok=True)
        meta = {
            # Data, hora e microssegundos: a ordem dos nomes é a ordem dos turnos.
            "id": f"{datetime.now():%Y%m%dT%H%M%S-%f}",
            "chat": chat_id,
            "state": RUNNING,
            "agents": agents,
            "origin": origin,  # user, mae, filhas, tarefa, agendada
            "started": _now(),
            "ended": "",
            "events": 0,
            "pid": os.getpid(),
        }
        _write(folder / f"{meta['id']}.json", meta)
        turn = Turn(folder, meta)
        self._prune(folder)
        return turn

    @staticmethod
    def _prune(folder: Path) -> None:
        old = sorted(f for f in folder.glob("*.json") if _TURN.fullmatch(f.stem))[:-KEEP]
        for file in old:
            for path in (file.with_suffix(".ndjson"), file):
                try:
                    path.unlink(missing_ok=True)
                except OSError:  # alguém está lendo: fica para a próxima
                    break

    # -- ler -----------------------------------------------------------------------------

    def list(self, chat_id: str) -> list[dict[str, Any]]:
        """As fichas dos turnos da conversa, do mais antigo ao mais novo."""
        folder = self._folder(chat_id)
        metas = []
        for file in sorted(folder.glob("*.json")) if folder.exists() else []:
            if not _TURN.fullmatch(file.stem):
                continue
            try:
                metas.append(json.loads(file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return metas

    def latest(self, chat_id: str) -> dict[str, Any] | None:
        metas = self.list(chat_id)
        return metas[-1] if metas else None

    def get(self, chat_id: str, turn_id: str) -> dict[str, Any]:
        file = self._events_file(chat_id, turn_id).with_suffix(".json")
        if not file.exists():
            raise LookupError("Turno não encontrado.")
        return json.loads(file.read_text(encoding="utf-8"))

    def _read(self, file: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
        """Os eventos inteiros a partir de `offset` (em bytes) e onde a leitura parou.
        Uma linha ainda sendo escrita fica para a próxima leitura."""
        try:
            with file.open("rb") as stream:
                stream.seek(offset)
                data = stream.read()
        except FileNotFoundError:
            return [], offset
        whole = data.rfind(b"\n") + 1
        events = []
        for raw in data[:whole].splitlines():
            try:
                events.append(json.loads(raw))
            except ValueError:  # linha cortada por uma queda no meio da escrita
                continue
        return events, offset + whole

    def events(self, chat_id: str, turn_id: str, since: int = 0) -> list[dict[str, Any]]:
        """O que já foi gravado, do evento `since` + 1 em diante."""
        events, _ = self._read(self._events_file(chat_id, turn_id), 0)
        return [e for e in events if e.get("seq", 0) > since]

    def follow(
        self,
        chat_id: str,
        turn_id: str,
        since: int = 0,
        idle: float = 3600.0,
        beat: float = 0.0,
    ) -> Iterator[dict[str, Any]]:
        """O que já foi gravado e, se o turno ainda roda, o que for chegando, até o
        evento de fim. É a mesma leitura para quem recarregou a página, para quem
        reconectou e para quem chegou depois.

        `beat`: a cada tantos segundos sem novidade sai um `{"ping": 1}`. Sem ele, quem
        lê não distingue agente pensando de conexão morta, e o celular que caiu segura
        uma thread do app e uma do túnel até o turno acabar."""
        file = self._events_file(chat_id, turn_id)
        self.get(chat_id, turn_id)  # 404 se o turno não existe
        offset, quiet = 0, time.monotonic()
        beaten = quiet
        while True:
            events, offset = self._read(file, offset)
            for event in events:
                if event.get("seq", 0) > since:
                    yield event
                if "end" in event:
                    return
            if events:
                quiet = beaten = time.monotonic()
                continue
            # Sem evento de fim no arquivo: o turno ainda roda, ou morreu sem avisar.
            state = self.get(chat_id, turn_id)["state"]
            if state != RUNNING:
                events, offset = self._read(file, offset)  # o fim pode ter chegado agora
                for event in events:
                    if event.get("seq", 0) > since:
                        yield event
                    if "end" in event:
                        return
                yield {"seq": 0, "agent": "", "end": state}
                return
            now = time.monotonic()
            if now - quiet > idle:
                return
            if beat and now - beaten >= beat:
                beaten = now
                yield {"ping": 1}
            time.sleep(_POLL)

    # -- o app subiu ---------------------------------------------------------------------

    def interrupt_orphans(self) -> list[dict[str, Any]]:
        """Turnos que ficaram em `running` de um app que não existe mais viram
        `interrupted`, com os eventos preservados. Devolve as fichas alteradas."""
        base = self.root / _DATA
        changed = []
        for file in base.glob("*/turnos/*.json") if base.exists() else []:
            if not _TURN.fullmatch(file.stem) or not _CHAT.fullmatch(file.parent.parent.name):
                continue
            try:
                meta = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if meta.get("state") != RUNNING:
                continue
            pid = int(meta.get("pid") or 0)
            if pid != os.getpid() and alive(pid):
                continue  # outro app aberto no mesmo cofre: o turno é dele
            events, _ = self._read(file.with_suffix(".ndjson"), 0)
            ended = next((e for e in events if "end" in e), None)
            last = max((e.get("seq", 0) for e in events), default=0)
            if ended is None:  # o caso comum: o app caiu antes de o turno terminar
                last += 1
                end = {"seq": last, "agent": "", "end": INTERRUPTED}
                with file.with_suffix(".ndjson").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(end, ensure_ascii=False) + "\n")
            meta.update(state=ended["end"] if ended else INTERRUPTED, ended=_now(), events=last)
            try:
                _write(file, meta)
            except OSError:
                log.exception("turno %s: não consegui marcar como interrompido", meta.get("id"))
                continue
            changed.append(meta)
        return changed
