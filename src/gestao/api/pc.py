"""A tela PC: o dono vê a tela do computador, toca, digita, usa a energia e manda pedidos
ao Atom, pela janela do app ou pelo celular pareado.

Tudo aqui depende da chave do computador (IA › Ambiente › Computador), que só muda na
tela do PC. As ações só obedecem a uma tela da Gestão (`services/owner_gate.py`): um
agente no PC continua limitado às ferramentas dele, com aprovação por aplicativo.
"""

import contextlib
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from gestao.api.computer import desktop_of
from gestao.api.workbench import same_origin
from gestao.services import brand, owner_gate, pc_mirror, remote_control
from gestao.services.desktop import DesktopError

Payload = Annotated[dict[str, Any], Body()]


def owner_only(request: Request) -> None:
    if not owner_gate.trusted(request.headers):
        raise HTTPException(403, "Só a tela da Gestão mexe no PC.")


router = APIRouter(tags=["pc"], dependencies=[Depends(same_origin)])
_act = Depends(owner_only)


def _folder(request: Request) -> Path:
    return Path(request.app.state.settings.vault_dir) / ".gestao"


def _who(request: Request) -> str:
    return "celular" if owner_gate.from_device(request.headers) else "PC"


def _do(
    request: Request, action: str, params: dict[str, Any], said: str, data: dict[str, Any]
) -> dict[str, Any]:
    try:
        answer = desktop_of(request).call(action, params, owner=True)
    except DesktopError as error:
        raise HTTPException(409, str(error)) from error
    except (TypeError, ValueError):
        raise HTTPException(422, "Pedido inválido.") from None
    pc_mirror.note(_folder(request), _who(request), said)
    window = answer.get("janela", "")
    if chat_id := str(data.get("chat") or "")[:64]:
        _in_chat(request, chat_id, f"{said} · {window}" if window else said)
    return {"ok": True, "janela": window}


def _in_chat(request: Request, chat_id: str, line: str) -> None:
    """O que o dono fez pela aba PC de uma conversa fica anotado nela: o agente lê na
    próxima resposta. Ações seguidas entram na mesma anotação, uma por linha."""
    from datetime import datetime

    from gestao.api.ai import _store

    now = datetime.now()
    entry = f"- {now:%H:%M:%S} {line}"

    def record(chat: dict) -> None:
        last = chat["messages"][-1] if chat["messages"] else {}
        if last.get("auto") == "pc":
            last["text"] += f"\n{entry}"
        else:
            stamp = now.isoformat(timespec="seconds")
            chat["messages"].append({"role": "user", "auto": "pc", "text": entry, "at": stamp})

    # Conversa apagada ou id estranho: a ação já foi feita e está no registro.
    with contextlib.suppress(LookupError, ValueError, OSError):
        _store(request).update(chat_id, record)


@router.get("/pc/status")
def status(request: Request) -> dict[str, Any]:
    state = desktop_of(request).status()
    return {
        "ligado": state["enabled"],
        "suportado": state["supported"],
        "celular": owner_gate.from_device(request.headers),
        "acoes": pc_mirror.recent(_folder(request)),
    }


@router.get("/pc/tela")
def screen(
    request: Request, tela: int | None = None, largura: int = 960, sabe: str = ""
) -> Response:
    """A imagem da tela. `sabe` é a marca (X-Marca) do quadro que a tela já tem: sem
    mudança, responde 204 sem corpo, que pelo túnel do celular é quase de graça."""
    try:
        found = pc_mirror.shot(desktop_of(request), tela, largura, sabe[:64])
    except DesktopError as error:
        raise HTTPException(409, str(error)) from error
    headers = {
        "Cache-Control": "no-store",
        "X-Tela": str(found["tela"]),
        "X-Telas": str(found["telas"]),
        "X-Travado": "1" if found["travado"] else "0",
        "X-Marca": found["marca"],
    }
    if not found["imagem"]:
        return Response(status_code=204, headers=headers)
    return Response(found["imagem"], media_type=found["tipo"], headers=headers)


@router.get("/pc/fluxo")
def stream(
    request: Request, tela: int | None = None, largura: int = 960, qps: int = 8
) -> StreamingResponse:
    """A tela ao vivo: um pedido, uma linha JSON por quadro que mudou (pc_mirror.frames)."""
    return StreamingResponse(
        pc_mirror.frames(desktop_of(request), tela, largura, qps),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
            remote_control.LATEST: "1",
        },
    )


def _screen(data: dict[str, Any]) -> int | None:
    return int(data["tela"]) if data.get("tela") else None


@router.post("/pc/toque", dependencies=[_act])
def tap(request: Request, data: Payload) -> dict[str, Any]:
    """{"tela", "x", "y"} com x e y de 0 a 1; "botao": "direito" e "duplo" opcionais."""
    button = "direito" if str(data.get("botao", "")).startswith("dir") else "esquerdo"
    params = {
        "screen": _screen(data),
        "fx": data.get("x"),
        "fy": data.get("y"),
        "button": button,
        "double": bool(data.get("duplo")),
    }
    kind = "Clique duplo" if params["double"] else f"Clique {button}"
    spot = f"{float(data.get('x') or 0):.2f}, {float(data.get('y') or 0):.2f}"
    return _do(request, "tap", params, f"{kind} em ({spot})", data)


@router.post("/pc/rolar", dependencies=[_act])
def wheel(request: Request, data: Payload) -> dict[str, Any]:
    amount = max(-10, min(10, int(data.get("quanto") or -3)))
    params = {
        "screen": _screen(data),
        "fx": data.get("x", 0.5),
        "fy": data.get("y", 0.5),
        "amount": amount,
    }
    return _do(
        request, "wheel", params, f"Rolagem {'para baixo' if amount < 0 else 'para cima'}", data
    )


@router.post("/pc/texto", dependencies=[_act])
def type_text(request: Request, data: Payload) -> dict[str, Any]:
    text = str(data.get("texto") or "")[:2000]
    if not text:
        raise HTTPException(422, "Escreva o que digitar.")
    # O que foi digitado não vai para o registro: pode ser uma senha.
    return _do(request, "type", {"text": text}, f"Digitou {len(text)} caracteres", data)


@router.post("/pc/tecla", dependencies=[_act])
def press(request: Request, data: Payload) -> dict[str, Any]:
    key = str(data.get("tecla") or "")[:40]
    return _do(request, "key", {"key": key}, f"Tecla {key}", data)


@router.post("/pc/energia", dependencies=[_act])
def power(request: Request, data: Payload) -> dict[str, Any]:
    action = str(data.get("acao") or "")
    if not desktop_of(request).status()["enabled"]:
        raise HTTPException(409, "O controle do computador está desligado no PC.")
    try:
        said = pc_mirror.power(action)
    except DesktopError as error:
        raise HTTPException(409, str(error)) from error
    pc_mirror.note(_folder(request), _who(request), f"Energia: {action}")
    return {"ok": True, "fala": said}


# -- Atom ---------------------------------------------------------------------------------


def _atom_chat(request: Request) -> dict[str, Any] | None:
    """A conversa onde o próximo pedido ao Atom entra: a mesma regra do widget do PC."""
    from gestao.api.ai import chat_list
    from gestao.api.atom import desk_of

    desk = desk_of(request)
    chats = sorted(chat_list(request), key=lambda c: str(c.get("updated", "")), reverse=True)
    target = desk.target() or (desk.open or {}).get("chat", "")
    found = next((c for c in chats if c["id"] == target), None)
    return found or next((c for c in chats if c.get("atom")), None)


def ending(text: str, room: int = 700) -> str:
    """O fim de uma resposta longa: o agente narra o caminho antes, e a resposta está nos
    últimos parágrafos. Corta sempre no começo de um parágrafo."""
    text = text.strip()
    if len(text) <= room:
        return text
    kept: list[str] = []
    for part in reversed([p.strip() for p in text.split("\n\n") if p.strip()]):
        if kept and len("\n\n".join([part, *kept])) > room:
            break
        kept.insert(0, part)
    return "… " + "\n\n".join(kept)[-room * 2 :]


def _tail(chat: dict[str, Any], count: int = 4) -> list[dict[str, str]]:
    said = [m for m in chat.get("messages", []) if m.get("role") != "system" and m.get("text")]
    return [
        {
            "de": "voce" if m.get("role") == "user" else "atom",
            "texto": str(m["text"])[:1500] if m.get("role") == "user" else ending(str(m["text"])),
            "quando": str(m.get("at", "")),
        }
        for m in said[-count:]
    ]


@router.get("/pc/atom")
def atom_state(request: Request) -> dict[str, Any]:
    from gestao.api.ai import _store
    from gestao.api.sessions import runner_of

    item = _atom_chat(request)
    if item is None:
        return {"chat": "", "titulo": "", "ocupado": False, "mensagens": []}
    chat = _store(request).peek(item["id"])
    return {
        "chat": item["id"],
        "titulo": item.get("title", ""),
        "ocupado": runner_of(request).running(item["id"]),
        "mensagens": _tail(chat),
    }


@router.post("/pc/atom", dependencies=[_act])
def atom_chat(request: Request) -> dict[str, Any]:
    """A conversa do Atom para escrever nela; cria uma se ainda não existe nenhuma. A
    mensagem em si segue pela rota de sempre das conversas."""
    from gestao.api.ai import _options, _store, settle_options

    item = _atom_chat(request)
    if item is None:
        options = _options(None)
        settle_options(request, options)
        item = _store(request).create(options, brand.current().assistant)
    return {"chat": item["id"]}
