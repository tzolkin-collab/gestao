"""Plugins do Claude Code e do Antigravity: listar, ligar, desligar e o custo em tokens.

Tudo passa pelos próprios CLIs (`claude plugin …`, `agy plugin …`): o app não
mexe nos arquivos de configuração deles.
"""

import json
import re
import shlex
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from gestao.i18n import Ui
from gestao.services.agents import Agent, clean_env

_TIMEOUT = 90
_COST_SECONDS = 30 * 60
_LIST_SECONDS = 60
_ID = re.compile(r"[\w.\-@]{1,120}")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")  # as cores que o CLI põe no terminal
_lock = threading.Lock()
_costs: dict[str, tuple[float, int | None]] = {}
_lists: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_pending: set[str] = set()


class PluginError(RuntimeError):
    pass


def _run(program: str, *args: str) -> str:
    try:
        done = subprocess.run(
            [program, *args],
            capture_output=True,
            timeout=_TIMEOUT,
            env=clean_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PluginError(f"Não consegui rodar {program}: {error}") from None
    output = done.stdout.decode("utf-8", "replace")
    if done.returncode != 0:
        said = _ANSI.sub("", done.stderr.decode("utf-8", "replace") or output)
        message = said.strip().splitlines()
        raise PluginError(message[-1].lstrip("×✘ ") if message else f"{program} falhou.")
    return output


def parse_claude(text: str) -> list[dict[str, Any]]:
    start = text.find("[")
    try:
        items = json.loads(text[start:]) if start >= 0 else []
    except ValueError:
        raise PluginError("O Claude Code respondeu a lista de plugins num formato novo.") from None
    return [
        {
            "id": i["id"],
            "name": i["id"].split("@")[0],
            "source": i["id"].partition("@")[2],
            "version": i.get("version", ""),
            "enabled": bool(i.get("enabled")),
            "errors": len(i.get("errors") or []),
            "error_list": [explain(str(e)) for e in i.get("errors") or []],
        }
        for i in items
    ]


def explain(error: str) -> dict[str, str]:
    """Um erro do `claude plugin list` em duas partes: o que significa, em português, e
    o texto do CLI (que costuma ser um JSON de validação)."""
    head = error.strip().splitlines()[0].rstrip(" [{:") if error.strip() else ""
    meaning = ""
    if error.startswith("Hook load failed") and re.search(r'"path":\s*\[\s*"hooks"\s*\]', error):
        meaning = (
            'O arquivo hooks/hooks.json do plugin não tem a chave "hooks" (pode ser vazia: '
            '"hooks": {}). Sem ela o Claude Code não carrega os ganchos nem os mods do plugin.'
        )
    elif error.startswith("Hook load failed"):
        meaning = "O Claude Code não conseguiu ler hooks/hooks.json do plugin."
    return {"title": head or "Erro", "meaning": meaning, "raw": error.strip()[:1500]}


def parse_agy(text: str) -> list[dict[str, Any]]:
    """`- nome (enabled, 1.0.0)` seguido de `Source:` e `Components:`."""
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        head = re.match(r"\s*-\s+(\S+)\s+\((enabled|disabled)(?:,\s*([^)]*))?\)", line)
        if head:
            name, state, version = head.groups()
            items.append(
                {
                    "id": name,
                    "name": name,
                    "source": "",
                    "version": version or "",
                    "enabled": state == "enabled",
                    "components": "",
                    "errors": 0,
                }
            )
        elif items and (field := re.match(r"\s+(Source|Components):\s*(.+)", line)):
            items[-1]["source" if field.group(1) == "Source" else "components"] = field.group(2)
    return items


def parse_cost(text: str) -> int | None:
    match = re.search(r"Always-on:\s*~?([\d.,]+)\s*(k?)\s*tok", text)
    if not match:
        return None
    number = float(match.group(1).replace(",", ""))
    return int(number * 1000) if match.group(2) else int(number)


def listing(agent: Agent, *, refresh: bool = False) -> list[dict[str, Any]]:
    cached = _lists.get(agent.key)
    if not refresh and cached and time.time() - cached[0] < _LIST_SECONDS:
        return cached[1]
    if agent.key == "claude":
        items = parse_claude(_run(agent.program, "plugin", "list", "--json"))
        for item in items:
            item["cost"] = cost(agent, item["id"]) if item["enabled"] else None
    else:
        items = parse_agy(_run(agent.program, "plugin", "list"))
    _lists[agent.key] = (time.time(), items)
    return items


_refreshing: set[str] = set()
_list_errors: dict[str, str] = {}


def peek(agent: Agent) -> list[dict[str, Any]] | None:
    """A última lista conhecida, sem esperar o CLI: se ela está velha (ou não existe),
    a consulta roda em segundo plano e a tela pergunta de novo. `None` = ainda não há."""
    cached = _lists.get(agent.key)
    if not cached or time.time() - cached[0] >= _LIST_SECONDS:
        with _lock:
            start = agent.key not in _refreshing
            _refreshing.add(agent.key)
        if start:
            _pool.submit(_refill, agent)
    return cached[1] if cached else None


def _refill(agent: Agent) -> None:
    try:
        listing(agent, refresh=True)
        _list_errors.pop(agent.key, None)
    except PluginError as error:
        _list_errors[agent.key] = str(error)
    finally:
        with _lock:
            _refreshing.discard(agent.key)


def list_error(key: str) -> str:
    return _list_errors.get(key, "")


def toggle(agent: Agent, plugin_id: str, enabled: bool) -> None:
    if not _ID.fullmatch(plugin_id):
        raise PluginError("Plugin inválido.")
    _run(agent.program, "plugin", "enable" if enabled else "disable", plugin_id)
    _lists.pop(agent.key, None)


def action(agent: Agent, verb: str, plugin_id: str) -> None:
    """`claude plugin install|uninstall|update <plugin@marketplace>`."""
    if verb not in ("install", "uninstall", "update") or not _ID.fullmatch(plugin_id):
        raise PluginError("Plugin inválido.")
    _run(agent.program, "plugin", verb, plugin_id)
    _lists.pop(agent.key, None)


_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,60}")


def add_connector(agent: Agent, name: str, url: str = "", command: str = "") -> None:
    """`claude mcp add --scope user …`: por URL (http) ou por comando local."""
    if not _NAME.fullmatch(name):
        raise PluginError("Nome inválido: use letras, números, ponto, hífen ou _.")
    if url:
        if not re.fullmatch(r"https?://[^\s]+", url):
            raise PluginError("URL inválida.")
        _run(agent.program, "mcp", "add", "--scope", "user", "--transport", "http", name, url)
    elif command.strip():
        _run(
            agent.program,
            "mcp",
            "add",
            "--scope",
            "user",
            name,
            "--",
            *shlex.split(command, posix=False),
        )
    else:
        raise PluginError("Informe a URL ou o comando.")


def _user_servers(key: str) -> dict[str, Any]:
    from pathlib import Path

    file = {
        "claude": Path.home() / ".claude.json",
        "antigravity": Path.home() / ".gemini" / "config" / "mcp_config.json",
    }[key]
    try:
        servers = json.loads(file.read_text(encoding="utf-8")).get("mcpServers", {})
    except (OSError, ValueError, AttributeError):
        servers = {}
    return servers if isinstance(servers, dict) else {}


def copy_connector(agents: dict[str, Agent], name: str, source: str) -> str:
    """Põe no outro agente um conector do escopo do usuário, com a mesma configuração
    (endereço, comando, variáveis, cabeçalhos). Os valores vão direto de um arquivo de
    configuração para o CLI do outro; nada aparece na tela. Devolve quem recebeu."""
    if source not in ("claude", "antigravity"):
        raise PluginError("Agente desconhecido.")
    target = "antigravity" if source == "claude" else "claude"
    conf = _user_servers(source).get(name)
    if not isinstance(conf, dict):
        raise PluginError("Só dá para copiar conectores do escopo do usuário.")
    if name in _user_servers(target):
        raise PluginError("O outro agente já tem um conector com esse nome.")
    url = str(conf.get("url") or conf.get("serverUrl") or conf.get("httpUrl") or "")
    env = {str(k): str(v) for k, v in (conf.get("env") or {}).items()}
    headers = {str(k): str(v) for k, v in (conf.get("headers") or {}).items()}
    command = str(conf.get("command", ""))
    args = [str(a) for a in conf.get("args", []) if isinstance(a, (str, int, float))]
    if not url and not command:
        raise PluginError("Esse conector não tem endereço nem comando para copiar.")
    program = agents[target].program
    if target == "antigravity":
        flags: list[str] = []
        for key, value in env.items():
            flags += ["--env", f"{key}={value}"]
        for key, value in headers.items():
            flags += ["--header", f"{key}: {value}"]
        _run(program, "mcp", "add", *flags, name, *([url] if url else ["--", command, *args]))
    else:
        spec: dict[str, Any] = (
            {"type": "http", "url": url, **({"headers": headers} if headers else {})}
            if url
            else {"type": "stdio", "command": command, "args": args, "env": env}
        )
        _run(program, "mcp", "add-json", "--scope", "user", name, json.dumps(spec))
    _lists.clear()
    return target


def add_marketplace(agent: Agent, source: str) -> None:
    if not source.strip() or len(source) > 300:
        raise PluginError("Informe o repositório (dono/repo) ou o caminho da pasta.")
    _run(agent.program, "plugin", "marketplace", "add", source.strip())


def cost(agent: Agent, plugin_id: str) -> int | None:
    """Tokens que o plugin soma a toda sessão. A conta leva alguns segundos por plugin,
    então roda em segundo plano e fica guardada; até lá, `None`."""
    with _lock:
        cached = _costs.get(plugin_id)
        if cached and time.time() - cached[0] < _COST_SECONDS:
            return cached[1]
        if plugin_id in _pending:
            return cached[1] if cached else None
        _pending.add(plugin_id)
    _pool.submit(_measure, agent, plugin_id)
    return cached[1] if cached else None


def _measure(agent: Agent, plugin_id: str) -> None:
    try:
        value = parse_cost(_run(agent.program, "plugin", "details", plugin_id))
    except PluginError:
        value = None
    with _lock:
        _costs[plugin_id] = (time.time(), value)
        _pending.discard(plugin_id)


def models(agent: Agent) -> dict[str, str]:
    """Modelos do Antigravity (`agy models`: `id<tab>nome`), guardados por uma hora."""
    cached = _lists.get(f"models:{agent.key}")
    if cached and time.time() - cached[0] < 3600:
        return dict(cached[1][0])
    found = {"": Ui("Padrão")}
    for line in _run(agent.program, "models").splitlines():
        key, _, label = line.partition("\t")
        if label and _ID.fullmatch(key.strip()):
            found[key.strip()] = label.strip()
    _lists[f"models:{agent.key}"] = (time.time(), [found])
    return found


def peek_models(agent: Agent) -> tuple[dict[str, str], bool]:
    """Os modelos já conhecidos, sem esperar o CLI, e se há uma consulta em andamento."""
    key = f"models:{agent.key}"
    cached = _lists.get(key)
    if cached and time.time() - cached[0] < 3600:
        return dict(cached[1][0]), False
    with _lock:
        start = key not in _refreshing
        _refreshing.add(key)
    if start:
        _pool.submit(_refill_models, agent, key)
    return dict(cached[1][0]) if cached else {"": Ui("Padrão")}, True


def _refill_models(agent: Agent, key: str) -> None:
    try:
        models(agent)
    except PluginError:
        # Sem resposta, vale o "Padrão" por uma hora: a tela não pergunta para sempre.
        _lists[key] = (time.time(), [{"": Ui("Padrão")}])
    finally:
        with _lock:
            _refreshing.discard(key)


def known_costs() -> dict[str, int]:
    return {k: v for k, (_, v) in _costs.items() if v is not None}


def measuring() -> bool:
    return bool(_pending or _refreshing)


_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="plugin-cost")


def gestao_registered() -> dict[str, bool]:
    """Em quais CLIs o servidor MCP `gestao` está registrado (só lê a configuração deles)."""
    from pathlib import Path

    home = Path.home()
    files = {
        "claude": home / ".claude.json",
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
    }
    found = {}
    for key, file in files.items():
        try:
            servers = json.loads(file.read_text(encoding="utf-8")).get("mcpServers", {})
        except (OSError, ValueError, AttributeError):
            servers = {}
        found[key] = "gestao" in servers
    return found
