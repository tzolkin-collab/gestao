"""Linha do tempo: o que foi feito, dia após dia, gerado do que o sistema já registra.

Fontes:
- o log de mudanças (`changes`): cada escrita guarda o retrato do registro, então dá
  para dizer o que mudou ("Status: A fazer → Concluída") sem tabela nova;
- as sessões do Claude Code nas pastas de código dos projetos (campo "Pasta do
  código"): só início, fim e duração, nunca a conversa.

Saídas:
- `Diário/AAAA-MM-DD.md`, um arquivo por dia, que só cresce;
- o `log.md` da base de cada projeto, que também só cresce;
- o `tracking.canvas` de cada projeto (JSON Canvas, abre no Obsidian), refeito sozinho;
- os dados da tela Linha do tempo e da ferramenta `linha_do_tempo` das IAs.

O que já foi escrito fica num arquivo de estado (`.gestao/linha-do-tempo.json`, no
cofre, fora da árvore de notas): nada é escrito duas vezes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS
from gestao.domain.formats import format_brl, format_date
from gestao.domain.properties import Kind
from gestao.i18n import current, original, shown, t, ui
from gestao.models import Change, Meeting, Project, Task
from gestao.models.project import family_ids
from gestao.services import project_base, project_kb, record_pages
from gestao.services.vault import Vault

_STATE = ".gestao/linha-do-tempo.json"
DIARY = "Diário"
_WEEKDAYS = ui(("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"))
_OPS = {
    "create": "criado",
    "update": "atualizado",
    "delete": "excluído",
    "restore": "restaurado",
}
_AUTHORS = {"claude": "Claude", "antigravity": "Antigravity", "meet": "Meet", "stripe": "Stripe"}


def author_label(author: str | None) -> str:
    """Quem gravou, para mostrar. Vazio: a pessoa, na própria tela."""
    if not author:
        return ""
    if author.startswith("conector-"):  # o Duet ou o claude.ai, pela nuvem
        return f"{author.removeprefix('conector-').capitalize()} ({t('conector')})"
    if author.startswith("pacote-"):  # a tela de um pacote do Marketplace
        return f"{author.removeprefix('pacote-').capitalize()} ({t('pacote')})"
    return _AUTHORS.get(author, author.capitalize())


_QUIET = {"icon", "color", "position", "series_id", "source", "external_id"}
_BULK = 5  # mais que isto do mesmo tipo no dia vira uma linha só (contas importadas)


@dataclass
class Event:
    seq: int
    at: datetime
    collection: str  # slug, ou "sessao"
    record_id: str | None
    title: str
    op: str
    changes: list[tuple[str, str, str]] = field(default_factory=list)
    project_id: str | None = None
    count: int = 1
    minutes: int = 0  # sessões: duração
    author: str | None = None  # quem gravou a última mudança do evento
    undo: int | None = None  # número da mudança que o "Desfazer" reverte, se ainda dá

    @property
    def day(self) -> date:
        return self.at.date()

    @property
    def kind(self) -> str:
        if self.collection == "sessao":
            return t("SESSÃO")
        return shown(COLLECTIONS[self.collection].singular).upper()

    def outcome(self) -> str:
        if self.collection == "sessao":
            return f"{self.title} ({_duration(self.minutes)})"
        if self.count > 1:
            label = shown(COLLECTIONS[self.collection].label).lower()
            done = _OPS.get(self.op, self.op)
            return f"{self.count} {label} {t(done) if current() != 'pt' else done + 's'}"
        status = next((c for c in self.changes if c[0] == "Status"), None)
        if status and self.op != "delete":  # criado e concluído no mesmo dia também
            suffix = f" ({t('criado')})" if self.op == "create" else ""
            return f"{self.title} → {status[2]}{suffix}"
        if self.op == "update" and self.changes:  # sem campo listado ficava "título ()"
            return f"{self.title} ({', '.join(c[0] for c in self.changes[:3])})"
        return f"{self.title} ({t(_OPS.get(self.op, self.op))})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": self.at.strftime("%H:%M"),
            "day": self.day.isoformat(),
            "collection": self.collection,
            "id": self.record_id,
            "title": self.title,
            "kind": self.kind,
            "op": self.op,
            "text": self.outcome(),
            "changes": [{"label": a, "before": b, "after": c} for a, b, c in self.changes],
            "project_id": self.project_id,
            "count": self.count,
            "author": author_label(self.author),
            "undo": self.undo,
        }


def _duration(minutes: int) -> str:
    hours, rest = divmod(max(minutes, 1), 60)
    return f"{hours}h{rest:02d}" if hours else f"{rest} min"


def _local(moment: datetime) -> datetime:
    if moment.tzinfo is None:  # SQLite guarda sem fuso: é UTC
        from datetime import UTC

        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone()


def _stored(session: Session, moment: datetime) -> datetime:
    """O mesmo instante como o banco guarda: no SQLite, UTC sem fuso (comparado como texto,
    um horário local com "-03:00" tira da consulta o que aconteceu depois das 21h)."""
    from datetime import UTC

    moment = moment.astimezone(UTC)
    return moment.replace(tzinfo=None) if session.get_bind().dialect.name == "sqlite" else moment


# -- eventos ------------------------------------------------------------------------


def _show(session: Session, prop, value: Any) -> str:
    if value in (None, "", []):
        return "vazio"
    match prop.kind:
        case Kind.SELECT | Kind.STATUS:
            option = prop.option(value)
            return option.label if option else str(value)
        case Kind.TAGS:
            labels = [(prop.option(v).label if prop.option(v) else v) for v in value]
            return ", ".join(labels) or "vazio"
        case Kind.DATE:
            try:
                return format_date(date.fromisoformat(str(value)[:10]))
            except ValueError:
                return str(value)
        case Kind.MONEY:
            return format_brl(int(value or 0))
        case Kind.RELATION:
            target = COLLECTIONS.get(prop.target or "")
            record = session.get(target.model, value) if target else None
            return str(record) if record is not None else t("outro registro")
        case Kind.RELATIONS:
            # Vários registros ligados (os projetos de um contato): os nomes, não os ids.
            target = COLLECTIONS.get(prop.target or "")
            ids = value if isinstance(value, list) else [value]
            names = [
                str(record)
                for record in (session.get(target.model, i) for i in ids if target)
                if record is not None
            ]
            if not names:
                return t("outro registro")
            extra = t(" e mais {n}", n=len(names) - 3) if len(names) > 3 else ""
            return ", ".join(names[:3]) + extra
        case Kind.LONG_TEXT:
            return t("texto novo")
    text = " ".join(str(value).split())
    if text.startswith(("http://", "https://")):
        # Um endereço inteiro (a transcrição no Google Docs) ocupava três linhas do item.
        host = urlsplit(text).netloc.removeprefix("www.")
        return t("link de {site}", site=host) if host else "link"
    return text if len(text) <= 60 else text[:57] + "…"


def _diff(session: Session, slug: str, before: dict, after: dict) -> list[tuple[str, str, str]]:
    out = []
    for prop in COLLECTIONS[slug].properties:
        if not prop.editable or prop.name in _QUIET or prop.kind is Kind.ICON:
            continue
        old, new = before.get(prop.name), after.get(prop.name)
        if old == new or (old in (None, "", []) and new in (None, "", [])):
            continue
        out.append((shown(prop.label), _show(session, prop, old), _show(session, prop, new)))
    return out


def _title(slug: str, payload: dict) -> str:
    collection = COLLECTIONS[slug]
    return str(payload.get(collection.title.name) or "").strip() or t("Sem título")


def _project_of(slug: str, payload: dict) -> str | None:
    return payload.get("id") if slug == "projetos" else payload.get("project_id")


def events_from(session: Session, changes: list[Change]) -> list[Event]:
    """Transforma linhas do log em eventos legíveis, juntando o que é do mesmo
    registro no mesmo dia e as levas grandes (contas fixas importadas)."""
    if not changes:
        return []
    ids = {c.entity_id for c in changes}
    first = min(c.seq for c in changes)
    previous: dict[str, dict] = {}
    for old in session.scalars(
        select(Change).where(Change.entity_id.in_(ids), Change.seq < first).order_by(Change.seq)
    ):
        previous[old.entity_id] = old.payload or {}

    events: list[Event] = []
    last: dict[tuple[str, date], Event] = {}
    for change in sorted(changes, key=lambda c: c.seq):
        slug = change.entity
        if slug not in COLLECTIONS:
            continue
        payload = change.payload or {}
        before = previous.get(change.entity_id, {})
        previous[change.entity_id] = payload
        at = _local(change.created_at)
        diff = _diff(session, slug, before, payload) if change.op == "update" else []
        if change.op == "update" and not diff:
            continue
        key = (change.entity_id, at.date())
        same = last.get(key)
        if same is not None and same.op in ("update", "create") and change.op == "update":
            merged = {label: (b, a) for label, b, a in same.changes}
            for label, b, a in diff:
                merged[label] = (merged.get(label, (b, a))[0], a)
            same.changes = [(k, b, a) for k, (b, a) in merged.items() if b != a]
            same.seq, same.title = change.seq, _title(slug, payload)
            same.project_id = _project_of(slug, payload) or same.project_id
            same.author = change.author
            continue
        event = Event(
            change.seq,
            at,
            slug,
            change.entity_id,
            _title(slug, payload),
            change.op,
            diff,
            _project_of(slug, payload),
            author=change.author,
        )
        events.append(event)
        last[key] = event
    return _collapse(events)


def _collapse(events: list[Event]) -> list[Event]:
    groups: dict[tuple[date, str, str], list[Event]] = {}
    for event in events:
        groups.setdefault((event.day, event.collection, event.op), []).append(event)
    out = []
    for (_, slug, op), items in groups.items():
        if len(items) > _BULK and slug == "lancamentos":
            head = items[-1]
            out.append(
                Event(head.seq, items[0].at, slug, None, "", op, count=len(items), project_id=None)
            )
        else:
            out += items
    return sorted(out, key=lambda e: (e.at, e.seq))


def events(session: Session, start: date, end: date, project_id: str | None = None) -> list[Event]:
    since = _stored(session, datetime.combine(start, datetime.min.time()).astimezone())
    until = _stored(
        session, datetime.combine(end + timedelta(days=1), datetime.min.time()).astimezone()
    )
    rows = list(
        session.scalars(
            select(Change)
            .where(Change.created_at >= since, Change.created_at < until)
            .order_by(Change.seq)
        )
    )
    found = events_from(session, rows)
    found += sessions(session, start, end)
    found = [e for e in found if start <= e.day <= end]
    if project_id:
        family = set(family_ids(session, project_id))
        found = [e for e in found if e.project_id in family or e.record_id in family]
    return sorted(found, key=lambda e: (e.at, e.seq))


# -- sessões do Claude Code ---------------------------------------------------------


def _session_folder(code: Path) -> Path:
    return Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(code))


def _stamp(line: str) -> datetime | None:
    try:
        value = json.loads(line).get("timestamp")
    except (ValueError, AttributeError):
        return None
    if not value:
        return None
    try:
        return _local(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _bounds(file: Path) -> tuple[datetime, datetime] | None:
    """Primeiro e último horário de uma sessão, lendo só o começo e o fim do arquivo."""
    try:
        with file.open("rb") as handle:
            head = handle.read(64_000).decode("utf-8", "replace").splitlines()
            handle.seek(max(file.stat().st_size - 64_000, 0))
            tail = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    first = next((s for s in map(_stamp, head) if s), None)
    last = next((s for s in map(_stamp, reversed(tail)) if s), None)
    return (first, last) if first and last else None


def sessions(session: Session, start: date, end: date) -> list[Event]:
    out = []
    since = datetime.combine(start, datetime.min.time()).timestamp()
    for project in project_kb.with_base(session):
        code = project_kb.code_folder(project)
        folder = _session_folder(code) if code else None
        if folder is None or not folder.is_dir():
            continue
        for file in folder.glob("*.jsonl"):
            try:
                if file.stat().st_mtime < since:
                    continue
            except OSError:
                continue
            bounds = _bounds(file)
            if not bounds or not (start <= bounds[0].date() <= end):
                continue
            minutes = int((bounds[1] - bounds[0]).total_seconds() // 60)
            out.append(
                Event(
                    0,
                    bounds[0],
                    "sessao",
                    file.stem,
                    f"Claude Code em {code.name}",
                    "create",
                    project_id=project.id,
                    minutes=minutes,
                )
            )
    return out


# -- diário e log dos projetos ------------------------------------------------------


def _state(vault: Vault) -> dict[str, Any]:
    path = vault.root / _STATE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seq": 0, "sessions": []}


def _save_state(vault: Vault, state: dict[str, Any]) -> None:
    path = vault.root / _STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _link(pages: dict[tuple[str, str], str], slug: str, record_id: str | None, title: str) -> str:
    path = pages.get((slug, record_id or ""))
    return f"[[{path.rsplit('/', 1)[-1].removesuffix('.md')}]]" if path else title


def _diary_entry(event: Event, pages: dict, projects: dict[str, str]) -> list[str]:
    lines = [f"## {event.at:%H:%M} · [{event.kind}] {event.outcome()}"]
    if event.collection == "sessao":
        name = projects.get(event.project_id or "")
        if name:
            lines.append(f"- Projeto: {_link(pages, 'projetos', event.project_id, name)}")
        lines.append(f"- Duração: {_duration(event.minutes)}")
        return lines
    if event.record_id:
        refs = [_link(pages, event.collection, event.record_id, event.title)]
        if event.project_id and event.project_id != event.record_id:
            name = projects.get(event.project_id)
            if name:
                refs.append(_link(pages, "projetos", event.project_id, name))
        lines.append(f"- Registros: {', '.join(refs)}")
    if event.author:
        lines.append(f"- Autor: {author_label(event.author)}")
    lines += [f"- {label}: {before} → {after}" for label, before, after in event.changes[:8]]
    return lines


def _diary_head(day: date) -> str:
    return (
        f"---\ndia: {day.isoformat()}\n---\n\n"
        f"# {day:%d/%m/%Y} ({_WEEKDAYS[day.weekday()]})\n\n"
        "Gerado pela Gestão a partir do que mudou no sistema. Só cresce: o que entra não é "
        "reescrito.\n"
    )


def _append(vault: Vault, path: str, head: str, blocks: list[list[str]]) -> None:
    target = vault.resolve(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_text(head, encoding="utf-8")
    text = "\n\n".join("\n".join(block) for block in blocks)
    current = target.read_text(encoding="utf-8")
    joiner = "\n" if current.endswith("\n") else "\n\n"
    with target.open("a", encoding="utf-8") as file:
        file.write(joiner + text + "\n")


@original()
def sync(session: Session, vault: Vault, today: date | None = None) -> dict[str, int]:
    """Escreve no diário e nos logs dos projetos o que ainda não foi escrito, e refaz o
    `tracking.canvas` e o `index.md` de cada projeto. Pode rodar quantas vezes quiser."""
    today = today or date.today()
    state = _state(vault)
    rows = list(
        session.scalars(select(Change).where(Change.seq > state.get("seq", 0)).order_by(Change.seq))
    )
    found = events_from(session, rows)
    seen = set(state.get("sessions", []))
    # Sessões entram quando terminam (sem mexer há 30 min), uma vez só.
    fresh = [
        s
        for s in sessions(session, today - timedelta(days=7), today)
        if s.record_id not in seen and datetime.now().astimezone() - s.at > timedelta(minutes=30)
    ]
    found = sorted(found + fresh, key=lambda e: (e.at, e.seq))
    pages = record_pages.page_index(vault)
    projects = {
        p.id: str(p) for p in session.scalars(select(Project).where(Project.deleted_at.is_(None)))
    }

    by_day: dict[date, list[list[str]]] = {}
    by_project: dict[str, list[str]] = {}
    for event in found:
        by_day.setdefault(event.day, []).append(_diary_entry(event, pages, projects))
        if event.project_id and event.project_id in projects:
            kind = "sessao" if event.collection == "sessao" else event.collection
            by_project.setdefault(event.project_id, []).append(
                f"## [{event.at:%Y-%m-%d %H:%M}] {kind} | {event.outcome()}"
            )
    for day, blocks in sorted(by_day.items()):
        _append(vault, f"{DIARY}/{day.isoformat()}", _diary_head(day), blocks)
    for project_id, lines in by_project.items():
        if folder := record_pages.project_folder(vault, project_id, pages):
            project_base.append_log(vault, folder, lines)

    canvases = 0
    for project_id in projects:
        if folder := record_pages.project_folder(vault, project_id, pages):
            project_base.refresh_index(vault, folder)
            data = view(session, vault, today - timedelta(days=30), today, project_id, pages)
            canvases += write_canvas(vault, f"{folder}/tracking.canvas", data, pages)

    state["seq"] = max([state.get("seq", 0), *(c.seq for c in rows)])
    state["sessions"] = sorted(seen | {s.record_id for s in fresh if s.record_id})[-500:]
    _save_state(vault, state)
    return {"events": len(found), "days": len(by_day), "canvases": canvases}


# -- dados da tela e do canvas ------------------------------------------------------


def view(
    session: Session,
    vault: Vault,
    start: date,
    end: date,
    project_id: str | None = None,
    pages: dict | None = None,
    ahead: int = 14,
) -> dict[str, Any]:
    """Dias (com os eventos) e os registros que cada dia tocou; à direita de hoje, o que
    vem (tarefas pelo prazo e reuniões marcadas)."""
    pages = record_pages.page_index(vault) if pages is None else pages
    today = date.today()
    found = events(session, start, end, project_id)
    _mark_undoable(session, found)
    days: dict[str, dict[str, Any]] = {}
    current = start
    while current <= end:
        days[current.isoformat()] = _day(current, today)
        current += timedelta(days=1)
    nodes: dict[str, dict[str, Any]] = {}
    kept = _preload(session, found)  # noqa: F841 — segura os registros na sessão
    for event in found:
        bucket = days.setdefault(event.day.isoformat(), _day(event.day, today))
        bucket["events"].append(event.to_dict())
        if event.record_id and event.collection in COLLECTIONS:
            _touch(nodes, session, pages, event.collection, event.record_id, event.day)
        if event.project_id and event.project_id != event.record_id:
            _touch(nodes, session, pages, "projetos", event.project_id, event.day)

    if end >= today:
        horizon = today + timedelta(days=ahead)
        tasks = select(Task).where(
            Task.deleted_at.is_(None),
            Task.status != "concluida",
            Task.due_on > today,
            Task.due_on <= horizon,
        )
        meetings = select(Meeting).where(
            Meeting.deleted_at.is_(None), Meeting.day > today, Meeting.day <= horizon
        )
        if project_id:
            family = family_ids(session, project_id)
            tasks = tasks.where(Task.project_id.in_(family))
            meetings = meetings.where(Meeting.project_id.in_(family))
        for slug, rows, when in (
            ("tarefas", session.scalars(tasks), "due_on"),
            ("reunioes", session.scalars(meetings), "day"),
        ):
            for record in rows:
                day = getattr(record, when)
                bucket = days.setdefault(day.isoformat(), _day(day, today))
                bucket["upcoming"].append(
                    {"collection": slug, "id": record.id, "title": str(record)}
                )
                _touch(nodes, session, pages, slug, record.id, day)

    ordered = [days[k] for k in sorted(days)]
    # Dias vazios no passado não ocupam espaço na tela (hoje sempre aparece).
    ordered = [d for d in ordered if d["events"] or d["upcoming"] or d["today"]]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "today": today.isoformat(),
        "project_id": project_id,
        "days": ordered,
        "nodes": sorted(nodes.values(), key=lambda n: (n["days"][0], n["collection"], n["title"])),
    }


def _preload(session: Session, found: list[Event]) -> list[Any]:
    """Os registros que os eventos citam, uma consulta por coleção em vez de uma por
    registro. A sessão só lembra deles enquanto alguém os segura: guarde o retorno."""
    wanted: dict[str, set[str]] = {}
    for event in found:
        if event.record_id and event.collection in COLLECTIONS:
            wanted.setdefault(event.collection, set()).add(event.record_id)
        if event.project_id:
            wanted.setdefault("projetos", set()).add(event.project_id)
    kept: list[Any] = []
    for slug, ids in wanted.items():
        model = COLLECTIONS[slug].model
        listed = sorted(ids)
        for at in range(0, len(listed), 500):  # o SQLite limita as variáveis por consulta
            part = listed[at : at + 500]
            kept += session.scalars(select(model).where(model.id.in_(part))).all()
    return kept


def _mark_undoable(session: Session, found: list[Event]) -> None:
    """Só a última mudança de cada registro pode ser desfeita (ver `writes.undo`)."""
    ids = {e.record_id for e in found if e.record_id and e.collection in COLLECTIONS}
    if not ids:
        return
    latest = dict(
        session.execute(
            select(Change.entity_id, func.max(Change.seq))
            .where(Change.entity_id.in_(ids))
            .group_by(Change.entity_id)
        ).all()
    )
    for event in found:
        if event.count == 1 and event.record_id and latest.get(event.record_id) == event.seq:
            event.undo = event.seq


def _day(day: date, today: date) -> dict[str, Any]:
    return {
        "date": day.isoformat(),
        "label": f"{day:%d/%m}",
        "weekday": _WEEKDAYS[day.weekday()],
        "today": day == today,
        "future": day > today,
        "diary": f"{DIARY}/{day.isoformat()}.md",
        "events": [],
        "upcoming": [],
    }


def _touch(nodes, session, pages, slug: str, record_id: str, day: date) -> None:
    key = f"{slug}:{record_id}"
    node = nodes.get(key)
    if node is None:
        collection = COLLECTIONS[slug]
        record = session.get(collection.model, record_id)
        if record is None:
            return
        status = record_pages._status(collection, record)  # noqa: SLF001
        node = nodes[key] = {
            "key": key,
            "collection": slug,
            "singular": collection.singular,
            "id": record_id,
            "title": record_pages.title_of(collection, record),
            "status": status,
            "deleted": record.deleted_at is not None,
            "page": pages.get((slug, record_id)),
            "days": [],
        }
    iso = day.isoformat()
    if iso not in node["days"]:
        node["days"].append(iso)
        node["days"].sort()


# Paleta do JSON Canvas (1 vermelho, 2 laranja, 3 amarelo, 4 verde, 5 ciano, 6 roxo).
_CANVAS_COLOR = {"projetos": "6", "tarefas": "4", "reunioes": "5", "contatos": "2", "metas": "3"}


def canvas(data: dict[str, Any], pages: dict) -> dict[str, Any]:
    """A linha do tempo como JSON Canvas: dias numa faixa horizontal, registros abaixo,
    ligados aos dias que os tocaram (o layout do tracking.canvas das bases Karpathy)."""
    width, gap = 380, 80
    nodes, edges = [], []
    column = {}
    for i, day in enumerate(data["days"]):
        x = i * (width + gap)
        column[day["date"]] = x
        lines = [f"## 📅 {day['label']} · {day['weekday']}" + (" · hoje" if day["today"] else "")]
        lines += [f"- {e['at']} [{e['kind']}] {e['text']}" for e in day["events"][:12]]
        if len(day["events"]) > 12:
            lines.append(f"- … e mais {len(day['events']) - 12}")
        lines += [f"- ⏳ {u['title']}" for u in day["upcoming"][:8]]
        if len(lines) == 1:
            lines.append("Nada registrado.")
        nodes.append(
            {
                "id": f"dia-{day['date']}",
                "type": "text",
                "text": "\n".join(lines),
                "x": x,
                "y": -40 - 24 * min(len(lines), 14),
                "width": width,
                "height": 70 + 24 * min(len(lines), 14),
                **({"color": "4"} if day["today"] else {"color": "6"} if day["future"] else {}),
            }
        )
    stack: dict[str, int] = {}
    for node in data["nodes"]:
        first = node["days"][0]
        if first not in column:
            continue
        y = 80 + stack.get(first, 0)
        stack[first] = stack.get(first, 0) + 120
        base = {"id": node["key"].replace(":", "-"), "x": column[first], "y": y}
        size = {"width": width, "height": 100}
        color = (
            {"color": _CANVAS_COLOR[node["collection"]]}
            if node["collection"] in _CANVAS_COLOR
            else {}
        )
        if node["page"]:
            nodes.append({**base, "type": "file", "file": node["page"], **size, **color})
        else:
            status = f" · {node['status']['label']}" if node["status"] else ""
            text = f"**{node['title']}**\n{node['singular']}{status}"
            nodes.append({**base, "type": "text", "text": text, **size, **color})
        for day in node["days"]:
            if day in column:
                edges.append(
                    {
                        "id": f"e-{base['id']}-{day}",
                        "fromNode": f"dia-{day}",
                        "fromSide": "bottom",
                        "toNode": base["id"],
                        "toSide": "top",
                    }
                )
    days = data["days"]
    for a, b in zip(days, days[1:], strict=False):
        edges.append(
            {
                "id": f"seq-{a['date']}",
                "fromNode": f"dia-{a['date']}",
                "fromSide": "right",
                "toNode": f"dia-{b['date']}",
                "toSide": "left",
            }
        )
    return {"nodes": nodes, "edges": edges}


def write_canvas(vault: Vault, path: str, data: dict[str, Any], pages: dict) -> int:
    """Grava o .canvas se mudou. Devolve 1 se gravou."""
    text = json.dumps(canvas(data, pages), ensure_ascii=False, indent=1)
    target = vault.root / path
    if target.exists() and target.read_text(encoding="utf-8") == text:
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return 1


def text(session: Session, start: date, end: date, project_id: str | None = None) -> str:
    """Para as IAs: a linha do tempo em Markdown curto."""
    found = events(session, start, end, project_id)
    if not found:
        return "Nada registrado nesse período."
    out, current = [], None
    for event in found:
        if event.day != current:
            current = event.day
            out.append(f"\n### {current:%d/%m/%Y} ({_WEEKDAYS[current.weekday()]})")
        by = f" · por {author_label(event.author)}" if event.author else ""
        out.append(f"- {event.at:%H:%M} [{event.kind}] {event.outcome()}{by}")
        out += [f"  - {label}: {before} → {after}" for label, before, after in event.changes[:4]]
    return "\n".join(out).strip()
