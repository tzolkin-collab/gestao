import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

from gestao.api import ai_config
from gestao.services import agents, plugins, schedules, usage


def test_options_are_cleaned_and_become_cli_flags(tmp_path):
    options = agents.clean_options(
        {
            "cwd": str(tmp_path),
            "mode": "plan",
            "effort": "high",
            "models": {"claude": "opus", "x": "y"},
        }
    )
    assert options["models"] == {"claude": "opus"}
    with pytest.raises(ValueError):
        agents.clean_options({"cwd": str(tmp_path / "nada")})
    assert (
        agents.clean_options({"mode": "inventado", "models": {"claude": "a b"}})
        == agents.default_options()
    )

    claude = agents.Agent("claude", "Claude Code", "claude -p --output-format text")
    flags = claude.flags(options, [Path("C:/cofre")])
    assert flags == [
        "--output-format=stream-json",
        "--verbose",
        "--include-partial-messages",
        "--allowedTools=mcp__gestao",
        "--model",
        "opus",
        "--permission-mode",
        "plan",
        "--effort",
        "high",
        "--add-dir",
        str(Path("C:/cofre")),
    ]
    agy = agents.Agent("antigravity", "Antigravity", "agy -p {prompt}")
    argv, stdin = agy.argv("oi", agy.flags({**options, "mode": "edit", "models": {}}, []))
    # Sem tela, as ferramentas da Gestão vão liberadas só nesta execução.
    assert argv[1] == "--output-format=stream-json"
    assert argv[2].startswith("--settings=") and "mcp(gestao/panorama)" in argv[2]
    assert argv[3:] == ["--mode", "accept-edits", "--effort", "high", "-p", "oi"] and stdin is None
    # O formato de saída do comando sai de cena: quem escolhe são as flags; e a sessão retoma.
    argv, _ = claude.argv("oi", claude.flags(agents.default_options(), [], resume="abc"))
    assert "text" not in argv and argv[4:6] == ["--resume", "abc"]
    other = agents.Agent("outro", "Outro", "outro")
    assert other.flags(options, []) == []


def test_chat_runs_in_chosen_folder_with_vault_as_extra(tmp_path):
    vault, project = tmp_path / "cofre", tmp_path / "projeto"
    vault.mkdir()
    project.mkdir()
    store = agents.ChatStore(vault)
    chat = store.create(agents.clean_options({"cwd": str(project)}))
    script = "import os,sys; print(os.path.basename(os.getcwd()), sys.argv[1:])"
    fake = agents.Agent("custom", "Custom", f'"{sys.executable}" -c "{script}"')
    list(agents.run_turn(store, chat["id"], "oi", [fake], vault, 30))
    assert store.get(chat["id"])["messages"][-1]["text"].startswith("projeto")
    assert store.list()[0]["project"] == "projeto"


def test_usage_counts_instructions_memory_and_conversation(tmp_path):
    home, cwd = tmp_path / "home", tmp_path / "work" / "app"
    cwd.mkdir(parents=True)
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_text("g" * 360, encoding="utf-8")
    (cwd / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
    (cwd / "AGENTS.md").write_text("a" * 720, encoding="utf-8")
    memory = usage.memory_file(home, cwd)
    memory.parent.mkdir(parents=True)
    memory.write_text("m" * 36, encoding="utf-8")
    result = usage.estimate(home, cwd, "c" * 3600, {"x@y": 500}, 100_000)
    parts = {p["label"]: p["tokens"] for p in result["parts"]}
    assert parts["Instruções"] == 100 + 4 + 200
    assert parts["Memória"] == 10
    assert parts["Plugins e skills"] == 500
    assert parts["Conversa"] == 1000
    assert result["total"] == sum(parts.values()) and 0 < result["percent"] < 100


def _reply(total, **extra):
    use = {"input_tokens": 2, "cache_read_input_tokens": total - 2, "output_tokens": 9}
    message = {"role": "assistant", "model": "claude-opus-5-6", "usage": use}
    row = {"type": "assistant", "timestamp": "2026-12-27T22:00:00Z", "message": message}
    return json.dumps({**row, **extra})


def test_usage_is_what_claude_code_recorded(tmp_path, monkeypatch):
    home, cwd, session = tmp_path / "home", tmp_path / "app", "76fc7b30-f5d0-4458"
    file = usage.memory_file(home, cwd).parent.parent / f"{session}.jsonl"
    file.parent.mkdir(parents=True)
    empty = _reply(2).replace('"input_tokens": 2', '"input_tokens": 0')
    file.write_text(
        "\n".join([_reply(100_000), _reply(930_114), _reply(5_000, isSidechain=True), empty]),
        encoding="utf-8",
    )
    monkeypatch.setattr(usage, "_TAIL", 97)  # linhas cortadas entre um pedaço e outro
    real = usage.measured(home, str(cwd), session)
    assert real["tokens"] == 930_114 and real["model"] == "claude-opus-5-6"
    result = usage.estimate(home, cwd, "oi", {}, 0, real=real)
    assert result["measured"] and result["total"] == 930_114 and result["window"] == 1_000_000
    assert result["percent"] == 93 and sum(p["tokens"] for p in result["parts"]) == 930_114

    # Depois de resumir a conversa, vale o que sobrou dela.
    cut = {"type": "system", "subtype": "compact_boundary"}
    cut["compactMetadata"] = {"preTokens": 930_114, "postTokens": 12_000}
    with file.open("a", encoding="utf-8") as out:
        out.write("\n" + json.dumps(cut))
    assert usage.measured(home, str(cwd), session)["tokens"] == 12_000

    assert usage.measured(home, str(cwd), "nao-existe-aqui") is None
    assert usage.measured(home, str(cwd), "../../../segredo") is None
    assert usage.window_of("claude-haiku-4-5-20251001") == 200_000


def test_plugin_parsers():
    claude = plugins.parse_claude(
        'aviso\n[{"id": "lista@tzolkin", "version": "0.7.0", "enabled": true}]'
    )
    assert (
        claude[0]["name"] == "lista" and claude[0]["source"] == "tzolkin" and claude[0]["enabled"]
    )
    # O erro do CLI vem explicado: o que significa e o texto dele.
    broken = plugins.parse_claude(
        '[{"id": "x@y", "errors": ["Hook load failed: [\\n {\\"path\\": [\\"hooks\\"]}]"]}]'
    )[0]
    assert broken["errors"] == 1 and "hooks/hooks.json" in broken["error_list"][0]["meaning"]
    assert broken["error_list"][0]["title"] == "Hook load failed"
    agy = plugins.parse_agy(
        "Installed plugins:\n- gdocs (disabled, 0.0.10)\n"
        "    Source:     oficial\n    Components: 1 skill\n"
    )
    assert agy == [
        {
            "id": "gdocs",
            "name": "gdocs",
            "source": "oficial",
            "version": "0.0.10",
            "enabled": False,
            "components": "1 skill",
            "errors": 0,
        }
    ]
    assert plugins.parse_cost("  Always-on:   ~105 tok   added") == 105
    assert plugins.parse_cost("Always-on: ~1.2k tok") == 1200
    with pytest.raises(plugins.PluginError):
        plugins.toggle(agents.Agent("claude", "C", "claude"), "rm -rf", True)


def test_schedules_validate_due_and_run(tmp_path):
    store = schedules.ScheduleStore(tmp_path)
    with pytest.raises(schedules.ScheduleError):
        store.save({"title": "x", "prompt": "y", "days": [], "time": "08:00", "agents": ["claude"]})
    item = store.save(
        {
            "title": "Resumo",
            "prompt": "Resuma",
            "days": [0, 2],
            "time": "08:00",
            "agents": ["claude"],
        }
    )
    monday_early, monday = datetime(2026, 12, 7, 7, 59), datetime(2026, 12, 7, 8, 1)
    assert not schedules.due(item, monday_early)
    assert schedules.due(item, monday)
    assert not schedules.due(item, datetime(2026, 12, 8, 9))  # terça

    fake = agents.Agent("claude", "Claude Code", f'"{sys.executable}" -c "print(42)"')
    assert schedules.run_due(store, {"claude": fake}, 30, monday) == 1
    saved = store.get(item["id"])
    assert saved["last_run"].startswith(datetime.now().date().isoformat())
    chat = agents.ChatStore(tmp_path).get(saved["chat_id"])
    assert chat["title"] == "Agendada: Resumo" and chat["messages"][-1]["text"] == "42"
    store.save({"enabled": False}, item["id"])
    assert store.get(item["id"])["enabled"] is False
    store.delete(item["id"])
    assert store.list() == []


def test_options_api_and_new_tabs(client):
    for path in ("/ia/agendados", "/ia/plugins"):
        assert client.get(path).status_code == 200, path
    chat = client.post("/api/ai/chats", json={"options": {"mode": "plan"}}).json()
    assert chat["options"]["mode"] == "plan"
    patched = client.patch(
        f"/api/ai/chats/{chat['id']}", json={"options": {"effort": "max"}}
    ).json()
    assert patched["options"] == {**agents.default_options(), "effort": "max"}
    assert (
        client.patch(
            f"/api/ai/chats/{chat['id']}", json={"options": {"cwd": "Z:/nada"}}
        ).status_code
        == 422
    )
    assert client.get("/api/ai/folders").json()["vault"]
    use = client.get("/api/ai/usage", params={"chat": chat["id"]}).json()
    assert (
        use["window"] == 1_000_000
        and not use["measured"]
        and use["parts"][0]["label"] == "Sistema e ferramentas"
    )
    listed = client.get("/api/ai/plugins").json()
    assert listed["claude"]["error"]  # CLI inexistente vira mensagem, não erro 500
    created = client.post(
        "/api/ai/schedules",
        json={"title": "T", "prompt": "P", "days": [1], "time": "09:30", "agents": ["claude"]},
    ).json()
    assert client.get("/api/ai/schedules").json()[0]["id"] == created["id"]
    assert client.get("/ia/agendados").status_code == 200
    assert client.delete(f"/api/ai/chats/{chat['id']}").json() == {"ok": True}
    assert client.get(f"/api/ai/chats/{chat['id']}").status_code == 404


def test_choosing_geral_leaves_the_project_folder(client, tmp_path):
    folder = tmp_path / "codigo-do-projeto"
    (folder / "src").mkdir(parents=True)
    project = client.post("/api/c/projetos", json={"name": "Site", "folder": str(folder)}).json()
    chat = client.post(
        "/api/ai/chats", json={"options": {"project": project["id"], "cwd": str(folder)}}
    ).json()
    assert chat["options"]["project"] == project["id"]
    # Geral: sem projeto. Antes, a pasta do projeto ligava a sessão de volta a ele.
    changed = client.patch(
        f"/api/ai/chats/{chat['id']}", json={"options": {"project": "", "cwd": str(folder)}}
    ).json()
    assert changed["options"]["project"] == ""
    assert changed["options"]["cwd"] == ""
    # Entrar numa pasta de projeto continua ligando a sessão a ele.
    again = client.patch(
        f"/api/ai/chats/{chat['id']}",
        json={"options": {"project": "", "cwd": str(folder / "src")}},
    ).json()
    assert again["options"]["project"] == project["id"]


def test_picked_folder_keeps_accents(client, tmp_path, monkeypatch):
    """O caminho escolhido volta inteiro: 'Códigos' já chegou quebrado e "não existia"."""
    folder = tmp_path / "Códigos" / "tzolkin_ estrutura"
    folder.mkdir(parents=True)
    monkeypatch.setattr(ai_config, "_PICK_SCRIPT", "import sys;print(sys.argv[1])")
    chosen = client.post("/api/ai/folders/pick", json={"start": str(folder)}).json()["path"]
    assert chosen == str(folder)


def test_a_long_request_goes_in_a_file_when_the_cli_takes_it_on_the_command_line(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    agy = agents.Agent("antigravity", "Antigravity", "agy -p {prompt}")
    long = "leia tudo. " * 4000  # 44 mil caracteres: o Windows recusaria na linha de comando
    argv, stdin = agy.argv(long, ["--mode", "plan"])
    assert stdin is None and sum(len(a) for a in argv) < 2000
    folder = argv[argv.index("--add-dir") + 1]
    (file,) = Path(folder).glob("pedido-*.md")
    assert file.read_text(encoding="utf-8") == long and str(file) in argv[-1]
    assert argv[-2] == "-p" and argv[1:3] == ["--mode", "plan"]
    short, _ = agy.argv("oi", [])  # o pedido curto segue como sempre
    assert short == ["agy", "-p", "oi"]


def test_deleting_is_only_from_the_screen(client):
    """Sem o Origin que o navegador manda, a API recusa apagar: é o caminho de um agente."""
    chat = client.post("/api/ai/chats", json={}).json()
    task = client.post("/api/c/tarefas", json={"title": "Fica"}).json()
    bare = {"origin": ""}
    assert client.delete(f"/api/ai/chats/{chat['id']}", headers=bare).status_code == 403
    refused = client.delete(f"/api/c/tarefas/{task['id']}", headers=bare)
    assert refused.status_code == 403 and "só pela tela" in refused.json()["detail"]
    assert client.delete(f"/api/c/tarefas/{task['id']}").status_code == 204
