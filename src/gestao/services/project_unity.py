"""Um projeto é uma coisa só: a ficha na Gestão, a base de notas no cofre e a pasta do
código. Este módulo confere o que está junto, o que está faltando e o que está solto
(pasta de código sem projeto, nota sobre o projeto fora da base) e sugere como unir.

A ficha e a base já nascem juntas (`record_pages.ensure_page`); a pasta do código é o
campo `folder` do projeto. Nada aqui muda dados: quem une é a rota, com o clique do
usuário.
"""

import re
import unicodedata
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.config import PROJECT_ROOT
from gestao.models import Project
from gestao.services import project_kb, record_pages
from gestao.services.vault import Vault

# Palavras que não dizem de que projeto se trata.
_STOP = {"site", "projeto", "app", "de", "da", "do", "das", "dos", "e", "crm", "the", "v2", "novo"}
_CODE_MARKS = ("package.json", "pyproject.toml", ".git", "index.html", "requirements.txt")
_LOOSE_SKIP = ("Projetos/", "Chats/", "Diário/")
_INSTRUCTIONS = {"CLAUDE.md", "AGENTS.md", "GEMINI.md", "MEMORY.md", "Início.md"}
_MAX_NOTE = 200_000


def company_root() -> Path | None:
    """A pasta da empresa: a primeira acima do app que tem Projetos/ e Interno/."""
    return next(
        (p for p in PROJECT_ROOT.parents if (p / "Projetos").is_dir() and (p / "Interno").is_dir()),
        None,
    )


def _tokens(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {w for w in re.split(r"[^a-z0-9]+", plain) if w and w not in _STOP}


def likeness(a: str, b: str) -> float:
    """Quanto dois nomes parecem o mesmo projeto (0 a 1)."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def code_folders(root: Path | None = None) -> list[Path]:
    """Pastas de código em Projetos/: as que têm cara de programa, ou as de um cliente
    (Projetos/carol/aurora), um nível abaixo."""
    root = root or company_root()
    base = root / "Projetos" if root else None
    if base is None or not base.is_dir():
        return []
    found: list[Path] = []

    def visible(folder: Path) -> list[Path]:
        return sorted(
            d for d in folder.iterdir() if d.is_dir() and not d.name.startswith((".", "_"))
        )

    for folder in visible(base):
        if any((folder / mark).exists() for mark in _CODE_MARKS):
            found.append(folder)
            continue
        inner = [d for d in visible(folder) if any((d / m).exists() for m in _CODE_MARKS)]
        found.extend(inner or [folder])
    return found


def _same(a: Path, b: Path) -> bool:
    """A mesma pasta, ou uma dentro da outra (projeto-assinatura e projeto-assinatura/designer)."""
    try:
        ra, rb = a.resolve(), b.resolve()
    except OSError:
        return False
    return ra == rb or ra.is_relative_to(rb) or rb.is_relative_to(ra)


# Texto de cada nota (em minúsculas), guardado enquanto ela não muda: a conferência
# procura o nome de cada projeto em todas as notas, e reler o cofre a cada projeto
# custava quase meio segundo.
_TEXTS: dict[str, tuple[float, int, str]] = {}


def _lower_text(vault: Vault, note) -> str | None:
    key = f"{vault.root}|{note.path}"
    stamp = (note.modified.timestamp(), note.size)
    cached = _TEXTS.get(key)
    if cached is not None and cached[:2] == stamp:
        return cached[2]
    try:
        text = (vault.root / note.path).read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return None
    _TEXTS[key] = (*stamp, text)
    return text


def _loose_notes(vault: Vault, name: str, notes: list | None = None) -> list[dict]:
    """Notas fora da base que falam do projeto pelo nome."""
    needle = name.lower()
    found = []
    for note in vault.notes() if notes is None else notes:
        if note.path.startswith(_LOOSE_SKIP) or note.path in _INSTRUCTIONS:
            continue
        if note.size > _MAX_NOTE:
            continue
        hit = needle in note.title.lower()
        if not hit:
            text = _lower_text(vault, note)
            hit = text is not None and needle in text
        if hit:
            found.append({"path": note.path, "title": note.title})
    return found


def check(session: Session, vault: Vault, root: Path | None = None) -> dict:
    """Cada projeto com as três partes e o que falta; e as peças soltas."""
    index = record_pages.page_index(vault)
    notes = vault.notes()  # uma varredura só, para todos os projetos
    projects = list(
        session.scalars(select(Project).where(Project.deleted_at.is_(None)).order_by(Project.name))
    )
    codes = code_folders(root)
    bases = (
        {
            f"Projetos/{d.name}"
            for d in (vault.root / "Projetos").iterdir()
            if (vault.root / "Projetos").is_dir() and d.is_dir() and not d.name.startswith(".")
        }
        if (vault.root / "Projetos").is_dir()
        else set()
    )
    used_codes: list[Path] = []
    used_bases: set[str] = set()
    items = []
    for project in projects:
        base = record_pages.project_folder(vault, project.id, index)
        code = project_kb.code_folder(project)
        if base:
            used_bases.add(base)
        used_codes.extend(folders_of(project))
        items.append({"project": project, "base": base, "code": code})

    free_codes = [c for c in codes if not any(_same(c, u) for u in used_codes)]
    result = []
    for item in items:
        project = item["project"]
        name = str(project)
        suggestions = []
        if not item["code"]:
            for folder in free_codes:
                score = max(likeness(name, folder.name), likeness(name, folder.parent.name))
                if score >= 0.5:
                    suggestions.append(
                        {
                            "action": "link_code",
                            "path": str(folder),
                            "label": f"Usar {folder.parent.name}/{folder.name} "
                            "como pasta do código",
                            "score": round(score, 2),
                        }
                    )
            suggestions.sort(key=lambda s: -s["score"])
        if item["base"]:
            for note in _loose_notes(vault, name, notes)[:10]:
                suggestions.append(
                    {
                        "action": "move_note",
                        "path": note["path"],
                        "label": f"Levar “{note['title']}” para a base do projeto",
                        "score": 1.0,
                    }
                )
        missing = [
            label for label, ok in (("notas", item["base"]), ("código", item["code"])) if not ok
        ]
        result.append(
            {
                "id": project.id,
                "name": name,
                "client": project.client,
                "status": project.status,
                "base": item["base"] or "",
                "code": str(item["code"]) if item["code"] else "",
                "missing": missing,
                "suggestions": suggestions,
            }
        )

    loose_codes = []
    for folder in free_codes:
        near = [
            r["name"] for r in result if not r["code"] and likeness(r["name"], folder.name) >= 0.5
        ]
        loose_codes.append(
            {"path": str(folder), "name": folder.name, "client": folder.parent.name, "near": near}
        )
    loose_bases = [{"path": b, "name": b.split("/", 1)[1]} for b in sorted(bases - used_bases)]
    return {"projects": result, "loose_code": loose_codes, "loose_bases": loose_bases}


def summary(report: dict) -> str:
    """O relatório em texto curto, para o agente ler."""
    lines = []
    for p in report["projects"]:
        state = "completo" if not p["missing"] else "falta " + " e ".join(p["missing"])
        lines.append(f"- {p['name']} ({p['status']}): {state}.")
        lines.extend(f"    sugestão: {s['label']}" for s in p["suggestions"][:5])
    if report["loose_code"]:
        lines.append("Pastas de código sem projeto:")
        lines.extend(
            f"- {c['client']}/{c['name']}"
            + (f" (parece {', '.join(c['near'])})" if c["near"] else "")
            for c in report["loose_code"]
        )
    if report["loose_bases"]:
        lines.append("Pastas de notas em Projetos/ sem ficha na Gestão:")
        lines.extend(f"- {b['path']}" for b in report["loose_bases"])
    return "\n".join(lines)


# -- pastas do projeto e o acerto da sessão ------------------------------------------


def folders_of(project: Project) -> list[Path]:
    """Todas as pastas do projeto: a principal primeiro, depois as outras."""
    found: list[Path] = []
    main = project_kb.code_folder(project)
    if main:
        found.append(main)
    for raw in project.folders or []:
        path = Path(raw)
        if path.is_dir() and not any(_equal(path, f) for f in found):
            found.append(path)
    return found


def _equal(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def project_for_path(session: Session, path: str) -> Project | None:
    """O projeto dono da pasta (ou da pasta de cima mais próxima)."""
    if not path:
        return None
    try:
        here = Path(path).resolve()
    except OSError:
        return None
    best: tuple[int, Project] | None = None
    for project in session.scalars(select(Project).where(Project.deleted_at.is_(None))):
        for folder in folders_of(project):
            root = folder.resolve()
            if here == root or here.is_relative_to(root):
                depth = len(root.parts)
                if best is None or depth > best[0]:
                    best = (depth, project)
    return best[1] if best else None


def add_folder(project: Project, path: str) -> bool:
    """Guarda a pasta no projeto (principal, se ele não tiver; senão, mais uma)."""
    resolved = str(Path(path).resolve())
    if any(_equal(Path(resolved), f) for f in folders_of(project)):
        return False
    if not project_kb.code_folder(project):
        project.folder = resolved
    else:
        project.folders = [*(project.folders or []), resolved]
    return True


def remove_folder(project: Project, path: str) -> bool:
    """Tira uma pasta do projeto. Tirando a principal, a próxima vira principal."""
    target = Path(path)
    rest = [f for f in folders_of(project) if not _equal(f, target)]
    if len(rest) == len(folders_of(project)):
        return False
    project.folder = str(rest[0]) if rest else ""
    project.folders = [str(f) for f in rest[1:]]
    return True


def settle(session: Session, options: dict, before: dict | None = None) -> list[str]:
    """Deixa projeto e pasta da sessão de acordo, e diz o que fez:

    - entrar numa pasta de um projeto liga a sessão a ele;
    - sessão com projeto e uma pasta que não é de ninguém: a pasta passa a ser do projeto;
    - projeto sem pasta na sessão: a sessão vai para a pasta principal do projeto;
    - trocar de projeto numa pasta de outro projeto: vai para a pasta do novo.
    """
    before = before or {}
    done: list[str] = []
    cwd, pid = options.get("cwd", ""), options.get("project", "")
    project = session.get(Project, pid) if pid else None
    if project is not None and project.deleted_at is not None:
        project, options["project"] = None, ""
    owner = project_for_path(session, cwd) if cwd else None
    moved = cwd != before.get("cwd", "")
    switched = options.get("project", "") != before.get("project", "")
    if owner is not None and not pid and before.get("project") and not moved:
        # Escolheu Geral numa sessão que estava num projeto: sai da pasta dele, senão a
        # regra de baixo ligaria a sessão de volta ao projeto.
        options["cwd"] = ""
        done.append("Sessão em Geral, fora dos projetos.")
        return done
    if owner is not None and (project is None or (owner.id != project.id and moved)):
        options["project"] = owner.id
        if project is None or owner.id != project.id:
            done.append(f"Sessão ligada ao projeto {owner} (a pasta é dele).")
        return done
    if project is None:
        return done
    if owner is not None and owner.id != project.id and switched:
        main = folders_of(project)
        options["cwd"] = str(main[0]) if main else ""
        done.append(f"Pasta trocada para a do projeto {project}.")
        return done
    if cwd and owner is None:
        if add_folder(project, cwd):
            done.append(f"{Path(cwd).name} agora é uma pasta do projeto {project}.")
        return done
    if not cwd:
        main = folders_of(project)
        if main:
            options["cwd"] = str(main[0])
            done.append(f"Sessão na pasta do projeto {project}.")
    return done


def code_docs(folder: Path, cap: int = 40) -> list[dict[str, str]]:
    """Os .md da pasta do código (README, docs, knowledge-base), até dois níveis."""
    skip = {"node_modules", ".git", "dist", "build", ".next", "raw", ".venv", "vendor"}
    found: list[dict[str, str]] = []
    for depth_glob in ("*.md", "*/*.md", "*/*/*.md", "knowledge-base/**/*.md", "docs/**/*.md"):
        for file in sorted(folder.glob(depth_glob)):
            rel = file.relative_to(folder)
            if skip & set(rel.parts) or any(p.startswith(".") for p in rel.parts):
                continue
            item = {"path": str(file), "title": file.stem, "where": rel.parent.as_posix()}
            if item not in found:
                found.append(item)
            if len(found) >= cap:
                return found
    return found
