import json
from datetime import date, timedelta

import httpx
from pydantic import SecretStr

from gestao.integrations.base import run_connector
from gestao.integrations.google import GoogleConnector
from gestao.services import calendar


def test_google_agenda_drive_and_calendar(client):
    today = date.today()
    tomorrow = today + timedelta(days=1)

    def google(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/token":
            return httpx.Response(
                200, json={"access_token": "a1", "refresh_token": "r1", "expires_in": 3600}
            )
        assert request.headers["authorization"] == "Bearer a1"
        if path.endswith("/userinfo"):
            return httpx.Response(200, json={"email": "conta@example.com"})
        if path.endswith("/calendarList"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": "principal@example.com", "summary": "Pessoal", "primary": True},
                        {"id": "oculta", "summary": "Oculta"},
                    ]
                },
            )
        if path.endswith("/events"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "e1",
                            "summary": "Reunião",
                            "start": {"dateTime": f"{today}T14:30:00-03:00"},
                            "end": {"dateTime": f"{today}T15:00:00-03:00"},
                        },
                        {
                            "id": "e2",
                            "summary": "Viagem",
                            "start": {"date": str(today)},
                            "end": {"date": str(tomorrow + timedelta(days=1))},
                        },
                        {"id": "e3", "status": "cancelled"},
                    ]
                },
            )
        if path.endswith("/files"):
            assert "name contains 'contrato'" in request.url.params["q"]
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "name": "Contrato.pdf",
                            "mimeType": "application/pdf",
                            "modifiedTime": "2026-12-01T10:00:00Z",
                            "webViewLink": "https://drive.google.com/x",
                        }
                    ]
                },
            )
        return httpx.Response(404, content=json.dumps({"error": {"message": path}}))

    connector = GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(google))
    session = client.app.state.db.session()
    assert connector.account(session) is None
    assert run_connector(connector, session).message == "Conecte a conta Google para sincronizar."

    assert (
        connector.connect(session, "codigo", "http://127.0.0.1/api/google/callback")
        == "conta@example.com"
    )
    session.commit()
    first = run_connector(connector, session)
    assert (first.ok, first.message) == (True, "2 evento(s) de 1 agenda.")
    run_connector(connector, session, quiet=True)  # repetir não duplica eventos nem o histórico

    client.post("/api/c/tarefas", json={"title": "Entregar", "due_on": today.isoformat()})
    month = calendar.month(session, today.replace(day=1), today)
    days = {day.date: day for week in month.weeks for day in week}
    assert sorted(i.title for i in days[today].items) == ["Entregar", "Reunião", "Viagem"]
    assert [i.title for i in days[tomorrow].items] == ["Viagem"]  # evento de dois dias
    assert (month.counts["event"] >= 2, month.counts["task"]) == (True, 1)

    assert [f.kind for f in connector.files(session, "contrato")] == ["PDF"]
    assert "Reunião" in client.get("/calendario").text
    assert client.get("/calendario?mes=2020-02").status_code == 200
    assert client.get("/drive").status_code == 200
    assert client.post("/api/open", json={"url": "https://evil.example/x"}).status_code == 422

    connector.disconnect(session)
    session.commit()
    assert "Reunião" not in client.get("/calendario").text


def test_google_says_the_connection_expired_on_invalid_grant(client):
    """Autorização vencida (invalid_grant ao renovar): o erro pede para conectar de novo."""
    import pytest

    from gestao.integrations.google import Expired
    from gestao.models import Credential

    def google(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/token" and b"grant_type=refresh_token" in request.content:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if request.url.path == "/token":
            return httpx.Response(
                200, json={"access_token": "a1", "refresh_token": "r1", "expires_in": 3600}
            )
        return httpx.Response(200, json={"email": "conta@example.com"})

    connector = GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(google))
    session = client.app.state.db.session()
    connector.connect(session, "codigo", "http://127.0.0.1/api/google/callback")
    credential = session.get(Credential, connector.name)
    credential.data = {**credential.data, "expires_at": 0}  # o acesso venceu: precisa renovar
    with pytest.raises(Expired, match="expirou"):
        connector.files(session, "", limit=5)
