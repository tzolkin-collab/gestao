"""A tela Configurar: guarda chaves e liga o servidor na nuvem. Só pela tela, neste PC."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.modules import board_of
from gestao.api.sessions import runner_of
from gestao.services import owner_gate, setup

router = APIRouter(tags=["configurar"])
Payload = Annotated[dict[str, Any], Body()]


def on_this_pc(request: Request) -> None:
    """Chaves não entram pelo celular nem por um agente: só pela tela deste computador."""
    if owner_gate.from_device(request.headers) or not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "Configure pela tela do gestão, no PC.")


def _idle(request: Request) -> None:
    """Gravar uma chave religa o servidor, e isso cortaria a resposta de um agente."""
    if runner_of(request).status()["running"]:
        raise HTTPException(409, "Uma IA está respondendo agora. Espere ela terminar e salve.")


def _after(request: Request, said: str) -> dict[str, Any]:
    if board_of(request).running():  # o app da área de trabalho vê a mudança e religa sozinho
        return {"message": f"{said} O app está se atualizando.", "restarts": True}
    return {"message": f"{said} Feche e abra o gestão para valer.", "restarts": False}


@router.post("/setup/nuvem/comando", dependencies=[Depends(on_this_pc)])
def server_command(request: Request, data: Payload) -> dict[str, str]:
    settings = request.app.state.settings
    if not setup.device_code(settings):
        _idle(request)
    try:
        return {"command": setup.server_command(settings, str(data.get("dominio") or ""))}
    except setup.SetupError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/setup/nuvem/ligar", dependencies=[Depends(on_this_pc)])
def connect(request: Request, data: Payload) -> dict[str, Any]:
    _idle(request)
    try:
        name = setup.connect(request.app.state.settings, str(data.get("endereco") or ""))
    except setup.SetupError as error:
        raise HTTPException(422, str(error)) from None
    return _after(request, f"Servidor ligado. Este computador entrou como “{name}”.")


@router.post("/setup/{key}", dependencies=[Depends(on_this_pc)])
def save(key: str, request: Request, data: Payload) -> dict[str, Any]:
    _idle(request)
    try:
        title = setup.save(request.app.state.settings, key, data)
    except setup.SetupError as error:
        raise HTTPException(422, str(error)) from None
    return _after(request, f"{title}: chaves guardadas.")
