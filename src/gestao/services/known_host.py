"""Por qual endereço o app aceita ser chamado.

O app só escuta nesta máquina, mas um site aberto no navegador pode apontar o próprio
domínio para 127.0.0.1 e falar com ele como se fosse a tela: o `Origin` e o `Host` batem,
porque os dois são do site. Por isso o nome no `Host` precisa ser conhecido. Um número de
IP passa: esse truque depende de um nome de domínio, e é pelo número que se abre o app
de outro computador da rede.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_REFUSED = (
    "O gestão não conhece este endereço. Abra por http://localhost ou, se você usa um nome "
    "próprio, ponha esse nome em GESTAO_ALLOWED_HOSTS no arquivo .env."
)


def name_of(host: str) -> str:
    """O nome no cabeçalho `Host`, sem a porta; vazio se ele não for um endereço."""
    if not host or any(c in host for c in "/\\@?# \t"):
        return ""
    try:
        parts = urlsplit(f"//{host}")
        _ = parts.port  # uma porta inválida recusa o endereço todo
        return (parts.hostname or "").rstrip(".")
    except ValueError:
        return ""


def _is_number(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class KnownHost:
    """Recusa, antes de qualquer rota, o pedido feito por um nome desconhecido."""

    def __init__(self, app: ASGIApp, names: list[str]) -> None:
        self.app = app
        self.names = {"localhost"} | {name for raw in names if (name := name_of(raw.strip()))}

    def knows(self, hosts: list[str]) -> bool:
        name = name_of(hosts[0]) if len(hosts) == 1 else ""
        return bool(name) and (name in self.names or _is_number(name))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        hosts = [v.decode("latin-1") for k, v in scope["headers"] if k == b"host"]
        if self.knows(hosts):
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await PlainTextResponse(_REFUSED, 403)(scope, receive, send)
