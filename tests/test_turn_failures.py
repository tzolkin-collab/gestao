"""Quando um turno dá errado: a falha aparece (no stream, na conversa e no log), o
"Parar" funciona em qualquer momento e um processo que não termina não prende a sessão."""

import json
import logging
import os
import queue
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from gestao import logs
from gestao.services import agent_process, agents, child_sessions
from gestao.services.child_sessions import Runner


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


def test_failed_turn_is_told_to_the_screen_and_kept_in_the_chat(tmp_path, monkeypatch, caplog):
    """Uma exceção no meio do turno não fecha o stream calada: sai uma linha `failed`, a
    conversa guarda o motivo e o log guarda o traceback."""
    agent = _agent("print('oi')")
    runner = _runner(tmp_path, monkeypatch, agent)
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))

    def broken(*_args, **_kwargs):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(agents, "run_turn", broken)
    lines: queue.Queue[str | None] = queue.Queue()
    monkeypatch.setattr(logging.getLogger("gestao"), "propagate", True)  # para o caplog ver
    with caplog.at_level(logging.INFO, logger="gestao"):
        runner.start_turn(chat["id"], "oi", [agent], listener=lines)
        events = _drain(lines)
    assert events == [{"agent": "", "failed": "RuntimeError: disco cheio"}]
    assert store.get(chat["id"])["failure"]["error"] == "RuntimeError: disco cheio"
    assert runner.status()["ended"][chat["id"]]["state"] == "failed"
    failure = [r for r in caplog.records if "o turno falhou" in r.getMessage()]
    assert failure and failure[0].exc_info  # com o traceback


def test_next_turn_clears_the_failure(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    chat["failure"] = {"at": "2026-12-14T10:00:00", "error": "RuntimeError: disco cheio"}
    store.save(chat)
    list(agents.run_turn(store, chat["id"], "de novo", [_agent("print('pronto')")], tmp_path, 30))
    saved = store.get(chat["id"])
    assert "failure" not in saved and saved["messages"][-1]["text"] == "pronto"


def test_log_rotation_keeps_the_previous_sessions(tmp_path):
    log = tmp_path / "server.log"
    for number in range(1, 8):
        log.write_text(f"sessão {number}", encoding="utf-8")
        logs.rotate(log, keep=3, days=0)  # sem a semana de folga: só os três últimos
    kept = sorted(p.name for p in tmp_path.iterdir())
    assert kept == ["server.1.log", "server.2.log", "server.3.log"]
    assert (tmp_path / "server.1.log").read_text(encoding="utf-8") == "sessão 7"
    assert (tmp_path / "server.3.log").read_text(encoding="utf-8") == "sessão 5"
    logs.rotate(log)  # sem log atual: nada a fazer, nada quebra
    assert (tmp_path / "server.1.log").read_text(encoding="utf-8") == "sessão 7"


# -- o processo do agente ---------------------------------------------------------------

# O CLI abre um programa que herda a saída e fica vivo; `pid` do neto sai na resposta.
_GRANDCHILD = (
    "import subprocess, sys, time; "
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep({child})']); "
    "print('neto', child.pid, flush=True); time.sleep({parent})"
)


def _alive(pid: int) -> bool:
    found = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
    )
    return str(pid) in found.stdout


def _turn(tmp_path, script: str, timeout: int = 60):
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    return (
        store,
        chat,
        agents.run_turn(store, chat["id"], "oi", [_agent(script)], tmp_path, timeout),
    )


def test_turn_ends_when_the_cli_leaves_something_holding_its_output(tmp_path, monkeypatch):
    """O CLI sai, mas um servidor que ele abriu segura a saída: antes o turno esperava um
    fim de arquivo que nunca vinha e a sessão ficava presa em "rodando"."""
    monkeypatch.setattr(agent_process, "_GRACE_SECONDS", 0.5)
    store, chat, turn = _turn(tmp_path, _GRANDCHILD.format(child=15, parent=0))
    began = time.monotonic()
    list(turn)
    assert time.monotonic() - began < 10
    assert not agents.turn_active(chat["id"])
    assert store.get(chat["id"])["messages"][-1]["text"].startswith("neto ")


@pytest.mark.skipif(os.name != "nt", reason="o grupo de processos é do Windows")
def test_stop_reaches_what_the_cli_opened(tmp_path):
    """Parar encerra também o que o agente abriu, não só o CLI."""
    store, chat, turn = _turn(tmp_path, _GRANDCHILD.format(child=60, parent=60))
    pid = 0
    for raw in turn:
        event = json.loads(raw)
        if "neto" in event.get("delta", ""):
            pid = int(event["delta"].split()[1])
            break
    assert pid and _alive(pid)
    assert agents.stop(chat["id"])
    list(turn)
    _wait(lambda: not _alive(pid), seconds=10)
    assert store.get(chat["id"])["messages"][-1]["text"].startswith("neto ")


def test_stop_between_phases_holds_the_next_one(tmp_path):
    """Parado quando nenhum processo está vivo (entre uma fase e outra): a parada vale
    assim mesmo, e o agente seguinte nem chega a começar."""
    store, chat, turn = _turn(tmp_path, "import time; time.sleep(30); print('não devia')")
    assert json.loads(next(turn))["start"]  # o turno começou; o processo ainda não
    assert agents.stop(chat["id"]) is True
    began = time.monotonic()
    events = [json.loads(raw) for raw in turn]
    assert time.monotonic() - began < 5
    assert events[-1]["done"] and events[-1]["stopped"]
    assert store.get(chat["id"])["messages"][-1]["text"] == "[interrompido]"
    assert agents.stop(chat["id"]) is False  # sem turno, nada a parar


def test_silent_agent_is_cut_and_the_answer_says_so(tmp_path, monkeypatch):
    """Um agente que para de dar sinal não segura a sessão por uma hora: é encerrado, e a
    resposta guardada diz o que houve em vez de parecer completa."""
    monkeypatch.setattr(agent_process, "_IDLE_SECONDS", 1)
    script = "import time; print('comecei', flush=True); time.sleep(60)"
    store, chat, turn = _turn(tmp_path, script)
    began = time.monotonic()
    list(turn)
    assert time.monotonic() - began < 15
    answer = store.get(chat["id"])["messages"][-1]["text"]
    assert answer.startswith("comecei") and "sem dar sinal; encerrei o processo" in answer


def test_turn_over_the_limit_is_cut(tmp_path):
    """Dando sinal o tempo todo, mas sem terminar: vale o teto do turno."""
    script = "import time; [(print(n, flush=True), time.sleep(0.2)) for n in range(100)]"
    store, chat, turn = _turn(tmp_path, script, timeout=2)
    list(turn)
    assert "sem terminar; encerrei o processo" in store.get(chat["id"])["messages"][-1]["text"]


def _fake_cli(monkeypatch, reply):
    """Troca o processo do agente por uma função: `reply(flags)` é o que ele "escreve"."""
    seen: list[list[str]] = []

    def stream(agent, prompt, flags, workdir, timeout, chat_id=""):
        seen.append(list(flags))
        yield reply(flags) + "\n"

    monkeypatch.setattr(agents, "_stream", stream)
    return seen


def _one_turn(store, chat, text, agent, tmp_path):
    return [json.loads(x) for x in agents.run_turn(store, chat["id"], text, [agent], tmp_path, 30)]


def test_repeating_a_request_that_failed_does_not_write_it_twice(tmp_path, monkeypatch):
    """ "Repetir" (ou redigitar) depois de um aviso de cota reaproveita a mensagem: a
    conversa fica com um pedido e uma resposta, não com dois pedidos e o aviso no meio."""
    agent = agents.Agent("claude", "Claude Code", "claude")
    store = agents.ChatStore(tmp_path)
    chat = store.create(agents.clean_options({"cwd": str(tmp_path)}))
    answers = iter(["You've hit your weekly limit · resets 11am", "Feito, está na pasta."])
    _fake_cli(monkeypatch, lambda _flags: next(answers))

    _one_turn(store, chat, "manda o relatório", agent, tmp_path)
    failed = store.get(chat["id"])["messages"]
    assert [m["role"] for m in failed] == ["user", "claude"] and failed[1]["error"] == "limite"

    _one_turn(store, chat, "manda o relatório", agent, tmp_path)
    messages = store.get(chat["id"])["messages"]
    assert [m["role"] for m in messages] == ["user", "claude"]
    assert messages[0]["retries"] == 1 and messages[1]["text"] == "Feito, está na pasta."

    _one_turn(
        store, chat, "manda o relatório", agent, tmp_path
    )  # depois de uma resposta de verdade
    assert [m["role"] for m in store.get(chat["id"])["messages"]] == ["user", "claude"] * 2


def test_a_refused_model_or_effort_runs_again_with_the_cli_defaults(tmp_path, monkeypatch):
    agent = agents.Agent("claude", "Claude Code", "claude")
    store = agents.ChatStore(tmp_path)
    options = agents.clean_options({"cwd": str(tmp_path), "effort": "high"})
    chat = store.create(options)
    seen = _fake_cli(
        monkeypatch,
        lambda flags: (
            "error: --effort is not supported for model x" if "--effort" in flags else "Feito."
        ),
    )
    events = _one_turn(store, chat, "oi", agent, tmp_path)
    assert ["--effort" in flags for flags in seen] == [True, False]
    reply = store.get(chat["id"])["messages"][-1]
    assert reply["text"] == "Feito." and "error" not in reply
    assert any(e.get("reset") for e in events)
