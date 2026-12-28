"""Avisos do app: cota perto do fim ou esgotada e Google desconectado."""

from datetime import UTC, datetime, timedelta

from gestao.integrations import google
from gestao.services import notices, quota


def _quota(monkeypatch, **info):
    quota.configure(None)
    later = (datetime.now(UTC) + timedelta(hours=2)).timestamp()
    quota.note_claude({"rateLimitType": "five_hour", "resetsAt": later, **info})


def test_quiet_when_all_is_well(monkeypatch):
    _quota(monkeypatch, status="allowed", utilization=0.3)
    google._mark_expired(False)
    assert notices.current() == []


def test_warns_before_the_quota_ends(monkeypatch):
    _quota(monkeypatch, status="allowed", utilization=0.86)
    google._mark_expired(False)
    (notice,) = notices.current()
    assert (
        notice["level"] == "warn" and "86% usado" in notice["text"] and "Renova" in notice["text"]
    )
    _quota(monkeypatch, status="rejected")
    assert notices.current()[0]["level"] == "stop"
    quota.configure(None)


def test_google_disconnected_shows_until_it_reconnects(monkeypatch):
    quota.configure(None)
    google._mark_expired(True)
    (notice,) = notices.current()
    assert notice["href"] == "/integracoes" and "Google desconectado" in notice["text"]
    google._mark_expired(False)
    assert notices.current() == []


def test_route(client):
    quota.configure(None)
    google._mark_expired(False)
    assert client.get("/api/avisos").json() == []


def test_tells_when_an_agent_finds_a_contact_email(client):
    """O e-mail do Valdemir foi achado e gravado por um agente, e ninguém avisou."""
    from gestao.domain.collections import get_collection
    from gestao.services.records import RecordService

    quota.configure(None)
    google._mark_expired(False)
    made = client.post("/api/c/contatos", json={"name": "Valdemir"}).json()
    assert client.get("/api/avisos").json() == []  # criado na tela, sem dado: nada a avisar

    with client.app.state.db.session() as session:
        RecordService(session, author="claude").update(
            get_collection("contatos"), made["id"], {"email": "valdemir@example.com"}
        )
        session.commit()
    (notice,) = client.get("/api/avisos").json()
    assert notice["level"] == "info" and notice["keep"] is True
    assert notice["text"] == "E-mail de Valdemir identificado pelo Claude: valdemir@example.com."
    assert notice["href"] == f"/c/contatos?open={made['id']}"

    # Digitado pelo usuário na tela não é novidade para ele.
    client.patch(f"/api/c/contatos/{made['id']}", json={"phone": "+55 31 99999-0000"})
    assert len(client.get("/api/avisos").json()) == 1
