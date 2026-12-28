"""Registro de lentidão: o que demorou no servidor e o que travou nas telas.

Fica em `data/lentidao.log` (ao lado do cofre), uma linha por ocorrência, para responder
"o que trava?" com dados em vez de palpite:

- `servidor`: uma resposta que levou mais de SERVER_MS (método, rota, status, tempo);
- `tela`: um trecho de JavaScript que segurou a tela mais de SCREEN_MS (a página e, quando
  foi uma interação, qual: clique, tecla), vindo de cada janela (lentidao.js).

O arquivo gira em 1 MB, com 3 cópias.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

SERVER_MS = 500
SCREEN_MS = 200
# Rotas que esperam de propósito (a extensão do navegador aguarda até 20 s por um pedido).
WAITS = {"/api/browser/poll"}

log = logging.getLogger("gestao.lentidao")
log.propagate = False  # não enche o server.log
log.setLevel(logging.INFO)
_configured: set[str] = set()


def configure(path: Path) -> None:
    key = str(path)
    if key in _configured:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    _configured.add(key)


def _clean(text: str, size: int) -> str:
    return re.sub(r"\s+", " ", str(text or ""))[:size]


def server(method: str, path: str, status: int, ms: float) -> None:
    if ms >= SERVER_MS and path not in WAITS:
        log.info("servidor %s %s %s %d ms", method, _clean(path, 160), status, ms)


def screen(page: str, ms: float, what: str = "") -> None:
    if ms >= SCREEN_MS:
        log.info("tela %s %d ms %s", _clean(page, 120), ms, _clean(what, 120))
