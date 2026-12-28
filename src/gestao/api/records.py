"""API JSON dos registros. É a mesma que a interface usa."""

import logging
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from gestao.api.screen import from_screen
from gestao.db import get_session
from gestao.domain.collections import COLLECTIONS, Collection
from gestao.services import record_pages, writes
from gestao.services.records import RecordService
from gestao.services.vault import Vault, VaultError

router = APIRouter(tags=["registros"])
log = logging.getLogger(__name__)


def collection_from_path(slug: str) -> Collection:
    try:
        return COLLECTIONS[slug]
    except KeyError:
        raise HTTPException(404, f"Coleção desconhecida: {slug}.") from None


def record_service(session: Annotated[Session, Depends(get_session)]) -> RecordService:
    return RecordService(session)


CollectionDep = Annotated[Collection, Depends(collection_from_path)]
ServiceDep = Annotated[RecordService, Depends(record_service)]
Payload = Annotated[dict[str, Any], Body()]


@router.get("/c/{slug}")
def list_records(
    collection: CollectionDep, service: ServiceDep, q: str = ""
) -> list[dict[str, Any]]:
    return [record.to_dict() for record in service.find(collection, query=q)]


@router.post("/c/{slug}", status_code=201)
def create_record(
    collection: CollectionDep, service: ServiceDep, data: Payload, request: Request
) -> dict[str, Any]:
    record = service.create(collection, data)
    service.session.commit()
    if collection.slug in record_pages.ALWAYS:  # todo projeto, contato… tem página no cofre
        vault = Vault(request.app.state.settings.vault_dir)
        vault.ensure()
        record_pages.ensure_page(service.session, vault, collection.slug, record.id)
    return _with_notice(record.to_dict(), service)


@router.patch("/c/{slug}/{record_id}")
def update_record(
    collection: CollectionDep, service: ServiceDep, record_id: str, data: Payload, request: Request
) -> dict[str, Any]:
    record = service.update(collection, record_id, data)
    service.session.commit()
    # Nome novo (ou projeto pai novo): a página no cofre acompanha.
    if collection.slug in record_pages.FOLDERS and (
        collection.title.name in data or "parent_id" in data
    ):
        vault = Vault(request.app.state.settings.vault_dir)
        try:
            if collection.slug == "projetos" and "parent_id" in data:
                for project in record.family:  # os filhos vão junto com a pasta
                    record_pages.ensure_page(service.session, vault, "projetos", project.id)
            record_pages.follow(service.session, vault, collection.slug, record.id)
        except (VaultError, OSError) as error:
            log.warning("O cofre não acompanhou %s/%s: %s", collection.slug, record.id, error)
    # O número da mudança, para a tela oferecer "Desfazer" (POST /api/changes/{n}/undo).
    changed = {"mudanca": writes.last_seq(service.session, record.id)}
    return _with_notice(record.to_dict() | changed, service)


def _with_notice(payload: dict[str, Any], service: RecordService) -> dict[str, Any]:
    """Junta o aviso da gravação ("virou subcontato de…"), que a tela mostra."""
    if service.notice:
        payload["aviso"] = service.notice
    return payload


@router.delete("/c/{slug}/{record_id}", status_code=204, dependencies=[Depends(from_screen)])
def delete_record(
    request: Request, collection: CollectionDep, service: ServiceDep, record_id: str
) -> Response:
    service.delete(collection, record_id)
    service.session.commit()
    from gestao.services import record_pages  # evita import circular

    # A página vazia do registro vai junto para a lixeira do cofre; o cofre fora do ar
    # não impede apagar.
    with suppress(Exception):
        record_pages.sweep_deleted(service.session, Vault(request.app.state.settings.vault_dir))
    return Response(status_code=204)


@router.get("/search")
def search(service: ServiceDep, q: str = "", lista: str = "") -> list[dict[str, str]]:
    if lista and lista not in COLLECTIONS:
        raise HTTPException(404, "Lista desconhecida.")
    return [
        {"collection": c.slug, "label": c.label, "icon": c.icon, "id": r.id, "title": str(r)}
        for c, r in service.search(q, lista=lista, limit=40 if lista else 12)
    ]
