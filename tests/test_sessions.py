"""Sessões de IA: eventos dos CLIs, sessão contínua, discussão entre agentes e a bancada."""

import json
import sys
import tempfile
from pathlib import Path

import pytest

from gestao.services import agents
from gestao.services.agent_stream import Reader


def _lines(*items: dict) -> str:
    return "".join(json.dumps(item) + "\n" for item in items)


def test_reader_translates_claude_events():
    reader = Reader()
    stream = {"type": "stream_event"}
    events = reader.feed(
        _lines(
            {"type": "system", "subtype": "init", "session_id": "abc"},
            {"type": "system", "subtype": "thinking_tokens", "estimated_tokens_delta": 120},
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
                    ]
                },
            },
            {
                "type": "user",
                "message": {
                    "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "a"}]
                },
            },
            {
                **stream,
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "Oi"},
                },
            },
            # Texto de subagente não entra na resposta do agente principal.
            {
                **stream,
                "parent_tool_use_id": "t9",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": "x"},
                },
            },
            {"type": "result", "is_error": False, "result": "Oi"},
        )
    )
    assert reader.session == "abc" and reader.answer == "Oi" and reader.think == 120
    assert not reader.failed
    assert [e["step"]["state"] for e in events if "step" in e] == ["run", "done"]
    assert reader.steps == [
        {
            "id": "t1",
            "name": "Bash",
            "detail": "ls",
            "state": "done",
            "output": "a",
            "args": {"command": "ls"},
            "at": 0,
        }
    ]


def _text(text: str) -> dict:
    return {
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
    }


def _tool(tool_id: str, name: str, data: dict) -> dict:
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "id": tool_id, "name": name, "input": data}]},
    }


def test_steps_say_where_they_happened_in_the_answer():
    """Cada passo guarda onde começou no texto, para o chat intercalar texto e trabalho
    como o do Claude; a descrição do comando vira o rótulo."""
    reader = Reader()
    reader.feed(
        _lines(
            _text("\n\nVou olhar os arquivos."),
            _tool("t1", "Bash", {"command": "git status", "description": "Confere o que mudou"}),
            _tool("t2", "Read", {"file_path": "C:/app/main.py"}),
            {
                "type": "stream_event",
                "event": {"type": "content_block_start", "content_block": {"type": "text"}},
            },
            _text("Achei o problema."),
        )
    )
    answer = reader.answer
    assert answer == "Vou olhar os arquivos.\n\nAchei o problema."
    first, second = reader.steps
    # Os brancos do começo saem da resposta; a posição acompanha.
    assert first["at"] == second["at"] == len("Vou olhar os arquivos.")
    assert answer[: first["at"]] == "Vou olhar os arquivos."
    assert first["label"] == "Confere o que mudou" and first["detail"] == "git status"
    assert "label" not in second


_STREAMING = r"""
import json, sys
sys.stdin.read()
me, limited = sys.argv[1], sys.argv[2] == "sem-cota"
def out(item):
    print(json.dumps(item), flush=True)
def text(t):
    out({"type": "stream_event", "event": {"type": "content_block_delta",
        "delta": {"type": "text_delta", "text": t}}})
if me == "claude":
    text("Vou conferir.")
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1",
        "name": "Bash", "input": {"command": "ls", "description": "Lista a pasta"}}]}})
    out({"type": "user", "message": {"content": [{"type": "tool_result",
        "tool_use_id": "t1", "content": "a.txt"}]}})
    if limited:
        print("You've hit your session limit · resets 3pm (America/Sao_Paulo)")
    else:
        out({"type": "stream_event", "event": {"type": "content_block_start",
            "content_block": {"type": "text"}}})
        text("Tem um arquivo.")
"""


def _streaming_agent(tmp_path, mode):
    script = tmp_path / "fake.py"
    script.write_text(_STREAMING, encoding="utf-8")
    return [
        agents.Agent(
            "claude", agents.AGENTS["claude"], f'"{sys.executable}" "{script}" claude {mode}'
        )
    ]


def test_saved_answer_keeps_where_each_step_happened(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    list(
        agents.run_turn(
            store, chat["id"], "O que tem na pasta?", _streaming_agent(tmp_path, "ok"), tmp_path, 30
        )
    )
    reply = next(m for m in store.get(chat["id"])["messages"] if m["role"] == "claude")
    assert reply["text"] == "Vou conferir.\n\nTem um arquivo."
    (step,) = reply["steps"]
    assert reply["text"][: step["at"]] == "Vou conferir."
    assert step["label"] == "Lista a pasta"


def test_rewritten_answer_drops_the_positions(tmp_path):
    """Sem cota no meio do turno, o texto guardado é o aviso do app: as posições do que
    o agente escreveu não valem nele, e o chat mostra a trilha inteira no topo."""
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    list(
        agents.run_turn(
            store,
            chat["id"],
            "O que tem na pasta?",
            _streaming_agent(tmp_path, "sem-cota"),
            tmp_path,
            30,
        )
    )
    notice = next(m for m in store.get(chat["id"])["messages"] if m["role"] == "claude")
    assert notice.get("error") == "limite"
    assert notice["steps"] and all("at" not in step for step in notice["steps"])


def test_reader_translates_antigravity_events_and_plain_text():
    reader = Reader()
    step = {"conversation_id": "c1", "step_index": 2, "step_type": "tool", "tool_name": "run"}
    reader.feed(
        "warning: --mode auto is not available\n"
        + _lines(
            {"event": "init", "conversation_id": "c1"},
            {
                "event": "step_update",
                "step_update": {
                    **step,
                    "state": "ACTIVE",
                    "tool_info": {"parameters": {"CommandLine": "dir"}},
                },
            },
            {
                "event": "step_update",
                "step_update": {**step, "state": "DONE", "tool_info": {"output": "ok"}},
            },
            {
                "event": "step_update",
                "step_update": {
                    "step_index": 3,
                    "step_type": "agent_response",
                    "state": "DONE",
                    "text_delta": "Pronto.",
                    "usage": {"thinking_tokens": 40},
                },
            },
            {"event": "result", "result": {"status": "SUCCESS", "response": "Pronto."}},
        )
    )
    assert (reader.session, reader.answer, reader.think) == ("c1", "Pronto.", 40)
    assert reader.steps[0]["detail"] == "dir" and reader.steps[0]["output"] == "ok"

    plain = Reader()
    plain.feed("linha um\nlinha ")
    plain.close()
    assert plain.answer == "linha um\nlinha"


def _fake(key: str, script: str) -> agents.Agent:
    return agents.Agent(key, key.title(), f'"{sys.executable}" -c "{script}"')


def test_discussion_rounds_stop_when_agents_agree(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"rounds": 3}))  # a opção antiga não vale mais
    # Na primeira vez cada um opina; ao reler a conversa com a opinião do outro, concorda.
    script = "import sys; t=sys.stdin.read(); print('[de acordo]' if 'Rodada' in t else 'opino')"
    pair = [_fake("claude", script), _fake("antigravity", script)]
    events = []
    for raw in agents.run_turn(store, chat["id"], "Revisem a API em dupla", pair, tmp_path, 30):
        events.append(json.loads(raw))
        if len(events) == 1:  # o Claude chama discussao_pedir no meio da resposta
            agents.ask_debate(chat["id"], "claude", 3, "revise a API")
    saved = store.get(chat["id"])["messages"]
    texts = [m["text"] for m in saved[1:]]
    # Os dois na mesa, a resposta unida, o pedido de discussão e uma rodada de acordo.
    assert texts[:3] == ["opino", "opino", "opino"] and texts[4:] == ["[de acordo]", "[de acordo]"]
    assert saved[4]["auto"] == "debate" and "3 rodadas" in texts[3] and "revise a API" in texts[3]
    assert [m.get("round") for m in saved[1:]] == [None, None, 1, None, 2, 2]  # parou na 1ª
    assert [e["round"] for e in events if e.get("start")] == [0, 0, 1, 2, 2]
    assert any("debate" in e for e in events)


def test_no_discussion_unless_an_agent_asks(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"rounds": 3}))
    pair = [
        _fake("claude", "print('oi SEM_EXECUCAO')"),
        _fake("antigravity", "print('oi SEM_EXECUCAO')"),
    ]
    # Pergunta curta: um agente só responde, e ninguém pediu discussão.
    list(agents.run_turn(store, chat["id"], "E aí?", pair, tmp_path, 30))
    assert len(store.get(chat["id"])["messages"]) == 2
    with pytest.raises(ValueError):
        agents.ask_debate(chat["id"], "claude", 1, "tarde demais")


def test_debate_brings_the_other_agent_in(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({}))
    script = "import sys; t=sys.stdin.read(); print('[de acordo]' if 'Rodada' in t else 'fiz')"
    claude, agy = _fake("claude", script), _fake("antigravity", script)
    turn = agents.run_turn(
        store,
        chat["id"],
        "Faça",
        [claude],
        tmp_path,
        30,
        pool={"claude": claude, "antigravity": agy},
    )
    for n, _ in enumerate(turn):
        if n == 0:
            agents.ask_debate(chat["id"], "claude", 1, "confira")
    roles = [m["role"] for m in store.get(chat["id"])["messages"]]
    assert roles == ["user", "claude", "user", "antigravity", "claude"]  # quem pediu, por último


def test_options_keep_project_extra_folders_and_rounds(tmp_path):
    extra = tmp_path / "docs"
    extra.mkdir()
    options = agents.clean_options(
        {
            "cwd": str(tmp_path),
            "project": "7f3c2a10-aaaa-bbbb-cccc-0123456789ab",
            "dirs": [str(extra), str(extra), str(tmp_path / "nada"), str(tmp_path)],
            "rounds": 99,
        }
    )
    assert options["project"].startswith("7f3c") and options["rounds"] == 4
    assert options["dirs"] == [str(extra.resolve())]
    assert agents.clean_options({"project": "../x", "rounds": "a"})["project"] == ""


def test_workbench_projects_files_and_terminal(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Site"}).json()
    code = tmp_path / "trabalho" / "site"
    code.mkdir(parents=True)
    (code / "app.py").write_text("print('oi')\n", encoding="utf-8")
    (code / ".env").write_text("SEGREDO=1\n", encoding="utf-8")

    linked = client.post(f"/api/ai/projects/{project['id']}/folder", json={"path": str(code)})
    assert linked.status_code == 200 and linked.json()["folder"] == str(code.resolve())
    listed = client.get("/api/ai/projects").json()
    assert [p["name"] for p in listed] == ["Site"]

    chat = client.post(
        "/api/ai/chats", json={"options": {"cwd": str(code), "project": project["id"]}}
    ).json()
    assert client.get("/api/ai/chats").json()[0]["project"] == "Site"
    assert chat["options"]["project"] == project["id"]

    tree = client.get("/api/ai/work/tree", params={"path": str(code)}).json()
    names = {e["name"]: e for e in tree["entries"]}
    assert names[".env"]["locked"] and not names["app.py"]["locked"]
    source = client.get("/api/ai/work/file", params={"path": str(code / "app.py")}).json()
    assert source["kind"] == "text" and "print" in source["text"]
    assert client.get("/api/ai/work/file", params={"path": str(code / ".env")}).status_code == 403
    outside = client.get("/api/ai/work/tree", params={"path": str(tmp_path)})
    assert outside.status_code == 403

    changes = client.get("/api/ai/work/changes", params={"cwd": str(code)}).json()
    assert changes["git"] is False and [f["path"] for f in changes["files"]] == ["app.py"]

    # A busca acha em qualquer nível, pula node_modules e põe o nome antes da pasta.
    (code / "src" / "app").mkdir(parents=True)
    (code / "src" / "app" / "rotas.py").write_text("", encoding="utf-8")
    (code / "src" / "application.md").write_text("", encoding="utf-8")
    (code / "node_modules").mkdir()
    (code / "node_modules" / "app.js").write_text("", encoding="utf-8")
    (code / ".claude" / "worktrees").mkdir(parents=True)
    (code / ".claude" / "worktrees" / "app.py").write_text("", encoding="utf-8")
    found = client.get("/api/ai/work/find", params={"path": str(code), "q": "app"}).json()
    names = [e["name"] for e in found["entries"]]
    assert names == ["app.py", "application.md", "rotas.py", "app.py"]  # a cópia oculta por último
    assert found["entries"][2]["where"] == "src/app" and found["entries"][0]["where"] == ""
    two = client.get("/api/ai/work/find", params={"path": str(code), "q": "src rotas"}).json()
    assert [e["name"] for e in two["entries"]] == ["rotas.py"]
    assert (
        client.get("/api/ai/work/find", params={"path": str(tmp_path), "q": "a"}).status_code == 403
    )

    foreign = client.post(
        "/api/ai/work/terminal",
        json={"id": "x", "cwd": str(code), "command": "echo oi"},
        headers={"origin": "https://outro.site"},
    )
    assert foreign.status_code == 403
    assert client.post("/api/ai/chats/" + chat["id"] + "/stop").json() == {"ok": False}


def test_antigravity_reads_only_in_auto(tmp_path):
    agy = agents.Agent("antigravity", "Antigravity", "agy -p {prompt}")
    auto = " ".join(agy.flags({"mode": "auto"}, []))
    assert "command(git log)" in auto and "command(cat)" in auto and "mcp(*)" in auto
    assert "command(*)" not in auto and "command(rm" not in auto and "command(find" not in auto
    assert "--mode" not in auto  # com --mode auto o agy ignora a lista e nega tudo
    assert "command(" not in " ".join(agy.flags({"mode": "edit"}, []))


def test_each_agent_gets_the_rules_only_the_other_reads(tmp_path):
    home, work = tmp_path / "home", tmp_path / "proj"
    (home / ".claude").mkdir(parents=True)
    (home / ".gemini").mkdir()
    work.mkdir()
    (home / ".claude" / "CLAUDE.md").write_text("regra do claude", encoding="utf-8")
    (home / ".gemini" / "GEMINI.md").write_text("regra do gemini", encoding="utf-8")
    (work / "AGENTS.md").write_text("regra comum", encoding="utf-8")
    agy = agents.Agent("antigravity", "Antigravity", "agy -p {prompt}")
    claude = agents.Agent("claude", "Claude Code", "claude -p {prompt}")
    to_agy = agents.shared_context(agy, work, home)
    to_claude = agents.shared_context(claude, work, home)
    assert "regra do claude" in to_agy and "regra do gemini" not in to_agy
    assert "regra do gemini" in to_claude and "regra comum" in to_claude
    assert "regra do claude" not in to_claude


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell e cmd só no Windows")
@pytest.mark.parametrize(
    ("shell", "ok", "fails"),
    [
        ("powershell", "Write-Output 'olá'; Get-Location; cd ..", "Get-Item nao-existe"),
        ("cmd", "echo olá & cd ..", "dir nao-existe"),
    ],
)
def test_terminal_runs_in_the_chosen_shell(tmp_path, shell, ok, fails):
    """O terminal da bancada roda no shell escolhido: a pasta acompanha o `cd`, os
    acentos chegam inteiros e o código de saída é o do comando, não o da linha final."""
    from gestao.api import workbench

    sub = tmp_path / "sub"
    sub.mkdir()

    def run(command):
        out = b"".join(workbench._run("t", sub, command, 60, shell)).decode()
        text, folder, _, code = out.split(workbench._MARK)
        return text, folder.strip(), code

    text, folder, code = run(ok)
    assert "olá" in text and code == "0"
    assert folder.lower() == str(tmp_path).lower()
    _, folder, code = run(fails)
    assert code != "0" and folder.lower() == str(sub).lower()
    assert not list(Path(tempfile.gettempdir()).glob("gestao-term-*.cmd"))


def test_reader_saves_text_files_and_points_vault_notes_to_the_notes_editor(client, tmp_path):
    """O leitor da aba Arquivos: nota do cofre abre no editor das Notas (vem o caminho
    dela no cofre); outro arquivo de texto é gravado pelo leitor, com o fim de linha que
    já tinha. Segredo, imagem e pasta de fora continuam barrados."""
    code = tmp_path / "site"
    code.mkdir()
    page = code / "index.html"
    page.write_bytes(b"<h1>oi</h1>\r\n<p>um</p>\r\n")
    (code / ".env").write_text("CHAVE=1", encoding="utf-8")
    (code / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    client.post("/api/ai/chats", json={"options": {"cwd": str(code)}})

    saved = client.put(
        "/api/ai/work/file", json={"path": str(page), "text": "<h1>novo</h1>\n<p>dois</p>\n"}
    )
    assert saved.status_code == 200 and "novo" in saved.json()["text"]
    assert page.read_bytes() == b"<h1>novo</h1>\r\n<p>dois</p>\r\n"
    assert "note" not in saved.json()
    for name in (".env", "logo.png"):
        refused = client.put("/api/ai/work/file", json={"path": str(code / name), "text": "x"})
        assert refused.status_code in (403, 422), name
    outside = tmp_path / "fora.txt"
    outside.write_text("a", encoding="utf-8")
    assert (
        client.put("/api/ai/work/file", json={"path": str(outside), "text": "x"}).status_code == 403
    )

    note = tmp_path / "cofre" / "Projetos" / "Plano.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Plano", encoding="utf-8")
    read = client.get("/api/ai/work/file", params={"path": str(note)}).json()
    assert read["note"] == "Projetos/Plano.md"
