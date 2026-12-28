"""IA: o cofre de notas (ler, gravar, criar, buscar, o grafo)."""

import hashlib
import json
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import Response

from gestao.api.ai import _vault_call, vault_of
from gestao.api.screen import from_screen
from gestao.services import (
    live_blocks,
    meet_sync,
    note_side,
    note_tasks,
    record_pages,
)
from gestao.services.vault import Vault, VaultError

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]


# -- cofre -------------------------------------------------------------------


def _icon(record, collection) -> str:
    from gestao.web.pages import lucide_svg, record_icon

    chosen = record_icon(record, collection)
    return chosen or lucide_svg(_COLLECTION_ICON.get(collection.slug, "file-text"))


_COLLECTION_ICON = {
    "projetos": "folder",
    "contatos": "user",
    "reunioes": "video",
    "metas": "target",
    "tarefas": "square-check",
}


def _chips(vault: Vault, session) -> dict[str, str]:
    """Ligações para páginas de registro viram chip (ícone e status) na leitura."""
    chips = {}
    for item in record_pages.catalog(session, vault, _icon):
        # Registro sem página: o chip leva o nome; clicar cria a página.
        key = item["path"] or f"title:{item['title'].lower()}"
        if key not in chips:
            status = item["status"]
            pill = ""
            if status:
                color, label = status["color"], _esc(status["label"])
                pill = f'<span class="tag pill tag-{color}"><i></i>{label}</span>'
            chips[key] = f"{item['icon']}<span>{{label}}</span>{pill}"
    return chips


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _etag_json(request: Request, payload: Any) -> Response:
    """Devolve JSON com ETag e responde 304 quando o aparelho já tem a mesma versão."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tag = '"' + hashlib.md5(raw, usedforsecurity=False).hexdigest() + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return Response(raw, media_type="application/json", headers={"ETag": tag})


@router.get("/vault/note")
def read_note(request: Request, path: str) -> Response:
    vault = vault_of(request)
    text = _vault_call(lambda: vault.read(path))
    front, body = record_pages.split_front(text)
    record = None
    with request.app.state.db.session() as session:
        # O que mudou nas tarefas pela Gestão volta para as caixas da nota.
        from gestao.services.records import RecordService

        synced = note_tasks.on_read(session, body, front, RecordService(session))
        session.commit()
        if synced != body:
            body = synced
            _vault_call(lambda: vault.write(path, record_pages.join_front(front, body)))
            note_side.mark(vault, path)
        if key := record_pages.identity(text):
            record = record_pages.info(session, *key, icon=_icon)
        chips = _chips(vault, session)
    return _etag_json(
        request,
        {
            "path": path,
            "text": body,  # o topo (identidade do registro) fica fora do editor
            "html": vault.render(body, chips),
            "record": record,
            "backlinks": [{"path": n.path, "title": n.title} for n in vault.backlinks(path)],
        },
    )


@router.put("/vault/note")
def save_note(request: Request, data: Payload) -> dict[str, Any]:
    from gestao.services.records import RecordService

    vault = vault_of(request)
    path, body = str(data.get("path", "")), str(data.get("text", ""))
    editing = data.get("editing")
    front, old = "", ""
    with suppress(VaultError):
        front, old = record_pages.split_front(vault.read(path))
    with request.app.state.db.session() as session:
        # Cada `- [ ]` novo vira tarefa; marcar/desmarcar e renomear vão para a Gestão.
        body, markers = note_tasks.on_save(
            session,
            RecordService(session),
            path,
            front,
            body,
            editing if isinstance(editing, int) else None,
            old,
            vault,
        )
        session.commit()
        saved = _vault_call(lambda: vault.write(path, record_pages.join_front(front, body)))
        note_side.mark(vault, saved)
        chips = _chips(vault, session)
    return {"path": saved, "html": vault.render(body, chips), "markers": markers}


@router.get("/vault/side")
def note_side_panel(request: Request, path: str) -> Response:
    """Barra da direita da nota: estrutura, ligações, o que ela é na Gestão, autoria."""
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        data = _vault_call(lambda: note_side.side(session, vault, path))
    return _etag_json(request, data)


@router.post("/vault/block")
def live_block(request: Request, data: Payload) -> dict[str, str]:
    """Lista viva de um bloco ```gestao``` (no editor e na leitura)."""
    source = str(data.get("query", ""))
    if (video := meet_sync.player(source)) is not None:  # gravação de uma chamada do Meet
        return {"html": video}
    vault, path, front = vault_of(request), str(data.get("path", "")), ""
    if path:
        with suppress(VaultError):
            front, _ = record_pages.split_front(vault.read(path))
    with request.app.state.db.session() as session:
        try:
            query = live_blocks.parse(source)
            rows, more = live_blocks.run(session, query, front, vault, path)
        except live_blocks.BlockError as error:
            return {"html": live_blocks.error_html(str(error))}
        skip = ("project_id",) if query.project else ()
        return {"html": live_blocks.render(query.collection, rows, more, _icon, skip)}


@router.get("/vault/catalog")
def vault_catalog(request: Request) -> Response:
    """Notas e registros para o [[ ]] e o Ctrl+O."""
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        records = record_pages.catalog(session, vault, _icon)
    notes = [{"path": n.path, "title": n.title, "folder": n.folder} for n in vault.notes()]
    return _etag_json(request, {"notes": notes, "records": records})


@router.post("/vault/pages/organize")
def organize_pages(request: Request) -> dict[str, Any]:
    """Arruma o cofre: páginas que faltam, Anotações dentro das páginas, uma pasta por
    projeto (a base dele) e as pastas da base central."""
    from gestao.services.records import RecordService

    vault = vault_of(request)
    with request.app.state.db.session() as session:
        created = record_pages.ensure_all(session, vault)
        moved = record_pages.move_notes(session, vault, RecordService(session))
        projects = record_pages.organize_projects(session, vault)
        # Páginas com nome velho ("Sem título") e subprojetos fora da pasta do pai.
        renamed = record_pages.follow_all(session, vault)
        session.commit()
    central = vault.ensure_central()
    return {
        "created": created,
        "moved": moved,
        "projects": projects,
        "renamed": renamed,
        "central": len(central),
    }


@router.post("/vault/page")
def record_page(request: Request, data: Payload) -> dict[str, str]:
    """Abre (criando se preciso) a página de um registro no cofre."""
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        path = _vault_call(
            lambda: record_pages.ensure_page(
                session, vault, str(data.get("collection", "")), str(data.get("id", ""))
            )
        )
    return {"path": path}


@router.post("/vault/note", status_code=201)
def create_note(request: Request, data: Payload) -> dict[str, str]:
    vault = vault_of(request)
    title = str(data.get("title", ""))
    # Ligação para uma nota que não existe: cria com o nome da ligação.
    path = _vault_call(lambda: vault.create(str(data.get("folder", "")), title))
    return {"path": path}


@router.post("/vault/rename")
def rename_note(request: Request, data: Payload) -> dict[str, str]:
    vault = vault_of(request)
    path = _vault_call(lambda: vault.rename(str(data.get("path", "")), str(data.get("to", ""))))
    return {"path": path}


@router.delete("/vault/note", dependencies=[Depends(from_screen)])
def trash_note(request: Request, path: str) -> dict[str, bool]:
    _vault_call(lambda: vault_of(request).trash(path))
    return {"ok": True}


@router.get("/vault/text")
def search_text(request: Request, q: str = "") -> list[dict]:
    """As linhas das páginas que têm as palavras, para a busca do Ctrl K."""
    from gestao.services import project_base, text_search

    return text_search.search(vault_of(request), q, skip=project_base.is_generated)


@router.get("/vault/search")
def search_notes(request: Request, q: str = "") -> list[dict]:
    return vault_of(request).search(q)


_CENTRAL_GROUPS = {"Diário": "diario", "Empresa": "empresa", "Fontes": "fontes"}


def _group_graph(session, vault: Vault, data: dict) -> None:
    """Dá a cada nota o seu grupo (a coleção do registro, ou a pasta central) e junta as
    ligações que existem no banco: a página de uma tarefa liga à do projeto dela."""
    from gestao.domain.collections import COLLECTIONS
    from gestao.services import project_base

    # index.md e log.md das bases são gerados: só poluiriam o grafo.
    data["nodes"] = [n for n in data["nodes"] if not project_base.is_generated(n["id"])]
    pages = record_pages.page_index(vault)
    by_path = {path: key for key, path in pages.items()}
    for node in data["nodes"]:
        key = by_path.get(node["id"])
        top = node["id"].split("/")[0]
        if key:
            node["group"] = key[0]
        elif top in _CENTRAL_GROUPS:
            node["group"] = _CENTRAL_GROUPS[top]
        elif top == record_pages.FOLDERS["projetos"] and node["id"].count("/") >= 2:
            node["group"] = "base"
        else:
            node["group"] = "nota"
    known = {(e["source"], e["target"]) for e in data["edges"]}
    for (slug, record_id), path in pages.items():
        collection = COLLECTIONS.get(slug)
        if slug == "projetos" or collection is None:
            continue
        record = session.get(collection.model, record_id)
        project_id = getattr(record, "project_id", None) if record is not None else None
        target = pages.get(("projetos", project_id)) if project_id else None
        if target and target != path:
            pair = tuple(sorted((path, target)))
            if pair not in known:
                known.add(pair)
                data["edges"].append({"source": pair[0], "target": pair[1], "relation": True})


@router.get("/vault/graph")
def graph(request: Request, folder: str = "") -> dict:
    """O grafo do cofre, ou só o de uma pasta (a base de um projeto) e seus vizinhos."""
    vault = vault_of(request)
    data = vault.graph()
    with request.app.state.db.session() as session:
        _group_graph(session, vault, data)
    prefix = folder.strip("/") + "/" if folder.strip("/") else ""
    if not prefix:
        return data
    inside = {n["id"] for n in data["nodes"] if n["id"].startswith(prefix)}
    edges = [e for e in data["edges"] if e["source"] in inside or e["target"] in inside]
    keep = inside | {e["source"] for e in edges} | {e["target"] for e in edges}
    return {"nodes": [n for n in data["nodes"] if n["id"] in keep], "edges": edges}
