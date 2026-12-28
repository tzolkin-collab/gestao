"""Chamadas do Google Meet para a tela Meet (só leitura)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from gestao.db import get_session
from gestao.integrations import build_google, meet
from gestao.services import minutes
from gestao.services.vault import Vault

router = APIRouter(tags=["meet"])
SessionDep = Annotated[Session, Depends(get_session)]


def _answer(session: Session, read) -> dict[str, Any]:
    try:
        data = read()
        session.commit()  # o token pode ter sido renovado
        return {"ok": True, **data}
    except meet.MeetProblem as problem:
        session.rollback()
        return {
            "ok": False,
            "kind": problem.kind,
            "message": str(problem),
            "enable_url": meet.ENABLE_URL,
        }


@router.get("/meet/calls")
def calls(
    request: Request, session: SessionDep, fresh: bool = False, limite: int = 25
) -> dict[str, Any]:
    google = build_google(request.app.state.settings)
    limit = max(1, min(limite, 100))
    return _answer(session, lambda: {"calls": meet.calls(google, session, limit, fresh)})


@router.get("/meet/calls/{record_id}")
def call(request: Request, session: SessionDep, record_id: str) -> dict[str, Any]:
    google = build_google(request.app.state.settings)
    return _answer(session, lambda: {"call": meet.call(google, session, record_id)})


@router.get("/meet/recordings/{file_id}/video")
def recording(request: Request, session: SessionDep, file_id: str):
    """A gravação tocando no app: o vídeo vem do Drive com o token da conta, aos
    pedaços, e o player pode pular para qualquer ponto."""
    google = build_google(request.app.state.settings)
    try:
        status, headers, chunks, close = meet.recording(
            google, session, file_id, request.headers.get("range", "")
        )
        session.commit()  # o token pode ter sido renovado
    except meet.MeetProblem as problem:
        session.rollback()
        return JSONResponse(
            {"ok": False, "kind": problem.kind, "message": str(problem)}, status_code=409
        )
    return StreamingResponse(
        chunks, status_code=status, headers=headers, background=BackgroundTask(close)
    )


@router.get("/drive/files/{file_id}/pdf")
def drive_pdf(request: Request, session: SessionDep, file_id: str):
    """Um Documento, Planilha ou Apresentação do Google em PDF, para a prévia do Drive."""
    google = build_google(request.app.state.settings)
    try:
        status, headers, chunks, close = meet.recording(
            google, session, file_id, export="application/pdf"
        )
        session.commit()
    except meet.MeetProblem as problem:
        session.rollback()
        return JSONResponse(
            {"ok": False, "kind": problem.kind, "message": str(problem)}, status_code=409
        )
    return StreamingResponse(
        chunks, status_code=status, headers=headers, background=BackgroundTask(close)
    )


@router.get("/meetings/minutes/pending")
def minutes_pending(request: Request, session: SessionDep) -> dict[str, Any]:
    """Reuniões com transcrição guardada e sem ata."""
    vault = Vault(request.app.state.settings.vault_dir)
    return {
        "meetings": [
            {"id": m.id, "title": m.title, "day": m.day.isoformat() if m.day else None}
            for m in minutes.pending(session, vault)
        ]
    }


@router.post("/meetings/{meeting_id}/minutes")
def write_minutes(request: Request, session: SessionDep, meeting_id: str) -> dict[str, Any]:
    """O botão "Gerar ata": um agente lê a transcrição e a reunião ganha resumo,
    decisões e tarefas no projeto. Leva até alguns minutos."""
    from gestao.services import agents

    settings = request.app.state.settings
    try:
        message = minutes.generate(
            session, Vault(settings.vault_dir), meeting_id, agents.build_agents(settings)
        )
    except minutes.MinutesError as error:
        session.rollback()
        raise HTTPException(409, str(error)) from None
    return {"message": message}
