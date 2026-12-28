"""Google Meet: as últimas chamadas da conta, com quem entrou, por quanto tempo, as
gravações, as transcrições (com o texto) e a reunião da agenda que cada uma era.

Usa a Google Meet REST API v2, só leitura. Precisa da permissão
`meetings.space.readonly` na conta (reconectar o Google libera) e da API ativada no
projeto do Google Cloud de onde vêm GESTAO_GOOGLE_CLIENT_ID e SECRET.
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.integrations.google import GoogleConnector, NotConnected
from gestao.models import Meeting

API = "https://meet.googleapis.com/v2"
SCOPE = "https://www.googleapis.com/auth/meetings.space.readonly"
ENABLE_URL = "https://console.cloud.google.com/apis/library/meet.googleapis.com"
_CACHE_SECONDS = 300
_ENTRIES_CAP = 2000  # falas de uma transcrição mostradas de uma vez
_CODE = re.compile(r"meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})", re.I)

_cache: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()


class MeetProblem(Exception):
    """Algo que a pessoa precisa resolver: `kind` diz o quê (connect, scope, enable)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def calls(
    google: GoogleConnector, session: Session, limit: int = 25, fresh: bool = False
) -> list[dict]:
    """As últimas chamadas, mais recentes primeiro, já com participantes, gravações e
    transcrições (sem o texto) e a reunião da agenda correspondente."""
    key = f"calls:{limit}"
    if not fresh and (hit := _cached(key)) is not None:
        return _with_meetings(session, hit)
    token = _token(google, session)
    with _client(google, token) as http:
        records = _get(http, f"{API}/conferenceRecords", {"pageSize": str(min(limit, 100))}).get(
            "conferenceRecords", []
        )[:limit]
    # Cada chamada pede quatro listas; em paralelo leva poucos segundos.
    with ThreadPoolExecutor(max_workers=8) as pool:
        items = list(pool.map(lambda r: _summary(google, token, r), records))
    _store(key, items)
    return _with_meetings(session, items)


def call(google: GoogleConnector, session: Session, record_id: str) -> dict:
    """Uma chamada inteira: participantes com cada entrada e saída, gravações e o texto
    das transcrições, fala por fala."""
    if not re.fullmatch(r"[\w-]+", record_id):
        raise MeetProblem("bad", "Chamada inválida.")
    key = f"call:{record_id}"
    if (hit := _cached(key)) is not None:
        return _with_meetings(session, [hit])[0]
    token = _token(google, session)
    name = f"conferenceRecords/{record_id}"
    with _client(google, token) as http:
        record = _get(http, f"{API}/{name}")
        item = _summary(google, token, record)
        names = {p["name"]: p["display"] for p in item["participants"]}
        for person in item["participants"]:
            person["sessions"] = [
                {"start": s.get("startTime", ""), "end": s.get("endTime", "")}
                for s in _all(
                    http, f"{API}/{person['name']}/participantSessions", "participantSessions"
                )
            ]
        for transcript in item["transcripts"]:
            entries = _all(
                http, f"{API}/{transcript['name']}/entries", "transcriptEntries", cap=_ENTRIES_CAP
            )
            transcript["entries"] = [
                {
                    "who": names.get(e.get("participant", ""), "Alguém"),
                    "text": e.get("text", ""),
                    "start": e.get("startTime", ""),
                }
                for e in entries
            ]
            transcript["truncated"] = len(entries) >= _ENTRIES_CAP
    _store(key, item)
    return _with_meetings(session, [item])[0]


# -- gravação -------------------------------------------------------------------------

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
_PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges")


def recording(
    google: GoogleConnector,
    session: Session,
    file_id: str,
    byte_range: str = "",
    export: str = "",
):
    """Abre a gravação no Drive para tocar no app, repassando o pedaço (Range) que o
    player pediu. Devolve (status, cabeçalhos, pedaços, fechar). Precisa da permissão
    `drive.readonly`; sem ela, MeetProblem("scope"). Com `export` (um tipo, como
    application/pdf), pede ao Google o documento convertido: é como um Documento,
    Planilha ou Apresentação do Google vira algo que o app consegue mostrar."""
    if not re.fullmatch(r"[\w-]+", file_id):
        raise MeetProblem("bad", "Gravação inválida.")
    token = _token(google, session)
    http = _client(google, token)
    headers = {"Range": byte_range} if byte_range else {}
    request = http.build_request(
        "GET",
        f"{_DRIVE_FILES}/{file_id}/export" if export else f"{_DRIVE_FILES}/{file_id}",
        params={"mimeType": export} if export else {"alt": "media", "supportsAllDrives": "true"},
        headers=headers,
    )
    response = http.send(request, stream=True)
    if response.status_code in (401, 403, 404):
        text = response.read().decode(errors="replace")
        response.close()
        http.close()
        # Sem a permissão de ver o Drive, o Google responde 404 (e não 403): só é
        # "apagada" de verdade quando a permissão está aceita.
        if response.status_code == 404 and DRIVE_SCOPE in (google.granted(session) or ""):
            raise MeetProblem(
                "missing", "A gravação não está mais no Drive (ou não é desta conta)."
            )
        if "SERVICE_DISABLED" in text or "has not been used" in text:
            raise MeetProblem("enable", "A API do Google Drive não está ativada no projeto do app.")
        raise MeetProblem(
            "scope",
            "Para tocar a gravação aqui, reconecte o Google e aceite ver os arquivos do Drive.",
        )
    if response.is_error:
        response.close()
        http.close()
        raise MeetProblem("error", f"O Google Drive respondeu {response.status_code}.")

    def close() -> None:
        response.close()
        http.close()

    passed = {k: v for k, v in response.headers.items() if k.lower() in _PASS_HEADERS}
    return response.status_code, passed, response.iter_bytes(64 * 1024), close


# -- partes ------------------------------------------------------------------------


def _summary(google: GoogleConnector, token: str, record: dict) -> dict:
    name = record["name"]
    with _client(google, token) as http:
        space = _get(http, f"{API}/{record['space']}") if record.get("space") else {}
        people = _all(http, f"{API}/{name}/participants", "participants")
        recordings = _all(http, f"{API}/{name}/recordings", "recordings")
        transcripts = _all(http, f"{API}/{name}/transcripts", "transcripts")
    start, end = record.get("startTime", ""), record.get("endTime", "")
    return {
        "id": name.split("/")[-1],
        "name": name,
        "start": start,
        "end": end,
        "minutes": _minutes(start, end),
        "live": not end,
        "expires": record.get("expireTime", ""),
        "code": space.get("meetingCode", ""),
        "url": space.get("meetingUri", ""),
        "access": (space.get("config") or {}).get("accessType", ""),
        "participants": sorted(
            (_person(p) for p in people), key=lambda p: (p["start"] or "", p["display"])
        ),
        "recordings": [
            {
                "name": r["name"],
                "state": r.get("state", ""),
                "start": r.get("startTime", ""),
                "end": r.get("endTime", ""),
                "url": (r.get("driveDestination") or {}).get("exportUri", ""),
                "file": _drive_file(r.get("driveDestination") or {}),
            }
            for r in recordings
        ],
        "transcripts": [
            {
                "name": t["name"],
                "state": t.get("state", ""),
                "start": t.get("startTime", ""),
                "end": t.get("endTime", ""),
                "url": (t.get("docsDestination") or {}).get("exportUri", ""),
            }
            for t in transcripts
        ],
    }


def _drive_file(destination: dict) -> str:
    """O id do arquivo da gravação no Drive: vem em `file` ou dentro do link."""
    if destination.get("file"):
        return destination["file"]
    found = re.search(r"/file/d/([\w-]+)|[?&]id=([\w-]+)", destination.get("exportUri", ""))
    return next((g for g in found.groups() if g), "") if found else ""


def _person(raw: dict) -> dict:
    kinds = (("signedinUser", "conta"), ("anonymousUser", "convidado"), ("phoneUser", "telefone"))
    key, label = next(((k, v) for k, v in kinds if k in raw), ("", "?"))
    who = raw.get(key, {}) if key else {}
    start, end = raw.get("earliestStartTime", ""), raw.get("latestEndTime", "")
    return {
        "name": raw["name"],
        "display": who.get("displayName") or "Sem nome",
        "kind": label,
        "start": start,
        "end": end,
        "minutes": _minutes(start, end),
    }


def _with_meetings(session: Session, items: list[dict]) -> list[dict]:
    """Junta cada chamada à reunião da agenda (mesmo código de sala, mesmo dia):
    título, projeto, convidados e as anotações do Gemini."""
    codes = {i["code"] for i in items if i["code"]}
    meetings: dict[str, list[Meeting]] = {}
    if codes:
        rows = session.scalars(
            select(Meeting).where(
                Meeting.deleted_at.is_(None), Meeting.link.contains("meet.google.com")
            )
        ).unique()
        for meeting in rows:
            if (found := _CODE.search(meeting.link or "")) and found.group(1).lower() in codes:
                meetings.setdefault(found.group(1).lower(), []).append(meeting)
    out = []
    for item in items:
        day = _local(item["start"]).date() if item["start"] else None
        options = meetings.get(item["code"].lower(), [])
        match = next((m for m in options if m.day == day), options[0] if options else None)
        out.append(
            {
                **item,
                "title": str(match) if match else "",
                "meeting_id": match.id if match else "",
                "project": str(match.project) if match and match.project else "",
                "project_tone": match.project.tone if match and match.project else "",
                "invited": match.attendees if match else "",
                "notes_url": match.notes_url if match else "",
            }
        )
    return out


# -- HTTP ----------------------------------------------------------------------------


def _token(google: GoogleConnector, session: Session) -> str:
    if not google.configured:
        raise MeetProblem("connect", f"Defina {google.env_var} no .env para conectar o Google.")
    try:
        return google._token(session)
    except NotConnected:
        raise MeetProblem(
            "connect", "Conecte a conta Google para ver as chamadas do Meet."
        ) from None


def _client(google: GoogleConnector, token: str) -> httpx.Client:
    return google._http(token)


def _get(http: httpx.Client, url: str, params: dict[str, str] | None = None) -> dict:
    response = http.get(url, params=params)
    if response.status_code in (401, 403):
        text = response.text
        if "SERVICE_DISABLED" in text or "has not been used" in text or "is disabled" in text:
            raise MeetProblem(
                "enable",
                "A Google Meet REST API não está ativada no projeto do Google Cloud deste app.",
            )
        if "SCOPE" in text.upper() or response.status_code == 401 or "insufficient" in text.lower():
            raise MeetProblem("scope", "A conta Google ainda não liberou o Meet para o app.")
        raise MeetProblem("scope", f"O Google recusou o acesso ao Meet ({response.status_code}).")
    if response.is_error:
        raise MeetProblem("error", f"O Google respondeu {response.status_code} ao ler o Meet.")
    return response.json()


def _all(http: httpx.Client, url: str, field: str, cap: int = 500) -> list[dict]:
    found: list[dict] = []
    page = None
    while len(found) < cap:
        payload = _get(http, url, {"pageSize": "100", **({"pageToken": page} if page else {})})
        found += payload.get(field, [])
        page = payload.get("nextPageToken")
        if not page:
            break
    return found[:cap]


def _cached(key: str) -> Any | None:
    with _lock:
        hit = _cache.get(key)
    return hit[1] if hit and time.time() - hit[0] < _CACHE_SECONDS else None


def _store(key: str, value: Any) -> None:
    with _lock:
        _cache[key] = (time.time(), value)


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _local(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()


def _minutes(start: str, end: str) -> int:
    if not start or not end:
        return 0
    return max(0, round((_local(end) - _local(start)).total_seconds() / 60))
