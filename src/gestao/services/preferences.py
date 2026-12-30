"""As preferências do dono, mudadas em IA › Configurações.

Cada uma tem quem obedeça: a tela da conversa, o aviso no celular, o aviso do Windows ou a
trava que não deixa o PC dormir. Ficam em `.gestao/preferencias.json`, no cofre. O tema não
está aqui: é de cada aparelho e fica no navegador dele.
"""

from __future__ import annotations

import json
import re
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

from gestao.i18n import LANGUAGES
from gestao.services import sidebar
from gestao.services.agent_engines import _MODEL, CLAUDE_MODELS, EFFORTS

FILE = "preferencias.json"
_LOCK = threading.Lock()

# Chave: valor de fábrica. Os de fábrica são o que o app já fazia.
DEFAULTS: dict[str, Any] = {
    "idioma": "",  # vazio: o do Windows ou do navegador (ver `i18n.choose`)
    "enviar": "enter",
    "capacidade": "",
    "modelo_claude": "",
    "modelo_antigravity": "",
    "aviso_celular": True,
    "aviso_windows": True,
    "aviso_segundos": 60,
    "manter_acordado": True,
    "barra": {},  # a barra lateral arrumada pela pessoa (ver `services/sidebar.py`)
    "fixadas": [],  # conversas presas no topo da lista, na ordem em que foram fixadas
}
CHOICES: dict[str, dict[Any, str]] = {
    "idioma": {"": "Automático", **LANGUAGES},
    "enviar": {"enter": "Enter", "ctrl": "Ctrl + Enter"},
    "capacidade": {"": "A última que usei", **{k: v for k, v in EFFORTS.items() if k}},
    "modelo_claude": {"": "O último que usei", **{k: v for k, v in CLAUDE_MODELS.items() if k}},
    "aviso_segundos": {
        10: "10 segundos",
        30: "30 segundos",
        60: "1 minuto",
        180: "3 minutos",
        600: "10 minutos",
    },
}


def _valid(key: str, value: Any) -> bool:
    if type(value) is not type(DEFAULTS[key]):
        return False
    if key == "barra":
        return sidebar.valid(value)
    if key == "fixadas":
        return len(value) <= 50 and all(
            isinstance(v, str) and re.fullmatch(r"[0-9a-f]{32}", v) for v in value
        )
    if key == "modelo_antigravity":  # a lista vem do CLI, que pode estar fechado agora
        return value == "" or bool(_MODEL.fullmatch(value))
    return key not in CHOICES or value in CHOICES[key]


def _path(vault: Path) -> Path:
    return Path(vault) / ".gestao" / FILE


def load(vault: Path) -> dict[str, Any]:
    data: Any = {}
    with suppress(OSError, ValueError):
        data = json.loads(_path(vault).read_text(encoding="utf-8"))
    data = data if isinstance(data, dict) else {}
    return {k: data[k] if k in data and _valid(k, data[k]) else v for k, v in DEFAULTS.items()}


def save(vault: Path, changes: dict[str, Any]) -> dict[str, Any]:
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError("Preferência desconhecida.")
        if not _valid(key, value):
            raise ValueError("Esse valor não serve para essa preferência.")
    with _LOCK:
        saved = {**load(vault), **changes}
        path = _path(vault)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
    return saved
