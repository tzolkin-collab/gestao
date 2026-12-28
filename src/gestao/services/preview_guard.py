"""Trava de produção e receitas das prévias.

Uma prévia roda o programa na pasta dele, e o programa carrega o `.env` que estiver lá.
Em dezembro/2026 a API do Aurora subiu duas vezes assim, com workers ligados contra
dados de clientes. Aqui o app olha o `.env` da pasta antes de subir e recusa quando ele
aponta para produção, a não ser que:

- a prévia venha com `variaveis` que trocam por valores locais o que apontava para fora
  (variável do processo vale mais que a do `.env` nos carregadores comuns); ou
- o usuário tenha liberado a pasta (`/liberar-previa` no chat).

O que deu certo vira receita (comando, pasta, porta, variáveis), guardada por pasta: da
próxima vez basta o nome. Só nomes de variáveis saem daqui; valores nunca.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# Os arquivos que um servidor de desenvolvimento carrega, do mais fraco ao mais forte.
ENV_FILES = (".env", ".env.development", ".env.local", ".env.development.local")
_MODE = {"NODE_ENV", "APP_ENV", "ENV", "ENVIRONMENT", "RAILS_ENV", "DJANGO_ENV", "FLASK_ENV"}
_DATA = re.compile(r"DATABASE|(^|_)DB(_|$)|POSTGRES|MYSQL|MONGO|REDIS|SUPABASE|PG(HOST|URL)", re.I)
_LIVE = re.compile(r"^(sk|rk|pk)_live_")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")
_LOCAL = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"}  # noqa: S104


def read_env(folder: Path) -> dict[str, str]:
    """As variáveis que o programa carregaria dos arquivos da pasta."""
    found: dict[str, str] = {}
    for name in ENV_FILES:
        file = folder / name
        try:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if match := _LINE.match(line):
                value = match.group(2)
                if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                found[match.group(1)] = value
    return found


def _remote(value: str) -> bool:
    """O endereço aponta para fora desta máquina?"""
    host = value
    if "://" in value:
        try:
            host = urlsplit(value).hostname or ""
        except ValueError:
            return False
    host = host.strip().strip("[]").lower()
    if not host or host in _LOCAL or host.startswith("127."):
        return False
    # Nome sem ponto é um serviço da rede local (docker compose: "db", "redis").
    return "." in host and not host.endswith(".local")


def reason(name: str, value: str) -> str:
    """Por que esta variável é de produção, ou "" se não é."""
    if name.upper() in _MODE:
        return "modo produção" if value.strip().lower() in ("production", "prod") else ""
    if _LIVE.match(value.strip()):
        return "chave de produção (live)"
    if _DATA.search(name) and ("://" in value or name.upper().endswith(("HOST", "URL"))):
        return "banco ou serviço de dados fora desta máquina" if _remote(value) else ""
    return ""


def findings(folder: Path, overrides: dict[str, str] | None = None) -> list[str]:
    """O que na pasta aponta para produção, já contando as variáveis trocadas pela
    prévia. Uma linha por variável: `NOME: motivo`."""
    env = {**read_env(folder), **(overrides or {})}
    out = []
    for name in sorted(env):
        if why := reason(name, env[name]):
            out.append(f"{name}: {why}")
    return out


def _key(folder: Path | str) -> str:
    return str(Path(folder).resolve()).lower()


class Book:
    """As receitas de prévia e as pastas liberadas, num arquivo JSON ao lado do cofre."""

    def __init__(self, file: Path | None) -> None:
        self.file = file
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if self.file is None:
            return {"recipes": {}, "allowed": []}
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {"recipes": data.get("recipes") or {}, "allowed": data.get("allowed") or []}

    def _save(self, data: dict[str, Any]) -> None:
        if self.file is None:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    # -- liberação -----------------------------------------------------------------------

    def allowed(self, folder: Path) -> bool:
        return _key(folder) in self._load()["allowed"]

    def allow(self, folder: Path, on: bool = True) -> None:
        with self._lock:
            data = self._load()
            keys = set(data["allowed"]) - {_key(folder)}
            if on:
                keys.add(_key(folder))
            data["allowed"] = sorted(keys)
            self._save(data)

    # -- receitas ------------------------------------------------------------------------

    def remember(
        self, folder: Path, name: str, command: str, port: int | None, env: dict[str, str]
    ) -> None:
        with self._lock:
            data = self._load()
            recipe = {"command": command, "cwd": str(folder), "port": port, "env": env}
            data["recipes"].setdefault(_key(folder), {})[name] = recipe
            self._save(data)

    def recipe(self, name: str, folder: Path | None = None) -> dict[str, Any] | None:
        """A receita desse nome na pasta; sem pasta certa, a única que existir com o nome."""
        recipes = self._load()["recipes"]
        if folder is not None and name in recipes.get(_key(folder), {}):
            return recipes[_key(folder)][name]
        found = [by[name] for by in recipes.values() if name in by]
        return found[0] if len(found) == 1 else None

    def recipes(self) -> list[dict[str, Any]]:
        return [
            {"name": name, **recipe, "env": sorted(recipe.get("env") or {})}
            for by in self._load()["recipes"].values()
            for name, recipe in sorted(by.items())
        ]


def refusal(folder: Path, found: list[str]) -> str:
    return (
        f"Prévia recusada: a pasta {folder} carrega um .env que aponta para produção "
        f"({'; '.join(found)}). Suba com dados locais: repita preview_iniciar passando em "
        "`variaveis` um valor local para cada uma dessas (a variável da prévia vale mais "
        "que a do .env). Se for mesmo para rodar contra produção, não contorne: peça ao "
        f"usuário para liberar a pasta com `/liberar-previa {folder}` no chat."
    )
