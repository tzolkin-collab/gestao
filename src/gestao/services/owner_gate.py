"""Quem pode mexer no PC pela tela PC: só o dono, na tela do app.

Três caminhos provam que o pedido veio de uma tela da Gestão aberta pelo dono:

- a janela do PC: o navegador manda `Origin` em todo POST, e ele bate com o `Host`;
- a voz do app: roda no processo da janela, que passa o segredo ao servidor quando o liga;
- o celular pareado: o túnel da nuvem tira o `Origin` de fora, então ele marca o pedido
  com um segredo que só existe na memória do app.

Um agente rodando no PC (curl, script) não conhece o segredo e não manda `Origin`: para
ele o controle do computador continua sendo o das ferramentas, com aprovação por
aplicativo. O mesmo desenho da marca do conector (`services/connector.py`).
"""

from __future__ import annotations

import hmac
import os
import secrets
from collections.abc import Mapping
from urllib.parse import urlparse

MARK = "x-tzolkin-aparelho"
_ENV = "GESTAO_SEGREDO_DO_DONO"
# Sai do ambiente na leitura: os agentes que o servidor abre herdam o que ficar nele.
_SECRET = os.environ.pop(_ENV, "") or secrets.token_urlsafe(32)


def server_env() -> dict[str, str]:
    """O ambiente do servidor que o app liga, com o segredo que a voz vai usar."""
    return {**os.environ, _ENV: _SECRET}


def mark_headers() -> list[tuple[str, str]]:
    """O que o túnel põe num pedido de aparelho pareado."""
    return [(MARK, _SECRET)]


def is_mark_header(name: str) -> bool:
    return name.lower() == MARK


def from_device(headers: Mapping[str, str]) -> bool:
    value = headers.get(MARK) or ""
    return bool(value) and hmac.compare_digest(value.encode(), _SECRET.encode())


def from_screen(headers: Mapping[str, str]) -> bool:
    origin = headers.get("origin") or ""
    return bool(origin) and urlparse(origin).netloc == (headers.get("host") or "")


def trusted(headers: Mapping[str, str]) -> bool:
    return from_device(headers) or from_screen(headers)
