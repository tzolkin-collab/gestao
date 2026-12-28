"""Ponte entre os agentes e a extensão de navegador do usuário.

O agente (pelo servidor MCP) pede uma ação; o pedido entra numa fila; a extensão, que
fica perguntando "tem algo para mim?", pega, executa no navegador de verdade do usuário
e devolve o resultado. Nada aqui abre porta nova: é o próprio app, em 127.0.0.1.

Duas travas de quem fala com a ponte:

- os agentes mandam um segredo que só existe num arquivo da máquina (`ponte.token`);
- a extensão é pareada: a primeira que se apresenta fica registrada e só ela é aceita.

Quem decide em quais sites o agente pode agir é a extensão, perguntando ao usuário.
"""

import json
import queue
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

POLL_SECONDS = 20  # quanto a extensão espera por um pedido antes de perguntar de novo
ALIVE_SECONDS = 45  # sem perguntar por esse tempo, a extensão conta como desconectada
CALL_SECONDS = 100  # cabe a espera pela aprovação do site (até 60 s) e a página carregar


class BridgeError(Exception):
    """A ação não foi feita; a mensagem vai para o agente."""


class Bridge:
    def __init__(self, state_dir: Path) -> None:
        self._dir = state_dir
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._waiting: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._seen = 0.0
        self._version = ""

    # -- segredo dos agentes e pareamento da extensão --------------------------------

    @property
    def token_file(self) -> Path:
        return self._dir / "ponte.token"

    def token(self) -> str:
        file = self.token_file
        if not file.exists():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        return file.read_text(encoding="utf-8").strip()

    def _state(self) -> dict[str, Any]:
        file = self._dir / "navegador.json"
        try:
            return json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
        except ValueError:
            return {}

    def pair(self, extension: str) -> bool:
        """A primeira extensão que aparece fica registrada; depois, só ela entra."""
        with self._lock:
            known = self._state().get("extension")
            if known:
                return known == extension
            self._dir.mkdir(parents=True, exist_ok=True)
            (self._dir / "navegador.json").write_text(
                json.dumps({"extension": extension}), encoding="utf-8"
            )
            return True

    def unpair(self) -> None:
        with self._lock:
            (self._dir / "navegador.json").unlink(missing_ok=True)
            self._seen = 0.0

    # -- lado da extensão -------------------------------------------------------------

    def poll(self, version: str = "", timeout: float = POLL_SECONDS) -> dict[str, Any] | None:
        self._seen, self._version = time.time(), version
        try:
            command = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        finally:
            self._seen = time.time()
        # Quem pediu já desistiu (tempo esgotado): o pedido não vai mais para o navegador.
        return command if command["id"] in self._waiting else None

    def resolve(self, call_id: str, ok: bool, data: Any) -> None:
        with self._lock:
            waiting = self._waiting.get(call_id)
        if waiting:
            waiting[1].update(ok=ok, data=data)
            waiting[0].set()

    # -- lado dos agentes -------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return time.time() - self._seen < ALIVE_SECONDS

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "paired": bool(self._state().get("extension")),
            "version": self._version if self.connected else "",
        }

    def call(self, action: str, params: dict[str, Any], timeout: float = CALL_SECONDS) -> Any:
        if not self.connected:
            raise BridgeError(
                "A extensão do navegador não está conectada. Peça ao usuário para abrir o "
                "navegador com a extensão Tzolkin Agentes ligada."
            )
        call_id = uuid4().hex
        done: tuple[threading.Event, dict[str, Any]] = (threading.Event(), {})
        with self._lock:
            self._waiting[call_id] = done
        try:
            self._queue.put({"id": call_id, "action": action, "params": params})
            if not done[0].wait(timeout):
                raise BridgeError("O navegador não respondeu a tempo.")
        finally:
            with self._lock:
                self._waiting.pop(call_id, None)
        if not done[1].get("ok"):
            raise BridgeError(str(done[1].get("data") or "A ação falhou no navegador."))
        return done[1].get("data")
