"""Mídias do WhatsApp: áudio de voz, arquivos, tipos que faltavam e áudio em texto."""

import base64
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from gestao.api import whatsapp as api
from gestao.db import Database
from gestao.models.whatsapp import WaMessage
from gestao.services import attachments, owner_gate, whatsapp, whatsapp_agents, whatsapp_media
from test_whatsapp import ANA, TEAM, _evolution, _record

OWNER = dict(owner_gate.mark_headers())
b64 = lambda data: base64.b64encode(data).decode()  # noqa: E731


def _raw(id_, message, jid=ANA):
    record = _record(id_, "x", jid=jid)
    return {**record, "message": message}


@pytest.fixture
def phone(client, monkeypatch):
    seen = []

    def handler(request):
        body = json.loads(request.content or b"{}")
        seen.append((request.url.path, body))
        if "sendWhatsAppAudio" in request.url.path:
            message = {"audioMessage": {"mimetype": "audio/ogg; codecs=opus"}}
        elif "sendMedia" in request.url.path:
            field = f"{body['mediatype']}Message"
            message = {field: {"mimetype": body["mimetype"], "fileName": body["fileName"]}}
        elif "getBase64" in request.url.path:
            return httpx.Response(200, json={"base64": b64(b"<script>1</script>")})
        else:
            return httpx.Response(200, json=[])
        record = {**_record(f"s{len(seen)}", "", mine=True), "message": message}
        return httpx.Response(201, json=record)

    monkeypatch.setattr(api, "build_evolution", lambda settings, account: _evolution(handler))
    return client, client.app.state.db.session(), seen


def _send(client, **body):
    return client.post(f"/api/whatsapp/pessoal/chats/{ANA}/send", json=body, headers=OWNER)


def test_files_go_as_what_whatsapp_can_show(phone):
    client, _, seen = phone
    for name, mime, kind in [
        ("foto.jpg", "image/jpeg", "image"),
        ("foto.heic", "image/heic", "document"),
        ("clipe.mov", "video/quicktime", "document"),
        ("musica.mp3", "", "audio"),
        ("contrato.pdf", "application/pdf", "document"),
    ]:
        answer = _send(client, text="veja", base64=b64(b"abc"), mime=mime, name=name)
        assert answer.json()["ok"], name
        assert seen[-1][1]["mediatype"] == kind and seen[-1][1]["caption"] == "veja"
    # O que saiu daqui abre sem baixar de volta.
    last = answer.json()["messages"][-1]
    before = len(seen)
    found = client.get(f"/api/whatsapp/pessoal/media/{last['id']}")
    assert found.content == b"abc" and len(seen) == before


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="precisa do ffmpeg")
@pytest.mark.parametrize("kind", ["webm", "mp4"])
def test_a_recording_becomes_a_voice_note(phone, tmp_path, kind):
    client, _, seen = phone
    source = tmp_path / f"voz.{kind}"
    make = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(source)]
    if kind == "webm":
        make[-1:-1] = ["-c:a", "libopus"]
    subprocess.run(make, check=True, timeout=30)
    answer = _send(client, voice=True, base64=b64(source.read_bytes()), mime=f"audio/{kind}")
    assert answer.json()["ok"]
    path, body = seen[-1]
    assert path == "/message/sendWhatsAppAudio/Sales" and body["encoding"] is False
    assert base64.b64decode(body["audio"])[:4] == b"OggS"
    message = answer.json()["messages"][-1]
    url = f"/api/whatsapp/pessoal/media/{message['id']}"
    assert message["kind"] == "audio" and client.get(url).content[:4] == b"OggS"
    mp3 = client.get(f"{url}?formato=mp3")
    assert mp3.headers["content-type"] == "audio/mpeg" and len(mp3.content) > 500
    part = client.get(url, headers={"Range": "bytes=0-3"})  # o iPhone pede em pedaços
    assert part.status_code == 206 and part.content == b"OggS"


def test_without_ffmpeg_the_evolution_converts(phone, monkeypatch):
    client, _, seen = phone
    monkeypatch.setattr(whatsapp_media.shutil, "which", lambda name: None)
    assert _send(client, voice=True, base64=b64(b"cru"), mime="audio/webm").json()["ok"]
    assert seen[-1][1]["encoding"] is True and seen[-1][1]["audio"] == b64(b"cru")


def test_a_received_file_never_runs_in_the_app(phone):
    client, session, _ = phone
    page = {"documentMessage": {"mimetype": "text/html", "fileName": 'a"\r\nx.html'}}
    whatsapp.ingest(session, "pessoal", [_raw("d1", page)])
    session.commit()
    found = client.get("/api/whatsapp/pessoal/media/d1")
    assert found.status_code == 200
    assert found.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in found.headers["content-security-policy"]
    assert found.headers["x-content-type-options"] == "nosniff"


def test_message_types_that_used_to_be_unknown():
    def read(message):
        return whatsapp.normalize(_raw("m", message))

    photo = {"imageMessage": {"mimetype": "image/jpeg", "caption": "oi"}}
    assert read({"associatedChildMessage": {"message": photo}})["kind"] == "image"
    assert read({"ptvMessage": {"mimetype": "video/mp4"}})["kind"] == "video"
    poll = {"name": "Dia?", "options": [{"optionName": "Seg"}, {"optionName": "Ter"}]}
    assert read({"pollCreationMessageV3": poll})["text"] == "Enquete: Dia?\n- Seg\n- Ter"
    button = {"hydratedTemplate": {"hydratedContentText": "Seu código"}}
    assert read({"templateMessage": button})["text"] == "Seu código"
    card = {"displayName": "Bia", "vcard": "BEGIN:VCARD\nTEL;waid=55:+55 11 9\nEND:VCARD"}
    assert read({"contactMessage": card})["text"] == "Bia · +55 11 9"
    place = read({"locationMessage": {"degreesLatitude": -23.5, "degreesLongitude": -46.6}})
    assert place["kind"] == "location" and place["file_name"] == "-23.5,-46.6"
    assert read({"albumMessage": {}, "messageContextInfo": {}}) is None
    assert read({"messageContextInfo": {}}) is None
    assert read({"novidadeMessage": {}})["mime"] == "x-wa/novidadeMessage"


def test_old_unknown_messages_are_read_again(client):
    session = client.app.state.db.session()
    whatsapp.ingest(session, "pessoal", [_record("ok", "oi")])
    for id_ in ("poll", "album", "velha"):
        session.add(WaMessage(account="pessoal", id=id_, jid=ANA, kind="other"))
    session.flush()
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["where"]["key"]["id"])
        messages = {
            "poll": {"pollCreationMessage": {"name": "Dia?", "options": []}},
            "album": {"albumMessage": {}},
        }
        found = [_raw(i, messages[i], jid="99@lid") for i in asked[-1:] if i in messages]
        return httpx.Response(200, json=found)

    assert whatsapp.relearn(_evolution(handler), session) == 3
    session.flush()
    assert whatsapp.relearn(_evolution(handler), session) == 0
    found = {m["id"]: (m["kind"], m["text"]) for m in whatsapp.messages(session, "pessoal", ANA)}
    assert found["poll"] == ("text", "Enquete: Dia?") and "album" not in found
    assert found["velha"][0] == "other" and sorted(asked) == ["album", "poll", "velha"]


def test_audio_becomes_text_once_and_reaches_the_agents(phone, monkeypatch):
    client, session, _ = phone
    heard = []
    monkeypatch.setattr(attachments, "available", lambda python: True)
    monkeypatch.setattr(
        attachments, "transcribe", lambda *a: heard.append(a) or "Me manda o orçamento?"
    )
    whatsapp.ingest(session, "pessoal", [_record("t0", "oi", at=datetime.now(UTC))])
    whatsapp_agents.set_access(session, "pessoal", ANA, True)
    audio = _raw("a1", {"audioMessage": {"mimetype": "audio/ogg"}})
    later = datetime.now(UTC) + timedelta(seconds=2)
    audio["messageTimestamp"] = int(later.timestamp())
    whatsapp.ingest(session, "pessoal", [audio])
    session.commit()
    assert "(sem transcrição)" in whatsapp_agents.read_text(session, "Ana")
    folder = client.app.state.settings.media_dir

    def listen(session, account, id_):
        evolution = api.build_evolution(None, account)
        whatsapp_media.transcribe(evolution, session, folder, id_, ("p", "m"))

    asked = []
    whatsapp_agents.triage(
        session,
        lambda text: asked.append(text) or {"precisa": False, "resumo": "", "resposta": ""},
        lambda n: None,
        whatsapp_agents.Pace(),
        later + timedelta(minutes=5),
        listen=listen,
    )
    assert "(falado) Me manda o orçamento?" in asked[0]
    again = client.post("/api/whatsapp/pessoal/media/a1/transcrever", headers=OWNER)
    assert again.json()["text"] == "Me manda o orçamento?" and len(heard) == 1


def test_group_album_keeps_the_sender():
    photo = {"imageMessage": {"mimetype": "image/jpeg"}}
    found = whatsapp.normalize(_raw("g", {"associatedChildMessage": {"message": photo}}, jid=TEAM))
    assert found["jid"] == TEAM and found["sender"]


def test_a_database_from_before_gets_the_new_column(tmp_path):
    database = Database(f"sqlite:///{(tmp_path / 'velho.db').as_posix()}")
    database.create_schema()
    with database.engine.begin() as connection:
        connection.exec_driver_sql('ALTER TABLE whatsapp_messages DROP COLUMN "transcript"')
    database.ensure_columns()
    with database.session() as session:
        whatsapp.ingest(session, "pessoal", [_record("m1", "oi")])
        assert whatsapp.messages(session, "pessoal", ANA)[0]["transcript"] == ""
    database.engine.dispose()
