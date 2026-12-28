"""Plugins, skills, conectores, logos e settings.json lidos de um ~/.claude falso."""

import json
import sys
from pathlib import Path

import pytest

from gestao.services import claude_settings, customize, logos, plugins


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def home(tmp_path) -> Path:
    home = tmp_path / "home"
    claude = home / ".claude"
    market = tmp_path / "markets" / "oficial"
    _write(
        market / ".claude-plugin" / "marketplace.json",
        {
            "plugins": [
                {
                    "name": "github",
                    "description": "PRs e issues",
                    "author": {"name": "GitHub"},
                    "category": "development",
                },
                {"name": "ui-kit", "description": "Design"},
            ]
        },
    )
    _write(
        claude / "plugins" / "known_marketplaces.json",
        {customize.OFFICIAL: {"installLocation": str(market)}},
    )
    plugin = tmp_path / "cache" / "ui-kit" / "1.0.0"
    # Skills numa pasta fora do padrão, declarada no plugin.json.
    _write(
        plugin / ".claude-plugin" / "plugin.json", {"name": "ui-kit", "skills": "./.claude/skills/"}
    )
    _write(
        plugin / ".claude" / "skills" / "cores" / "SKILL.md",
        "---\nname: cores\ndescription: Paletas\n---\n",
    )
    _write(plugin / "commands" / "ajuda.md", "Mostra ajuda.")
    _write(plugin / ".mcp.json", {"mcpServers": {"figma": {"url": "https://mcp.figma.com/mcp"}}})
    _write(
        claude / "plugins" / "installed_plugins.json",
        {
            "version": 2,
            "plugins": {
                f"ui-kit@{customize.OFFICIAL}": [{"installPath": str(plugin), "version": "1.0.0"}],
            },
        },
    )
    _write(
        claude / "settings.json",
        {"enabledPlugins": {f"ui-kit@{customize.OFFICIAL}": True}, "theme": "dark"},
    )
    _write(
        claude / "skills" / "deploy" / "SKILL.md",
        "---\nname: deploy\ndescription: Sobe o site\n---\n",
    )
    folder = tmp_path / "projeto"
    _write(
        folder / ".mcp.json",
        {"mcpServers": {"banco": {"command": "npx", "args": ["-y", "@x/db-mcp"]}}},
    )
    _write(
        home / ".claude.json",
        {
            "oauthAccount": {"emailAddress": "segredo@exemplo.com"},
            "mcpServers": {
                "sentry": {
                    "type": "http",
                    "url": "https://mcp.sentry.dev/mcp",
                    "headers": {"Authorization": "Bearer SEGREDO"},
                },
                "local": {"command": "node", "args": ["srv.js"], "env": {"API_KEY": "SEGREDO"}},
            },
            "projects": {str(folder): {"mcpServers": {}, "enabledMcpjsonServers": []}},
            "skillUsage": {"deploy": {"usageCount": 5}},
            "claudeAiMcpEverConnected": ["claude.ai Notion"],
        },
    )
    return home


def test_plugins_read_components_and_custom_skill_folder(home):
    [plugin] = customize.plugins(home)
    assert plugin["enabled"] and plugin["verified"] and plugin["version"] == "1.0.0"
    parts = plugin["components"]
    assert [s["name"] for s in parts["skills"]] == ["cores"]
    assert [c["name"] for c in parts["commands"]] == ["/ajuda"]
    assert parts["mcp"][0]["name"] == "figma" and parts["mcp"][0]["description"] == "mcp.figma.com"


def test_catalog_marks_installed(home):
    items = {i["name"]: i for i in customize.catalog(home)}
    assert items["ui-kit"]["installed"] and not items["github"]["installed"]
    assert items["github"]["author"] == "GitHub"


def test_skills_have_origin_and_usage(home, tmp_path):
    found = customize.skills(home, tmp_path / "vazio", customize.plugins(home))
    by_name = {s["name"]: s for s in found}
    assert by_name["deploy"]["origin"] == "pessoal" and by_name["deploy"]["uses"] == 5
    assert by_name["cores"]["origin"] == "plugin" and by_name["cores"]["scope"] == "ui-kit"
    assert found[0]["name"] == "deploy"  # mais usada primeiro


def test_connectors_never_leak_secrets(home):
    found = customize.connectors(home, customize.plugins(home))
    text = json.dumps(found)
    assert "SEGREDO" not in text and "segredo@" not in text
    by_name = {c["name"]: c for c in found}
    assert by_name["sentry"]["target"] == "mcp.sentry.dev"
    assert by_name["local"]["env"] == ["API_KEY"]
    assert by_name["banco"]["scope"] == "projeto" and by_name["banco"]["status"] == "pending"
    assert by_name["figma"]["scope"] == "plugin"
    assert by_name["Notion"]["scope"] == "claude.ai"


def test_health_parser():
    text = (
        "Checking MCP server health…\n\n"
        "aurora: https://x.app/api/mcp (HTTP) - √ Connected\n"
        "figma: https://mcp.figma.com/mcp (HTTP) - ! Needs authentication\n"
        "db: npx db (stdio) - ✗ Failed to connect\n"
    )
    assert customize.parse_health(text) == {"aurora": "ok", "figma": "auth", "db": "failed"}


def test_memory_and_recent_folders(home, tmp_path):
    folder = tmp_path / "projeto"
    memory = home / ".claude" / "projects" / customize.encode_folder(folder) / "memory"
    _write(memory / "MEMORY.md", "- [x](x.md)")
    _write(memory / "x.md", "fato")
    [item] = customize.memory(home)
    assert item["facts"] == 1 and item["folder"] == str(folder)
    assert customize.recent_folders(home)[0]["path"] == str(folder)


def test_logo_resolution_aliases_and_fallback(tmp_path):
    cache = _write(
        tmp_path / "svgl.json",
        [
            {
                "title": "GitHub",
                "route": {"light": "https://svgl.app/gh.svg", "dark": "https://svgl.app/gh-d.svg"},
            },
            {"title": "Chrome", "route": "https://svgl.app/chrome.svg"},
            {"title": "Sentry", "route": "https://svgl.app/sentry.svg"},
            {"title": "Go", "route": "https://svgl.app/go.svg"},
        ],
    )
    logos._index.update(at=0.0, by_key={})
    index = logos.load(
        cache, fetch=lambda: pytest.fail("não devia buscar na rede"), fetch_simple=lambda: []
    )
    assert logos.resolve(index, "github")["dark"] == "https://svgl.app/gh-d.svg"
    assert logos.resolve(index, "chrome-devtools-mcp")["light"] == "https://svgl.app/chrome.svg"
    assert logos.resolve(index, "meu-servidor", ["mcp.sentry.dev"])["light"].endswith("sentry.svg")
    # Tokens curtos não casam por pedaço ("go" dentro de "google-ads").
    fallback = logos.resolve(index, "google-ads")
    assert fallback["source"] == "letra" and fallback["letter"] == "G"
    logos._index.update(at=0.0, by_key={})


def test_settings_patch_keeps_other_keys_and_backs_up(home):
    claude_settings.patch(home, {"autoMemoryEnabled": False, "outputStyle": "Explanatory"})
    data = claude_settings.read(home)
    assert data["theme"] == "dark" and data["autoMemoryEnabled"] is False
    assert list((home / ".claude" / "backups").glob("settings-*.json"))
    with pytest.raises(claude_settings.SettingsError):
        claude_settings.patch(home, {"permissions": {}})
    with pytest.raises(claude_settings.SettingsError):
        claude_settings.write_raw(home, "{quebrado")
    assert claude_settings.read(home)["theme"] == "dark"


def test_customize_and_file_api(client, tmp_path):
    home = tmp_path / "home"
    _write(home / ".claude" / "CLAUDE.md", "# Regras")
    _write(home / ".claude" / "skills" / "a" / "SKILL.md", "---\nname: a\ndescription: b\n---\n")
    data = client.get("/api/ai/customize").json()
    assert data["skills"][0]["name"] == "a" and data["plugins"] == []
    personal = str(home / ".claude" / "CLAUDE.md")
    assert client.get("/api/ai/file", params={"path": personal}).json()["text"] == "# Regras"
    assert client.put("/api/ai/file", json={"path": personal, "text": "# Novo"}).json()["ok"]
    assert (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8") == "# Novo"
    _write(home / ".claude.json", {"oauthAccount": {}})
    denied = client.get("/api/ai/file", params={"path": str(home / ".claude.json")})
    assert denied.status_code == 403
    config = client.get("/api/ai/config").json()
    assert config["settings"]["autoMemoryEnabled"] is True
    assert client.patch("/api/ai/config", json={"outputStyle": "Learning"}).json()["ok"]
    assert client.patch("/api/ai/config", json={"permissions": 1}).status_code == 422
    env = client.get("/api/ai/env").json()
    assert env["instructions"][0]["path"] == personal


def test_brand_only_matches_leading_brand_name():
    index = {"notion": {"title": "Notion", "light": "https://svgl.app/notion.svg"}}
    assert logos.brand(index, "Claude Pro") == "/static/img/brands/claude.svg"
    assert logos.brand(index, "Antigravity") == "/static/img/brands/antigravity.svg"
    assert logos.brand(index, "Notion - plano anual") == "https://svgl.app/notion.svg"
    assert logos.brand(index, "Revisar o Notion") is None
    assert logos.brand(index, "") is None


def test_claude_ai_connectors_follow_the_health_check(monkeypatch):
    text = (
        "claude.ai Gmail: https://gmailmcp.googleapis.com/mcp/v1 - ✔ Connected\n"
        "claude.ai Stripe: https://mcp.stripe.com - ! Needs authentication\n"
        "claude.ai Designer: https://x.host/mcp - ✘ Failed to connect\n"
        "aurora: https://k.app/api/mcp (HTTP) - ✔ Connected\n"
    )
    monkeypatch.setitem(customize._health, "items", customize.parse_health(text))
    monkeypatch.setitem(customize._health, "targets", customize.parse_targets(text))
    monkeypatch.setitem(customize._health, "at", 1.0)
    found = [
        {"name": n, "scope": "claude.ai", "agent": "claude", "target": "claude.ai"}
        for n in ("Gmail", "Stripe", "Notion")
    ] + [{"name": "aurora", "scope": "usuário", "agent": "claude", "target": ""}]
    customize._apply_health(found)
    by_name = {c["name"]: c for c in found}
    assert by_name["Gmail"]["status"] == "ok"
    assert by_name["Gmail"]["target"] == "https://gmailmcp.googleapis.com/mcp/v1"
    assert by_name["Stripe"]["status"] == "auth"
    assert by_name["Notion"]["status"] == "off"  # saiu do claude.ai
    assert by_name["Designer"]["status"] == "failed"  # ligado depois, entra pela checagem
    assert by_name["aurora"]["status"] == "ok"


def test_favicon_of_the_service():
    from gestao.services import logos

    assert logos.favicon("https://mcp.vidiq.com/mcp") == "https://vidiq.com/favicon.ico"
    assert logos.favicon("https://aurora-site-admin.vercel.app/api/mcp") == (
        "https://aurora-site-admin.vercel.app/favicon.ico"
    )


def test_unchecked_connectors_are_not_called_off(monkeypatch):
    """Sem nenhum conector do claude.ai na lista do CLI, ele não está falando com a conta:
    o estado fica sem dizer, em vez de "desligado". E o check do Claude Code não vale para
    os conectores do Antigravity."""
    monkeypatch.setitem(customize._health, "items", {"aurora": "ok", "gestao": "ok"})
    monkeypatch.setitem(customize._health, "targets", {})
    monkeypatch.setitem(customize._health, "at", 1.0)
    found = [
        {"name": "Gmail", "scope": "claude.ai", "agent": "claude", "target": "claude.ai"},
        {"name": "gestao", "scope": "usuário", "agent": "claude", "target": ""},
        {"name": "gestao", "scope": "usuário", "agent": "antigravity", "target": ""},
    ]
    customize._apply_health(found)
    assert [c["status"] for c in found] == ["", "ok", ""]


def test_mods_count_as_plugin_components(tmp_path):
    root = tmp_path / "env-cofre"
    _write(root / "hooks" / "hooks.json", {"hooks": {}, "modules": ["./register.tsx"]})
    parts = customize.components(root, {})
    assert [m["name"] for m in parts["mods"]] == ["register.tsx"] and parts["hooks"] == []


def test_plugins_page_does_not_wait_for_the_cli(monkeypatch):
    """A primeira consulta devolve o que já se sabe e deixa o CLI rodando ao fundo."""
    import threading

    from gestao.services import agents, plugins

    gate, calls = threading.Event(), []

    def slow(program, *args):
        calls.append(args)
        gate.wait(5)
        return '[{"id": "a@b", "enabled": false, "errors": ["Hook load failed: x"]}]'

    monkeypatch.setattr(plugins, "_run", slow)
    monkeypatch.setattr(plugins, "_lists", {})
    agent = agents.Agent("claude", "Claude Code", "claude")
    assert plugins.peek(agent) is None and plugins.measuring()
    assert plugins.peek(agent) is None and len(calls) <= 1  # não dispara duas vezes
    gate.set()
    for _ in range(100):
        if not plugins.measuring():
            break
        threading.Event().wait(0.05)
    assert plugins.peek(agent)[0]["error_list"][0]["title"] == "Hook load failed: x"


def test_the_error_of_the_cli_comes_without_terminal_colors():
    painted = "\\x1b[0m\\x1b[31m\\u00d7 Path does not exist\\x1b[0m"
    code = f"import sys; sys.stderr.buffer.write('{painted}'.encode()); sys.exit(1)"
    with pytest.raises(plugins.PluginError) as error:
        plugins._run(sys.executable, "-c", code)
    assert str(error.value) == "Path does not exist"
