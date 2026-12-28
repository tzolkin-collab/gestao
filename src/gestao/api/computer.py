"""Rotas do controle nativo do computador: os agentes pedem ações (com o segredo da
ponte) e a tela da IA liga, desliga e revoga aplicativos."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.browser import agent_only
from gestao.api.workbench import same_origin
from gestao.services import agents, owner_gate, quick_screen
from gestao.services.desktop import Desktop, DesktopError

router = APIRouter(tags=["computador"])
Payload = Annotated[dict[str, Any], Body()]
_SHOTS = "Anexos/computador"


def desktop_of(request: Request) -> Desktop:
    desktop = getattr(request.app.state, "desktop", None)
    if desktop is None:
        folder = Path(request.app.state.settings.vault_dir) / ".gestao"
        desktop = request.app.state.desktop = Desktop(folder)
        app = request.app
        desktop.guard.on_end = lambda chats: _end_turns(app, chats)
    return desktop


def _end_turns(app: Any, chats: list[str]) -> None:
    """Esc duas vezes: para o turno de quem estava no controle do computador."""
    for chat in chats:
        agents.stop(chat)
    close_recording(app)


def user_wrote(request: Request, chat_id: str) -> None:
    """Uma mensagem dele na conversa devolve o controle do computador a ela."""
    desktop = getattr(request.app.state, "desktop", None)
    if desktop is not None:
        desktop.guard.resume(chat_id)


@router.post("/computer/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    action = str(data.get("action", ""))
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    try:
        answer = desktop_of(request).call(action, params, chat=str(data.get("chat") or ""))
    except DesktopError as error:
        return {"ok": False, "error": str(error)}
    except TypeError:
        return {"ok": False, "error": "Argumentos inválidos para esta ação."}
    image = answer.pop("png", None)
    if image:  # a captura vai para o cofre; o agente abre o arquivo pelo caminho
        folder = Path(request.app.state.settings.vault_dir) / _SHOTS
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S-%f")[:-3]  # várias por segundo
        file = folder / f"{stamp}.png"
        file.write_bytes(image)
        answer["path"] = str(file.resolve())
    video, grid = answer.pop("mp4", None), answer.pop("mosaico_png", None)
    if video and grid:  # gravação: o vídeo e o mosaico vão para o cofre, e o wallpaper mostra
        vault = Path(request.app.state.settings.vault_dir)
        folder = vault / _SHOTS
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
        (folder / f"{stamp} gravação.mp4").write_bytes(video)
        (folder / f"{stamp} mosaico.png").write_bytes(grid)
        answer["video"] = str((folder / f"{stamp} gravação.mp4").resolve())
        answer["mosaico"] = str((folder / f"{stamp} mosaico.png").resolve())
        request.app.state.last_recording = {
            "video": f"{_SHOTS}/{stamp} gravação.mp4",
            "mosaico": f"{_SHOTS}/{stamp} mosaico.png",
            "segundos": answer.get("segundos", 0),
            "quadros": answer.get("quadros", 0),
            "at": stamp,
        }
    long = answer.pop("longa", None)
    if long:
        answer.update(_keep_long(request, long))
    return {"ok": True, "data": answer}


def _keep_long(request: Request, long: dict[str, Any]) -> dict[str, Any]:
    """A gravação longa terminou: vai para o cofre, ganha o mosaico e, com passos
    marcados, o vídeo narrado com legenda."""
    import shutil
    import subprocess

    from gestao.services import desktop, screen_video

    settings = request.app.state.settings
    folder = Path(settings.vault_dir) / _SHOTS
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
    raw, grid = folder / f"{stamp} gravação.mp4", folder / f"{stamp} mosaico.png"
    shutil.move(long["path"], raw)
    shutil.rmtree(Path(long["path"]).parent, ignore_errors=True)
    seconds = max(1, int(long["segundos"]))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        desktop.mosaic_command(raw, seconds, grid),
        capture_output=True,
        timeout=60,
        creationflags=flags,
    )
    out: dict[str, Any] = {
        "video": str(raw.resolve()),
        "segundos": long["segundos"],
        "quadros": desktop.MOSAIC,
    }
    record = {
        "video": f"{_SHOTS}/{raw.name}",
        "segundos": long["segundos"],
        "quadros": desktop.MOSAIC,
    }
    if grid.is_file():
        out["mosaico"] = str(grid.resolve())
        record["mosaico"] = f"{_SHOTS}/{grid.name}"
    marks = [(float(at), str(text)) for at, text in long.get("marcas", [])]
    if marks:
        final = folder / f"{stamp} vídeo narrado.mp4"
        try:
            made = screen_video.compose(
                raw,
                marks,
                float(long["segundos"]),
                final,
                settings.whisper_python,
                settings.voice_models,
            )
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            out["aviso"] = f"Não montei o vídeo narrado: {error}"
        else:
            out["narrado"] = str(final.resolve())
            out["narrado_segundos"] = made["segundos"]
            out["passos"] = made["passos"]
            record["narrado"] = f"{_SHOTS}/{final.name}"
    record["at"] = stamp
    request.app.state.last_recording = record
    return out


@router.post("/computer/gravacao/parar", dependencies=[Depends(same_origin)])
def stop_recording(request: Request) -> dict[str, Any]:
    """Fecha a gravação longa que ficou aberta (o turno acabou ou foi parado) e guarda o
    que já foi gravado, com o vídeo narrado dos passos marcados."""
    return close_recording(request.app)


def close_recording(app: Any) -> dict[str, Any]:
    desktop = getattr(app.state, "desktop", None)
    if desktop is None or getattr(desktop, "_recording", None) is None:
        return {"ok": False}
    try:
        answer = desktop.call("record_long", {"action": "parar"})
    except DesktopError as error:
        return {"ok": False, "error": str(error)}
    long = answer.pop("longa", None)
    fake = type("R", (), {"app": app})()
    return {"ok": True, **(_keep_long(fake, long) if long else {})}


@router.get("/computer/gravacao", dependencies=[Depends(same_origin)])
def last_recording(request: Request) -> dict[str, Any]:
    """A última gravação da tela (vídeo e mosaico, caminhos no cofre), para o wallpaper."""
    return getattr(request.app.state, "last_recording", None) or {}


@router.get("/computer/status", dependencies=[Depends(same_origin)])
def status(request: Request) -> dict[str, Any]:
    return desktop_of(request).status()


@router.post("/computer/rapido", dependencies=[Depends(same_origin)])
def quick(request: Request, data: Payload) -> dict[str, Any]:
    if not owner_gate.trusted(request.headers):  # age sem aprovação: um agente não passa
        raise HTTPException(403, "Só a voz e as telas da Gestão usam este atalho.")
    return _quick(request, data)


def _quick(request: Request, data: dict[str, Any]) -> dict[str, Any]:
    """Um pedido falado que é uma ação fixa ("desce a página"): faz na hora, sem agente.
    `feito` falso devolve o pedido ao caminho normal."""
    found = quick_screen.find(str(data.get("texto") or ""))
    if found is None:
        return {"feito": False}
    try:
        desktop_of(request).call(found[0], found[1], owner=True)
    except DesktopError as error:
        return {"feito": False, "motivo": str(error)}
    return {"feito": True}


@router.get("/computer/controle/{chat_id}", dependencies=[Depends(same_origin)])
def control_of(request: Request, chat_id: str) -> dict[str, str]:
    """Quem está com o computador nesta conversa: vazio (livre), "paused" ou "ended"."""
    return {"state": desktop_of(request).guard.state(chat_id)}


@router.post("/computer/enable", dependencies=[Depends(same_origin)])
def enable(request: Request, data: Payload) -> dict[str, Any]:
    # Só a tela do app liga a chave: o navegador sempre manda a origem num POST, e um
    # comando solto (de um agente, pelo terminal) não manda.
    if not request.headers.get("origin"):
        raise HTTPException(403, "A chave do computador só muda pela tela da Gestão.")
    desktop = desktop_of(request)
    desktop.enable(bool(data.get("enabled")))
    return desktop.status()


@router.post("/computer/forget", dependencies=[Depends(same_origin)])
def forget(request: Request, data: Payload) -> dict[str, Any]:
    desktop = desktop_of(request)
    desktop.forget(str(data.get("app", "")))
    return desktop.status()
