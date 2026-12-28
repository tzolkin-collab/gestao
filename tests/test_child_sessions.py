"""Sessões filhas: rodam em segundo plano, o relatório volta para a mãe e ela continua."""

import sys
import time
from types import SimpleNamespace

import pytest

from gestao.services import agents, child_sessions, session_tools
from gestao.services.child_sessions import Runner, SessionError

# O "agente" de teste: como filha, faz o trabalho; como mãe, ao receber relatórios, conclui.
SCRIPT = (
    "import sys, re, time; t = sys.stdin.read(); time.sleep(0.3); "
    "print('tudo junto e conferido' if 'Confira o trabalho' in t "
    "else 'relatorio: fiz ' + re.findall('(alfa|beta|gama|delta):', t)[-1] + ':')"
)


def _runner(tmp_path, monkeypatch, script=SCRIPT):
    fake = agents.Agent("claude", "Claude Code", f'"{sys.executable}" -c "{script}"')
    other = agents.Agent("antigravity", "Antigravity", f'"{sys.executable}" -c "{script}"')
    monkeypatch.setattr(agents, "build_agents", lambda _s: {"claude": fake, "antigravity": other})
    monkeypatch.setattr(child_sessions, "_TICK", 0.05)
    settings = SimpleNamespace(ai_timeout_seconds=30)
    return Runner(lambda: agents.ChatStore(tmp_path), settings, lambda _id: None)


def _wait(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("não terminou a tempo")


def test_children_run_and_report_back(tmp_path, monkeypatch):
    runner = _runner(tmp_path, monkeypatch)
    store = agents.ChatStore(tmp_path)
    parent = store.create(agents.clean_options({"cwd": str(tmp_path)}), title="Mãe")

    one = runner.spawn(parent["id"], "claude", "Frente A", "alfa: monte a API")
    two = runner.spawn(parent["id"], "claude", "Revisão", "beta: revise", agent="antigravity")
    assert one["state"] == "running" and two["agent"] == "antigravity"
    assert {c["title"] for c in runner.children(parent["id"])} == {"Frente A", "Revisão"}
    assert one["id"] in runner.status()["running"]

    # As duas terminam, a mãe recebe um único turno com os dois relatórios e responde.
    _wait(
        lambda: len(store.get(parent["id"])["messages"]) == 2 and not runner.running(parent["id"])
    )
    report, reply = store.get(parent["id"])["messages"]
    assert report["auto"] == "filhas" and set(report["children"]) == {one["id"], two["id"]}
    assert (
        "### Frente A (Claude Code)" in report["text"] and "relatorio: fiz alfa:" in report["text"]
    )
    assert (
        "### Revisão (Antigravity)" in report["text"] and "relatorio: fiz beta:" in report["text"]
    )
    assert reply["role"] == "claude" and reply["text"] == "tudo junto e conferido"
    assert store.get(parent["id"])["auto"] == 1

    child = store.get(one["id"])
    assert child["parent"] == parent["id"] and child["messages"][0]["auto"] == "mae"
    assert child["options"]["cwd"] == str(tmp_path.resolve())
    read = runner.read(parent["id"], one["id"])
    assert read["state"] == "done" and read["answer"].startswith("relatorio: fiz alfa")
    listed = {c["id"]: c for c in store.list()}
    assert listed[one["id"]]["parent"] == parent["id"] and listed[parent["id"]]["parent"] == ""


def test_report_waits_for_a_child_that_is_still_closing(tmp_path, monkeypatch):
    """Uma filha que já parou de rodar mas ainda não gravou o relatório (a anotação do
    resultado demora) segura a entrega: a mãe recebe os dois relatórios num turno só."""
    runner = _runner(tmp_path, monkeypatch)
    store = agents.ChatStore(tmp_path)
    parent = store.create(agents.clean_options({"cwd": str(tmp_path)}), title="Mãe")
    runner.on_finish = lambda chat, _state: time.sleep(0.8 if chat["title"] == "Lenta" else 0)

    one = runner.spawn(parent["id"], "claude", "Rápida", "alfa: faça")
    two = runner.spawn(parent["id"], "claude", "Lenta", "beta: faça")
    _wait(
        lambda: len(store.get(parent["id"])["messages"]) >= 2 and not runner.running(parent["id"])
    )
    time.sleep(1.2)  # tempo de uma segunda entrega aparecer, se houvesse
    messages = store.get(parent["id"])["messages"]
    assert len(messages) == 2
    assert set(messages[0]["children"]) == {one["id"], two["id"]}


def test_limits(tmp_path, monkeypatch):
    runner = _runner(tmp_path, monkeypatch)
    store = agents.ChatStore(tmp_path)
    parent = store.create(title="Mãe")
    with pytest.raises(SessionError, match="pedido"):
        runner.spawn(parent["id"], "claude", "Vazia", "  ")
    with pytest.raises(SessionError, match="qual sessão"):
        runner.spawn("", "claude", "Sem mãe", "faça")
    child = runner.spawn(parent["id"], "claude", "Filha", "gama: faça")
    with pytest.raises(SessionError, match="não abre outras"):
        runner.spawn(child["id"], "claude", "Neta", "faça")
    with pytest.raises(SessionError, match="trabalhando"):
        runner.message(parent["id"], child["id"], "mais uma coisa")
    with pytest.raises(SessionError, match="não é filha"):
        runner.read(store.create(title="Outra")["id"], child["id"])
    _wait(
        lambda: len(store.get(parent["id"])["messages"]) == 2 and not runner.running(parent["id"])
    )

    # Depois de continuar sozinha vezes demais, a mãe só guarda o relatório e espera o usuário.
    saved = store.get(parent["id"])
    saved["auto"] = child_sessions.MAX_AUTO
    store.save(saved)
    runner.message(parent["id"], child["id"], "delta: corrija")
    _wait(lambda: len(store.get(parent["id"])["messages"]) == 3)
    time.sleep(0.3)
    last = store.get(parent["id"])["messages"][-1]
    assert last["held"] is True and last["auto"] == "filhas" and not runner.running(parent["id"])


def test_tools_send_where_the_request_came_from(monkeypatch, tmp_path):
    sent = {}

    def ask_app(area, action, mapping, args, port, state_dir):
        sent.update(area=area, action=action, params={mapping[k]: v for k, v in args.items()})
        return {"id": "a" * 32, "title": "Frente A", "agent": "claude", "state": "running"}

    monkeypatch.setattr(session_tools, "ask_app", ask_app)
    monkeypatch.setenv("GESTAO_CHAT_ID", "f" * 32)
    monkeypatch.setenv("GESTAO_AGENT", "antigravity")
    text = session_tools.call("sessao_abrir", {"titulo": "Frente A", "pedido": "x"}, 8400, tmp_path)
    assert sent["area"] == "ai/sessions" and sent["action"] == "spawn"
    assert sent["params"] == {
        "title": "Frente A",
        "request": "x",
        "chat": "f" * 32,
        "by": "antigravity",
    }
    assert "Frente A | claude | rodando" in text and "não fique esperando" in text


def test_routes(client):
    assert client.get("/api/ai/sessions/status").json() == {
        "running": {},
        "ended": {},
        "previews": {},
    }
    assert client.post("/api/ai/sessions/call", json={"action": "list"}).status_code == 403
    client.get("/api/browser/status")
    head = {"x-gestao-token": client.app.state.browser_bridge.token()}
    chat = client.post("/api/ai/chats", json={}).json()
    listed = client.post(
        "/api/ai/sessions/call",
        json={"action": "list", "params": {"chat": chat["id"]}},
        headers=head,
    ).json()
    assert listed == {"ok": True, "data": {"sessions": []}}
    orphan = client.post(
        "/api/ai/sessions/call",
        json={"action": "spawn", "params": {"title": "x", "request": "y"}},
        headers=head,
    ).json()
    assert orphan["ok"] is False and "qual sessão" in orphan["error"]


def test_turn_survives_the_screen_leaving(tmp_path, monkeypatch):
    """A tela que enviou fecha no meio: o turno segue e a resposta fica guardada."""
    import queue

    runner = _runner(tmp_path, monkeypatch)
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    both = list(agents.build_agents(None).values())
    lines = queue.Queue()
    runner.start_turn(chat["id"], "gama: façam em dupla", both, listener=lines)
    assert runner.running(chat["id"])
    assert '"start"' in lines.get(timeout=10)  # a tela viu o começo e foi embora
    _wait(lambda: not runner.running(chat["id"]))
    saved = store.get(chat["id"])["messages"]
    assert [m.get("phase") for m in saved[1:]] == ["mesa", "mesa", "unir"]
    assert {m["role"] for m in saved[1:3]} == {"claude", "antigravity"}
    assert "relatorio: fiz gama:" in [m["text"] for m in saved]
    assert runner.status()["ended"][chat["id"]]["state"] == "done"


def test_partial_answer_survives_a_crash(tmp_path, monkeypatch):
    """O app cai no meio da resposta: o que já tinha chegado fica, marcado como interrompido."""
    monkeypatch.setattr(agents, "_DRAFT_SECONDS", 0)
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    slow = agents.Agent(
        "claude",
        "Claude Code",
        f'"{sys.executable}" -c "import time; print(\'parte um\', flush=True); time.sleep(30)"',
    )
    turn = agents.run_turn(store, chat["id"], "oi", [slow], tmp_path, 60)
    for raw in turn:
        if "delta" in raw:
            break  # o primeiro pedaço chegou e foi guardado; agora o app "morre"
    saved = store.get(chat["id"])["messages"]
    assert saved[-1]["partial"] and "parte um" in saved[-1]["text"]
    agents.stop(chat["id"])
    turn.close()
    recovered = agents.recover(store, store.get(chat["id"]))
    assert (
        recovered["messages"][-1].get("interrupted") and "partial" not in recovered["messages"][-1]
    )


def test_note_outside_a_turn_is_kept_in_the_chat(client):
    """Com a mesa fechada, mesa_escrever não é recusada: o recado fica na conversa."""
    client.get("/api/browser/status")
    head = {"x-gestao-token": client.app.state.browser_bridge.token()}
    chat = client.post("/api/ai/chats", json={}).json()
    params = {"chat": chat["id"], "by": "claude", "text": "runbook revisado, falta commitar"}
    left = client.post(
        "/api/ai/sessions/call", json={"action": "board_write", "params": params}, headers=head
    ).json()
    assert left == {"ok": True, "data": {"later": True}}
    saved = client.get(f"/api/ai/chats/{chat['id']}").json()
    assert [(n["by"], n["text"]) for n in saved["recados"]] == [("claude", params["text"])]


def test_outside_a_chat_there_are_no_children(tmp_path, monkeypatch):
    """Sem conversa de origem, a lista não devolve as conversas soltas como filhas."""
    runner = _runner(tmp_path, monkeypatch)
    store = agents.ChatStore(tmp_path)
    loose = store.create(title="Conversa solta")
    assert runner.children("") == []
    with pytest.raises(SessionError):
        runner.read("", loose["id"])
    monkeypatch.delenv("GESTAO_CHAT_ID", raising=False)
    monkeypatch.setattr(
        session_tools, "ask_app", lambda *a, **k: pytest.fail("não devia chamar o app")
    )
    assert "só vale dentro de uma conversa" in session_tools.call(
        "sessao_listar", {}, 8400, tmp_path
    )
