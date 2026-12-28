from datetime import date

import httpx
import pytest
from pydantic import SecretStr

from gestao.integrations import meet
from gestao.integrations.google import GoogleConnector
from gestao.models import Credential, Meeting
from gestao.services import calendar


@pytest.fixture(autouse=True)
def _no_cache():
    meet.clear_cache()
    yield
    meet.clear_cache()


def _google(handler):
    connector = GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))
    return connector


def _connected(session):
    session.merge(
        Credential(
            provider="google",
            data={"access_token": "a1", "refresh_token": "r1", "expires_at": 9999999999},
        )
    )
    session.commit()


def _meet_api(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v2/conferenceRecords":
        return httpx.Response(
            200,
            json={
                "conferenceRecords": [
                    {
                        "name": "conferenceRecords/c1",
                        "startTime": "2026-12-08T13:00:00Z",
                        "endTime": "2026-12-08T13:45:00Z",
                        "space": "spaces/s1",
                    }
                ]
            },
        )
    if path == "/v2/conferenceRecords/c1":
        return httpx.Response(
            200,
            json={
                "name": "conferenceRecords/c1",
                "startTime": "2026-12-08T13:00:00Z",
                "endTime": "2026-12-08T13:45:00Z",
                "space": "spaces/s1",
            },
        )
    if path == "/v2/spaces/s1":
        return httpx.Response(
            200,
            json={
                "meetingCode": "abc-defg-hij",
                "meetingUri": "https://meet.google.com/abc-defg-hij",
            },
        )
    if path.endswith("/participantSessions"):
        return httpx.Response(
            200,
            json={
                "participantSessions": [
                    {"startTime": "2026-12-08T13:01:00Z", "endTime": "2026-12-08T13:40:00Z"}
                ]
            },
        )
    if path.endswith("/participants"):
        return httpx.Response(
            200,
            json={
                "participants": [
                    {
                        "name": "conferenceRecords/c1/participants/p1",
                        "signedinUser": {"displayName": "Rafa Souza"},
                        "earliestStartTime": "2026-12-08T13:01:00Z",
                        "latestEndTime": "2026-12-08T13:40:00Z",
                    },
                    {
                        "name": "conferenceRecords/c1/participants/p2",
                        "anonymousUser": {"displayName": "Visitante"},
                        "earliestStartTime": "2026-12-08T13:05:00Z",
                        "latestEndTime": "2026-12-08T13:30:00Z",
                    },
                ]
            },
        )
    if path.endswith("/recordings"):
        return httpx.Response(
            200,
            json={
                "recordings": [
                    {
                        "name": "conferenceRecords/c1/recordings/r1",
                        "state": "FILE_GENERATED",
                        "driveDestination": {
                            "exportUri": "https://drive.google.com/r1",
                            "file": "f1",
                        },
                    }
                ]
            },
        )
    if path.endswith("/entries"):
        return httpx.Response(
            200,
            json={
                "transcriptEntries": [
                    {
                        "participant": "conferenceRecords/c1/participants/p1",
                        "text": "Vamos fechar o escopo.",
                        "startTime": "2026-12-08T13:02:00Z",
                    }
                ]
            },
        )
    if path.endswith("/transcripts"):
        return httpx.Response(
            200,
            json={
                "transcripts": [
                    {"name": "conferenceRecords/c1/transcripts/t1", "state": "FILE_GENERATED"}
                ]
            },
        )
    return httpx.Response(404)


def test_meet_calls_with_people_files_transcript_and_agenda(client):
    session = client.app.state.db.session()
    _connected(session)
    session.add(
        Meeting(
            title="Kickoff Loja", day=date(2026, 12, 8), link="https://meet.google.com/abc-defg-hij"
        )
    )
    session.commit()
    google = _google(_meet_api)

    (item,) = meet.calls(google, session)
    assert item["title"] == "Kickoff Loja"
    assert item["minutes"] == 45 and item["code"] == "abc-defg-hij"
    assert [p["display"] for p in item["participants"]] == ["Rafa Souza", "Visitante"]
    assert item["recordings"][0]["url"] == "https://drive.google.com/r1"
    assert item["recordings"][0]["file"] == "f1"
    link = {"exportUri": "https://drive.google.com/file/d/AbC-9_x/view?usp=drive_web"}
    assert meet._drive_file(link) == "AbC-9_x"
    assert meet._drive_file({"exportUri": "https://drive.google.com/open?id=Z1"}) == "Z1"
    assert meet._drive_file({}) == ""

    full = meet.call(google, session, "c1")
    assert full["participants"][0]["sessions"][0]["start"] == "2026-12-08T13:01:00Z"
    entry = full["transcripts"][0]["entries"][0]
    assert (entry["who"], entry["text"]) == ("Rafa Souza", "Vamos fechar o escopo.")
    with pytest.raises(meet.MeetProblem):
        meet.call(google, session, "../x")


def test_meet_explains_missing_permission_and_disabled_api(client):
    session = client.app.state.db.session()
    with pytest.raises(meet.MeetProblem) as missing:
        meet.calls(_google(_meet_api), session)
    assert missing.value.kind == "connect"
    _connected(session)

    def no_scope(request):
        return httpx.Response(
            403,
            json={
                "error": {
                    "status": "PERMISSION_DENIED",
                    "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}],
                }
            },
        )

    def disabled(request):
        return httpx.Response(
            403,
            json={
                "error": {
                    "status": "PERMISSION_DENIED",
                    "details": [{"reason": "SERVICE_DISABLED"}],
                }
            },
        )

    for handler, kind in ((no_scope, "scope"), (disabled, "enable")):
        meet.clear_cache()
        with pytest.raises(meet.MeetProblem) as problem:
            meet.calls(_google(handler), session, fresh=True)
        assert problem.value.kind == kind


def test_meet_recording_streams_from_drive_with_range_or_asks_permission(client):
    session = client.app.state.db.session()
    _connected(session)
    seen = {}

    def drive(request):
        seen["range"] = request.headers.get("range")
        seen["path"] = request.url.path
        return httpx.Response(
            206,
            content=b"abcd",
            headers={"content-type": "video/mp4", "content-range": "bytes 0-3/10"},
        )

    status, headers, chunks, close = meet.recording(_google(drive), session, "f1", "bytes=0-3")
    assert status == 206 and b"".join(chunks) == b"abcd"
    assert headers["content-range"] == "bytes 0-3/10"
    assert seen == {"range": "bytes=0-3", "path": "/drive/v3/files/f1"}
    close()
    # Documento do Google: o app pede a versão em PDF.
    *_, close = meet.recording(_google(drive), session, "d1", export="application/pdf")
    assert seen["path"] == "/drive/v3/files/d1/export"
    close()

    def no_scope(request):
        return httpx.Response(403, json={"error": {"message": "Insufficient Permission"}})

    with pytest.raises(meet.MeetProblem) as problem:
        meet.recording(_google(no_scope), session, "f1")
    assert problem.value.kind == "scope"
    with pytest.raises(meet.MeetProblem):
        meet.recording(_google(drive), session, "../x")
    answer = client.get("/api/meet/recordings/f1/video")
    assert answer.status_code == 409 and answer.json()["ok"] is False


def test_meet_page_and_api_without_account(client):
    moved = client.get("/meet", follow_redirects=False)  # o Meet mora nas Reuniões
    assert moved.status_code == 307 and moved.headers["location"].endswith("view=gravadas")
    answer = client.get("/api/meet/calls").json()
    assert answer["ok"] is False and answer["kind"] == "connect"


def test_day_view_places_items_by_hour_and_splits_overlaps(client):
    session = client.app.state.db.session()
    day = date(2026, 12, 9)
    session.add_all(
        [
            Meeting(title="Daily", day=day, time="09:00"),
            Meeting(title="Cliente", day=day, time="09:30"),
            Meeting(title="Almoço", day=day, time="12:00"),
        ]
    )
    session.commit()
    client.post("/api/c/tarefas", json={"title": "Pagar boleto", "due_on": day.isoformat()})

    month = calendar.month(session, day.replace(day=1), day, day=day)
    assert month.title == "quarta, 9 de dezembro de 2026"
    assert month.previous == "visao=dia&dia=2026-12-08"
    slots, loose = calendar.day_grid(month.weeks[0][0].items)
    by = {s.item.title: s for s in slots}
    assert (by["Daily"].top, by["Daily"].height) == (540, 60)
    assert {by["Daily"].lane, by["Cliente"].lane} == {0, 1} and by["Daily"].lanes == 2
    assert by["Almoço"].lanes == 1
    assert [i.title for i in loose] == ["Pagar boleto"]

    page = client.get("/calendario?visao=dia&dia=2026-12-09").text
    assert "dv-grid" in page and "Daily" in page and "Pagar boleto" in page


def test_drive_404_means_missing_permission_until_drive_scope_is_granted(client):
    session = client.app.state.db.session()
    _connected(session)  # conexão antiga: o app não sabe quais permissões foram aceitas

    def not_found(request):
        return httpx.Response(404, json={"error": {"message": "File not found"}})

    with pytest.raises(meet.MeetProblem) as old:
        meet.recording(_google(not_found), session, "f1")
    assert old.value.kind == "scope"  # o Google esconde o arquivo de quem não tem permissão

    credential = session.get(Credential, "google")
    credential.data = {**credential.data, "scope": f"openid {meet.DRIVE_SCOPE}"}
    session.commit()
    with pytest.raises(meet.MeetProblem) as gone:
        meet.recording(_google(not_found), session, "f1")
    assert gone.value.kind == "missing"


def test_token_refresh_keeps_the_granted_scopes():
    from gestao.integrations.google import _stamped

    assert _stamped({"access_token": "a", "scope": "x y"})["scope"] == "x y"
    assert "scope" not in _stamped({"access_token": "a"})


def test_shared_google_client_streams_without_closing_the_connection():
    """O cliente compartilhado da conta abre a gravação aos pedaços (o player do app)."""
    import httpx

    from gestao.integrations.google import _Authed

    seen = {}

    def answer(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["range"] = request.headers.get("range")
        return httpx.Response(206, content=b"abcd")

    client = httpx.Client(transport=httpx.MockTransport(answer))
    http = _Authed(client, "tok")
    request = http.build_request("GET", "https://x/f1", headers={"Range": "bytes=0-3"})
    response = http.send(request, stream=True)
    assert response.status_code == 206 and response.read() == b"abcd"
    assert seen == {"auth": "Bearer tok", "range": "bytes=0-3"}
    response.close()
    http.close()
    assert not client.is_closed
