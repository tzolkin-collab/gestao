"""As ações das IAs: o pedido delas (com o segredo da ponte), o sim do dono e os modos."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.api.browser import agent_only
from gestao.db import get_session
from gestao.services import agent_actions, owner_gate, whatsapp_agents

router = APIRouter(tags=["ações das IAs"])
SessionDep = Annotated[Session, Depends(get_session)]
Payload = Annotated[dict[str, Any], Body()]


@router.post("/acoes/call", dependencies=[Depends(agent_only)])
def call(request: Request, session: SessionDep, data: Payload) -> dict[str, Any]:
    action = data.get("action")
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    remote = params.get("remote") is True
    try:
        if action == "list":
            text = agent_actions.list_text(
                session, str(params.get("group") or ""), int(params.get("request") or 0), remote
            )
        elif action == "do":
            text = agent_actions.ask(
                session,
                request.app,
                str(params.get("key") or ""),
                params.get("data") or {},
                str(params.get("why") or ""),
                str(params.get("author") or ""),
                remote,
            )
        elif action == "social":
            text = agent_actions.social_text(
                session,
                str(params.get("network") or ""),
                str(params.get("what") or ""),
                str(params.get("media") or ""),
                str(params.get("account") or ""),
            )
        else:
            raise agent_actions.ActionError("Ação desconhecida.")
    except (agent_actions.ActionError, whatsapp_agents.AgentAccessError, TypeError) as error:
        return {"ok": False, "error": str(error)}
    except ValueError:
        return {"ok": False, "error": "Um dos números não está certo."}
    return {"ok": True, "data": {"texto": text}}


def _owner(request: Request) -> None:
    if not owner_gate.trusted(request.headers):
        raise HTTPException(403, "Só você decide isto, na tela do gestão.")


@router.post("/acoes/pedidos/{request_id}", dependencies=[Depends(_owner)])
def decide(request: Request, session: SessionDep, request_id: int, data: Payload) -> dict[str, Any]:
    try:
        row = agent_actions.decide(session, request.app, request_id, data.get("yes") is True)
    except agent_actions.ActionError as error:
        raise HTTPException(409, str(error)) from None
    said = "Recusado. Nada foi feito." if row.state == "refused" else row.result
    return {"state": row.state, "message": said}


# Embaixo de /api/ai/permissoes: o túnel do celular não passa, só a tela do PC muda.
@router.get("/ai/permissoes/acoes")
def get_modes(session: SessionDep) -> dict[str, Any]:
    return agent_actions.permissions(session)


@router.put("/ai/permissoes/acoes")
def put_mode(request: Request, session: SessionDep, data: Payload) -> dict[str, Any]:
    if not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "As permissões das IAs só mudam pela tela do gestão, no PC.")
    try:
        agent_actions.set_mode(session, str(data.get("key")), str(data.get("mode")))
    except agent_actions.ActionError as error:
        raise HTTPException(422, str(error)) from None
    return agent_actions.permissions(session)
