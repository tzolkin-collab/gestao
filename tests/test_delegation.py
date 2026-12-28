"""Delegar uma tarefa aos agentes: sessão com o contexto, subsessão para subtarefa, e o
resultado anotado na tarefa pelo app."""

import sys
import time

import pytest

from gestao.services import agents, child_sessions

SCRIPT = "import sys; sys.stdin.read(); print('feito e conferido')"


@pytest.fixture
def fake_agents(monkeypatch):
    def build(_settings):
        return {
            key: agents.Agent(key, label, f'"{sys.executable}" -c "{SCRIPT}"')
            for key, label in agents.AGENTS.items()
        }

    monkeypatch.setattr(agents, "build_agents", build)
    monkeypatch.setattr(child_sessions, "_TICK", 0.05)


def _wait(check, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("não terminou a tempo")


def _task(client, **data):
    made = client.post("/api/c/tarefas", json=data)
    assert made.status_code in (200, 201), made.text
    return made.json()


def _get(client, task_id):
    rows = client.get("/api/c/tarefas").json()
    return next(r for r in rows if r["id"] == task_id)


def _chat(client, chat_id):
    return client.get(f"/api/ai/chats/{chat_id}").json()


def _asked(client, chat_id):
    """O pedido que abriu a sessão (o turno roda em outra thread: espera ele ser guardado)."""
    _wait(lambda: _chat(client, chat_id)["messages"])
    return _chat(client, chat_id)["messages"][0]["text"]


def test_task_becomes_a_session_and_gets_the_result(client, fake_agents):
    task = _task(client, title="Publicar a página de preços", notes="Ver o rascunho.")
    done = client.post(f"/api/ai/tasks/{task['id']}/delegate", json={"agents": ["antigravity"]})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["url"] == f"/ia#{body['chat']}" and "sessão aberta para a tarefa" in body["text"]

    sessions = client.get("/api/ai/tasks/sessions").json()
    assert sessions[task["id"]]["chat"] == body["chat"]
    _wait(lambda: "IA ·" in _get(client, task["id"])["notes"])

    fresh = _get(client, task["id"])
    assert fresh["status"] == "em_andamento"  # o app marca; concluir é do agente, conferido
    assert fresh["notes"].startswith("Ver o rascunho.") and "feito e conferido" in fresh["notes"]
    assert f"/ia#{body['chat']}" in fresh["notes"]
    asked = _asked(client, body["chat"])
    assert "Publicar a página de preços" in asked and task["id"] in asked
    assert "`contexto`" in asked and "`concluir`" in asked


def test_task_with_subtasks_is_managed(client, fake_agents):
    task = _task(client, title="Lançar o site")
    kid = _task(client, title="Revisar textos", parent_id=task["id"])
    _task(client, title="Já feita", parent_id=task["id"], status="concluida")
    done = client.post(
        f"/api/ai/tasks/{task['id']}/delegate", json={"agents": ["claude", "antigravity"]}
    ).json()
    assert "gerenciar a tarefa e as 1 subtarefas" in done["text"]
    asked = _asked(client, done["chat"])
    assert "Revisar textos" in asked and kid["id"] in asked and "Já feita" not in asked
    assert "`sessao_abrir`" in asked and "Vocês dois receberam" in asked
    _wait(lambda: "IA ·" in _get(client, task["id"])["notes"])
    assert "Claude Code e Antigravity" in _get(client, task["id"])["notes"]


def test_result_note_survives_a_busy_database(client, fake_agents, monkeypatch):
    """A anotação do resultado é gravada por outra linha de execução; se o banco estiver
    ocupado nessa hora, o app tenta de novo em vez de perder a anotação."""
    from gestao.services.records import RecordService

    real, failed = RecordService.update, []

    def flaky(self, collection, record_id, data, *args, **kwargs):
        if "notes" in data and not failed:
            failed.append(1)
            raise RuntimeError("database is locked")
        return real(self, collection, record_id, data, *args, **kwargs)

    monkeypatch.setattr(RecordService, "update", flaky)
    task = _task(client, title="Publicar")
    client.post(f"/api/ai/tasks/{task['id']}/delegate", json={"agents": ["claude"]})
    _wait(lambda: "IA ·" in _get(client, task["id"])["notes"])
    assert failed


def test_subtask_runs_as_a_subsession_of_the_parent_task(client, fake_agents):
    task = _task(client, title="Lançar o site", notes="Domínio já apontado.")
    kid = _task(client, title="Revisar textos", parent_id=task["id"])
    other = _task(client, title="Trocar fotos", parent_id=task["id"])
    done = client.post(
        f"/api/ai/tasks/{kid['id']}/delegate", json={"agents": ["antigravity"]}
    ).json()
    assert done["parent_chat"] and "subsessão" in done["text"]
    child = _chat(client, done["chat"])
    assert child["parent"] == done["parent_chat"] and child["agent"] == "antigravity"
    asked = _asked(client, done["chat"])
    assert "Contexto geral (tarefa mãe)" in asked and "Domínio já apontado." in asked
    assert "Trocar fotos" in asked
    assert _chat(client, done["parent_chat"])["title"] == "Lançar o site"

    # A segunda subtarefa entra na mesma sessão mãe.
    again = client.post(f"/api/ai/tasks/{other['id']}/delegate", json={"agents": ["claude"]}).json()
    assert again["parent_chat"] == done["parent_chat"]
    _wait(lambda: "IA ·" in _get(client, kid["id"])["notes"])
    assert "IA ·" not in _get(client, task["id"])["notes"]


def test_refusals(client, fake_agents):
    task = _task(client, title="Feita", status="concluida")
    assert (
        client.post(f"/api/ai/tasks/{task['id']}/delegate", json={"agents": []}).status_code == 422
    )
    gone = client.post(f"/api/ai/tasks/{task['id']}/delegate", json={"agents": ["claude"]})
    assert gone.status_code == 409
    assert (
        client.post("/api/ai/tasks/nada/delegate", json={"agents": ["claude"]}).status_code == 404
    )
