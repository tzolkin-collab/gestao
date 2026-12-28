"""Logo de marca para plugins, conectores e registros, a partir de duas bibliotecas
abertas: o svgl.app (logos coloridos, preferido) e a Simple Icons (mais de 3 mil
marcas, para as que o svgl não tem, como a ElevenLabs).

Os catálogos inteiros são baixados uma vez e guardados por 7 dias; o casamento entre o
nome e a marca é feito aqui, sem mandar nomes para fora.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

SVGL = "https://api.svgl.app"
SIMPLE = "https://unpkg.com/simple-icons@latest/data/simple-icons.json"
SIMPLE_CDN = "https://cdn.simpleicons.org"
_TTL = 7 * 24 * 3600
_index: dict[str, Any] = {"at": 0.0, "by_key": {}}
_downloading = threading.Event()

# Nomes que não batem com o título da marca no svgl.
ALIASES = {
    "chrome-devtools-mcp": "chrome",
    "claude-in-chrome": "chrome",
    "browser": "chrome",
    "computer-use": "claude",
    "desktop-commander": "terminal",
    "agent-sdk-dev": "claude",
    "claude.ai": "claude",
    "claude docs": "claudeai",
    "claude-docs": "claudeai",
    "google-drive": "drive",
    "google-calendar": "google-calendar",
    "gmail": "gmail",
    "cloudflare": "cloudflare",
    "github": "github",
    "laravel-boost": "laravel",
    "microsoft-365": "microsoft",
    "whatsapp": "whatsapp",
    "aurora": "",
    "antigravity": "googleantigravity",
    "claude": "claudeai",
}
_PREFIXES = ("mcp-", "claude-", "plugin-")
_SUFFIXES = (
    "-mcp",
    "-plugin",
    "-skills",
    "-skill",
    "-lsp",
    "-server",
    "-best-practices",
    "-tools",
    "-toolkit",
    "-ai",
    "-dev",
    "-cli",
    "-sdk",
    "-official",
)
_COLORS = ("#d97757", "#4285f4", "#0f9d58", "#a142f4", "#f4b400", "#db4437", "#00acc1", "#5e6ad2")


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _by_key(items: Any) -> dict[str, dict[str, str]]:
    by_key: dict[str, dict[str, str]] = {}
    for item in items if isinstance(items, list) else []:
        route = item.get("route")
        light = route.get("light") if isinstance(route, dict) else route
        dark = route.get("dark") if isinstance(route, dict) else route
        if not light or not str(light).startswith("https://"):
            continue
        logo = {"title": str(item.get("title", "")), "light": light, "dark": dark or light}
        by_key.setdefault(_key(logo["title"]), logo)
    return by_key


def _cached(cache: Path, fetch) -> list[dict[str, Any]]:
    """O catálogo guardado em disco, baixado de novo quando passa de 7 dias. Só uma
    lista com itens é guardada: o serviço responde `{"error": "Too many requests"}` quando
    está cheio, e isso em disco derrubaria todas as telas."""
    kept = _read(cache)
    if kept and time.time() - cache.stat().st_mtime < _TTL:
        return kept
    try:
        items = fetch()
        if not isinstance(items, list) or not items:
            return kept
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(items), encoding="utf-8")
        return items
    except (httpx.HTTPError, ValueError, OSError):
        return kept


def _read(file: Path) -> list[dict[str, Any]]:
    """A lista guardada, ou vazia se o arquivo falta ou não é um catálogo."""
    try:
        items = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return items if isinstance(items, list) else []


def _simple_icons() -> list[dict[str, Any]]:
    """A Simple Icons no mesmo formato do svgl: logo na cor da marca (claro) e branco
    (escuro), servidos pelo CDN dela."""
    data = httpx.get(SIMPLE, timeout=30, follow_redirects=True).json()
    icons = data.get("icons", []) if isinstance(data, dict) else data
    return [
        {
            "title": icon["title"],
            "category": ["Simple Icons"],
            "route": {
                "light": f"{SIMPLE_CDN}/{icon['slug']}",
                "dark": f"{SIMPLE_CDN}/{icon['slug']}/_/white",
            },
        }
        for icon in icons
        if icon.get("slug") and icon.get("title")
    ]


def simple_cache(cache: Path) -> Path:
    return cache.with_name("simpleicons.json")


def catalog(cache: Path, fetch=None, fetch_simple=None) -> list[dict[str, Any]]:
    """Os dois catálogos juntos, svgl primeiro: uma marca que está nos dois fica com o
    logo do svgl."""
    svgl = _cached(cache, fetch or (lambda: httpx.get(SVGL, timeout=20).json()))
    simple = _cached(simple_cache(cache), fetch_simple or _simple_icons)
    seen = {_key(str(item.get("title", ""))) for item in svgl if isinstance(item, dict)}
    extra = [item for item in simple if _key(item["title"]) not in seen]
    return svgl + extra


def load(cache: Path, fetch=None, fetch_simple=None) -> dict[str, dict[str, str]]:
    """Índice título-normalizado → {title, light, dark}. Usa o cache em disco se estiver novo."""
    if _index["by_key"] and time.time() - _index["at"] < _TTL:
        return _index["by_key"]
    by_key = _by_key(catalog(cache, fetch, fetch_simple))
    _index.update(at=time.time(), by_key=by_key)
    return by_key


def _candidates(name: str, hints: list[str]) -> list[str]:
    base = name.lower().strip()
    found = []
    if base in ALIASES:
        if not ALIASES[base]:
            return []
        found.append(ALIASES[base])
    trimmed = base
    for prefix in _PREFIXES:
        trimmed = trimmed.removeprefix(prefix)
    for _ in range(2):
        for suffix in _SUFFIXES:
            trimmed = trimmed.removesuffix(suffix)
    found += [base, trimmed]
    first = re.split(r"[-_ .@/]", trimmed)[0]
    if len(first) >= 4:
        found.append(first)
    for hint in hints:
        hint = hint.strip()
        if not hint:
            continue
        if "://" in hint or "." in hint:
            host = urlparse(hint if "://" in hint else f"https://{hint}").hostname or ""
            parts = [
                p
                for p in host.split(".")
                if p
                not in (
                    "www",
                    "mcp",
                    "api",
                    "app",
                    "com",
                    "io",
                    "dev",
                    "ai",
                    "net",
                    "org",
                    "co",
                    "br",
                )
            ]
            if parts and host not in ("github.com",):
                found.append(parts[-1])
        else:
            found.append(hint)
    return [c for c in found if c]


def favicon(url: str) -> str:
    """Ícone do site do serviço: mcp.vidiq.com -> https://vidiq.com/favicon.ico."""
    host = urlparse(url).hostname or ""
    parts = host.split(".")
    if len(parts) > 2 and parts[0] in ("mcp", "api", "www", "bindings", "app"):
        parts = parts[1:]
    return f"https://{'.'.join(parts)}/favicon.ico" if parts and parts[0] else ""


def monogram(name: str) -> dict[str, str]:
    letter = (re.sub(r"[^A-Za-z0-9]", "", name)[:1] or "?").upper()
    color = _COLORS[int(hashlib.md5(name.encode()).hexdigest(), 16) % len(_COLORS)]
    return {"letter": letter, "color": color}


def resolve(
    index: dict[str, dict[str, str]], name: str, hints: list[str] | None = None
) -> dict[str, str]:
    for candidate in _candidates(name, hints or []):
        logo = index.get(_key(candidate))
        if logo:
            return {**logo, "source": "svgl"}
    return {**monogram(name), "source": "letra"}


# Marcas com arquivo próprio no app: aparecem mesmo sem internet.
LOCAL = {
    "claude": "/static/img/brands/claude.svg",
    "claudeai": "/static/img/brands/claude.svg",
    "claudecode": "/static/img/brands/claude.svg",
    "anthropic": "/static/img/brands/claude.svg",
    "antigravity": "/static/img/brands/antigravity.svg",
    "googleantigravity": "/static/img/brands/antigravity.svg",
}


def warm(cache: Path) -> None:
    """Carrega o índice do disco, sem rede, se ainda não estiver na memória. Se falta
    um dos catálogos, baixa em segundo plano (a página não espera)."""
    if not simple_cache(cache).is_file() and not _downloading.is_set():
        _downloading.set()

        def download() -> None:
            try:
                _index.update(at=0.0, by_key={})
                load(cache)
            finally:
                _downloading.clear()

        threading.Thread(target=download, daemon=True).start()
    from_disk(cache)


def from_disk(cache: Path) -> None:
    """Só o índice que já está no disco, sem rede (o MCP, fora do app, usa este)."""
    if not _index["by_key"] and cache.is_file():
        _index["at"] = 0.0
        _index["by_key"] = _by_key(_read(cache) + _read(simple_cache(cache)))


_dark: dict[str, Any] = {"of": None, "map": {}}


def dark_of(url: str) -> str | None:
    """A versão para o tema escuro de um logo do svgl ou da Simple Icons, se for outra."""
    by_key = _index["by_key"]
    if _dark["of"] is not by_key:
        _dark.update(
            of=by_key,
            map={
                logo["light"]: logo["dark"]
                for logo in by_key.values()
                if logo.get("dark") and logo["dark"] != logo.get("light")
            },
        )
    return _dark["map"].get(url)


def brand(index: dict[str, dict[str, str]], text: str | None) -> str | None:
    """Logo da marca que abre o título ("Claude Pro", "Notion - plano anual"), ou None.

    Só olha as primeiras palavras e só aceita nome exato de marca, para não pôr logo
    em "Revisar pendências" por engano.
    """
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    for n in (3, 2, 1):
        if len(words) < n:
            continue
        key = "".join(words[:n])
        if len(key) < 4:
            continue
        key = ALIASES.get(key) or key
        key = _key(key)
        if key in LOCAL:
            return LOCAL[key]
        logo = index.get(key)
        if logo:
            return logo["light"]
    return None
