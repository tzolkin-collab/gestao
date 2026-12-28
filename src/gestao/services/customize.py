"""O que configura os agentes, lido dos arquivos reais do Claude Code e do Antigravity.

Plugins, skills, conectores (MCP), instruções, memória e pastas recentes. Nada é
copiado: a tela lê as fontes e abre o próprio arquivo para editar. Segredos nunca
saem daqui: dos conectores só vão nome, tipo, host e os nomes das variáveis.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

OFFICIAL = "claude-plugins-official"
_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_SKIP_DIRS = {"node_modules", ".git", ".next", "dist", "build", ".venv", "_Arquivo", "cache"}


def _json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def meta(file: Path) -> tuple[str, str]:
    """Nome e descrição do frontmatter, ou do primeiro título e parágrafo."""
    try:
        text = file.read_text(encoding="utf-8", errors="replace")[:6000]
    except OSError:
        return file.stem, ""
    name, description = "", ""
    match = _FRONTMATTER.match(text)
    if match:
        for line in match.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "name":
                name = value.strip().strip("\"'")
            elif key.strip() == "description" and value.strip():
                description = value.strip().strip("\"'")
        text = text[match.end() :]
    if not name:
        heading = re.search(r"^#\s+(.+)$", text, re.M)
        name = heading.group(1).strip() if heading else ""
    if not description:
        description = next(
            (
                line.strip()
                for line in text.splitlines()
                if line.strip() and not line.startswith(("#", "|", "-", "`", ">", "<", "@"))
            ),
            "",
        )
    return name or file.stem, description[:280]


def _stamp(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="minutes")
    except OSError:
        return ""


# -- marketplaces e plugins ----------------------------------------------------


def marketplaces(home: Path) -> dict[str, list[dict[str, Any]]]:
    """Catálogo de cada marketplace conhecido (leitura local, sem rede)."""
    known = _json(home / ".claude" / "plugins" / "known_marketplaces.json")
    found: dict[str, list[dict[str, Any]]] = {}
    for name, info in known.items():
        location = Path(str((info or {}).get("installLocation", "")))
        data = _json(location / ".claude-plugin" / "marketplace.json")
        items = []
        for p in data.get("plugins", []):
            if not isinstance(p, dict) or not p.get("name"):
                continue
            author = p.get("author")
            items.append(
                {
                    "name": str(p["name"]),
                    "description": str(p.get("description", ""))[:400],
                    "author": str(author.get("name", "")) if isinstance(author, dict) else "",
                    "category": str(p.get("category") or ""),
                    "homepage": str(p.get("homepage") or ""),
                }
            )
        found[name] = items
    return found


def _paths(value: Any, default: str) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, str)]
    return [default]


def components(root: Path, manifest: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
    """Skills, comandos, agents, hooks e MCPs que um plugin traz."""
    skills = []
    for folder in _paths(manifest.get("skills"), "./skills/"):
        base = (root / folder).resolve()
        for file in sorted(base.glob("*/SKILL.md")) + sorted(base.glob("SKILL.md")):
            name, description = meta(file)
            skills.append({"name": name, "description": description, "path": str(file)})
    commands = []
    for folder in _paths(manifest.get("commands"), "./commands/"):
        for file in sorted((root / folder).glob("*.md")):
            commands.append(
                {"name": f"/{file.stem}", "description": meta(file)[1], "path": str(file)}
            )
    agents = [
        {"name": meta(f)[0], "description": meta(f)[1], "path": str(f)}
        for f in sorted((root / "agents").glob("*.md"))
    ]
    hooks_file = root / "hooks" / "hooks.json"
    hooks = [
        {"name": event, "description": "", "path": str(hooks_file)}
        for event in _json(hooks_file).get("hooks", {})
    ]
    # Mods: módulos que mudam a interface do Claude (painéis, comandos, ferramentas).
    modules = _json(hooks_file).get("modules")
    mods = [
        {"name": Path(str(m)).name, "description": "Módulo de interface", "path": ""}
        for m in (modules if isinstance(modules, list) else [])
    ]
    servers = manifest.get("mcpServers")
    if not isinstance(servers, dict):
        servers = _json(root / ".mcp.json").get("mcpServers", _json(root / ".mcp.json"))
    mcp = [
        {"name": name, "description": safe_server(conf).get("target", ""), "path": ""}
        for name, conf in (servers or {}).items()
        if isinstance(conf, dict)
    ]
    return {
        "skills": skills,
        "commands": commands,
        "agents": agents,
        "hooks": hooks,
        "mods": mods,
        "mcp": mcp,
    }


def plugins(home: Path) -> list[dict[str, Any]]:
    """Plugins instalados no Claude Code, com componentes, origem e uso."""
    installed = _json(home / ".claude" / "plugins" / "installed_plugins.json").get("plugins", {})
    enabled = _json(home / ".claude" / "settings.json").get("enabledPlugins", {})
    usage = _json(home / ".claude.json").get("pluginUsage", {})
    catalog = {(m, p["name"]): p for m, items in marketplaces(home).items() for p in items}
    found = []
    for plugin_id, entries in installed.items():
        entry = entries[0] if isinstance(entries, list) and entries else {}
        root = Path(str(entry.get("installPath", "")))
        name, _, market = plugin_id.partition("@")
        manifest = _json(root / ".claude-plugin" / "plugin.json")
        info = catalog.get((market, name), {})
        author = manifest.get("author")
        found.append(
            {
                "id": plugin_id,
                "kind": "plugin",
                "name": name,
                "market": market,
                "verified": market == OFFICIAL,
                "version": str(entry.get("version", manifest.get("version", ""))),
                "enabled": bool(enabled.get(plugin_id)),
                "description": str(manifest.get("description") or info.get("description", "")),
                "author": (author.get("name", "") if isinstance(author, dict) else "")
                or info.get("author", ""),
                "homepage": str(manifest.get("homepage") or info.get("homepage", "")),
                "category": info.get("category", ""),
                "installed_at": str(entry.get("installedAt", ""))[:10],
                "path": str(root),
                "uses": int((usage.get(plugin_id) or {}).get("usageCount", 0)),
                "components": components(root, manifest) if root.is_dir() else {},
            }
        )
    return sorted(found, key=lambda p: (not p["enabled"], -p["uses"], p["name"]))


def catalog(home: Path) -> list[dict[str, Any]]:
    """Plugins dos marketplaces, marcando os já instalados."""
    installed = _json(home / ".claude" / "plugins" / "installed_plugins.json").get("plugins", {})
    items = []
    for market, entries in marketplaces(home).items():
        for p in entries:
            plugin_id = f"{p['name']}@{market}"
            items.append(
                {
                    **p,
                    "id": plugin_id,
                    "market": market,
                    "verified": market == OFFICIAL,
                    "installed": plugin_id in installed,
                }
            )
    return items


# -- skills ----------------------------------------------------------------------


def _walk(root: Path, name: str, depth: int) -> list[Path]:
    found: list[Path] = []

    def visit(folder: Path, level: int) -> None:
        try:
            entries = list(folder.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if level < depth and entry.name not in _SKIP_DIRS:
                    visit(entry, level + 1)
            elif entry.name == name:
                found.append(entry)

    if root.is_dir():
        visit(root, 0)
    return found


def skills(home: Path, workspace: Path, plugin_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    usage = _json(home / ".claude.json").get("skillUsage", {})
    found: list[dict[str, Any]] = []

    def add(file: Path, origin: str, scope: str, key: str, enabled: bool = True) -> None:
        name, description = meta(file)
        uses = int((usage.get(key) or usage.get(name) or {}).get("usageCount", 0))
        found.append(
            {
                "kind": "skill",
                "name": name,
                "description": description,
                "origin": origin,
                "scope": scope,
                "path": str(file),
                "uses": uses,
                "enabled": enabled,
            }
        )

    for file in sorted((home / ".claude" / "skills").glob("*/SKILL.md")):
        add(file, "pessoal", "", file.parent.name)
    for plugin in plugin_list:
        for skill in plugin["components"].get("skills", []):
            file = Path(skill["path"])
            add(
                file,
                "plugin",
                plugin["name"],
                f"{plugin['name']}:{file.parent.name}",
                plugin["enabled"],
            )
    for file in _walk(workspace, "SKILL.md", 7):
        if ".claude" in file.parts and "plugins" not in file.parts:
            scope = (
                file.parts[len(workspace.parts)] if len(file.parts) > len(workspace.parts) else ""
            )
            add(file, "projeto", scope, file.parent.name)
    unique = {s["path"]: s for s in found}
    return sorted(unique.values(), key=lambda s: (-s["uses"], s["name"].lower()))


# -- conectores (MCP) ------------------------------------------------------------


def safe_server(conf: dict[str, Any]) -> dict[str, Any]:
    """Só o que pode aparecer na tela: nada de headers, valores de env ou tokens."""
    url = str(conf.get("url", ""))
    transport = str(conf.get("type") or ("http" if url else "stdio"))
    if url:
        target = urlparse(url).hostname or ""
    else:
        args = [str(a) for a in conf.get("args", []) if isinstance(a, str)]
        package = next(
            (a for a in args if a.startswith("@") or a.endswith("-mcp") or "mcp" in a), ""
        )
        target = package or Path(str(conf.get("command", ""))).name
    env = conf.get("env")
    return {
        "transport": transport,
        "target": target[:120],
        "env": sorted(env) if isinstance(env, dict) else [],
    }


def connectors(home: Path, plugin_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    data = _json(home / ".claude.json")
    found: list[dict[str, Any]] = []

    def add(
        name: str,
        conf: dict[str, Any],
        scope: str,
        agent: str = "claude",
        folder: str = "",
        by: str = "",
    ) -> None:
        found.append(
            {
                "kind": "connector",
                "name": name,
                "scope": scope,
                "agent": agent,
                "folder": folder,
                "by": by,
                **safe_server(conf),
            }
        )

    for name, conf in (data.get("mcpServers") or {}).items():
        if isinstance(conf, dict):
            add(name, conf, "usuário")
    for folder, project in (data.get("projects") or {}).items():
        if not isinstance(project, dict):
            continue
        for name, conf in (project.get("mcpServers") or {}).items():
            if isinstance(conf, dict):
                add(name, conf, "pasta", folder=folder)
        shared = Path(folder) / ".mcp.json"
        if shared.is_file():
            approved = set(project.get("enabledMcpjsonServers") or [])
            for name, conf in (_json(shared).get("mcpServers") or {}).items():
                if isinstance(conf, dict):
                    add(name, conf, "projeto", folder=folder)
                    if name not in approved:
                        found[-1]["status"] = "pending"
    for plugin in plugin_list:
        if plugin["enabled"]:
            for server in plugin["components"].get("mcp", []):
                found.append(
                    {
                        "kind": "connector",
                        "name": server["name"],
                        "scope": "plugin",
                        "agent": "claude",
                        "folder": "",
                        "by": plugin["author"] or plugin["name"],
                        "plugin": plugin["name"],
                        "transport": "",
                        "target": server["description"],
                        "env": [],
                    }
                )
    for label in data.get("claudeAiMcpEverConnected") or []:
        found.append(
            {
                "kind": "connector",
                "name": str(label).removeprefix("claude.ai ").strip(),
                "scope": "claude.ai",
                "agent": "claude",
                "folder": "",
                "by": "claude.ai",
                "transport": "http",
                "target": "claude.ai",
                "env": [],
            }
        )
    gemini = _json(home / ".gemini" / "config" / "mcp_config.json")
    for name, conf in (gemini.get("mcpServers") or {}).items():
        if isinstance(conf, dict):
            add(name, conf, "usuário", agent="antigravity")
    _apply_health(found)
    return found


def _apply_health(found: list[dict[str, Any]]) -> None:
    """Põe em cada conector o estado do último `claude mcp list`. Os do claude.ai vêm de
    lá também: o que aparece só no histórico de conectados não está mais ligado."""
    status = health_cache()
    targets = dict(_health.get("targets") or {})
    checked = bool(_health["at"])
    cloud = {k.removeprefix("claude.ai ").strip() for k in status if k.startswith("claude.ai ")}
    listed = {i["name"] for i in found if i["scope"] == "claude.ai"}
    for name in sorted(cloud - listed):
        found.append(
            {
                "kind": "connector",
                "name": name,
                "scope": "claude.ai",
                "agent": "claude",
                "folder": "",
                "by": "claude.ai",
                "transport": "http",
                "target": "claude.ai",
                "env": [],
            }
        )
    for item in found:
        if item["agent"] != "claude":  # o check é do Claude Code; o do Antigravity não se sabe
            item.setdefault("status", "")
            continue
        full = f"claude.ai {item['name']}" if item["scope"] == "claude.ai" else item["name"]
        state = status.get(full) or status.get(item["name"], "")
        if item["scope"] == "claude.ai":
            # "Desligado" só quando o CLI listou os conectores da conta e este não veio.
            # Sem nenhum na lista, o CLI não está falando com o claude.ai: não se sabe.
            if not state and checked and cloud:
                state = "off"
            if full in targets:
                item["target"] = targets[full]
        item.setdefault("status", state)


# Estado dos conectores: `claude mcp list` faz o health-check e leva alguns segundos,
# então roda em segundo plano e a tela usa o último resultado.
_health: dict[str, Any] = {"at": 0.0, "items": {}, "running": False}
_health_lock = threading.Lock()
_HEALTH_SECONDS = 300


def parse_health(text: str) -> dict[str, str]:
    found = {}
    for line in text.splitlines():
        match = re.match(r"^(.+?):\s.*\s-\s(.+)$", line.strip())
        if not match:
            continue
        name, state = match.group(1).strip(), match.group(2).lower()
        if "connected" in state and "fail" not in state:
            found[name] = "ok"
        elif "auth" in state:
            found[name] = "auth"
        elif "pending" in state or "approval" in state:
            found[name] = "pending"
        else:
            found[name] = "failed"
    return found


def parse_targets(text: str) -> dict[str, str]:
    """Endereço de cada servidor na saída de `claude mcp list` (só os http)."""
    found = {}
    for line in text.splitlines():
        match = re.match(r"^(.+?):\s+(https?://\S+)", line.strip())
        if match:
            found[match.group(1).strip()] = match.group(2)
    return found


def health_status() -> dict[str, Any]:
    return {"running": _health["running"], "at": _health["at"]}


def health_cache() -> dict[str, str]:
    return dict(_health["items"])


def refresh_health(program: str, cwd: Path, env: dict[str, str], force: bool = False) -> bool:
    """Dispara o health-check se o último tiver mais de 5 minutos. Devolve se está rodando."""
    with _health_lock:
        if _health["running"]:
            return True
        if not force and time.time() - _health["at"] < _HEALTH_SECONDS:
            return False
        _health["running"] = True

    def run() -> None:
        try:
            done = subprocess.run(
                [program, "mcp", "list"],
                capture_output=True,
                timeout=120,
                cwd=cwd,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            text = done.stdout.decode("utf-8", "replace")
            items, targets = parse_health(text), parse_targets(text)
        except (OSError, subprocess.TimeoutExpired):
            items, targets = _health["items"], _health.get("targets") or {}
        with _health_lock:
            _health.update(at=time.time(), items=items, targets=targets, running=False)

    threading.Thread(target=run, daemon=True).start()
    return True


# -- instruções, memória e pastas -----------------------------------------------


def encode_folder(folder: Path | str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def instructions(home: Path, folders: list[Path]) -> list[dict[str, Any]]:
    files: list[tuple[Path, str]] = [
        (home / ".claude" / "CLAUDE.md", "Claude Code · global"),
        (home / ".gemini" / "GEMINI.md", "Antigravity · global"),
    ]
    for folder in folders:
        for current in [folder, *folder.parents]:
            for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md"):
                files.append((current / name, str(current)))
    seen: set[Path] = set()
    found = []
    for file, scope in files:
        if file in seen or not file.is_file():
            continue
        seen.add(file)
        found.append(
            {
                "name": file.name,
                "scope": scope,
                "path": str(file),
                "size": file.stat().st_size,
                "modified": _stamp(file),
                "description": meta(file)[1],
            }
        )
    return found


def memory(home: Path) -> list[dict[str, Any]]:
    """MEMORY.md de cada pasta onde o Claude Code guardou algo, mais o registro do mod lista."""
    found = []
    folders = {encode_folder(f): f for f in (_json(home / ".claude.json").get("projects") or {})}
    for index in (home / ".claude" / "projects").glob("*/memory/MEMORY.md"):
        encoded = index.parent.parent.name
        facts = [f for f in index.parent.glob("*.md") if f.name != "MEMORY.md"]
        found.append(
            {
                "origin": "Claude Code",
                "folder": folders.get(encoded, encoded),
                "path": str(index),
                "facts": len(facts),
                "modified": _stamp(index),
            }
        )
    for file in (home / ".claude" / "lista").glob("*/registro.md"):
        found.append(
            {
                "origin": "Registro (lista)",
                "folder": file.parent.name,
                "path": str(file),
                "facts": 0,
                "modified": _stamp(file),
            }
        )
    return sorted(found, key=lambda m: m["modified"], reverse=True)


def recent_folders(home: Path, limit: int = 40) -> list[dict[str, str]]:
    """Pastas onde o Claude Code já trabalhou, da mais recente para a mais antiga."""
    projects = home / ".claude" / "projects"
    found = []
    for folder in _json(home / ".claude.json").get("projects") or {}:
        path = Path(folder)
        if not path.is_dir():
            continue
        sessions = projects / encode_folder(folder)
        used = sessions.stat().st_mtime if sessions.is_dir() else 0
        found.append((used, path))
    found.sort(key=lambda x: x[0], reverse=True)
    return [
        {"path": str(p), "label": p.name or str(p), "parent": str(p.parent)}
        for _, p in found[:limit]
    ]
