"""A conversa no disco: a nota Markdown é uma cópia que nunca derruba a gravação, e as
ferramentas da Gestão dentro do app não dividem a sessão do banco entre threads."""

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gestao.services import agents, chat_store
from gestao.services.child_sessions import Runner


def _wait(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("não terminou a tempo")


def _chat(store: agents.ChatStore, title: str = "Primeira") -> dict:
    chat = store.create(agents.clean_options({}), title=title)
    chat["messages"].append({"role": "user", "text": "oi", "at": "2026-12-14T10:00:00"})
    store.save(chat)
    return chat


def _notes(tmp_path) -> list[str]:
    return sorted(p.name for p in (tmp_path / "Chats").iterdir() if p.is_file())


def test_renamed_chat_keeps_a_single_note(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = _chat(store)
    assert _notes(tmp_path) == [f"{chat['created'][:10]} Primeira {chat['id'][:8]}.md"]
    chat["title"] = "Segunda"
    store.save(chat)
    assert _notes(tmp_path) == [f"{chat['created'][:10]} Segunda {chat['id'][:8]}.md"]  # sem .tmp


def test_note_is_never_missing_while_it_is_rewritten(tmp_path, monkeypatch):
    """Antes a nota era apagada e escrita de novo: quem lesse no intervalo não a achava."""
    store = agents.ChatStore(tmp_path)
    chat = _chat(store)
    note = agents.chat_note(tmp_path, chat["id"])
    seen: list[bool] = []
    real = Path.write_text

    def watching(self, *args, **kwargs):
        if self.suffix == ".tmp":
            seen.append(note.is_file())  # no meio da regravação a nota antiga continua lá
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", watching)
    chat["messages"].append({"role": "claude", "text": "olá", "at": "2026-12-14T10:00:05"})
    store.save(chat)
    assert seen == [True, True]  # o JSON e a nota, os dois por troca
    assert "olá" in note.read_text(encoding="utf-8")


def test_note_that_cannot_be_written_does_not_lose_the_message(tmp_path, monkeypatch):
    """Alguém com a nota aberta (antivírus, o índice) não pode abortar o turno."""
    store = agents.ChatStore(tmp_path)
    chat = _chat(store)

    def locked(_chat):
        raise PermissionError("arquivo em uso")

    monkeypatch.setattr(store, "_markdown", locked)
    chat["messages"].append({"role": "claude", "text": "resposta", "at": "2026-12-14T10:00:05"})
    store.save(chat)  # não levanta
    assert store.get(chat["id"])["messages"][-1]["text"] == "resposta"


def test_gestao_tools_keep_one_database_session_per_thread(client):
    from gestao import mcp_server

    gestao = mcp_server.Gestao(client.app.state.settings, db=client.app.state.db)
    gestao.session = "principal"
    seen: list[object] = []

    def other() -> None:
        gestao.session = "outra"
        seen.append(gestao.session)

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    assert seen == ["outra"] and gestao.session == "principal"


# -- gravações durante um turno -----------------------------------------------------------


def test_title_renamed_during_a_turn_survives_the_turn(client):
    """O turno regrava a conversa com a cópia que leu no começo; o título trocado na tela
    nesse meio tempo vale mais que essa cópia."""
    chat = client.post("/api/ai/chats", json={}).json()
    store = agents.ChatStore(client.app.state.settings.vault_dir)
    held = store.get(chat["id"])  # a cópia do turno em andamento
    renamed = client.patch(f"/api/ai/chats/{chat['id']}", json={"title": "Nome novo"}).json()
    assert renamed["title"] == "Nome novo"
    held["messages"].append({"role": "claude", "text": "pronto", "at": "2026-12-14T10:00:00"})
    store.save(held)
    saved = store.get(chat["id"])
    assert saved["title"] == "Nome novo" and saved["messages"][-1]["text"] == "pronto"


def test_command_and_rename_during_a_turn_are_kept(client, monkeypatch):
    """Um /comando ou um título novo no meio do turno eram gravados e sumiam quando o
    turno regravava a conversa. Agora entram na conversa que o turno tem em mãos."""
    script = "import time; print('comecei', flush=True); time.sleep(1.5); print('terminei')"
    agent = agents.Agent("claude", "Claude Code", f'"{sys.executable}" -c "{script}"')
    monkeypatch.setattr(agents, "build_agents", lambda _s: {"claude": agent})
    chat = client.post("/api/ai/chats", json={}).json()
    base = f"/api/ai/chats/{chat['id']}"
    sent: list = []
    turn = threading.Thread(
        target=lambda: sent.append(
            client.post(f"{base}/messages", json={"text": "trabalhe", "agents": ["claude"]})
        )
    )
    turn.start()
    _wait(lambda: agents.turn_active(chat["id"]))

    assert client.post(f"{base}/command", json={"text": "/ajuda"}).status_code == 200
    assert client.patch(f"{base}", json={"title": "Nome novo"}).json()["title"] == "Nome novo"
    turn.join(timeout=20)
    _wait(lambda: not client.get(base).json()["running"])

    saved = client.get(base).json()
    texts = [m["text"] for m in saved["messages"]]
    assert saved["title"] == "Nome novo"
    assert texts[0] == "trabalhe" and any(t.startswith("`/ajuda`") for t in texts)
    assert "terminei" in texts[-1] and sent[0].status_code == 200


def test_updates_from_many_threads_all_land(tmp_path):
    """Vinte escritas ao mesmo tempo na mesma conversa: nenhuma some."""
    store = agents.ChatStore(tmp_path)
    chat = store.create()

    def add(number: int) -> None:
        agents.ChatStore(tmp_path).update(
            chat["id"], lambda c: c["messages"].append({"role": "user", "text": str(number)})
        )

    threads = [threading.Thread(target=add, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(int(m["text"]) for m in store.get(chat["id"])["messages"]) == list(range(20))


def test_turn_that_fails_to_start_gives_the_chat_back(tmp_path, monkeypatch):
    """Se o turno quebra antes de começar, a conversa não fica presa na cópia dele: a
    próxima escrita vai para o disco."""
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    agent = agents.Agent("claude", "Claude Code", "nada")

    def broken(*_args, **_kwargs):
        raise RuntimeError("quebrou cedo")

    monkeypatch.setattr(agents, "route", broken)
    with pytest.raises(RuntimeError, match="quebrou cedo"):
        list(agents.run_turn(store, chat["id"], "oi", [agent], tmp_path, 30))
    assert not agents.turn_active(chat["id"]) and not chat_store._chat_open  # noqa: SLF001
    store.update(chat["id"], lambda c: c.update(title="Depois da falha"))
    assert store.get(chat["id"])["title"] == "Depois da falha"


def test_reports_are_kept_when_the_mother_cannot_continue(tmp_path, monkeypatch):
    """Com o agente da mãe indisponível, a entrega tentava de novo a cada 1,5 s para
    sempre. Agora os relatórios ficam na conversa, esperando o usuário."""
    monkeypatch.setattr(agents, "build_agents", lambda _s: {})
    store = agents.ChatStore(tmp_path)
    runner = Runner(lambda: store, SimpleNamespace(ai_timeout_seconds=30), lambda _id: None)
    mother = _chat(store, "Mãe")
    report = {
        "id": "f1",
        "title": "Frente A",
        "agent": "Claude Code",
        "text": "feito",
        "by": "claude",
    }
    runner._reports[mother["id"]] = [report]  # noqa: SLF001
    runner._deliver(mother["id"])  # noqa: SLF001
    last = store.get(mother["id"])["messages"][-1]
    assert last["held"] is True and last["children"] == ["f1"] and "### Frente A" in last["text"]
    assert not runner._reports  # noqa: SLF001 — nada volta para a fila


def test_reading_survives_a_file_being_replaced(tmp_path, monkeypatch):
    """No Windows, ler a conversa no instante em que ela é trocada dá PermissionError por
    um momento: a leitura tenta de novo em vez de derrubar o turno."""
    store = agents.ChatStore(tmp_path)
    chat = _chat(store)
    real, calls = Path.read_text, {"n": 0}

    def busy(self, *args, **kwargs):
        if self.suffix == ".json" and calls["n"] < 3:
            calls["n"] += 1
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy)
    assert store.get(chat["id"])["title"] == "Primeira"
    assert calls["n"] == 3
