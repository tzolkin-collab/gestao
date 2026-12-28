"""Guarda as chamadas do Meet nas reuniões, para que nada dependa de perguntar ao
Google de novo.

Cada chamada terminada vira (ou completa) uma Reunião: a da agenda com a mesma sala
no mesmo dia, ou uma nova "Realizada" quando a call não estava na agenda. A reunião
guarda os links da gravação e da transcrição, e a página dela no cofre ganha a seção
"Chamada no Meet": quando foi, quem entrou e por quanto tempo, os links, a prévia da
gravação (um bloco ```gestao``` que o app desenha como player) e o texto da
transcrição, fala por fala. Por ser texto na nota, a busca, os agentes e a base do
projeto passam a enxergar o que foi dito.

A seção vai do título "## Chamada no Meet" até um marcador invisível e é reescrita
pela sincronização quando o Google tem algo novo; o resto da página é de quem escreve.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import MEETINGS
from gestao.i18n import original
from gestao.integrations import meet
from gestao.integrations.google import GoogleConnector, NotConnected
from gestao.models import Meeting
from gestao.services import contact_links, project_base, record_pages
from gestao.services.records import RecordService
from gestao.services.vault import Vault

HEADING = "## Chamada no Meet"
END = "<!-- meet:fim -->"  # invisível no app e no Obsidian
# Do título ao marcador de fim: o que vem depois é de quem escreve.
_SECTION = re.compile(r"^## Chamada no Meet[ \t]*\n.*?<!-- meet:fim -->[ \t]*\n?", re.S | re.M)
_FRONT_MARK = re.compile(r"^meet:.*$", re.M)
_PLAYER = re.compile(r"^\s*grava[cç][aã]o\s+([\w-]+)\s*$", re.I)
_DONE = ("FILE_GENERATED",)  # "ENDED": a call acabou, mas o Google ainda gera o texto
_LIMIT = 15  # chamadas olhadas a cada sincronização


@original()
def run(google: GoogleConnector, session: Session, vault: Vault) -> str:
    """Sincroniza e devolve a frase para o aviso. Sem conta ou sem permissão, explica."""
    try:
        changed = sync(google, session, vault)
    except NotConnected:
        return "Meet: conecte a conta Google."
    except meet.MeetProblem as problem:
        return f"Meet: {problem}"
    session.commit()
    if not changed:
        return "Meet: nenhuma chamada nova."
    return f"Meet: {changed} chamada(s) guardada(s) nas reuniões."


@original()
def sync(google: GoogleConnector, session: Session, vault: Vault, limit: int = _LIMIT) -> int:
    """Guarda as últimas chamadas terminadas; devolve quantas páginas mudaram."""
    service = RecordService(session, author="meet")
    index = record_pages.page_index(vault)
    changed = 0
    for item in meet.calls(google, session, limit=limit, fresh=True):
        session.commit()  # grava a call anterior: o banco não fica preso enquanto busca a próxima
        if item["live"] or not item["start"]:
            continue
        if _discarded(session, item):
            continue
        meeting = _meeting_for(session, service, item, google.account(session) or "")
        _remember(service, meeting, item)
        path = record_pages.ensure_page(session, vault, "reunioes", meeting.id, index)
        front, body = record_pages.split_front(vault.read(path))
        mark = _mark(item)
        if mark in front:
            continue  # já escrita com o que o Google tem hoje
        full = meet.call(google, session, item["id"]) if _transcribed(item) else item
        first = HEADING not in body
        contact_links.link(session, google.account(session) or "")  # quem entrou vira contato
        names = [p["display"] for p in full["participants"]]
        links = contact_links.stems(session, vault, names)
        body = _with_section(body, section(full, links) + END + "\n")
        vault.write(path, record_pages.join_front(_marked(front, mark), body))
        if first and (base := record_pages.base_of(vault, path)):
            _log(vault, base, path, full)
        changed += 1
    return changed


# -- a reunião ---------------------------------------------------------------------


def _discarded(session: Session, item: dict) -> bool:
    """A pessoa apagou a reunião desta chamada: ela não volta. Sem isto, criar de
    novo batia no `external_id` da apagada e a importação inteira parava ali."""
    return (
        session.scalar(
            select(Meeting.id).where(
                Meeting.external_id == f"meet:{item['id']}", Meeting.deleted_at.is_not(None)
            )
        )
        is not None
    )


def _meeting_for(session: Session, service: RecordService, item: dict, account: str) -> Meeting:
    """A reunião desta chamada: a que já a guardou, a da agenda (mesma sala, mesmo dia)
    ou uma nova. Uma sala fixa usada todo dia nunca junta chamadas de dias diferentes."""
    found = session.scalar(
        select(Meeting).where(Meeting.call_id == item["id"], Meeting.deleted_at.is_(None))
    )
    if found:
        return found
    start = _local(item["start"])
    code = (item.get("code") or "").lower()
    if code:
        same_day = session.scalars(
            select(Meeting).where(
                Meeting.deleted_at.is_(None),
                Meeting.day == start.date(),
                Meeting.link.icontains(code),
                Meeting.call_id.is_(None),
            )
        ).first()
        if same_day:
            return same_day
    people = ", ".join(p["display"] for p in item["participants"])
    return service.create(
        MEETINGS,
        {},
        internal={
            "title": title(item, start, account),
            "day": start.date(),
            "time": f"{start:%H:%M}",
            "status": "realizada",
            "link": item.get("url", ""),
            "attendees": people,
            "source": "meet",
            "external_id": f"meet:{item['id']}",
            "call_id": item["id"],
        },
    )


def title(item: dict, start: datetime, account: str = "") -> str:
    """Nome da reunião criada para uma call fora da agenda: com quem foi e o dia
    ("Meet com Carol Dias · 01-12"). Quem é dono da conta não entra no nome."""
    owner = account.split("@")[0].lower()
    others = [
        p["display"]
        for p in item["participants"]
        if p["display"] != "Sem nome"
        and not (owner and (p["display"].lower() in owner or owner in p["display"].lower()))
    ]
    if not others:
        return f"Meet · {start:%d-%m %Hh%M}"
    names = (
        others[0]
        if len(others) == 1
        else ", ".join(others[:2]) + (" e outros" if len(others) > 2 else "")
    )
    return f"Meet com {names} · {start:%d-%m}"


def _remember(service: RecordService, meeting: Meeting, item: dict) -> None:
    """Grava na reunião o que a chamada deixou, só quando muda (cada escrita vai pro log)."""
    meeting.call_id = item["id"]
    patch: dict[str, Any] = {}
    recording = next((r for r in item["recordings"] if r.get("url")), None)
    transcript = next((t for t in item["transcripts"] if t.get("url")), None)
    if recording and meeting.recording_url != recording["url"]:
        patch["recording_url"] = recording["url"]
    if transcript and meeting.transcript_url != transcript["url"]:
        patch["transcript_url"] = transcript["url"]
    if meeting.status == "agendada":
        patch["status"] = "realizada"
    if not meeting.link and item.get("url"):
        patch["link"] = item["url"]
    if patch:
        service.update(MEETINGS, meeting.id, patch)


# -- a página ------------------------------------------------------------------------


def _mark(item: dict) -> str:
    """Linha no topo da nota (o editor não mostra): muda quando o Google tem algo novo
    (gravação pronta, transcrição gerada), e só então a seção é reescrita."""
    recordings = sum(1 for r in item["recordings"] if r.get("file") or r.get("url"))
    transcripts = sum(1 for t in item["transcripts"] if t.get("state") in _DONE)
    return f"meet: chamada={item['id']} gravações={recordings} transcrições={transcripts}"


def _marked(front: str, mark: str) -> str:
    if _FRONT_MARK.search(front):
        return _FRONT_MARK.sub(lambda _: mark, front, count=1)
    head = front.rstrip()
    return f"{head[:-3]}{mark}\n---\n" if head.endswith("---") else f"---\n{mark}\n---\n"


def _transcribed(item: dict) -> bool:
    return any(t.get("state") in _DONE for t in item["transcripts"])


def section(item: dict, links: dict[str, str] | None = None) -> str:
    """O Markdown da seção "Chamada no Meet" (sem os marcadores). `links` leva o nome
    de cada participante que é contato à página dele, e ele vira [[link]]."""
    links = links or {}
    start = _local(item["start"])
    end = _local(item["end"]) if item.get("end") else None
    when = f"{start:%d/%m/%Y}, {start:%H:%M}"
    if end:
        when += f" às {end:%H:%M} ({item['minutes']} min)"
    lines = [HEADING, "", f"- **Quando:** {when}"]
    people = []
    for p in item["participants"]:
        name = p["display"]
        if name in links:
            name = contact_links.wikilink(links[name], name)
        people.append(f"{name} ({p['minutes']} min)" if p.get("minutes") else name)
    if people:
        lines.append(f"- **Participantes:** {', '.join(people)}")
    for recording in item["recordings"]:
        if recording.get("url"):
            lines.append(f"- **Gravação:** [abrir no Drive]({recording['url']})")
    for transcript in item["transcripts"]:
        if transcript.get("url"):
            lines.append(f"- **Transcrição:** [abrir no Google Docs]({transcript['url']})")
        elif transcript.get("state") not in _DONE:
            lines.append("- **Transcrição:** o Google ainda está gerando.")
    if item.get("url"):
        lines.append(f"- **Sala:** {item['url']}")
    for recording in item["recordings"]:
        if recording.get("file"):
            lines += ["", "```gestao", f"gravação {recording['file']}", "```"]
    spoken = [e for t in item["transcripts"] for e in t.get("entries", [])]
    if spoken:
        lines += ["", "### Transcrição", ""]
        lines += _speech(spoken, start)
        if any(t.get("truncated") for t in item["transcripts"]):
            lines += ["", "_A transcrição continua no Google Docs (aqui vão as primeiras falas)._"]
    return "\n".join(lines) + "\n"


def _speech(entries: list[dict], start: datetime) -> list[str]:
    """Falas seguidas da mesma pessoa viram um parágrafo, com o minuto em que começou."""
    out: list[str] = []
    who, said, at = None, [], ""
    for entry in entries:
        if entry["who"] != who and said:
            out += [f"**{who}** · {at}", " ".join(said), ""]
            said = []
        if not said:
            who, at = entry["who"], _clock(entry.get("start", ""), start)
        if text := entry.get("text", "").strip():
            said.append(text)
    if said:
        out += [f"**{who}** · {at}", " ".join(said), ""]
    return out


def _clock(stamp: str, start: datetime) -> str:
    if not stamp:
        return ""
    seconds = max(0, int((_local(stamp) - start).total_seconds()))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def _with_section(body: str, block: str) -> str:
    """Troca a seção pela nova; o resto da nota (o que a pessoa escreveu) fica."""
    if _SECTION.search(body):
        return _SECTION.sub(lambda _: block, body, count=1)
    return f"{body.rstrip()}\n\n{block}" if body.strip() else block


def _log(vault: Vault, base: str, path: str, item: dict) -> None:
    """Uma linha no log.md da base do projeto, como as outras fontes novas."""
    log = f"{base}/log.md"
    if not vault.resolve(log).exists():
        return
    stem = path.rpartition("/")[2].removesuffix(".md")
    line = f"- {date.today():%Y-%m-%d} · chamada do Meet guardada em [[{stem}]]"
    if item["transcripts"]:
        line += " (com transcrição)"
    vault.write(log, vault.read(log).rstrip() + "\n" + line + ".\n")
    project_base.refresh_index(vault, base)


def _local(stamp: str) -> datetime:
    return meet._local(stamp)  # noqa: SLF001 (mesma conta de fuso da tela do Meet)


# -- prévia nas notas ------------------------------------------------------------------


def player(source: str) -> str | None:
    """HTML do bloco ```gestao``` "gravação <id>": o player da gravação, ou None se o
    bloco é outra coisa (uma lista viva)."""
    found = _PLAYER.match(source)
    if not found:
        return None
    file = escape(found.group(1))
    return (
        '<div class="gestao-block meet-block">'
        f'<video class="meet-video" controls preload="metadata" '
        f'src="/api/meet/recordings/{file}/video"></video>'
        f'<a class="text-btn" href="https://drive.google.com/file/d/{file}/view" '
        'target="_blank" rel="noopener">Abrir a gravação no Drive</a>'
        "</div>"
    )
