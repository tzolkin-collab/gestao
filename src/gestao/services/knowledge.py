"""O que os agentes sabem da empresa: índice de busca, contexto e panorama.

Tudo aqui só lê. O índice (FTS5) fica num arquivo próprio, descartável: é refeito
sozinho quando um registro ou uma nota muda, e apagá-lo não perde nada.
As respostas saem em Markdown curto, para caber no contexto de um agente.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.domain.formats import format_brl, format_date
from gestao.domain.properties import Kind, read_cell
from gestao.models import Change, Contact, Meeting, Project, Record, Task
from gestao.models.project import family_ids
from gestao.services import finance, project_kb, record_pages
from gestao.services.vault import Vault

_SKIP = (Kind.ICON,)
_SKIP_NAMES = {"color"}  # cor de etiqueta: só serve à tela
_SCHEMA = 3  # 3: índice incremental (carimbo por documento)


class KnowledgeError(LookupError):
    pass


# -- texto de um registro ------------------------------------------------------


def fields(collection: Collection, record: Record) -> list[tuple[str, str]]:
    """Campos preenchidos, com rótulo e valor legível. Anotações ficam por último."""
    found, notes = [], []
    for prop in collection.properties:
        if prop.kind in _SKIP or prop.kind is Kind.TITLE or prop.name in _SKIP_NAMES:
            continue
        cell = read_cell(record, prop)
        if not cell.text:
            continue
        (notes if prop.kind is Kind.LONG_TEXT else found).append((prop.label, cell.text))
    return found + notes


def describe(collection: Collection, record: Record) -> str:
    title = read_cell(record, collection.title).text or "Sem título"
    lines = [f"### {title}", f"- {collection.singular.capitalize()} · id `{record.id}`"]
    for label, value in fields(collection, record):
        if "\n" in value or len(value) > 120:
            lines.append(f"- {label}:\n\n{_indent(value)}\n")
        else:
            lines.append(f"- {label}: {value}")
    return "\n".join(lines)


def line(collection: Collection, record: Record, keys: tuple[str, ...] = ()) -> str:
    """Uma linha por registro, para listas: título, campos pedidos e o id."""
    title = read_cell(record, collection.title).text or "Sem título"
    parts = []
    for name in keys:
        try:
            text = read_cell(record, collection.prop(name)).text
        except KeyError:
            continue
        if text:
            parts.append(text)
    meta = f" — {' · '.join(parts)}" if parts else ""
    return f"- {title}{meta} (`{collection.slug}:{record.id}`)"


def _indent(text: str) -> str:
    return "\n".join(f"  > {row}" if row else "  >" for row in text.strip().splitlines())


# -- índice --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hit:
    kind: str  # registro | nota
    ref: str  # "tarefas:<id>" ou o caminho da nota
    title: str
    where: str  # coleção ou pasta
    snippet: str
    updated: str


class Index:
    def __init__(self, path: Path, session: Session, vault: Vault) -> None:
        self.path, self.session, self.vault = path, session, vault

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        return db

    def _stamps(self) -> dict[str, str]:
        """O carimbo de cada documento (data da última mudança), sem ler conteúdo: o
        banco só devolve id e data, e as notas vêm com data e tamanho da varredura."""
        stamps: dict[str, str] = {}
        for collection in COLLECTIONS.values():
            model = collection.model
            rows = self.session.execute(
                select(model.id, model.updated_at).where(model.deleted_at.is_(None))
            )
            for record_id, updated in rows:
                stamps[f"r|{collection.slug}:{record_id}"] = str(updated)
        for note in self.vault.notes():
            if not note.path.startswith("Chats/"):  # conversas do chat têm o próprio histórico
                stamps[f"n|{note.path}"] = f"{note.modified.timestamp()}:{note.size}"
        for project in project_kb.with_base(self.session):
            for page in project_kb.pages(project):
                stamps[f"b|{page.path}"] = f"{page.modified.timestamp()}|{project.id}"
        return stamps

    def refresh(self, force: bool = False) -> bool:
        """Põe o índice em dia, mexendo só no que mudou: documento novo ou alterado é
        relido, o que sumiu sai. Do zero só na primeira vez ou quando o formato muda.
        Devolve se mudou algo."""
        stamps = self._stamps()
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS stamps (key TEXT PRIMARY KEY, stamp TEXT)")
            row = db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            fresh = force or not row or row[0] != str(_SCHEMA)
            if fresh:
                db.execute("DROP TABLE IF EXISTS docs")
                db.execute("DELETE FROM stamps")
                db.execute(
                    "CREATE VIRTUAL TABLE docs USING fts5(kind UNINDEXED, ref UNINDEXED, "
                    "title, body, project, where_ UNINDEXED, updated UNINDEXED, "
                    "tokenize = 'unicode61 remove_diacritics 2')"
                )
                db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(_SCHEMA),))
            stored = dict(db.execute("SELECT key, stamp FROM stamps"))
            changed = {k for k, v in stamps.items() if stored.get(k) != v}
            gone = set(stored) - set(stamps)
            if not changed and not gone:
                return False
            refs = [k.split("|", 1)[1] for k in changed | gone]
            for start in range(0, len(refs), 500):
                chunk = refs[start : start + 500]
                marks = ",".join("?" * len(chunk))
                db.execute(f"DELETE FROM docs WHERE ref IN ({marks})", chunk)  # noqa: S608
            db.executemany(
                "INSERT INTO docs VALUES (?, ?, ?, ?, ?, ?, ?)", list(self._documents(changed))
            )
            db.executemany("DELETE FROM stamps WHERE key = ?", [(k,) for k in gone])
            db.executemany(
                "INSERT OR REPLACE INTO stamps VALUES (?, ?)", [(k, stamps[k]) for k in changed]
            )
        return True

    def backlinks(self, path: str) -> list[str]:
        """Notas que ligam para esta, pelo índice: só as que citam o nome são lidas
        (do próprio índice) para conferir o [[link]]."""
        self.refresh()
        stem = Path(path).stem
        words = _match(stem)
        if not words:
            return []
        with self._connect() as db:
            try:
                rows = db.execute(
                    "SELECT ref, title, body FROM docs WHERE kind = 'nota' AND docs MATCH ?",
                    [words],
                ).fetchall()
            except sqlite3.OperationalError:
                return []
        lower = stem.lower()
        return sorted(
            title
            for ref, title, body in rows
            if ref != path and any(link.lower() == lower for link in self.vault.links(body))
        )

    def _documents(self, wanted: set[str]):
        by_slug: dict[str, list[str]] = {}
        for key in wanted:
            kind, _, ref = key.partition("|")
            if kind == "r":
                slug, _, record_id = ref.partition(":")
                by_slug.setdefault(slug, []).append(record_id)
        for collection in COLLECTIONS.values():
            ids = by_slug.get(collection.slug)
            if not ids:
                continue
            for record in self.session.scalars(
                select(collection.model).where(collection.model.id.in_(ids))
            ).unique():
                title = read_cell(record, collection.title).text or "Sem título"
                body = "\n".join(f"{label}: {value}" for label, value in fields(collection, record))
                project = getattr(record, "project", None)
                if collection.slug == "projetos":
                    project = record
                yield (
                    "registro",
                    f"{collection.slug}:{record.id}",
                    title,
                    body,
                    str(project) if project else "",
                    collection.label,
                    record.updated_at.isoformat() if record.updated_at else "",
                )
        for note in self.vault.notes():
            if f"n|{note.path}" not in wanted:
                continue
            try:
                text = self.vault.read(note.path)
            except (OSError, ValueError):
                continue
            yield (
                "nota",
                note.path,
                note.title,
                text,
                "",
                note.folder or "Cofre",
                note.modified.isoformat(),
            )
        # A base que mora junto do código de cada projeto (só leitura).
        for project in project_kb.with_base(self.session):
            for page in project_kb.pages(project):
                if f"b|{page.path}" not in wanted:
                    continue
                try:
                    text = page.path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                yield (
                    "base",
                    str(page.path),
                    page.title,
                    text,
                    str(project),
                    f"Base do código · {project}",
                    page.modified.isoformat(),
                )

    def search(self, query: str, limit: int = 15, kind: str = "") -> list[Hit]:
        match = _match(query)
        if not match:
            return []
        self.refresh()
        sql = (
            "SELECT kind, ref, title, where_, snippet(docs, 3, '**', '**', ' … ', 18), updated "
            "FROM docs WHERE docs MATCH ?"
        )
        args: list[Any] = [match]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY bm25(docs, 0, 0, 8.0, 1.0, 3.0) LIMIT ?"
        args.append(limit)
        with self._connect() as db:
            try:
                rows = db.execute(sql, args).fetchall()
            except sqlite3.OperationalError:
                return []
        return [Hit(*row) for row in rows]


def _match(query: str) -> str:
    """Texto livre em consulta FTS5: cada palavra com prefixo, todas obrigatórias."""
    words = re.findall(r"[\wÀ-ÿ]+", query.lower())
    return " ".join(f'"{w}"*' for w in words if len(w) > 1)


# -- ferramentas de leitura ----------------------------------------------------


def collection_of(name: str) -> Collection:
    key = name.strip().lower()
    for collection in COLLECTIONS.values():
        if key in (collection.slug, collection.label.lower(), collection.singular.lower()):
            return collection
    options = ", ".join(COLLECTIONS)
    raise KnowledgeError(f"Coleção “{name}” não existe. Use uma destas: {options}.")


def find_record(session: Session, collection: Collection, key: str) -> Record:
    """Por id ou pelo título (exato primeiro, depois contém)."""
    key = key.strip()
    if ":" in key and key.split(":", 1)[0] in COLLECTIONS:
        key = key.split(":", 1)[1]
    record = session.get(collection.model, key)
    if record is not None and record.deleted_at is None:
        return record
    title = getattr(collection.model, collection.title.name)
    alive = collection.model.deleted_at.is_(None)
    exact = session.scalars(
        select(collection.model).where(alive, func.lower(title) == key.lower())
    ).first()
    if exact:
        return exact
    partial = session.scalars(select(collection.model).where(alive, title.icontains(key))).all()
    if len(partial) == 1:
        return partial[0]
    if partial:
        names = "; ".join(str(r) for r in partial[:8])
        raise KnowledgeError(
            f"Mais de um {collection.singular} bate com “{key}”: {names}. Use o id."
        )
    raise KnowledgeError(f"Nenhum {collection.singular} encontrado para “{key}”.")


def search_text(index: Index, query: str, kind: str = "", limit: int = 15) -> str:
    # Contas que se repetem têm um registro por mês: mostra o primeiro e conta os outros.
    groups: dict[tuple[str, str], list[Hit]] = {}
    for hit in index.search(query, limit=limit * 4, kind=kind):
        groups.setdefault((hit.title, hit.where), []).append(hit)
    hits = list(groups.values())[:limit]
    if not hits:
        return f"Nada encontrado para “{query}”."
    rows = [f"{len(hits)} resultado(s) para “{query}”:"]
    for group in hits:
        hit = group[0]
        snippet = " ".join(hit.snippet.split())
        more = f" (+{len(group) - 1} com o mesmo título)" if len(group) > 1 else ""
        rows.append(f"- **{hit.title}** · {hit.where} · `{hit.ref}`{more}\n  {snippet}")
    return "\n".join(rows)


_LIST_KEYS = {
    "tarefas": ("status", "priority", "assignee", "due_on", "project_id"),
    "lancamentos": ("kind", "amount_cents", "status", "due_on", "project_id"),
    "projetos": ("status", "client", "contract_value_cents", "outstanding_cents"),
    "metas": ("status", "area", "target_on"),
    "contatos": ("role", "project_ids"),
    "reunioes": ("day", "time", "status", "project_id"),
}


def _keys(collection: Collection) -> tuple[str, ...]:
    """Os campos que a lista mostra por linha; num pacote, os cinco primeiros."""
    if collection.package:
        skip = (Kind.TITLE, Kind.ICON, Kind.LONG_TEXT)
        return tuple(p.name for p in collection.properties if p.kind not in skip)[:5]
    return _LIST_KEYS.get(collection.slug, ())


def list_text(
    session: Session,
    collection: Collection,
    *,
    status: str = "",
    project: str = "",
    text: str = "",
    open_only: bool = False,
    limit: int = 30,
) -> str:
    model = collection.model
    statement = select(model).where(model.deleted_at.is_(None))
    if status:
        prop = next((p for p in collection.properties if p.kind is Kind.STATUS), None)
        if prop is None:
            raise KnowledgeError(f"{collection.label} não têm status.")
        value = next(
            (o.value for o in prop.choices if status.lower() in (o.value, o.label.lower())), status
        )
        statement = statement.where(getattr(model, prop.name) == value)
    if open_only and collection.done:
        for name, value in collection.done.items():
            statement = statement.where(getattr(model, name).is_distinct_from(value))
    if project:
        if not hasattr(model, "project_id"):
            raise KnowledgeError(f"{collection.label} não têm projeto.")
        target = find_record(session, COLLECTIONS["projetos"], project)
        statement = statement.where(model.project_id.in_(family_ids(session, target.id)))
    if text:
        statement = statement.where(getattr(model, collection.title.name).icontains(text))
    if collection.date_field:
        column = getattr(model, collection.date_field)
        statement = statement.order_by(column.is_(None), column)
    rows = list(session.scalars(statement.limit(limit + 1)).unique())
    if not rows:
        return f"Nenhum registro em {collection.label} com esses filtros."
    more = len(rows) > limit
    body = [line(collection, r, _keys(collection)) for r in rows[:limit]]
    head = f"{collection.label} ({len(body)}{'+' if more else ''}):"
    return "\n".join([head, *body] + (["… há mais; filtre ou aumente o limite."] if more else []))


def open_tasks(session: Session, project_id: str | None = None) -> list[Task]:
    statement = select(Task).where(Task.deleted_at.is_(None), Task.status != "concluida")
    if project_id:
        statement = statement.where(Task.project_id.in_(family_ids(session, project_id)))
    return list(session.scalars(statement.order_by(Task.due_on.is_(None), Task.due_on)))


def recent_changes(session: Session, ids: set[str], days: int = 7) -> list[Change]:
    if not ids:
        return []
    since = datetime.now().astimezone() - timedelta(days=days)
    return list(
        session.scalars(
            select(Change)
            .where(Change.entity_id.in_(ids), Change.created_at >= since)
            .order_by(Change.created_at.desc())
            .limit(25)
        )
    )


_OPS = {"create": "criado", "update": "alterado", "delete": "excluído"}


def _local(moment: datetime) -> datetime:
    """A hora da mudança no relógio daqui: o SQLite guarda sem fuso, e é UTC."""
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone()


def _changes_text(changes: list[Change]) -> list[str]:
    seen, rows = set(), []
    for change in changes:
        key = (change.entity_id, change.op, change.created_at.date())
        if key in seen:
            continue
        seen.add(key)
        payload = change.payload or {}
        name = payload.get("title") or payload.get("name") or payload.get("description")
        name = name or "sem título"
        when = _local(change.created_at).strftime("%d/%m %H:%M")
        rows.append(f"- {when} · {change.entity} “{name}” {_OPS.get(change.op, change.op)}")
    return rows


def context_text(session: Session, index: Index, name: str, today: date) -> str:
    """Resumo de um projeto, de um contato ou de um assunto qualquer."""
    for slug in ("projetos", "contatos"):
        try:
            record = find_record(session, COLLECTIONS[slug], name)
        except KnowledgeError:
            continue
        if isinstance(record, Project):
            return _project_context(session, index, record, today)
        return _contact_context(session, index, record)
    hits = search_text(index, name, limit=12)
    return (
        f"“{name}” não é um projeto nem um contato. O que o sistema tem sobre o assunto:\n\n{hits}"
    )


def _page_section(index: Index, slug: str, record_id: str, limit: int = 3000) -> list[str]:
    """O texto da página do registro no cofre (onde ficam decisões e histórico)."""
    found = record_pages.page_body(index.vault, slug, record_id)
    if not found or not found[1]:
        return []
    text = found[1] if len(found[1]) <= limit else found[1][:limit] + "\n…"
    return [f"\n## Página (`{found[0]}`)\n", text]


def _project_context(session: Session, index: Index, project: Project, today: date) -> str:
    projects = COLLECTIONS["projetos"]
    out = [f"# Contexto: {project}", describe(projects, project)]
    if len(project.path) > 1:
        chain = " › ".join(str(p) for p in project.path)
        out.append(f"- Subprojeto de: {chain} (`projetos:{project.parent_id}`)")
    out += _page_section(index, "projetos", project.id)

    money = finance.overview(session, today, project_id=project.id)
    receivable = [
        t for t in project.transactions if t.deleted_at is None and t.status == "pendente"
    ]
    out.append(
        "\n## Financeiro\n"
        f"- Contratado {format_brl(project.contract_value_cents)}, recebido "
        f"{format_brl(project.received_cents)}, a receber {format_brl(project.outstanding_cents)}."
    )
    if children := project.subprojects:
        out.append(
            f"- Com os subprojetos: contratado {format_brl(project.total_contract_cents)}, "
            f"recebido {format_brl(project.total_received_cents)}, "
            f"a receber {format_brl(project.total_outstanding_cents)}."
        )
    if money.receivable.overdue_count:
        out.append(
            f"- Atrasado: {money.receivable.overdue_count} recebimento(s), "
            f"{format_brl(money.receivable.overdue_cents)}."
        )
    for t in sorted(receivable, key=lambda t: t.due_on or date.max)[:6]:
        when = format_date(t.due_on) or "sem data"
        out.append(
            f"- Pendente: {t.description} · {format_brl(t.amount_cents)} · {when} ({t.kind})"
        )
    if children:
        out.append(f"\n## Subprojetos ({len(children)})")
        out += [line(projects, c, ("status", "client", "total_contract_cents")) for c in children]

    tasks = open_tasks(session, project.id)
    out.append(f"\n## Tarefas abertas ({len(tasks)})")
    keys = _LIST_KEYS["tarefas"][:-1]
    out += [line(COLLECTIONS["tarefas"], t, keys) for t in tasks[:15]] or ["- Nenhuma."]

    meetings = list(
        session.scalars(
            select(Meeting)
            .where(Meeting.deleted_at.is_(None), Meeting.project_id == project.id)
            .order_by(Meeting.day.desc())
            .limit(3)
        )
    )
    if meetings:
        out.append("\n## Últimas reuniões")
        for m in meetings:
            page = record_pages.page_body(index.vault, "reunioes", m.id)
            text = m.notes or (page[1] if page else "")
            ata = f" — {' '.join(text.split())[:300]}" if text else ""
            out.append(f"- {format_date(m.day)} {m.time} · {m.title} ({m.status}){ata}")

    contacts = list(
        session.scalars(
            select(Contact).where(
                Contact.deleted_at.is_(None),
                cast(Contact.project_ids, String).contains(f'"{project.id}"'),
            )
        )
    )
    if contacts:
        out.append("\n## Contatos")
        out += [line(COLLECTIONS["contatos"], c, ("role", "email")) for c in contacts]

    ids = {project.id, *(t.id for t in tasks), *(m.id for m in meetings)}
    ids |= {t.id for t in project.transactions}
    changes = _changes_text(recent_changes(session, ids))
    out.append("\n## Mudanças dos últimos 7 dias")
    out += changes or ["- Nenhuma."]

    # A base do projeto: a pasta dele no cofre e a base que mora junto do código.
    folder = record_pages.project_folder(
        index.vault, project.id, record_pages.page_index(index.vault)
    )
    if folder:
        own = f"{folder}/{folder.rsplit('/', 1)[-1]}.md"
        inside = [
            n for n in index.vault.notes() if n.path.startswith(f"{folder}/") and n.path != own
        ]
        if inside:
            out.append(f"\n## Base do projeto no cofre (`{folder}/`)")
            out += [f"- `{n.path}`" for n in inside[:40]]
    out += project_kb.summary(project)

    notes = [h for h in index.search(str(project), limit=8, kind="nota")]
    if folder:
        notes = [h for h in notes if not h.ref.startswith(f"{folder}/")]
    if notes:
        out.append("\n## Notas que citam o projeto")
        out += [f"- {h.title} (`{h.ref}`): {' '.join(h.snippet.split())}" for h in notes]
    return "\n".join(out)


def _contact_context(session: Session, index: Index, contact: Contact) -> str:
    out = [f"# Contexto: {contact}", describe(COLLECTIONS["contatos"], contact)]
    out += _page_section(index, "contatos", contact.id)
    from gestao.services import contact_links  # evita import circular

    meetings = contact_links.meetings_of(session, contact, limit=10)
    if meetings:
        out.append("\n## Reuniões com a pessoa")
        for m in meetings:
            extra = contact_links.badges(m)
            status = f"{m.status}, {extra}" if extra else m.status
            out.append(f"- {format_date(m.day)} · {m.title} ({status}) (`reunioes:{m.id}`)")
    if contact.projects:
        out.append("\n## Projetos")
        out += [f"- {p} (`projetos:{p.id}`)" for p in contact.projects]
    hits = index.search(contact.name, limit=6, kind="nota")
    if hits:
        out.append("\n## Notas que citam a pessoa")
        out += [f"- {h.title} (`{h.ref}`)" for h in hits]
    return "\n".join(out)


def overview_text(session: Session, today: date) -> str:
    """O estado da empresa hoje: tarefas, dinheiro, projetos e agenda."""
    out = [f"# Panorama de {format_date(today)}"]
    tasks = open_tasks(session)
    late = [t for t in tasks if t.due_on and t.due_on < today]
    now = [t for t in tasks if t.due_on == today]
    week = [t for t in tasks if t.due_on and today < t.due_on <= today + timedelta(days=7)]
    keys = ("status", "priority", "assignee", "due_on", "project_id")
    for label, group in (("Atrasadas", late), ("Para hoje", now), ("Próximos 7 dias", week)):
        out.append(f"\n## Tarefas — {label} ({len(group)})")
        out += [line(COLLECTIONS["tarefas"], t, keys) for t in group[:12]] or ["- Nenhuma."]
    undated = [t for t in tasks if not t.due_on]
    if undated:
        out.append(f"- Mais {len(undated)} tarefa(s) aberta(s) sem prazo.")

    money = finance.overview(session, today)
    current = money.current
    out.append(
        "\n## Financeiro\n"
        f"- Caixa: {format_brl(money.balance_cents)}.\n"
        f"- {current.label}: entrou {format_brl(current.income_cents)}, saiu "
        f"{format_brl(current.expense_cents)}, resultado {format_brl(current.result_cents)}.\n"
        f"- A receber vencido: {format_brl(money.receivable.overdue_cents)} "
        f"({money.receivable.overdue_count}); a pagar vencido: "
        f"{format_brl(money.payable.overdue_cents)} ({money.payable.overdue_count})."
    )
    for alert in finance._alerts(money)[:5]:
        out.append(f"- Alerta: {alert.text}")

    active = list(
        session.scalars(
            select(Project).where(
                Project.deleted_at.is_(None), Project.status.in_(("ativo", "proposta"))
            )
        )
    )
    out.append(f"\n## Projetos ativos e propostas ({len(active)})")
    out += [line(COLLECTIONS["projetos"], p, _LIST_KEYS["projetos"]) for p in active] or [
        "- Nenhum."
    ]

    meetings = list(
        session.scalars(
            select(Meeting)
            .where(Meeting.deleted_at.is_(None), Meeting.day >= today, Meeting.status == "agendada")
            .order_by(Meeting.day)
            .limit(5)
        )
    )
    if meetings:
        out.append("\n## Próximas reuniões")
        out += [f"- {format_date(m.day)} {m.time} · {m.title}" for m in meetings]
    return "\n".join(out)
