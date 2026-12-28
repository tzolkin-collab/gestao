"""Adaptador do servidor em nuvem (gestao-servidor), por HTTP."""

import base64
import json
from collections.abc import Sequence
from typing import Any

import httpx

from gestao.models import Change


class RemoteError(RuntimeError):
    """A nuvem não respondeu ou recusou o lote inteiro (token, rede, servidor fora)."""


class HttpRemote:
    def __init__(self, url: str, token: str, client: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self._client = client or httpx.Client(timeout=60)
        self._headers = {"Authorization": f"Bearer {token}"}

    def push(self, changes: Sequence[Change]) -> list[int]:
        """Manda o lote e devolve os `seq` que a nuvem recusou, para ficarem na fila.

        Versão mais velha que a da nuvem (`stale`) conta como entregue: a nuvem já
        tem uma mais nova, e reenviar não muda nada.
        """
        body = {
            "changes": [
                {"entity": c.entity, "entity_id": c.entity_id, "op": c.op, "payload": c.payload}
                for c in changes
            ]
        }
        try:
            response = self._client.post(
                f"{self.url}/api/v1/sync/push", json=body, headers=self._headers
            )
        except httpx.HTTPError as error:
            raise RemoteError(f"Sem resposta da nuvem: {error}") from error
        if response.status_code != 200:
            raise RemoteError(f"A nuvem respondeu {response.status_code}: {response.text[:200]}")
        refused = {(e["entity"], e["entity_id"]) for e in response.json().get("errors", [])}
        return [c.seq for c in changes if (c.entity, c.entity_id) in refused]

    def pull(self, since: int) -> dict[str, Any]:
        """Mudanças de outros aparelhos depois de `since`: `changes`, `cursor`, `more`."""
        return self._json("GET", f"/api/v1/sync/pull?since={since}")

    def notes_push(self, notes: list[dict[str, Any]]) -> dict[str, Any]:
        """Manda notas do cofre: `applied`, `conflicts` (a versão da nuvem) e `errors`."""
        return self._json("POST", "/api/v1/notes/push", body={"notes": notes})

    def notes_pull(self, since: int) -> dict[str, Any]:
        """Notas que outros mudaram depois de `since`: `notes`, `cursor`, `more`."""
        return self._json("GET", f"/api/v1/notes/pull?since={since}")

    def pair(self) -> dict[str, Any]:
        """Pede um código para conectar outro aparelho: `code` e `expires_at`."""
        return self._json("POST", "/api/v1/pair/start")

    def relay_next(self) -> list[dict[str, Any]]:
        """Pedidos dos aparelhos a este PC. A nuvem segura a resposta por até 25
        segundos esperando um pedido chegar."""
        return self._json("GET", "/api/v1/relay/next", timeout=40).get("jobs", [])

    def relay_part(self, job_id: str, data: bytes, head: dict[str, Any] | None, done: bool) -> bool:
        """Manda uma parte da resposta a um pedido. Devolve se o aparelho ainda espera."""
        headers = dict(self._headers)
        if head is not None:
            headers["x-relay-head"] = base64.b64encode(json.dumps(head).encode()).decode()
        try:
            response = self._client.post(
                f"{self.url}/api/v1/relay/part/{job_id}",
                params={"done": int(done)},
                content=data,
                headers=headers,
                timeout=120,
            )
        except httpx.HTTPError:
            return False
        return response.status_code == 200 and bool(response.json().get("delivered"))

    # -- o chat com Gemini na nuvem (ai.rs) ---------------------------------------

    def ai_status(self) -> dict[str, Any]:
        """Se o chat da nuvem está pronto e, se não, por quê; o final da chave e o modelo."""
        return self._json("GET", "/api/v1/ai/status", timeout=15)

    def ai_key(self, key: str, model: str) -> dict[str, Any]:
        """Manda a chave paga do Gemini. Só o token deste PC (anfitrião) pode."""
        return self._json("POST", "/api/v1/ai/key", body={"key": key, "model": model}, timeout=15)

    def ai_forget(self) -> dict[str, Any]:
        return self._json("POST", "/api/v1/ai/key/forget", timeout=15)

    def wake_status(self) -> dict[str, Any]:
        """Se a nuvem já sabe ligar este PC pela Alexa, e o último pedido."""
        return self._json("GET", "/api/v1/pc/wake", timeout=15)

    def wake_key(self, token: str, trigger: str) -> dict[str, Any]:
        """Manda o token e o gatilho do Voice Monkey. Só o token deste PC pode."""
        body = {"token": token, "trigger": trigger}
        return self._json("POST", "/api/v1/pc/wake/key", body=body, timeout=15)

    def wake_forget(self) -> dict[str, Any]:
        return self._json("POST", "/api/v1/pc/wake/key/forget", timeout=15)

    def alexa_save(self, skill: dict[str, str]) -> dict[str, Any]:
        """Guarda a skill própria da pessoa; volta o código do Lambda, já com a chave."""
        return self._json("POST", "/api/v1/pc/alexa", body=skill, timeout=15)

    def alexa_forget(self) -> dict[str, Any]:
        return self._json("POST", "/api/v1/pc/alexa/forget", timeout=15)

    def wake(self) -> dict[str, Any]:
        """Dispara a rotina da Alexa, como o botão do celular."""
        return self._json("POST", "/api/v1/pc/wake", timeout=30)

    def hooks_pull(self, keys: list[str], done: list[str]) -> dict[str, Any]:
        """Diz quais portas de webhook valem, confirma o que já entrou e traz o resto."""
        body = {"keys": keys, "done": done}
        return self._json("POST", "/api/v1/hooks/pull", body=body, timeout=20)

    def notify(self, notice: dict[str, str]) -> dict[str, Any]:
        """Pede um aviso nos celulares que ligaram os avisos. Só o token deste PC pode."""
        return self._json("POST", "/api/v1/push/send", body=notice, timeout=20)

    def _json(
        self, method: str, path: str, *, body: Any = None, timeout: float = 60
    ) -> dict[str, Any]:
        try:
            response = self._client.request(
                method, f"{self.url}{path}", headers=self._headers, json=body, timeout=timeout
            )
        except httpx.HTTPError as error:
            raise RemoteError(f"Sem resposta da nuvem: {error}") from error
        if response.status_code != 200:
            raise RemoteError(_refusal(response))
        return response.json()


def _refusal(response: httpx.Response) -> str:
    """O motivo que a nuvem deu (`detail`), em vez do corpo cru."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, str) and detail:
        return detail
    return f"A nuvem respondeu {response.status_code}: {response.text[:200]}"
