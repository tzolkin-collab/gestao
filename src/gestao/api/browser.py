"""Rotas da ponte do navegador: a extensão busca pedidos, os agentes fazem pedidos e a
tela da IA mostra se a extensão está conectada. Cada grupo só aceita quem deve falar."""

import base64
import hmac
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.workbench import same_origin
from gestao.config import PROJECT_ROOT
from gestao.services.browser_bridge import Bridge, BridgeError

router = APIRouter(tags=["navegador"])
Payload = Annotated[dict[str, Any], Body()]

EXTENSION_DIR = PROJECT_ROOT / "extensao-navegador"
_SHOTS = "Anexos/navegador"
_MAX_SHOT = 12_000_000


def bridge_of(request: Request) -> Bridge:
    bridge = getattr(request.app.state, "browser_bridge", None)
    if bridge is None:
        folder = Path(request.app.state.settings.vault_dir) / ".gestao"
        bridge = request.app.state.browser_bridge = Bridge(folder)
        bridge.token()  # o arquivo do segredo já fica pronto para o servidor MCP
    return bridge


# -- extensão ---------------------------------------------------------------------


def _extension(request: Request) -> Bridge:
    """Só a extensão pareada. O navegador põe a origem `chrome-extension://<id>` em todo
    POST dela, e uma página comum não consegue falsificar esse cabeçalho."""
    origin = request.headers.get("origin", "")
    if not origin.startswith(("chrome-extension://", "moz-extension://")):
        raise HTTPException(403, "Só a extensão fala com esta rota.")
    bridge = bridge_of(request)
    if not bridge.pair(origin):
        raise HTTPException(403, "Outra extensão já está pareada com este app.")
    return bridge


@router.post("/browser/poll")
def poll(request: Request, data: Payload) -> dict[str, Any]:
    bridge = _extension(request)
    return {"command": bridge.poll(str(data.get("version", ""))[:20])}


@router.post("/browser/result")
def result(request: Request, data: Payload) -> dict[str, bool]:
    bridge = _extension(request)
    bridge.resolve(str(data.get("id", "")), bool(data.get("ok")), data.get("data"))
    return {"ok": True}


# -- agentes ------------------------------------------------------------------------


def agent_only(request: Request) -> None:
    """Pedido de um agente: exige o segredo do arquivo local e recusa qualquer navegador
    (páginas mandam `Origin`; o servidor MCP não manda)."""
    token = request.headers.get("x-gestao-token", "")
    expected = bridge_of(request).token()
    if request.headers.get("origin") or not hmac.compare_digest(token, expected):
        raise HTTPException(403, "Pedido sem o segredo da ponte.")


def _save_shot(request: Request, data_url: str) -> str:
    """Guarda a captura no cofre e devolve o caminho: o agente abre a imagem por ele."""
    head, _, body = data_url.partition(",")
    if "image/png" not in head or len(body) > _MAX_SHOT:
        raise BridgeError("A captura veio num formato inesperado.")
    folder = Path(request.app.state.settings.vault_dir) / _SHOTS
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{datetime.now().strftime('%Y-%m-%d %H%M%S')}.png"
    file.write_bytes(base64.b64decode(body))
    return str(file.resolve())


@router.post("/browser/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    bridge = bridge_of(request)
    action = str(data.get("action", ""))
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    try:
        answer = bridge.call(action, params)
        if action == "screenshot" and isinstance(answer, dict) and answer.get("image"):
            answer = {**answer, "image": None, "path": _save_shot(request, answer["image"])}
    except BridgeError as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, "data": answer}


# -- tela da IA ---------------------------------------------------------------------


@router.get("/browser/status", dependencies=[Depends(same_origin)])
def status(request: Request) -> dict[str, Any]:
    return {**bridge_of(request).status(), "folder": str(EXTENSION_DIR)}


@router.post("/browser/unpair", dependencies=[Depends(same_origin)])
def unpair(request: Request) -> dict[str, bool]:
    """Esquece a extensão registrada (para parear outra, ou outro navegador)."""
    if request.headers.get("origin", "").startswith(("chrome-extension://", "moz-extension://")):
        raise HTTPException(403, "A extensão não pode se desparear sozinha.")
    bridge_of(request).unpair()
    return {"ok": True}
