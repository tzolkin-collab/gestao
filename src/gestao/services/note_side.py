"""Barra da direita das Notas: estrutura da nota, ligações, o que ela é na Gestão e quem
mexeu por último.

Autoria: o app guarda a data do arquivo cada vez que ele mesmo grava uma nota
(`.gestao/autoria.json`, no cofre). Se a data do arquivo não bate mais, alguém mudou a
nota por fora: uma IA (Claude Code, Antigravity) ou o Obsidian.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS
from gestao.models import Task
from gestao.services import note_tasks, project_base, record_pages
from gestao.services.vault import Vault

_STATE = ".gestao/autoria.json"
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def outline(body: str) -> list[dict[str, Any]]:
    """Títulos da nota, com a linha (contada no texto sem o topo) para rolar até lá."""
    found, fenced = [], False
    for number, line in enumerate(body.split("\n")):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced and (match := _HEADING.match(line.rstrip("\r"))):
            found.append(
                {"level": len(match[1]), "text": note_tasks.plain(match[2]), "line": number}
            )
    return found


# -- autoria ------------------------------------------------------------------------


def _load(vault: Vault) -> dict[str, int]:
    try:
        return json.loads((vault.root / _STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark(vault: Vault, path: str) -> None:
    """Anota que o app acabou de gravar esta nota."""
    try:
        stamp = vault.resolve(path).stat().st_mtime_ns
    except OSError:
        return
    state = _load(vault)
    state[path] = stamp
    target = vault.root / _STATE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def _when(moment: datetime) -> str:
    today = datetime.now().date()
    if moment.date() == today:
        return f"hoje às {moment:%H:%M}"
    if (today - moment.date()).days == 1:
        return f"ontem às {moment:%H:%M}"
    return f"{moment:%d/%m/%Y às %H:%M}"


def authorship(vault: Vault, path: str) -> dict[str, str]:
    try:
        stat = vault.resolve(path).stat()
    except OSError:
        return {"who": "", "when": ""}
    when = _when(datetime.fromtimestamp(stat.st_mtime))
    if path.startswith("Diário/") or (project_base.is_generated(path) and "/" in path):
        return {"who": "Gerado pela Gestão", "when": when, "kind": "app"}
    saved = _load(vault).get(path)
    if saved == stat.st_mtime_ns:
        return {"who": "Editado aqui no app", "when": when, "kind": "app"}
    if saved is None:  # o app nunca gravou esta nota (ou gravou antes de anotar)
        return {"who": "Última mudança", "when": when, "kind": ""}
    return {"who": "Editado fora do app (IA ou Obsidian)", "when": when, "kind": "outside"}


# -- tudo junto ---------------------------------------------------------------------


def _item(slug: str, record, why: str) -> dict[str, Any]:
    collection = COLLECTIONS[slug]
    return {
        "collection": slug,
        "id": record.id,
        "singular": collection.singular,
        "title": record_pages.title_of(collection, record),
        "status": record_pages._status(collection, record),  # noqa: SLF001
        "why": why,
    }


def side(session: Session, vault: Vault, path: str) -> dict[str, Any]:
    text = vault.read(path)
    front, body = record_pages.split_front(text)
    by_stem = {n.title.lower(): n.path for n in vault.notes(hidden=True)}
    outgoing, missing, seen = [], [], set()
    for link in vault.links(body):
        key = link.split("#")[0].strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        if target := by_stem.get(key):
            if target != path:
                outgoing.append({"path": target, "title": target.rsplit("/", 1)[-1][:-3]})
        else:
            missing.append(link.split("#")[0].strip())
    backlinks = [{"path": n.path, "title": n.title} for n in vault.backlinks(path)]

    gestao: list[dict[str, Any]] = []
    taken = set()
    if key := record_pages.identity(text):
        slug, record_id = key
        record = session.get(COLLECTIONS[slug].model, record_id)
        if record is not None and record.deleted_at is None:
            gestao.append(_item(slug, record, "esta página"))
            taken.add(record_id)
    if project_id := record_pages.project_for(session, vault, path, front):
        project = session.get(COLLECTIONS["projetos"].model, project_id)
        if project is not None and project.deleted_at is None and project_id not in taken:
            gestao.append(_item("projetos", project, "projeto desta nota"))
            taken.add(project_id)
    for line in note_tasks.task_lines(body):
        if line.task_id and line.task_id not in taken:
            task = session.get(Task, line.task_id)
            if task is not None and task.deleted_at is None:
                gestao.append(_item("tarefas", task, "criada nesta nota"))
                taken.add(task.id)
    pages = {p: k for k, p in record_pages.page_index(vault).items()}
    for link in outgoing:
        if found := pages.get(link["path"]):
            slug, record_id = found
            record = session.get(COLLECTIONS[slug].model, record_id)
            if record is not None and record.deleted_at is None and record_id not in taken:
                gestao.append(_item(slug, record, "citado aqui"))
                taken.add(record_id)

    return {
        "outline": outline(body),
        "outgoing": outgoing,
        "missing": missing,
        "backlinks": backlinks,
        "gestao": gestao,
        "authorship": authorship(vault, path),
    }
