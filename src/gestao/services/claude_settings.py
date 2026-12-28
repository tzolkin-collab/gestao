"""Leitura e escrita do `~/.claude/settings.json`, só por ação explícita do usuário.

Toda escrita valida o JSON, guarda uma cópia em `~/.claude/backups/` e grava de
forma atômica. Os toggles mudam só a chave pedida.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

# Chaves que a tela de configurações pode mudar uma a uma.
from gestao.i18n import ui

EDITABLE = {
    "autoMemoryEnabled": bool,
    "outputStyle": str,
    "language": str,
    "cleanupPeriodDays": int,
    "autoCompactEnabled": bool,
    "respectGitignore": bool,
    "autoUpdatesChannel": str,
}
# Listas fechadas. O Claude Code apaga conversas mais velhas que cleanupPeriodDays: abaixo
# dos 30 dias dele, só escrevendo no settings.json.
ALLOWED: dict[str, dict[Any, str]] = {
    "language": {"": "A que eu usar", "portuguese": "Português", "english": "Inglês"}
    | {"spanish": "Espanhol"},
    "cleanupPeriodDays": ui({30: "30 dias", 90: "3 meses", 180: "6 meses", 365: "1 ano"}),
    "autoUpdatesChannel": {"latest": "As mais recentes", "stable": "Só as estáveis"},
}
SIGNATURE = "assinatura"  # liga e desliga os dois textos de `attribution`
OUTPUT_STYLES = ui({"": "Padrão", "Explanatory": "Explicativo", "Learning": "Aprendizado"})


class SettingsError(ValueError):
    pass


def path_of(home: Path) -> Path:
    return home / ".claude" / "settings.json"


def read(home: Path) -> dict[str, Any]:
    try:
        data = json.loads(path_of(home).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise SettingsError(f"settings.json inválido: {error}") from None
    return data if isinstance(data, dict) else {}


def _write(home: Path, data: dict[str, Any]) -> None:
    target = path_of(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        backups = home / ".claude" / "backups"
        backups.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        (backups / f"settings-{stamp}.json").write_bytes(target.read_bytes())
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(target)


def view(data: dict[str, Any]) -> dict[str, Any]:
    """O valor que vale para cada chave da tela, com o de fábrica do Claude Code no que falta."""
    texts = data.get("attribution")
    signed = (
        texts is not False
        and not (isinstance(texts, dict) and texts.get("commit") == "" == texts.get("pr"))
        and (data.get("includeCoAuthoredBy", True) is not False or isinstance(texts, dict))
    )
    return {
        "autoMemoryEnabled": data.get("autoMemoryEnabled", True),
        "outputStyle": data.get("outputStyle", ""),
        "language": data.get("language", ""),
        "cleanupPeriodDays": data.get("cleanupPeriodDays", 30),
        "autoCompactEnabled": data.get("autoCompactEnabled", True),
        "respectGitignore": data.get("respectGitignore", True),
        "autoUpdatesChannel": data.get("autoUpdatesChannel", "latest"),
        SIGNATURE: signed,
    }


def _sign(data: dict[str, Any], on: bool) -> None:
    current = data.get("attribution")
    texts = dict(current) if isinstance(current, dict) else {}
    if not on:
        data["attribution"] = {**texts, "commit": "", "pr": ""}
        return
    for part in ("commit", "pr"):
        if texts.get(part) == "":
            del texts[part]
    data.pop("attribution", None)
    if data.get("includeCoAuthoredBy") is False:  # a chave antiga também desligava
        del data["includeCoAuthoredBy"]
    if texts:
        data["attribution"] = texts


def patch(home: Path, changes: dict[str, Any]) -> dict[str, Any]:
    data = read(home)
    for key, value in changes.items():
        if key == SIGNATURE and isinstance(value, bool):
            _sign(data, value)
            continue
        kind = EDITABLE.get(key)
        if kind is None:
            raise SettingsError(f"Chave não editável aqui: {key}")
        if kind is str and value in ("", None):
            data.pop(key, None)
            continue
        if type(value) is not kind or (key in ALLOWED and value not in ALLOWED[key]):
            raise SettingsError(f"Valor inválido para {key}.")
        data[key] = value
    _write(home, data)
    return data


def write_raw(home: Path, text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as error:
        raise SettingsError(f"JSON inválido: {error}") from None
    if not isinstance(data, dict):
        raise SettingsError("O settings.json precisa ser um objeto { … }.")
    _write(home, data)
    return data


def output_styles(home: Path) -> dict[str, str]:
    found = dict(OUTPUT_STYLES)
    for file in sorted((home / ".claude" / "output-styles").glob("*.md")):
        found[file.stem] = file.stem
    return found
