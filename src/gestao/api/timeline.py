"""Linha do tempo: os dados da tela e o "Salvar como .canvas"."""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.i18n import original
from gestao.models import Project
from gestao.services import record_pages, timeline, writes
from gestao.services.vault import Vault

router = APIRouter(tags=["linha do tempo"])
SessionDep = Annotated[Session, Depends(get_session)]


def window(days: int) -> tuple[date, date]:
    today = date.today()
    return today - timedelta(days=max(min(days, 365), 1) - 1), today


@router.get("/timeline")
def timeline_data(request: Request, session: SessionDep, dias: int = 14, projeto: str = "") -> dict:
    start, end = window(dias)
    vault = Vault(request.app.state.settings.vault_dir)
    return timeline.view(session, vault, start, end, projeto or None)


@router.post("/changes/{seq}/undo")
def undo_change(request: Request, session: SessionDep, seq: int) -> dict:
    """Desfaz uma mudança do log (de um agente, de uma integração ou da própria tela):
    o registro volta ao retrato anterior. Só a última mudança de cada registro."""
    vault = Vault(request.app.state.settings.vault_dir)
    try:
        return {"text": writes.undo(session, vault, seq)}
    except writes.WriteError as error:
        raise HTTPException(409, str(error)) from None


@router.post("/timeline/canvas")
@original()
def save_canvas(
    request: Request, session: SessionDep, payload: Annotated[dict[str, Any], Body()]
) -> dict:
    """Grava a linha do tempo como JSON Canvas no cofre: na base do projeto
    (`tracking.canvas`) ou, sem projeto, em `Linha do tempo.canvas`."""
    start, end = window(int(payload.get("dias") or 14))
    project_id = payload.get("projeto") or None
    vault = Vault(request.app.state.settings.vault_dir)
    pages = record_pages.page_index(vault)
    data = timeline.view(session, vault, start, end, project_id, pages)
    folder = record_pages.project_folder(vault, project_id, pages) if project_id else None
    if project_id and session.get(Project, project_id) and folder:
        path = f"{folder}/tracking.canvas"
    else:
        path = "Linha do tempo.canvas"
    timeline.write_canvas(vault, path, data, pages)
    return {"path": path}
