"""Escrita dos agentes pelo servidor MCP, autor no log e desfazer."""

import pytest
from sqlalchemy import select, text

from gestao.config import Settings
from gestao.db import Database
from gestao.domain.collections import COLLECTIONS
from gestao.mcp_server import Gestao, all_tools, handle
from gestao.models import Change, Meeting, Project, Task
from gestao.services import catalog, writes
from gestao.services.records import RecordService


@pytest.fixture
def gestao(tmp_path) -> Gestao:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    db = Database(settings.database_url)
    db.create_schema()
    with db.session() as session:
        catalog.ensure(session)
        records = RecordService(session)
        records.create(COLLECTIONS["projetos"], {"name": "Aurora", "status": "ativo"})
        records.create(COLLECTIONS["reunioes"], {"title": "Meet com Carol", "status": "realizada"})
        session.commit()
    (tmp_path / "cofre").mkdir()
    server = Gestao(settings, index_path=tmp_path / "indice.db")
    handle(
        server,
        {"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "claude-code"}}},
    )
    return server


def call(gestao: Gestao, name: str, **args) -> tuple[str, bool]:
    reply = handle(
        gestao, {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    )
    result = reply["result"]
    return result["content"][0]["text"], result["isError"]


def seq_of(text_: str) -> int:
    return int(text_.split("Mudança nº ")[1].split(" ")[0])


def test_write_tools_are_listed_and_there_is_no_delete():
    names = {tool["name"] for tool in all_tools()}
    assert {"criar", "editar", "concluir", "desfazer"} <= names
    assert not any(name.startswith(("excluir", "apagar")) for name in names)


def test_author_comes_from_the_client():
    assert writes.author_of({"name": "claude-code"}) == "claude"
    assert writes.author_of({"name": "Antigravity"}) == "antigravity"
    assert writes.author_of({"name": "gemini-cli"}) == "antigravity"
    assert writes.author_of(None) == "agente"


def test_create_by_labels_logs_the_author(gestao):
    out, error = call(
        gestao,
        "criar",
        colecao="tarefas",
        campos={
            "Tarefa": "Emitir a nota fiscal",
            "Status": "Em andamento",
            "Prioridade": "alta",
            "Prazo": "2026-12-22",
            "Projeto": "Aurora",
            "Etiquetas": ["Cliente"],
        },
    )
    assert not error, out
    assert "Criado por Claude" in out and "Aurora" in out
    with gestao.db.session() as session:
        task = session.scalars(select(Task)).one()
        assert (task.status, task.priority, task.tags) == ("em_andamento", "alta", ["cliente"])
        assert task.project_id == session.scalars(select(Project)).one().id
        change = session.get(Change, seq_of(out))
        assert (change.entity, change.op, change.author) == ("tarefas", "create", "claude")


def test_unknown_label_is_left_out_and_the_task_is_still_created(gestao):
    out, error = call(
        gestao,
        "criar",
        colecao="tarefas",
        campos={"Tarefa": "Gravar o vídeo", "Etiquetas": ["Cliente", "Onboarding"]},
    )
    assert not error, out
    assert "“Onboarding” não é opção" in out and "ficou de fora" in out
    with gestao.db.session() as session:
        assert session.scalars(select(Task)).one().tags == ["cliente"]


def test_create_refuses_untitled_duplicate_and_unknown(gestao):
    out, error = call(gestao, "criar", colecao="tarefas", campos={"Status": "A fazer"})
    assert error and "título" in out
    out, error = call(gestao, "criar", colecao="projetos", campos={"Projeto": "aurora"})
    assert error and "Já existe" in out
    out, error = call(gestao, "criar", colecao="tarefas", campos={"Tarefa": "X", "Cor": "azul"})
    assert error and "Campos:" in out
    out, error = call(gestao, "criar", colecao="tarefas", campos={"Tarefa": "X", "Status": "feito"})
    assert error and "Opções:" in out and "Concluída" in out
    with gestao.db.session() as session:
        assert session.scalars(select(Task)).all() == []


def test_edit_links_meeting_to_project_and_writes_the_minutes(gestao):
    out, error = call(
        gestao,
        "editar",
        colecao="reunioes",
        registro="Meet com Carol",
        campos={"Projeto": "Aurora", "Ata": "Decidido: entrega em 22/12."},
    )
    assert not error, out
    with gestao.db.session() as session:
        meeting = session.scalars(select(Meeting)).one()
        assert meeting.project_id and meeting.notes == "Decidido: entrega em 22/12."


def test_finish_then_undo_restores_the_previous_state(gestao):
    out, _ = call(gestao, "criar", colecao="tarefas", campos={"Tarefa": "Enviar à Carol"})
    created = seq_of(out)
    out, error = call(gestao, "concluir", colecao="tarefas", registro="Enviar à Carol")
    assert not error and "Concluído" in out
    finished = seq_of(out)

    # Só a última mudança do registro pode ser desfeita.
    out, error = call(gestao, "desfazer", seq=created)
    assert error and "mais recente" in out

    out, error = call(gestao, "desfazer", seq=finished)
    assert not error and "voltou ao que era" in out
    with gestao.db.session() as session:
        task = session.scalars(select(Task)).one()
        assert task.status == "a_fazer" and task.deleted_at is None
        last = session.scalars(select(Change).order_by(Change.seq.desc())).first()
        assert (last.op, last.author) == ("update", "claude")


def test_undo_of_a_creation_sends_it_to_the_trash(gestao):
    out, _ = call(gestao, "criar", colecao="metas", campos={"Meta": "Ler 1 livro"})
    out, error = call(gestao, "desfazer", seq=seq_of(out))
    assert not error and "lixeira" in out
    out, _ = call(gestao, "listar", colecao="metas")
    assert "Ler 1 livro" not in out


def test_agent_cannot_undo_what_someone_else_did(gestao):
    with gestao.db.session() as session:
        project = session.scalars(select(Project)).one()
        RecordService(session).update(COLLECTIONS["projetos"], project.id, {"client": "Carol"})
        session.commit()
        seq = writes.last_seq(session, project.id)
    out, error = call(gestao, "desfazer", seq=seq)
    assert error and "só quem fez" in out


def test_old_database_gains_the_author_column(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'velho.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    db = Database(settings.database_url)
    db.create_schema()
    with db.engine.begin() as connection:
        connection.execute(text("ALTER TABLE changes DROP COLUMN author"))
    with db.session() as session:
        catalog.ensure(session)
        session.commit()
    (tmp_path / "cofre").mkdir()
    server = Gestao(settings, index_path=tmp_path / "indice.db")
    out, error = call(server, "linha_do_tempo")
    assert not error, out
    out, error = call(server, "criar", colecao="tarefas", campos={"Tarefa": "Primeira"})
    assert not error, out


def test_screen_shows_author_and_undoes(client):
    task = client.post("/api/c/tarefas", json={"title": "Proposta"}).json()
    with client.app.state.db.session() as session:
        RecordService(session, "antigravity").update(
            COLLECTIONS["tarefas"], task["id"], {"status": "concluida"}
        )
        session.commit()

    today = next(d for d in client.get("/api/timeline?dias=2").json()["days"] if d["today"])
    event = next(e for e in today["events"] if e["id"] == task["id"])
    assert event["author"] == "Antigravity" and event["undo"]
    page = client.get("/linha-do-tempo").text
    assert "Antigravity" in page and f'data-tl-undo="{event["undo"]}"' in page

    done = client.post(f"/api/changes/{event['undo']}/undo")
    assert done.status_code == 200 and "voltou ao que era" in done.json()["text"]
    assert client.get("/api/c/tarefas").json()[0]["status"] == "a_fazer"
    assert client.post(f"/api/changes/{event['undo']}/undo").status_code == 409
