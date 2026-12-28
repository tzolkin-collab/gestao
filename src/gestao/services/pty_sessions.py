"""O terminal de verdade da bancada: um shell vivo num pseudo-terminal do Windows (ConPTY).

Antes, cada linha digitada virava um processo com a entrada fechada: servia para `git
status`, mas programa que conversa (o `claude`, um login que pede código, `npm init`)
saía na hora. Aqui o shell fica aberto, recebe as teclas e devolve a tela como um
terminal: cores, cursor, Ctrl+C, programas de tela cheia.

Cada sessão guarda o que já saiu (até `_KEEP` caracteres), numerado: a tela que recarrega
ou volta para a aba pede "a partir de N" e recebe o resto, sem perder nada.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

log = logging.getLogger("gestao.pty")

SHELLS = {"powershell": ["powershell.exe", "-NoLogo"], "cmd": ["cmd.exe"]}
MAX_SESSIONS = 6
_KEEP = 400_000  # caracteres de saída guardados por sessão
_WAKE = 20.0  # de quanto em quanto quem acompanha confere se ainda é o dono da leitura


class PtyError(Exception):
    """Algo que a tela deve mostrar: sem a biblioteca, shell desconhecido, sessão fechada."""


class Session:
    def __init__(self, process, shell: str, folder: Path) -> None:
        self.id = uuid4().hex
        self.shell = shell
        self.folder = str(folder)
        self._process = process
        self._text = ""
        self._start = 0  # posição, na saída inteira, do primeiro caractere guardado
        self._changed = threading.Condition()
        self._reader = ""  # só a leitura mais nova recebe: a anterior sai sozinha
        self.exit: int | None = None
        threading.Thread(target=self._pump, daemon=True, name=f"pty-{self.id[:6]}").start()

    @property
    def alive(self) -> bool:
        return self.exit is None

    def _pump(self) -> None:
        try:
            while True:
                piece = self._process.read(4096)
                if not piece:
                    if not self._process.isalive():
                        break
                    continue
                with self._changed:
                    self._text += piece
                    extra = len(self._text) - _KEEP
                    if extra > 0:
                        self._text = self._text[extra:]
                        self._start += extra
                    self._changed.notify_all()
        except EOFError:
            pass
        except Exception:  # noqa: BLE001 — o shell caiu: a sessão termina, o app segue
            log.exception("a leitura do terminal %s parou", self.id)
        self._process.isalive()  # atualiza o código de saída
        code = self._process.exitstatus
        with self._changed:
            self.exit = code if isinstance(code, int) else 0
            self._changed.notify_all()

    def follow(self, since: int = 0) -> Iterator[bytes]:
        """A saída a partir da posição `since`, ao vivo, até o shell terminar: uma linha
        JSON por pedaço, `{"at": posição em que ele acaba, "d": texto}`, para a tela saber
        de onde continuar; a última é `{"exit": código}`."""
        mine = uuid4().hex
        with self._changed:
            self._reader = mine
            self._changed.notify_all()
        at = max(since, 0)
        while True:
            with self._changed:
                while self._reader == mine and self.alive and at >= self._start + len(self._text):
                    self._changed.wait(_WAKE)
                if self._reader != mine:
                    return
                at = max(at, self._start)
                piece = self._text[at - self._start :]
                at += len(piece)
                over = not self.alive
            if piece:
                yield (json.dumps({"at": at, "d": piece}) + "\n").encode()
            if over:
                yield (json.dumps({"exit": self.exit}) + "\n").encode()
                return

    def write(self, data: str) -> None:
        if not self.alive:
            raise PtyError("Este terminal já fechou.")
        self._process.write(data)

    def resize(self, cols: int, rows: int) -> None:
        if self.alive:
            self._process.setwinsize(max(rows, 2), max(cols, 10))

    def close(self) -> None:
        with self._changed:
            self._reader = ""
            self._changed.notify_all()
        try:
            if self._process.isalive():
                self._process.terminate(force=True)
        except Exception:  # noqa: BLE001 — já tinha saído
            pass


_lock = threading.Lock()
_sessions: dict[str, Session] = {}


def open_session(
    shell: str, folder: Path, env: dict[str, str], cols: int = 100, rows: int = 28
) -> Session:
    if shell not in SHELLS:
        raise PtyError("Terminal desconhecido: use powershell ou cmd.")
    try:
        from winpty import PtyProcess
    except ImportError as error:  # só no Windows, com o extra `desktop` instalado
        raise PtyError("Falta a biblioteca pywinpty: instale o app com o extra desktop.") from error
    size = (max(rows, 2), max(cols, 10))
    process = PtyProcess.spawn(SHELLS[shell], cwd=str(folder), env=env, dimensions=size)
    session = Session(process, shell, folder)
    with _lock:
        _sessions[session.id] = session
        gone = [s for s in _sessions.values() if not s.alive]
        open_ = [s for s in _sessions.values() if s.alive]
        gone += open_[: max(0, len(open_) - MAX_SESSIONS)]  # as mais antigas saem
        for old in gone:
            _sessions.pop(old.id, None)
    for old in gone:
        old.close()
    return session


def get(session_id: str) -> Session:
    with _lock:
        session = _sessions.get(session_id)
    if session is None:
        raise PtyError("Este terminal não existe mais.")
    return session


def close(session_id: str) -> bool:
    with _lock:
        session = _sessions.pop(session_id, None)
    if session is None:
        return False
    session.close()
    return True


def close_all() -> None:
    with _lock:
        sessions = list(_sessions.values())
        _sessions.clear()
    for session in sessions:
        session.close()
