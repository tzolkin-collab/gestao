"""IA: arquivos dos agentes (instruções, memória, skills), plugins e conectores."""

import time
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request

from gestao.api.ai import vault_of, workspace_of
from gestao.services import (
    agents,
    customize,
    logos,
    plugins,
    usage,
)

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]
_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_SECONDS = 120


# -- arquivos dos agentes (instruções, memória, skills) ------------------------

# Arquivos que nunca são abertos, mesmo dentro das pastas permitidas.
_DENIED = {".credentials.json", ".claude.json", "oauth_creds.json", "google_accounts.json"}
_READ = {".md", ".txt"}


def _roots(request: Request) -> list[Path]:
    home = Path.home()
    return [
        home / ".claude",
        home / ".gemini",
        workspace_of(request),
        vault_of(request).root,
        *(Path(f["path"]) for f in customize.recent_folders(home)),
    ]


def _allowed_file(request: Request, raw: str) -> Path:
    try:
        path = Path(raw).resolve(strict=True)
    except (OSError, ValueError):
        raise HTTPException(404, "Arquivo não encontrado.") from None
    roots = [r.resolve() for r in _roots(request) if r.exists()]
    if (
        path.suffix.lower() not in _READ
        or path.name in _DENIED
        or "sessions" in path.parts
        or not any(path.is_relative_to(root) for root in roots)
    ):
        raise HTTPException(403, "Este arquivo não pode ser aberto aqui.")
    return path


@router.get("/ai/file")
def read_file(request: Request, path: str) -> dict[str, Any]:
    file = _allowed_file(request, path)
    text = file.read_text(encoding="utf-8", errors="replace")
    name, description = customize.meta(file)
    return {
        "path": str(file),
        "name": name,
        "description": description,
        "text": text,
        "html": vault_of(request).render(text),
        "tokens": usage.tokens(text),
    }


@router.put("/ai/file")
def write_file(request: Request, data: Payload) -> dict[str, Any]:
    file = _allowed_file(request, str(data.get("path", "")))
    if file.suffix.lower() != ".md":
        raise HTTPException(403, "Só arquivos Markdown podem ser editados aqui.")
    text = str(data.get("text", ""))
    file.write_text(text, encoding="utf-8")
    return {"ok": True, "html": vault_of(request).render(text), "tokens": usage.tokens(text)}


# -- plugins, skills e conectores ----------------------------------------------


def _cached(key: str, build, refresh: bool = False):
    cached = _CACHE.get(key)
    if refresh or cached is None or time.time() - cached[0] > _CACHE_SECONDS:
        _CACHE[key] = (time.time(), build())
    return _CACHE[key][1]


def logo_index(request: Request) -> dict:
    return logos.load(request.app.state.settings.media_dir / "logos" / "svgl.json")


def _with_logo(index: dict, item: dict[str, Any]) -> dict[str, Any]:
    hints = [
        item.get("target", ""),
        item.get("homepage", ""),
        item.get("author", ""),
        item.get("by", ""),
    ]
    if item.get("plugin"):
        hints.insert(0, item["plugin"])
    item["logo"] = logos.resolve(index, item["name"], [h for h in hints if h and h != "claude.ai"])
    if item["logo"].get("source") == "letra" and str(item.get("target", "")).startswith("http"):
        item["logo"]["favicon"] = logos.favicon(item["target"])  # o ícone do próprio serviço
    return item


@router.get("/ai/customize")
def customize_overview(request: Request, refresh: bool = False) -> dict[str, Any]:
    """Tudo o que a página Plugins mostra: plugins, conectores e skills, com logo e estado."""
    home = Path.home()
    settings = request.app.state.settings
    available = agents.build_agents(settings)
    claude = available["claude"]
    plugin_list = _cached("plugins", lambda: customize.plugins(home), refresh)

    # Os CLIs levam segundos para responder: a tela recebe o que já se sabe e pergunta de
    # novo enquanto `checking` (só o "atualizar" e o que vem depois de uma ação esperam).
    def listed(agent) -> list[dict[str, Any]]:
        if refresh:
            return plugins.listing(agent, refresh=True)
        return plugins.peek(agent) or []

    found: dict[str, dict[str, Any]] = {}
    if claude.available:
        with suppress(plugins.PluginError):
            found = {p["id"]: p for p in listed(claude)}
        checking = customize.refresh_health(
            claude.program, workspace_of(request), agents.clean_env(), refresh
        )
    else:
        checking = False
    costs = plugins.known_costs()
    index = logo_index(request)
    for p in plugin_list:
        p["errors"] = found.get(p["id"], {}).get("errors", 0)
        p["error_list"] = found.get(p["id"], {}).get("error_list", [])
        p["cost"] = costs.get(p["id"])
        counts = {k: len(v) for k, v in p["components"].items()}
        p["counts"] = counts
        _with_logo(index, p)
    connector_list = [_with_logo(index, c) for c in customize.connectors(home, plugin_list)]
    skill_list = _cached(
        "skills", lambda: customize.skills(home, workspace_of(request), plugin_list), refresh
    )
    agy: dict[str, Any] = {"items": [], "error": ""}
    if available["antigravity"].available:
        try:
            agy["items"] = [_with_logo(index, i) for i in listed(available["antigravity"])]
        except plugins.PluginError as error:
            agy["error"] = str(error)
        agy["error"] = agy["error"] or plugins.list_error("antigravity")
    return {
        "plugins": plugin_list,
        "connectors": connector_list,
        "skills": skill_list,
        "antigravity": agy,
        "checking": checking or plugins.measuring(),
    }


@router.get("/ai/catalog")
def plugin_catalog(request: Request) -> list[dict[str, Any]]:
    """Plugins dos marketplaces instalados, com logo. Leitura local."""
    index = logo_index(request)
    return [_with_logo(index, item) for item in customize.catalog(Path.home())]


@router.post("/ai/plugins/claude/{action}")
def plugin_action(request: Request, action: str, data: Payload) -> dict[str, Any]:
    if action not in ("install", "uninstall", "update"):
        raise HTTPException(404, "Ação desconhecida.")
    claude = agents.build_agents(request.app.state.settings)["claude"]
    plugin_id = str(data.get("id", ""))
    try:
        plugins.action(claude, action, plugin_id)
    except plugins.PluginError as error:
        raise HTTPException(422, str(error)) from None
    _CACHE.pop("plugins", None)
    _CACHE.pop("skills", None)
    done = {"install": "instalado", "uninstall": "removido", "update": "atualizado"}[action]
    return {"ok": True, "message": f"Plugin {done}. Vale a partir da próxima sessão."}


@router.post("/ai/connectors", status_code=201)
def add_connector(request: Request, data: Payload) -> dict[str, Any]:
    """Conector novo (MCP) no escopo do usuário, ou um marketplace de plugins."""
    claude = agents.build_agents(request.app.state.settings)["claude"]
    try:
        if data.get("kind") == "marketplace":
            plugins.add_marketplace(claude, str(data.get("source", "")))
            message = "Marketplace adicionado. Os plugins dele já aparecem no catálogo."
        else:
            plugins.add_connector(
                claude,
                str(data.get("name", "")),
                str(data.get("url", "")),
                str(data.get("command", "")),
            )
            message = "Conector adicionado. Vale a partir da próxima sessão."
    except plugins.PluginError as error:
        raise HTTPException(422, str(error)) from None
    _CACHE.pop("plugins", None)
    customize.refresh_health(claude.program, workspace_of(request), agents.clean_env(), True)
    return {"ok": True, "message": message}


@router.post("/ai/connectors/copy")
def copy_connector(request: Request, data: Payload) -> dict[str, Any]:
    """O mesmo conector no outro agente (só os do escopo do usuário)."""
    pool = agents.build_agents(request.app.state.settings)
    try:
        target = plugins.copy_connector(pool, str(data.get("name", "")), str(data.get("agent", "")))
    except plugins.PluginError as error:
        raise HTTPException(422, str(error)) from None
    _CACHE.pop("plugins", None)
    label = "Antigravity" if target == "antigravity" else "Claude Code"
    return {"ok": True, "message": f"Conector adicionado no {label}. Vale na próxima sessão."}


@router.post("/ai/connectors/check")
def check_connectors(request: Request) -> dict[str, Any]:
    claude = agents.build_agents(request.app.state.settings)["claude"]
    if not claude.available:
        raise HTTPException(422, "Claude Code não encontrado.")
    customize.refresh_health(claude.program, workspace_of(request), agents.clean_env(), True)
    return {"ok": True, "message": "Verificando os conectores…"}


@router.get("/ai/plugins")
def list_plugins(request: Request, refresh: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, agent in agents.build_agents(request.app.state.settings).items():
        try:
            result[key] = {"items": plugins.listing(agent, refresh=refresh), "error": ""}
        except plugins.PluginError as error:
            result[key] = {"items": [], "error": str(error)}
    result["measuring"] = plugins.measuring()
    return result


@router.post("/ai/plugins/{cli}")
def toggle_plugin(request: Request, cli: str, data: Payload) -> dict[str, Any]:
    available = agents.build_agents(request.app.state.settings)
    if cli not in available:
        raise HTTPException(404, "CLI desconhecido.")
    try:
        plugins.toggle(available[cli], str(data.get("id", "")), bool(data.get("enabled")))
    except plugins.PluginError as error:
        raise HTTPException(422, str(error)) from None
    state = "ligado" if data.get("enabled") else "desligado"
    return {"ok": True, "message": f"Plugin {state}. Vale a partir da próxima resposta."}
