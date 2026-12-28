"""IA: as conversas agendadas."""

import threading
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Request

from gestao.api.ai import vault_of
from gestao.services import (
    agents,
    schedules,
)

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]


# -- agendadas -----------------------------------------------------------------


def schedule_turn(app: Any):
    """A porta por onde um agendamento roda o turno dele: a mesma dos outros turnos."""
    from types import SimpleNamespace

    from gestao.api.sessions import runner_of

    runner = runner_of(SimpleNamespace(app=app))  # type: ignore[arg-type]

    def turn(chat_id: str, prompt: str, chosen: list[agents.Agent]) -> None:
        runner.run(chat_id, prompt, chosen, origin="agendada")

    return turn


def _schedules(request: Request) -> schedules.ScheduleStore:
    return schedules.ScheduleStore(vault_of(request).root)


@router.get("/ai/schedules")
def list_schedules(request: Request) -> list[dict[str, Any]]:
    return _schedules(request).list()


@router.post("/ai/schedules", status_code=201)
def create_schedule(request: Request, data: Payload) -> dict[str, Any]:
    try:
        return _schedules(request).save(data)
    except schedules.ScheduleError as error:
        raise HTTPException(422, str(error)) from None


@router.patch("/ai/schedules/{schedule_id}")
def update_schedule(request: Request, schedule_id: str, data: Payload) -> dict[str, Any]:
    try:
        return _schedules(request).save(data, schedule_id)
    except schedules.ScheduleError as error:
        raise HTTPException(422, str(error)) from None
    except LookupError as error:
        raise HTTPException(404, str(error)) from None


@router.delete("/ai/schedules/{schedule_id}")
def delete_schedule(request: Request, schedule_id: str) -> dict[str, bool]:
    _schedules(request).delete(schedule_id)
    return {"ok": True}


@router.post("/ai/schedules/{schedule_id}/run", status_code=202)
def run_schedule(request: Request, schedule_id: str) -> dict[str, Any]:
    store = _schedules(request)
    try:
        item = store.get(schedule_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    settings = request.app.state.settings
    threading.Thread(
        target=schedules.run,
        args=(store, item, agents.build_agents(settings), settings.ai_timeout_seconds),
        kwargs={"turn": schedule_turn(request.app)},
        daemon=True,
    ).start()
    return {"ok": True, "message": "Rodando. A resposta aparece na conversa do agendamento."}
