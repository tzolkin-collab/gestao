"""Rotas das sessões filhas: os agentes abrem e acompanham sessões (com o segredo da
ponte) e a tela pergunta o que está rodando em segundo plano."""

import logging
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request

from gestao.api.browser import agent_only
from gestao.api.workbench import project_context, same_origin
from gestao.services import agents, mesa, phone_notice
from gestao.services.child_sessions import Runner, SessionError
from gestao.services.vault import Vault

log = logging.getLogger("gestao.sessions")
router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]


def runner_of(request: Request) -> Runner:
    app = request.app
    runner = getattr(app.state, "session_runner", None)
    if runner is None:

        def store() -> agents.ChatStore:
            vault = Vault(app.state.settings.vault_dir)
            vault.ensure()
            return agents.ChatStore(vault.root)

        def project_of(project_id: str) -> dict[str, str] | None:
            return project_context(SimpleNamespace(app=app), project_id)  # type: ignore[arg-type]

        runner = app.state.session_runner = Runner(store, app.state.settings, project_of)

        def finished(chat: dict[str, Any], state: str) -> None:
            from gestao.api.delegation import record_result
            from gestao.api.modules import board_of

            record_result(app, chat, state)
            phone_notice.ai_finished(
                app.state.settings,
                chat,
                state,
                runner.took.get(chat.get("id", ""), 0.0),
                show=board_of(SimpleNamespace(app=app)).tell,  # type: ignore[arg-type]
            )

        runner.on_finish = finished
        try:
            runner.recover()  # o que o app anterior deixou rodando ou por entregar
        except Exception:  # noqa: BLE001 — a recuperação não impede o app de subir
            log.exception("não consegui recuperar os turnos interrompidos")
    return runner


def _leave(request: Request, chat_id: str, by: str, text: str) -> bool:
    vault = Vault(request.app.state.settings.vault_dir)
    vault.ensure()
    store = agents.ChatStore(vault.root)

    def leave(chat: dict[str, Any]) -> None:
        chat["recados"] = [*chat.get("recados", []), mesa.note(by, text)][-20:]

    try:
        store.update(chat_id, leave)
    except (LookupError, ValueError) as error:
        raise SessionError(str(error)) from None
    return True


@router.post("/ai/sessions/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    runner = runner_of(request)
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    chat, by = str(params.pop("chat", "")), str(params.pop("by", ""))
    action = str(data.get("action", ""))
    try:
        if action == "spawn":
            answer: Any = runner.spawn(
                chat,
                by,
                str(params.get("title", "")),
                str(params.get("request", "")),
                str(params.get("agent", "")),
                str(params.get("model", "")),
            )
        elif action == "list":
            answer = {"sessions": runner.children(chat)}
        elif action == "read":
            answer = runner.read(chat, str(params.get("id", "")))
        elif action == "message":
            answer = runner.message(chat, str(params.get("id", "")), str(params.get("text", "")))
        elif action == "stop":
            answer = {"stopped": runner.stop(chat, str(params.get("id", "")))}
        elif action == "ask_claude":
            answer = runner.ask_claude(chat, by, str(params.get("request", "")))
        elif action == "board_write":
            if mesa.is_open(chat):
                mesa.write(chat, by, str(params.get("text", "")))
                answer = {}
            else:
                # Fora do turno o recado não se perde: fica na conversa e abre o próximo.
                mesa.check_note(str(params.get("text", "")))
                answer = {"later": _leave(request, chat, by, str(params.get("text", "")))}
        elif action == "board_read":
            fresh = mesa.unread(chat, by)
            answer = {"text": mesa.as_text(fresh), "delivery": mesa.delivery(fresh)}
        elif action == "debate":
            answer = runner.debate(chat, by, params.get("rounds", 1), str(params.get("why", "")))
        else:
            raise SessionError(f"Ação desconhecida: {action}")
    except ValueError as error:  # SessionError e a recusa de uma nota da mesa
        return {"ok": False, "error": str(error)}
    return {"ok": True, "data": answer}


@router.get("/ai/sessions/status", dependencies=[Depends(same_origin)])
def status(request: Request) -> dict[str, Any]:
    from gestao.api.previews import previews_of  # previews importa este módulo

    return {**runner_of(request).status(), "previews": previews_of(request).all()}
