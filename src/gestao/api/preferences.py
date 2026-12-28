"""As preferências do dono (IA › Configurações) e o que o app do PC faz com elas."""

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.modules import board_of
from gestao.i18n import t
from gestao.services import ai_sheet, owner_gate, preferences
from gestao.services.modules import SPEAKERS, VOICE_AGENTS

router = APIRouter(tags=["preferências"])
Payload = Annotated[dict[str, Any], Body()]


def _owner(request: Request) -> None:
    if not owner_gate.trusted(request.headers):
        raise HTTPException(403, "As preferências só mudam pela tela da Gestão.")


def _at_the_pc(request: Request) -> None:
    if not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "Isto só muda pela tela da Gestão no PC.")


def _vault(request: Request) -> Path:
    return Path(request.app.state.settings.vault_dir)


def _answerers() -> dict[str, str]:
    """Quem pode responder ao Atom: as que vêm no app e as cadastradas que dão conta."""
    return VOICE_AGENTS | {k: a.label for k, a in ai_sheet.allowed("atom").items()}


def _view(request: Request) -> dict[str, Any]:
    from gestao import desktop_shell

    board = board_of(request)
    return {
        "values": preferences.load(_vault(request)),
        "choices": {
            key: [[value, t(label)] for value, label in options.items()]
            for key, options in preferences.CHOICES.items()
        },
        "app": {
            "aberto": board.running(),
            "ouvir": board.state()["voz"],
            "falante": board.extra("falante"),
            "respondente": board.extra("respondente"),
            "falantes": list(SPEAKERS.items()),
            "respondentes": list(_answerers().items()),
            "iniciar": desktop_shell.autostart_enabled(),
        },
    }


@router.get("/preferencias")
def get_preferences(request: Request) -> dict[str, Any]:
    return _view(request)


@router.patch("/preferencias", dependencies=[Depends(_owner)])
def patch_preferences(request: Request, data: Payload) -> dict[str, Any]:
    try:
        return {"values": preferences.save(_vault(request), data)}
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/preferencias/iniciar", dependencies=[Depends(_at_the_pc)])
def start_with_windows(data: Payload) -> dict[str, Any]:
    from gestao import desktop_shell

    try:
        desktop_shell.set_autostart(data.get("on") is True)
    except OSError:
        raise HTTPException(500, "O Windows não deixou mudar isso.") from None
    return {"on": desktop_shell.autostart_enabled()}


@router.post("/preferencias/atom", dependencies=[Depends(_at_the_pc)])
def atom_voice(request: Request, data: Payload) -> dict[str, Any]:
    """A voz e quem responde: quem guarda e obedece é o app da área de trabalho."""
    board = board_of(request)
    if not board.running():
        raise HTTPException(409, "O app do PC não está aberto. Abra o gestão e tente de novo.")
    for key, known in (("falante", SPEAKERS), ("respondente", _answerers())):
        if key not in data:
            continue
        if data[key] not in known:
            raise HTTPException(422, "Opção desconhecida.")
        if not board.ask(key, data[key]):
            raise HTTPException(504, "O app não conseguiu mudar. Tente de novo.")
    return {"falante": board.extra("falante"), "respondente": board.extra("respondente")}
