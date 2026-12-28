"""A base de conhecimento que mora junto do código de um projeto.

Os projetos da Tzolkin têm uma base Karpathy (`knowledge-base/wiki/*.md`) dentro da
pasta do código. O campo "Pasta do código" do projeto aponta para essa pasta; a Gestão
lê a base dali, sem copiar nada: ela entra na busca e no contexto das IAs, só para
leitura. Quem escreve nela continua sendo o trabalho no repositório.
"""

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.config import PROJECT_ROOT
from gestao.models import Project

_KB_DIRS = ("knowledge-base/wiki", "knowledge-base", "docs")
_SKIP_PARTS = {"node_modules", ".git", "raw", ".obsidian"}
_MAX_PAGES = 400
_MAX_BYTES = 400_000


@dataclass(frozen=True, slots=True)
class Page:
    path: Path
    title: str
    relative: str  # dentro da base, com "/"
    modified: datetime


def code_folder(project: Project) -> Path | None:
    """Pasta do código do projeto. Aceita caminho completo ou a partir de uma das pastas
    acima do app (`Projetos/carol/aurora` a partir da pasta da Tzolkin)."""
    raw = (getattr(project, "folder", "") or "").strip().strip('"')
    if not raw:
        return None
    direct = Path(raw)
    if direct.is_absolute():
        return direct if direct.is_dir() else None
    for base in PROJECT_ROOT.parents:
        candidate = base / raw
        if candidate.is_dir():
            return candidate
    return None


def kb_root(project: Project) -> Path | None:
    folder = code_folder(project)
    if folder is None:
        return None
    return next((folder / d for d in _KB_DIRS if (folder / d).is_dir()), None)


def pages(project: Project) -> list[Page]:
    root = kb_root(project)
    if root is None:
        return []
    # os.walk cortando as pastas puladas: nem entra em node_modules ou .git (o rglob
    # descia nelas inteiras só para descartar o que achava).
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_PARTS)
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            file = Path(folder) / name
            try:
                stat = file.stat()
            except OSError:
                continue
            if stat.st_size > _MAX_BYTES:
                continue
            relative = file.relative_to(root).as_posix()
            found.append(Page(file, file.stem, relative, datetime.fromtimestamp(stat.st_mtime)))
    found.sort(key=lambda p: p.relative)
    return found[:_MAX_PAGES]


def with_base(session: Session) -> list[Project]:
    projects = session.scalars(select(Project).where(Project.deleted_at.is_(None)))
    return [p for p in projects if (getattr(p, "folder", "") or "").strip()]


def read(session: Session, raw: str) -> tuple[Project, str] | None:
    """Texto de uma página, só se ela está dentro da base de algum projeto."""
    try:
        target = Path(raw).resolve(strict=True)
    except (OSError, ValueError):
        return None
    if target.suffix.lower() != ".md":
        return None
    for project in with_base(session):
        root = kb_root(project)
        if root is not None and target.is_relative_to(root.resolve()):
            return project, target.read_text(encoding="utf-8", errors="replace")
    return None


def summary(project: Project, limit: int = 2500) -> list[str]:
    """Seção do contexto: onde está a base, a visão geral e as páginas que ela tem."""
    root = kb_root(project)
    if root is None:
        return []
    found = pages(project)
    out = [f"\n## Base de conhecimento do código (`{root}`)"]
    overview = next(
        (p for name in ("overview", "index") for p in found if p.relative == f"{name}.md"), None
    )
    if overview is not None:
        text = overview.path.read_text(encoding="utf-8", errors="replace").strip()
        out.append(text if len(text) <= limit else text[:limit] + "\n…")
    names = [p.relative for p in found if overview is None or p.path != overview.path]
    if names:
        shown = ", ".join(f"`{n}`" for n in names[:40])
        more = f" e mais {len(names) - 40}" if len(names) > 40 else ""
        out.append(f"\nPáginas ({len(names)}): {shown}{more}. Leia uma com `ver_nota`.")
    return out
