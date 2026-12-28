"""A reunião vira ata, decisões e tarefas ligadas ao projeto."""

import pytest
from sqlalchemy import select

from gestao.config import Settings
from gestao.db import Database
from gestao.domain.collections import COLLECTIONS
from gestao.mcp_server import Gestao, handle
from gestao.models import Change, Meeting, Project, Task
from gestao.services import catalog, minutes, record_pages
from gestao.services.records import RecordService
from gestao.services.vault import Vault

CALL = (
    "Anotação de quem escreve.\n\n"
    "## Chamada no Meet\n\n- **Quando:** 04/12/2026, 17:17\n\n### Transcrição\n\n"
    "**Carol Dias** · 00:10\nFechamos a entrega do CRM para 22 de dezembro.\n\n"
    "**usuário** · 00:40\nEu mando a nota fiscal de 1.600 até sexta.\n\n"
    "<!-- meet:fim -->\n"
)
ATA = {
    "projeto": "Aurora",
    "resumo": "Carol e Pedro fecharam a data de entrega do CRM.",
    "decisoes": ["Entrega do CRM em 22/12/2026."],
    "tarefas": [
        {
            "titulo": "Enviar a nota fiscal de R$ 1.600",
            "responsavel": "Eu",
            "prazo": "2026-12-18",
        },
        {"titulo": "Revisar o contrato", "responsavel": "Carol"},
        {"titulo": "Finalizar CRM"},
    ],
    "pendencias": ["Quem aprova o layout final."],
}


@pytest.fixture
def gestao(tmp_path) -> Gestao:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    db = Database(settings.database_url)
    db.create_schema()
    vault = Vault(settings.vault_dir)
    vault.ensure()
    with db.session() as session:
        catalog.ensure(session)
        records = RecordService(session)
        project = records.create(COLLECTIONS["projetos"], {"name": "Aurora", "status": "ativo"})
        records.create(COLLECTIONS["tarefas"], {"title": "Finalizar CRM", "project_id": project.id})
        meeting = records.create(
            COLLECTIONS["reunioes"],
            {"title": "Meet com Carol", "status": "realizada", "day": "2026-12-04"},
        )
        meeting.call_id = "conferenceRecords/abc"
        records.create(COLLECTIONS["reunioes"], {"title": "Sem chamada", "status": "realizada"})
        session.commit()
        record_pages.ensure_page(session, vault, "projetos", project.id)
        path = record_pages.ensure_page(session, vault, "reunioes", meeting.id)
        front, _ = record_pages.split_front(vault.read(path))
        vault.write(path, record_pages.join_front(front, CALL))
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
    return reply["result"]["content"][0]["text"], reply["result"]["isError"]


def test_pending_lists_only_transcribed_meetings_without_minutes(gestao):
    out, error = call(gestao, "reunioes_sem_ata")
    assert not error and "Meet com Carol" in out and "sem projeto" in out
    assert "Sem chamada" not in out


def test_minutes_link_project_create_tasks_and_write_the_page(gestao):
    args = {k: v for k, v in ATA.items() if k != "resumo"}
    out, error = call(gestao, "reuniao_ata", reuniao="Meet com Carol", resumo=ATA["resumo"], **args)
    assert not error, out
    assert "projeto Aurora" in out and "1 tarefa(s) criada(s)" in out and "1 tarefa(s) não" in out
    assert "1 compromisso(s) de gente de fora" in out

    with gestao.db.session() as session:
        meeting = session.scalars(select(Meeting).where(Meeting.title == "Meet com Carol")).one()
        project = session.scalars(select(Project)).one()
        assert meeting.project_id == project.id and meeting.notes == ATA["resumo"]
        tasks = {t.title: t for t in session.scalars(select(Task)).all()}
        invoice = tasks["Enviar a nota fiscal de R$ 1.600"]
        assert invoice.project_id == project.id and invoice.assignee == "eu"
        assert invoice.due_on.isoformat() == "2026-12-18" and "[[Meet com Carol]]" in invoice.notes
        # "Carol" não é da equipe: o compromisso é dela, fica na ata e não vira tarefa.
        assert "Revisar o contrato" not in tasks
        assert len(tasks) == 2  # "Finalizar CRM" já existia e não foi repetida
        authors = {c.author for c in session.scalars(select(Change).where(Change.seq > 4))}
        assert authors == {"claude"}

        path, body = record_pages.page_body(gestao.vault, "reunioes", meeting.id)
    assert path.startswith("Projetos/Aurora/")  # a página foi para a pasta do projeto
    assert body.index("## Ata") < body.index("## Chamada no Meet")
    assert body.startswith("Anotação de quem escreve.")
    assert "Entrega do CRM em 22/12/2026." in body and "Quem aprova o layout final." in body
    assert "Finalizar CRM (já existia)" in body and "### Transcrição" in body
    assert "### Aguardando de fora" in body and "- Revisar o contrato · Carol" in body
    log = (gestao.vault.root / "Projetos" / "Aurora" / "log.md").read_text(encoding="utf-8")
    assert "decisão | Meet com Carol" in log and "Entrega do CRM em 22/12/2026." in log

    out, _ = call(gestao, "reunioes_sem_ata")
    assert "Nenhuma reunião" in out


def test_applying_again_replaces_the_section_and_repeats_nothing(gestao):
    call(gestao, "reuniao_ata", reuniao="Meet com Carol", **ATA)
    again = dict(ATA, resumo="Versão nova do resumo.")
    out, error = call(gestao, "reuniao_ata", reuniao="Meet com Carol", **again)
    assert not error and "0 tarefa(s) criada(s)" in out
    with gestao.db.session() as session:
        meeting = session.scalars(select(Meeting).where(Meeting.title == "Meet com Carol")).one()
        assert len(session.scalars(select(Task)).all()) == 2
        _, body = record_pages.page_body(gestao.vault, "reunioes", meeting.id)
    assert body.count("## Ata") == 1 and "Versão nova do resumo." in body
    log = (gestao.vault.root / "Projetos" / "Aurora" / "log.md").read_text(encoding="utf-8")
    assert log.count("decisão | Meet com Carol") == 1


def test_minutes_need_a_summary_and_a_known_project_is_optional(gestao):
    out, error = call(gestao, "reuniao_ata", reuniao="Meet com Carol", resumo="  ")
    assert error and "resumo" in out
    out, error = call(
        gestao, "reuniao_ata", reuniao="Meet com Carol", resumo="Conversa.", projeto="Inexistente"
    )
    assert not error and "não encontrado" in out


def test_parse_reads_json_inside_other_text():
    data = minutes.parse('Segue:\n```json\n{"resumo": "Ok.", "decisoes": []}\n```')
    assert data["resumo"] == "Ok."
    with pytest.raises(minutes.MinutesError):
        minutes.parse("Não consegui.")
    with pytest.raises(minutes.MinutesError):
        minutes.parse('{"resumo": ""}')


def test_button_generates_with_the_agent_answer(client, tmp_path, monkeypatch):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    meeting = client.post("/api/c/reunioes", json={"title": "Meet com Carol"}).json()
    vault = Vault(client.app.state.settings.vault_dir)
    with client.app.state.db.session() as session:
        session.get(Meeting, meeting["id"]).call_id = "conferenceRecords/abc"
        session.commit()
        path = record_pages.ensure_page(session, vault, "reunioes", meeting["id"])
        front, _ = record_pages.split_front(vault.read(path))
        vault.write(path, record_pages.join_front(front, CALL))

    seen = {}

    def fake(agent, text, workdir):
        seen["prompt"] = text
        return (
            '{"projeto": "Aurora", "resumo": "Fechou a data.", '
            '"tarefas": [{"titulo": "Enviar NF"}]}'
        )

    monkeypatch.setattr(minutes, "ask", fake)
    monkeypatch.setattr(
        "gestao.services.agents.Agent.available", property(lambda self: True), raising=False
    )
    assert "Gerar ata" in client.get(f"/c/reunioes/{meeting['id']}/peek").text
    pending = client.get("/api/meetings/minutes/pending").json()["meetings"]
    assert [m["id"] for m in pending] == [meeting["id"]]

    done = client.post(f"/api/meetings/{meeting['id']}/minutes")
    assert done.status_code == 200, done.text
    assert "1 tarefa(s) criada(s)" in done.json()["message"]
    assert "22 de dezembro" in seen["prompt"] and "- Aurora" in seen["prompt"]
    saved = client.get("/api/c/reunioes").json()[0]
    assert saved["project_id"] == project["id"] and saved["notes"] == "Fechou a data."
    assert "Refazer ata" in client.get(f"/c/reunioes/{meeting['id']}/peek").text

    other = client.post("/api/c/reunioes", json={"title": "Sem chamada"}).json()
    refused = client.post(f"/api/meetings/{other['id']}/minutes")
    assert refused.status_code == 409 and "transcrição" in refused.json()["detail"]
