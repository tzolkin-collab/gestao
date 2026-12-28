"""Ligar e desligar os módulos do app (página Marketplace)."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request

from gestao.services import owner_gate
from gestao.services.modules import MODULES, Switchboard

router = APIRouter(tags=["módulos"])
Payload = Annotated[dict[str, Any], Body()]


def board_of(request: Request) -> Switchboard:
    state = request.app.state
    if getattr(state, "modules", None) is None:
        state.modules = Switchboard()
    return state.modules


@router.get("/modules")
def modules_state(request: Request) -> dict[str, Any]:
    board = board_of(request)
    return {"app": board.running(), "on": board.state()}


@router.post("/modules/app")
def app_report(request: Request, data: Payload) -> dict[str, Any]:
    """O app da área de trabalho passa aqui: {"wallpaper": true, …} → o que foi pedido."""
    return board_of(request).report(data)


@router.post("/modules/{key}")
def switch_module(key: str, request: Request, data: Payload) -> dict[str, Any]:
    # Um deles abre o microfone e outro a câmera: só a tela do app no PC pede isso, nunca um
    # comando solto de um agente (o navegador sempre manda a origem num POST).
    if not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "Os módulos só mudam pela tela do gestão, no PC.")
    module = MODULES.get(key)
    if module is None:
        raise HTTPException(404, "Módulo desconhecido.")
    board = board_of(request)
    if not board.running():
        raise HTTPException(409, "O app do PC não está aberto. Abra o gestão e tente de novo.")
    on = data.get("on") is True
    if not board.ask(key, on):
        raise HTTPException(504, f"{module.label}: o app não conseguiu mudar. Tente de novo.")
    return {"on": board.state(), "message": f"{module.label} {'ligado' if on else 'desligado'}."}
