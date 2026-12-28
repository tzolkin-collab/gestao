"""As chamadas do Meet ficam guardadas nas reuniões e nas páginas delas no cofre."""

from datetime import date
from types import SimpleNamespace

import pytest

from gestao.integrations import meet
from gestao.models import Meeting
from gestao.services import meet_sync, record_pages
from gestao.services.vault import Vault

SALA = "https://meet.google.com/abc-defg-hij"
GOOGLE = SimpleNamespace(account=lambda session: None)  # as chamadas vêm do fake_meet


def _call(cid="c1", *, start="2026-12-08T13:00:00Z", end="2026-12-08T13:45:00Z", **extra):
    item = {
        "id": cid,
        "name": f"conferenceRecords/{cid}",
        "start": start,
        "end": end,
        "minutes": 45,
        "live": False,
        "code": "abc-defg-hij",
        "url": SALA,
        "participants": [
            {"display": "Usuário", "minutes": 45},
            {"display": "Rafael", "minutes": 40},
        ],
        "recordings": [],
        "transcripts": [],
    }
    item.update(extra)
    return item


REC = {"url": "https://drive.google.com/file/d/f1/view", "file": "f1", "state": "FILE_GENERATED"}
DOC = {"url": "https://docs.google.com/document/d/d1/edit", "state": "FILE_GENERATED"}
ENTRIES = [
    {"who": "Usuário", "text": "Bom dia, Rafael.", "start": "2026-12-08T13:00:05Z"},
    {
        "who": "Usuário",
        "text": "Vamos fechar os criativos de janeiro?",
        "start": "2026-12-08T13:00:09Z",
    },
    {"who": "Rafael", "text": "Fechado: quatro peças por semana.", "start": "2026-12-08T13:01:30Z"},
]


@pytest.fixture
def fake_meet(monkeypatch):
    state = {"calls": [], "full": {}, "asked": []}

    def calls(google, session, limit=25, fresh=False):
        return [dict(c) for c in state["calls"]]

    def call(google, session, record_id):
        state["asked"].append(record_id)
        return state["full"][record_id]

    monkeypatch.setattr(meet, "calls", calls)
    monkeypatch.setattr(meet, "call", call)
    return state


def _vault(client):
    return Vault(client.app.state.settings.vault_dir)


def test_call_is_kept_in_the_calendar_meeting_and_its_page(client, fake_meet):
    project = client.post("/api/c/projetos", json={"name": "Tzolkin 2027"}).json()["id"]
    session = client.app.state.db.session()
    agenda = Meeting(
        title="Kickoff Rafael", day=date(2026, 12, 8), time="10:00", link=SALA, project_id=project
    )
    other_day = Meeting(title="Daily", day=date(2026, 12, 7), link=SALA)  # mesma sala, outro dia
    session.add_all([agenda, other_day])
    session.commit()
    vault = _vault(client)

    # 1) A gravação e a transcrição ainda não ficaram prontas.
    pending = dict(DOC, url="", state="ENDED", entries=[])
    fake_meet["calls"] = [_call(transcripts=[pending])]
    assert meet_sync.sync(GOOGLE, session, vault) == 1
    session.commit()
    session.refresh(agenda)
    assert agenda.call_id == "c1" and agenda.status == "realizada"
    assert other_day.call_id is None
    path = record_pages.page_index(vault)[("reunioes", agenda.id)]
    assert path.startswith("Projetos/Tzolkin 2027/Reuniões/")  # na base do projeto
    text = vault.read(path)
    assert "## Chamada no Meet" in text and "Usuário (45 min), Rafael (40 min)" in text
    assert "o Google ainda está gerando" in text
    assert fake_meet["asked"] == []  # sem transcrição pronta, não busca as falas
    # A marca da sincronização vai no topo (o editor não mostra) e o fim da seção é um
    # comentário, que a leitura do app esconde.
    front, body = record_pages.split_front(text)
    assert f"gestao: reunioes/{agenda.id}" in front and "meet: chamada=c1" in front
    assert "<!-- meet:fim -->" in body and "meet:fim" not in vault.render(body)

    # Nada mudou no Google: a página não é reescrita (nem o texto do usuário tocado).
    vault.write(path, vault.read(path) + "\nMinha anotação depois da call.\n")
    assert meet_sync.sync(GOOGLE, session, vault) == 0

    # 2) Ficou tudo pronto: links, prévia da gravação e o texto da transcrição.
    full = _call(recordings=[REC], transcripts=[dict(DOC, entries=ENTRIES)])
    fake_meet["calls"] = [_call(recordings=[REC], transcripts=[DOC])]
    fake_meet["full"]["c1"] = full
    assert meet_sync.sync(GOOGLE, session, vault) == 1
    session.commit()
    session.refresh(agenda)
    assert agenda.recording_url == REC["url"] and agenda.transcript_url == DOC["url"]
    text = vault.read(path)
    assert text.count("## Chamada no Meet") == 1  # a seção foi trocada, não repetida
    assert "Minha anotação depois da call." in text
    assert "```gestao\ngravação f1\n```" in text
    assert "**Usuário** · 00:05\nBom dia, Rafael. Vamos fechar os criativos de janeiro?" in text
    assert "**Rafael** · 01:30\nFechado: quatro peças por semana." in text
    assert "chamada do Meet guardada em [[Kickoff Rafael]]" in vault.read(
        "Projetos/Tzolkin 2027/log.md"
    )

    # O que foi dito entra na busca do cofre (e daí nos agentes).
    assert any(
        "quatro peças" in hit.get("snippet", "") or hit.get("path") == path
        for hit in client.get("/api/vault/search?q=quatro%20pe%C3%A7as").json()
    )

    # A reunião aparece em "Gravadas"; a outra não.
    gravadas = client.get("/c/reunioes?view=gravadas").text
    assert "Kickoff Rafael" in gravadas and 'value="Daily"' not in gravadas


def test_call_without_calendar_event_becomes_a_meeting(client, fake_meet):
    session = client.app.state.db.session()
    vault = _vault(client)
    fake_meet["calls"] = [_call("c9", code="", url=""), _call("c10", live=True)]
    assert meet_sync.sync(GOOGLE, session, vault) == 1
    session.commit()
    made = session.query(Meeting).filter(Meeting.call_id == "c9").one()
    assert made.status == "realizada" and made.day == date(2026, 12, 8)
    assert made.title == "Meet com Usuário, Rafael · 08-12" and made.attendees == "Usuário, Rafael"
    assert session.query(Meeting).filter(Meeting.call_id == "c10").count() == 0  # ainda no ar
    # Na próxima rodada a mesma chamada cai na mesma reunião.
    assert meet_sync.sync(GOOGLE, session, vault) == 0
    assert session.query(Meeting).count() == 1


def test_deleted_meeting_stays_deleted_and_does_not_stop_the_rest(client, fake_meet):
    fake_meet["calls"] = [_call("c1")]
    session = client.app.state.db.session()
    meet_sync.sync(GOOGLE, session, _vault(client))
    session.commit()
    first = session.query(Meeting).one()
    client.delete(f"/api/c/reunioes/{first.id}")

    fake_meet["calls"] = [_call("c1"), _call("c2", start="2026-12-09T13:00:00Z")]
    session = client.app.state.db.session()
    assert meet_sync.sync(GOOGLE, session, _vault(client)) == 1
    session.commit()
    alive = session.query(Meeting).filter(Meeting.deleted_at.is_(None)).all()
    assert [m.call_id for m in alive] == ["c2"]
    assert session.query(Meeting).count() == 2


def test_recording_block_becomes_a_player_in_notes(client):
    html = client.post("/api/vault/block", json={"query": "gravação f1"}).json()["html"]
    assert '<video class="meet-video"' in html and "/api/meet/recordings/f1/video" in html
    assert "drive.google.com/file/d/f1/view" in html
    assert meet_sync.player("tarefas abertas") is None
    assert meet_sync.player('gravação "><script>') is None  # só ids do Drive


def test_meet_page_moved_into_meetings(client):
    page = client.get("/c/reunioes").text
    assert 'href="/meet"' not in page and "Gravadas" in page


def test_new_columns_reach_an_existing_database(tmp_path):
    """Um banco de antes desta versão ganha as colunas novas ao abrir o app."""
    import sqlite3

    from sqlalchemy import inspect

    from gestao.db import Database

    url = f"sqlite:///{(tmp_path / 'velho.db').as_posix()}"
    Database(url).create_schema()
    with sqlite3.connect(tmp_path / "velho.db") as raw:
        raw.execute("DROP INDEX ix_meetings_call_id")
        for table, column in (
            ("meetings", "call_id"),
            ("meetings", "recording_url"),
            ("meetings", "transcript_url"),
        ):
            raw.execute(f'ALTER TABLE "{table}" DROP COLUMN "{column}"')
    database = Database(url)
    database.create_schema()
    columns = {c["name"] for c in inspect(database.engine).get_columns("meetings")}
    assert {"call_id", "recording_url", "transcript_url"} <= columns


def test_title_leaves_out_the_account_owner():
    from datetime import datetime

    item = _call(participants=[{"display": "tzolkin"}, {"display": "Carol Dias"}])
    when = datetime(2026, 12, 1, 23, 1)
    assert meet_sync.title(item, when, "suatzolkin@provedor.com") == "Meet com Carol Dias · 01-12"
    alone = _call(participants=[{"display": "tzolkin"}])
    assert meet_sync.title(alone, when, "suatzolkin@provedor.com") == "Meet · 01-12 23h01"
