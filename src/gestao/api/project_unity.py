"""Rotas do projeto como coisa só: conferir as três partes, unir peças soltas e criar um
projeto que já nasce completo (ficha na Gestão + base de notas + pasta do código)."""

import re
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.ai import vault_of
from gestao.api.browser import agent_only
from gestao.api.records import collection_from_path
from gestao.api.workbench import same_origin
from gestao.models import Project
from gestao.services import project_base, project_unity, record_pages
from gestao.services.records import RecordError, RecordService
from gestao.services.vault import VaultError

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]
_SLUG = re.compile(r"[^\w\- ]+")


def report(request: Request) -> dict[str, Any]:
    with request.app.state.db.session() as session:
        return project_unity.check(session, vault_of(request))


@router.get("/ai/projects/check", dependencies=[Depends(same_origin)])
def check(request: Request) -> dict[str, Any]:
    return report(request)


@router.post("/ai/projects/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    """Ferramentas dos agentes: conferir (só lê) e escolher o projeto da sessão. A ponte
    espera {"ok": ..., "data": ...}."""
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    if data.get("action") == "pick":
        texto = _pick(request, str(params.get("chat", "")), str(params.get("project", "")))
        return {"ok": True, "data": {"texto": texto}}
    found = report(request)
    return {"ok": True, "data": {"texto": project_unity.summary(found), **found}}


def _find(session, wanted: str) -> Project | None:
    wanted = wanted.strip()
    alive = session.query(Project).filter(Project.deleted_at.is_(None)).all()
    exact = [p for p in alive if p.id == wanted or str(p).lower() == wanted.lower()]
    if exact:
        return exact[0]
    scored = sorted(
        ((project_unity.likeness(str(p), wanted), p) for p in alive), key=lambda t: -t[0]
    )
    return scored[0][1] if scored and scored[0][0] >= 0.5 else None


def _pick(request: Request, chat_id: str, wanted: str) -> str:
    from gestao.api.ai import _store

    with request.app.state.db.session() as session:
        if not wanted:
            rows = []
            for p in (
                session.query(Project).filter(Project.deleted_at.is_(None)).order_by(Project.name)
            ):
                folders = ", ".join(str(f) for f in project_unity.folders_of(p)) or "sem pasta"
                rows.append(f"- {p} ({p.status}) | id {p.id} | pastas: {folders}")
            return "Projetos:\n" + "\n".join(rows) if rows else "Nenhum projeto cadastrado."
        project = _find(session, wanted)
        if project is None:
            return (
                f"Não achei um projeto com o nome “{wanted}”. Rode sem `projeto` para ver a lista."
            )
    store = _store(request)
    try:
        chat = store.get(chat_id)
    except (LookupError, ValueError):
        return "Não achei esta sessão (a ferramenta só funciona dentro de uma sessão do app)."
    options = dict(chat["options"])
    current = options.get("project", "")
    talked = any(m["role"] != "user" for m in chat["messages"])
    if current == project.id:
        return f"A sessão já é do projeto {project}."
    if current and talked:
        return (
            "Esta sessão já é de outro projeto e já conversou: não troquei. Sugira ao usuário "
            f"abrir uma sessão nova em {project} (ou trocar o projeto no seletor da sessão)."
        )
    before = dict(options)
    options["project"] = project.id
    with request.app.state.db.session() as session:
        done = project_unity.settle(session, options, before)
        session.commit()
        fresh = session.get(Project, project.id)
        folders = [str(f) for f in project_unity.folders_of(fresh)]
        base = record_pages.project_folder(
            vault_of(request), fresh.id, record_pages.page_index(vault_of(request))
        )

    def link(chat: dict) -> None:
        chat["options"] = options
        chat["options_rev"] = chat.get("options_rev", 0) + 1

    store.update(chat_id, link)
    lines = [f"Sessão ligada ao projeto {project}.", *done]
    if base:
        lines.append(f"Base de notas: {vault_of(request).root / base} (registre lá o que decidir).")
    lines.append("Pastas do projeto: " + (", ".join(folders) or "nenhuma ainda"))
    if options.get("cwd") and options["cwd"] != before.get("cwd"):
        lines.append(
            f"Este turno continua na pasta em que você começou; a partir do próximo, a sessão "
            f"roda em {options['cwd']}. Trabalhe nos arquivos de lá por caminho completo."
        )
    return "\n".join(lines)


def _refuse_twin(session, name: str) -> None:
    """Projeto com o mesmo nome já existe: não cria outro (nem pasta, nem base de notas)."""
    wanted = name.strip().casefold()
    for other in session.query(Project).filter(Project.deleted_at.is_(None)):
        if (other.name or "").strip().casefold() == wanted:
            folders = ", ".join(str(f) for f in project_unity.folders_of(other)) or "sem pasta"
            raise HTTPException(
                409,
                f"Já existe o projeto “{other.name}” ({other.status}, {folders}). Escolha-o "
                "no seletor da sessão ou dê outro nome a este.",
            )


def _create(session, name: str, client: str = "", folder: str = "") -> Project:
    name = name.strip()
    if not name:
        raise HTTPException(422, "Dê um nome ao projeto.")
    _refuse_twin(session, name)
    collection = collection_from_path("projetos")
    data: dict[str, Any] = {"name": name}
    if client.strip():
        data["client"] = client.strip()
    if folder:
        data["folder"] = folder
    try:
        project = RecordService(session).create(collection, data)
    except RecordError as error:
        raise HTTPException(422, str(error)) from None
    session.flush()
    return project


def _folder_value(raw: str) -> str:
    raw = raw.strip().strip('"')
    if not raw:
        return ""
    if not Path(raw).is_dir():
        raise HTTPException(422, "Essa pasta não existe.")
    return str(Path(raw).resolve())


@router.post("/ai/projects/new", dependencies=[Depends(same_origin)])
def new_project(request: Request, data: Payload) -> dict[str, Any]:
    """Projeto novo, completo: ficha na Gestão, base no cofre e pasta do código (uma que
    já existe, ou uma criada em Projetos/<nome>)."""
    name = str(data.get("name", "")).strip()
    folder = _folder_value(str(data.get("folder", "")))
    with request.app.state.db.session() as session:
        _refuse_twin(session, name)  # antes de criar a pasta: nada fica pela metade
    if not folder and data.get("create_folder"):
        root = project_unity.company_root()
        if root is None:
            raise HTTPException(422, "Não achei a pasta Projetos da empresa.")
        target = root / "Projetos" / (_SLUG.sub("", name).strip() or "novo-projeto")
        target.mkdir(parents=True, exist_ok=True)
        folder = str(target)
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        project = _create(session, name, str(data.get("client", "")), folder)
        session.commit()
        page = record_pages.ensure_page(session, vault, "projetos", project.id)
        return {"id": project.id, "name": str(project), "folder": folder, "notes": page}


@router.post("/ai/projects/unify", dependencies=[Depends(same_origin)])
def unify(request: Request, data: Payload) -> dict[str, Any]:
    action = str(data.get("action", ""))
    path = str(data.get("path", "")).strip()
    project_id = str(data.get("project_id", ""))
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        if action in ("link_code", "remove_folder"):
            project = session.get(Project, project_id)
            if project is None or project.deleted_at is not None:
                raise HTTPException(404, "Projeto não encontrado.")
            if action == "remove_folder":
                project_unity.remove_folder(project, path)
                session.commit()
                return {"ok": True, "done": "Pasta tirada do projeto."}
            folder = _folder_value(path)
            other = project_unity.project_for_path(session, folder)
            if other is not None and other.id != project.id:
                raise HTTPException(422, f"Essa pasta já é do projeto {other}.")
            project_unity.add_folder(project, folder)
            session.commit()
            return {"ok": True, "done": f"Pasta guardada no projeto: {folder}"}
        if action == "move_note":
            index = record_pages.page_index(vault)
            base = record_pages.project_folder(vault, project_id, index)
            if not base:
                raise HTTPException(422, "Este projeto ainda não tem base de notas.")
            name = path.rsplit("/", 1)[-1]
            try:
                moved = vault.rename(path, f"{base}/{name}")
            except VaultError as error:
                raise HTTPException(422, str(error)) from None
            project_base.refresh_index(vault, base)
            return {"ok": True, "done": f"Nota levada para {moved}"}
        if action == "create_from_code":
            folder = _folder_value(path)
            name = str(data.get("name") or Path(folder).name)
            project = _create(session, name, folder=folder)
            session.commit()
            record_pages.ensure_page(session, vault, "projetos", project.id)
            return {"ok": True, "id": project.id, "done": f"Projeto {name} criado com a pasta"}
        if action == "create_from_base":
            folder = (vault.root / path).resolve()
            inside = folder.is_relative_to((vault.root / "Projetos").resolve())
            if not path.startswith("Projetos/") or not inside or not folder.is_dir():
                raise HTTPException(422, "Pasta de notas não encontrada.")
            name = path.split("/", 1)[1]
            project = _create(session, name)
            session.commit()
            # A nota da pasta passa a ser a página do projeto: a base existente fica ligada.
            page = f"{path}/{name}"
            front = f"---\ngestao: projetos/{project.id}\n---\n"
            try:
                text = vault.read(page)
            except VaultError:
                text = ""
            old_front, body = record_pages.split_front(text)
            if old_front:
                front = (
                    re.sub(r"\n---\s*$", "", old_front.rstrip())
                    + f"\ngestao: projetos/{project.id}\n---\n"
                )
            vault.write(page, f"{front}\n{body}")
            project_base.ensure(vault, path)
            return {"ok": True, "id": project.id, "done": f"Projeto {name} criado com a base"}
    raise HTTPException(422, "Ação desconhecida.")
