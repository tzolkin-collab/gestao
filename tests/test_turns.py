"""O turno gravado: ficha e eventos numerados em disco, que sobrevivem à tela fechada, à
reconexão e ao reinício do app."""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from gestao.services import agents, child_sessions, schedules, turns
from gestao.services.child_sessions import Runner, SessionError

SLOW = "import time; [(print('linha', i, flush=True), time.sleep(0.25)) for i in range(6)]"
# Como filha, faz o trabalho; como mãe, ao receber relatórios, conclui.
FAMILY = (
    "import sys; t = sys.stdin.read(); "
    "print('conferido' if 'Confira o trabalho' in t else 'relatorio pronto')"
)


def _agent(script: str, key: str = "claude") -> agents.Agent:
    return agents.Agent(key, key.title(), f'"{sys.executable}" -c "{script}"')


def _runner(tmp_path, monkeypatch, agent: agents.Agent) -> Runner:
    monkeypatch.setattr(agents, "build_agents", lambda _s: {agent.key: agent})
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


def _drain(lines: "queue.Queue[str | None]", seconds: float = 20) -> list[dict]:
    events = []
    while (line := lines.get(timeout=seconds)) is not None:
        events.append(json.loads(line))
    return events


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def test_turn_is_recorded_with_numbered_events(tmp_path, monkeypatch):
    """O que foi à tela fica em disco, na mesma ordem, numerado, e termina com o fim."""
    agent = _agent("print('oi'); print('tchau')")
    runner = _runner(tmp_path, monkeypatch, agent)
    chat = agents.ChatStore(tmp_path).create(agents.clean_options({"cwd": str(tmp_path)}))
    lines: queue.Queue[str | None] = queue.Queue()

    turn_id = runner.start_turn(chat["id"], "diga oi", [agent], listener=lines)
    seen = _drain(lines)
    _wait(lambda: not runner.running(chat["id"]))

    log = runner.turn_log()
    (meta,) = log.list(chat["id"])
    assert meta["id"] == turn_id and meta["state"] == "done" and meta["agents"] == ["claude"]
    assert meta["origin"] == "user" and meta["ended"]
    events = log.events(chat["id"], turn_id)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["end"] == "done" and meta["events"] == events[-1]["seq"]
    # Os mesmos eventos que a tela recebeu, sem tirar nem pôr.
    assert [{k: v for k, v in e.items() if k != "seq"} for e in events[:-1]] == seen
    assert "".join(e.get("delta", "") for e in events).split() == ["oi", "tchau"]
    # A partir do número que a tela já tem.
    assert [e["seq"] for e in log.events(chat["id"], turn_id, since=3)] == [
        e["seq"] for e in events[3:]
    ]
    assert runner.status()["ended"][chat["id"]]["turn"] == turn_id


def test_following_a_live_turn_replays_and_then_tails(tmp_path, monkeypatch):
    """Quem chega no meio recebe o que já saiu e segue ao vivo até o fim; quem reconecta
    a partir de um número não recebe nada repetido."""
    agent = _agent(SLOW)
    runner = _runner(tmp_path, monkeypatch, agent)
    chat = agents.ChatStore(tmp_path).create(agents.clean_options({"cwd": str(tmp_path)}))
    turn_id = runner.start_turn(chat["id"], "devagar", [agent])
    log = runner.turn_log()
    _wait(lambda: any("delta" in e for e in log.events(chat["id"], turn_id)))
    assert runner.running(chat["id"])  # chegou no meio

    followed = list(log.follow(chat["id"], turn_id))
    assert followed[-1]["end"] == "done"
    assert [e["seq"] for e in followed] == list(range(1, len(followed) + 1))
    text = "".join(e.get("delta", "") for e in followed)
    assert all(f"linha {i}" in text for i in range(6))

    again = list(log.follow(chat["id"], turn_id, since=followed[2]["seq"]))
    assert again == followed[3:]


def test_one_turn_per_chat(tmp_path, monkeypatch):
    """Duas mensagens na mesma conversa ao mesmo tempo: a segunda é recusada e só um
    turno fica gravado."""
    agent = _agent(SLOW)
    runner = _runner(tmp_path, monkeypatch, agent)
    chat = agents.ChatStore(tmp_path).create(agents.clean_options({"cwd": str(tmp_path)}))
    refused = []

    def send() -> None:
        try:
            runner.start_turn(chat["id"], "ao mesmo tempo", [agent])
        except SessionError as error:
            refused.append(str(error))

    threads = [threading.Thread(target=send) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(refused) == 3 and all("trabalhando" in r for r in refused)
    _wait(lambda: not runner.running(chat["id"]))
    assert len(runner.turn_log().list(chat["id"])) == 1
    users = [
        m for m in agents.ChatStore(tmp_path).get(chat["id"])["messages"] if m["role"] == "user"
    ]
    assert len(users) == 1


def test_turn_left_running_by_a_dead_app_becomes_interrupted(tmp_path, monkeypatch):
    """O app caiu no meio: ao subir de novo, o turno vira interrompido, os eventos que
    já tinham saído continuam lá e a resposta parcial aparece como interrompida."""
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    chat["messages"] += [
        {"role": "user", "text": "faça", "at": "2026-12-14T10:00:00"},
        {"role": "claude", "text": "até aqui", "at": "2026-12-14T10:00:05", "partial": True},
    ]
    store.save(chat)
    log = turns.TurnLog(tmp_path)
    monkeypatch.setattr(turns.os, "getpid", _dead_pid)  # a ficha é de um app que morreu
    turn = log.open(chat["id"], ["claude"])
    turn.append({"agent": "claude", "start": True})
    turn.append({"agent": "claude", "delta": "até aqui"})
    turn._log.close()  # noqa: SLF001 — o processo morreu sem fechar nada
    monkeypatch.undo()

    runner = _runner(tmp_path, monkeypatch, _agent("print('x')"))
    runner.recover()

    meta = log.get(chat["id"], turn.id)
    assert meta["state"] == "interrupted" and meta["ended"] and meta["events"] == 3
    events = log.events(chat["id"], turn.id)
    assert [e.get("delta") for e in events[:2]] == [None, "até aqui"]
    assert events[-1] == {"seq": 3, "agent": "", "end": "interrupted"}
    assert list(log.follow(chat["id"], turn.id, since=2)) == [events[-1]]
    assert runner.status()["ended"][chat["id"]]["state"] == "interrupted"
    # A conversa mostra a resposta até onde chegou, marcada.
    shown = agents.recover(store, store.get(chat["id"]))
    assert shown["messages"][-1]["text"] == "até aqui" and shown["messages"][-1]["interrupted"]
    # Subir de novo não mexe no que já foi resolvido.
    assert runner.turn_log().interrupt_orphans() == []


def test_turn_of_another_live_app_is_left_alone(tmp_path, monkeypatch):
    """Dois apps no mesmo cofre: o turno que o outro está rodando não é dado como morto."""
    chat = agents.ChatStore(tmp_path).create()
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        log = turns.TurnLog(tmp_path)
        monkeypatch.setattr(turns.os, "getpid", lambda: other.pid)
        turn = log.open(chat["id"], ["claude"])
        monkeypatch.undo()
        assert turns.TurnLog(tmp_path).interrupt_orphans() == []
        assert log.get(chat["id"], turn.id)["state"] == "running"
    finally:
        other.kill()
        other.wait()
        turn._log.close()  # noqa: SLF001
    assert not turns.alive(other.pid)
    assert [m["id"] for m in turns.TurnLog(tmp_path).interrupt_orphans()] == [turn.id]


def test_mother_hears_about_a_child_interrupted_by_restart(tmp_path, monkeypatch):
    """A filha rodava quando o app caiu: ao subir, a mãe recebe o relatório dizendo que
    ela foi interrompida, em vez de esperar para sempre."""
    store = agents.ChatStore(tmp_path)
    parent = store.create(agents.clean_options({"cwd": str(tmp_path)}), title="Mãe")
    child = store.create(
        agents.clean_options({"cwd": str(tmp_path)}),
        title="Frente A",
        extra={"parent": parent["id"], "agent": "claude", "spawned_by": "claude"},
    )
    child["messages"] += [
        {"role": "user", "text": "faça", "at": "2026-12-14T10:00:00", "auto": "mae"},
        {"role": "claude", "text": "metade feita", "at": "2026-12-14T10:00:05", "partial": True},
    ]
    store.save(child)
    monkeypatch.setattr(turns.os, "getpid", _dead_pid)
    turn = turns.TurnLog(tmp_path).open(child["id"], ["claude"], "mae")
    turn._log.close()  # noqa: SLF001
    monkeypatch.undo()

    runner = _runner(tmp_path, monkeypatch, _agent(FAMILY))
    runner.recover()

    _wait(
        lambda: len(store.get(parent["id"])["messages"]) == 2 and not runner.running(parent["id"])
    )
    report, reply = store.get(parent["id"])["messages"]
    assert "Frente A (interrompida: o app foi fechado no meio)" in report["text"]
    assert "metade feita" in report["text"] and reply["text"] == "conferido"
    assert not (tmp_path / child_sessions._REPORTS_FILE).exists()  # noqa: SLF001 — entregue


def test_pending_reports_survive_a_restart(tmp_path, monkeypatch):
    """A filha terminou, mas o app fechou antes de a mãe ser acordada: o relatório fica
    em disco e é entregue na próxima subida."""
    store = agents.ChatStore(tmp_path)
    parent = store.create(agents.clean_options({"cwd": str(tmp_path)}), title="Mãe")
    child = store.create(
        agents.clean_options({"cwd": str(tmp_path)}),
        title="Frente B",
        extra={"parent": parent["id"], "agent": "claude", "spawned_by": "claude"},
    )
    child["messages"].append({"role": "claude", "text": "relatorio pronto", "at": "x"})
    store.save(child)
    agent = _agent(FAMILY)
    first = _runner(tmp_path, monkeypatch, agent)
    first._closing = True  # noqa: SLF001 — o app está fechando: nada mais é entregue
    first._finished(child["id"], "done")  # noqa: SLF001
    saved = json.loads((tmp_path / child_sessions._REPORTS_FILE).read_text(encoding="utf-8"))  # noqa: SLF001
    assert saved[parent["id"]][0]["title"] == "Frente B"
    assert store.get(parent["id"])["messages"] == []
    # A fila de relatórios não aparece como conversa.
    assert {c["id"] for c in store.list()} == {parent["id"], child["id"]}

    second = _runner(tmp_path, monkeypatch, agent)
    second.recover()
    _wait(
        lambda: len(store.get(parent["id"])["messages"]) == 2 and not second.running(parent["id"])
    )
    report, reply = store.get(parent["id"])["messages"]
    assert "### Frente B (Claude Code)" in report["text"] and "relatorio pronto" in report["text"]
    assert reply["text"] == "conferido"


def test_closing_the_app_interrupts_and_kills_what_runs(tmp_path, monkeypatch):
    """Ao fechar, o agente vivo é encerrado e o turno fica como interrompido (não como
    parado pelo usuário, nem como concluído)."""
    script = "import os, time; print('pid', os.getpid(), flush=True); time.sleep(60)"
    agent = _agent(script)
    runner = _runner(tmp_path, monkeypatch, agent)
    chat = agents.ChatStore(tmp_path).create(agents.clean_options({"cwd": str(tmp_path)}))
    turn_id = runner.start_turn(chat["id"], "demore", [agent])
    log = runner.turn_log()
    _wait(lambda: "pid" in "".join(e.get("delta", "") for e in log.events(chat["id"], turn_id)))
    text = "".join(e.get("delta", "") for e in log.events(chat["id"], turn_id))
    pid = int(text.split("pid")[1].split()[0])
    assert turns.alive(pid)

    began = time.monotonic()
    runner.shutdown()
    assert time.monotonic() - began < 5 and not runner.running(chat["id"])
    assert log.get(chat["id"], turn_id)["state"] == "interrupted"
    assert log.events(chat["id"], turn_id)[-1]["end"] == "interrupted"
    _wait(lambda: not turns.alive(pid), 5)
    with pytest.raises(SessionError, match="fechando"):
        runner.start_turn(chat["id"], "de novo", [agent])


def test_schedule_runs_through_the_same_door(tmp_path, monkeypatch):
    """O agendamento roda pelo executor: fica gravado como turno e não entra por cima
    de uma sessão que já está trabalhando."""
    agent = _agent("print(42)")
    runner = _runner(tmp_path, monkeypatch, agent)
    store = schedules.ScheduleStore(tmp_path)
    item = store.save(
        {"title": "Resumo", "prompt": "Resuma", "days": [0], "time": "08:00", "agents": ["claude"]}
    )

    def turn(chat_id: str, prompt: str, chosen: list[agents.Agent]) -> None:
        runner.run(chat_id, prompt, chosen, origin="agendada")

    monday = datetime(2026, 12, 7, 8, 1)
    assert schedules.run_due(store, {"claude": agent}, 30, monday, turn) == 1
    chat_id = store.get(item["id"])["chat_id"]
    chat = agents.ChatStore(tmp_path).get(chat_id)
    assert chat["messages"][-1]["text"] == "42" and "auto" not in chat["messages"][0]
    (meta,) = runner.turn_log().list(chat_id)
    assert meta["state"] == "done" and meta["origin"] == "agendada"

    # Com a conversa ocupada, o agendamento não entra por cima.
    slow = _agent(SLOW)
    runner.start_turn(chat_id, "ocupada", [slow])
    with pytest.raises(SessionError, match="trabalhando"):
        schedules.run(store, store.get(item["id"]), {"claude": agent}, 30, turn)
    _wait(lambda: not runner.running(chat_id))
    assert len(runner.turn_log().list(chat_id)) == 2


def test_old_turns_are_pruned(tmp_path, monkeypatch):
    chat = agents.ChatStore(tmp_path).create()
    log = turns.TurnLog(tmp_path)
    monkeypatch.setattr(turns, "KEEP", 3)
    ids = []
    for number in range(5):
        turn = log.open(chat["id"], ["claude"])
        turn.append({"agent": "claude", "delta": str(number)})
        turn.finish("done")
        ids.append(turn.id)
        time.sleep(0.01)
    kept = [m["id"] for m in log.list(chat["id"])]
    assert kept == sorted(ids)[-3:]
    folder = tmp_path / "Chats/.dados" / chat["id"] / "turnos"
    assert len(list(folder.glob("*.ndjson"))) == 3


def test_api_serves_the_turn_and_its_events(client, monkeypatch):
    """Pela rota: a resposta do envio diz qual é o turno, a conversa aponta o último, e
    os eventos saem a partir do número pedido. Excluir a conversa leva os turnos junto."""
    agent = _agent("print('pela rota')")
    monkeypatch.setattr(agents, "build_agents", lambda _s: {"claude": agent})
    chat = client.post("/api/ai/chats", json={}).json()
    sent = client.post(
        f"/api/ai/chats/{chat['id']}/messages", json={"text": "oi", "agents": ["claude"]}
    )
    assert sent.status_code == 200
    turn_id = sent.headers["x-turn-id"]
    streamed = [json.loads(line) for line in sent.text.splitlines()]

    def idle() -> bool:
        return not client.get(f"/api/ai/chats/{chat['id']}").json()["running"]

    _wait(idle)
    got = client.get(f"/api/ai/chats/{chat['id']}").json()
    assert got["turn"]["id"] == turn_id and got["turn"]["state"] == "done"
    assert [t["id"] for t in client.get(f"/api/ai/chats/{chat['id']}/turnos").json()] == [turn_id]

    base = f"/api/ai/chats/{chat['id']}/turnos/{turn_id}/eventos"
    events = [json.loads(line) for line in client.get(base).text.splitlines()]
    assert [{k: v for k, v in e.items() if k != "seq"} for e in events[:-1]] == streamed
    assert events[-1]["end"] == "done"
    later = [json.loads(line) for line in client.get(f"{base}?desde=2").text.splitlines()]
    assert later == events[2:]
    assert client.get(f"{base}?desde={events[-1]['seq']}").text == ""
    assert (
        client.get(f"/api/ai/chats/{chat['id']}/turnos/20260101T000000-000001/eventos").status_code
        == 404
    )
    assert client.get(f"/api/ai/chats/{chat['id']}/turnos/..%2F..%2Fx/eventos").status_code == 404

    assert client.delete(f"/api/ai/chats/{chat['id']}").status_code == 200
    vault = client.app.state.settings.vault_dir
    assert not (vault / "Chats/.dados" / chat["id"]).exists()
    assert (vault / ".lixeira/chats" / chat["id"] / "turnos" / f"{turn_id}.ndjson").exists()


def test_pid_check_does_not_kill():
    assert turns.alive(os.getpid())
    assert not turns.alive(0) and not turns.alive(_dead_pid())


def test_sending_can_just_open_the_turn(client, monkeypatch):
    """Com `stream: false` o envio só abre o turno e devolve o id: a tela acompanha pelos
    eventos gravados, o mesmo caminho de quem recarrega a página."""
    agent = _agent("print('pelo caminho unico')")
    monkeypatch.setattr(agents, "build_agents", lambda _s: {"claude": agent})
    chat = client.post("/api/ai/chats", json={}).json()
    sent = client.post(
        f"/api/ai/chats/{chat['id']}/messages",
        json={"text": "oi", "agents": ["claude"], "stream": False},
    )
    assert sent.status_code == 200
    turn_id = sent.json()["turn"]
    assert sent.headers["x-turn-id"] == turn_id
    base = f"/api/ai/chats/{chat['id']}/turnos/{turn_id}/eventos"
    events = [json.loads(line) for line in client.get(base).text.splitlines()]  # segue até o fim
    assert events[-1]["end"] == "done"
    assert "pelo caminho unico" in "".join(e.get("delta", "") for e in events)
    again = client.post(
        f"/api/ai/chats/{chat['id']}/messages",
        json={"text": "", "agents": ["claude"], "stream": False},
    )
    assert again.status_code == 422


def test_a_quiet_turn_gives_signs_of_life(tmp_path, monkeypatch):
    """Sem novidade, `beat` manda um sinal de vida, que não entra na contagem dos eventos."""
    agent = _agent(SLOW)
    runner = _runner(tmp_path, monkeypatch, agent)
    chat = agents.ChatStore(tmp_path).create(agents.clean_options({"cwd": str(tmp_path)}))
    turn_id = runner.start_turn(chat["id"], "devagar", [agent])
    followed = list(runner.turn_log().follow(chat["id"], turn_id, beat=0.01))
    assert {"ping": 1} in followed
    real = [e for e in followed if "ping" not in e]
    assert real[-1]["end"] == "done"
    assert [e["seq"] for e in real] == list(range(1, len(real) + 1))
