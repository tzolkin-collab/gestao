"""Rotas das prévias: o agente sobe e mostra programas (com o segredo da ponte); a tela
lista e para as prévias da sessão aberta."""

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from gestao.api.browser import agent_only
from gestao.api.sessions import runner_of
from gestao.api.workbench import same_origin
from gestao.services import agents
from gestao.services.previews import PreviewError, Previews, shots_dir

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]


def previews_of(request: Request) -> Previews:
    app = request.app
    if getattr(app.state, "previews", None) is None:
        vault = Path(app.state.settings.vault_dir)
        app.state.previews = Previews(shots_dir(vault), vault / ".gestao" / "previas.json")
        app.state.previews.revive()  # o que um reinício à força derrubou volta sozinho
    return app.state.previews


def _folder(request: Request, chat_id: str, raw: str) -> Path:
    """A pasta pedida pelo agente; relativa, conta a partir da pasta da sessão."""
    store = runner_of(request)._store()
    try:
        base = agents.workdir_of(store.get(chat_id), store.root) if chat_id else store.root
    except (LookupError, ValueError):
        base = store.root
    if not raw.strip():
        return base
    path = Path(raw.strip())
    return path if path.is_absolute() else (base / path).resolve()


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


@router.post("/ai/previews/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    previews = previews_of(request)
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    chat = str(params.get("chat", ""))
    name = str(params.get("name", "") or "")
    action = str(data.get("action", ""))
    try:
        if action == "start":
            folder = _folder(request, chat, str(params.get("cwd", "")))
            env = params.get("env") if isinstance(params.get("env"), dict) else None
            answer: Any = previews.start(
                chat, name, str(params.get("command", "")), folder, _int(params.get("port")), env
            )
        elif action == "open":
            answer = previews.open(chat, name, str(params.get("url", "")))
        elif action == "shot":
            answer = previews.shot(
                chat,
                name,
                str(params.get("url", "") or ""),
                _int(params.get("width")) or 1280,
                _int(params.get("height")) or 800,
            )
        elif action == "logs":
            item = previews.get(chat, name)
            answer = {"log": item.tail(_int(params.get("lines")) or 60)}
        elif action == "list":
            answer = {"running": previews.of_chat(chat), "recipes": previews.book.recipes()}
        elif action == "stop":
            answer = {"stopped": previews.stop(chat, name or previews.get(chat, "").name)}
        else:
            raise PreviewError(f"Ação desconhecida: {action}")
    except PreviewError as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, "data": answer}


@router.get("/ai/chats/{chat_id}/previews", dependencies=[Depends(same_origin)])
def chat_previews(request: Request, chat_id: str) -> list[dict[str, Any]]:
    return previews_of(request).of_chat(chat_id)


@router.post("/ai/chats/{chat_id}/previews/stop", dependencies=[Depends(same_origin)])
def stop_preview(request: Request, chat_id: str, data: Payload) -> dict[str, bool]:
    try:
        return {"stopped": previews_of(request).stop(chat_id, str(data.get("name", "")))}
    except PreviewError as error:
        raise HTTPException(404, str(error)) from None


@router.get("/ai/chats/{chat_id}/previews/shot", dependencies=[Depends(same_origin)])
def preview_shot(request: Request, chat_id: str, name: str = "") -> FileResponse:
    try:
        item = previews_of(request).get(chat_id, name)
    except PreviewError as error:
        raise HTTPException(404, str(error)) from None
    if not item.shot or not Path(item.shot).is_file():
        raise HTTPException(404, "Sem foto.")
    return FileResponse(item.shot, media_type="image/png")
