"""A rota do conector remoto (`/api/mcp`): só atende pedidos marcados pelo túnel."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from gestao.services import connector

router = APIRouter(tags=["conector"])


def _error(code: int, message: str, status: int) -> JSONResponse:
    body = {"jsonrpc": "2.0", "id": None, "error": {"code": code, "message": message}}
    return JSONResponse(body, status_code=status)


@router.post("/mcp")
async def mcp(request: Request) -> Response:
    if not connector.is_marked(request.headers.get(connector.MARK)):
        raise HTTPException(403, "Esta rota só atende o conector, pela nuvem.")
    try:
        message = await request.json()
    except ValueError:
        return _error(-32700, "JSON inválido.", 400)
    if not isinstance(message, dict):
        return _error(-32600, "Pedido inválido: mande uma mensagem JSON-RPC por vez.", 400)
    state = request.app.state
    write = (
        state.settings.connector_write
        and request.headers.get(connector.SCOPE) == connector.WRITE_SCOPE
    )
    client = request.headers.get(connector.CLIENT, "")
    reply = await run_in_threadpool(state.connector.handle, message, client, write)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.get("/mcp")
def mcp_stream() -> Response:
    """O MCP por HTTP permite abrir um canal de avisos por GET; aqui não há avisos."""
    return Response(status_code=405, headers={"Allow": "POST"})
