"""Delegar uma tarefa da Gestão aos agentes do chat (botão de IA na lista de tarefas)."""

import logging
import time
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.records import collection_from_path
from gestao.api.sessions import runner_of
from gestao.api.workbench import same_origin
from gestao.models import Project, Task
from gestao.services import agents, ai_sheet, delegation, project_unity
from gestao.services.child_sessions import SessionError
from gestao.services.records import RecordError, RecordService

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]
DONE = "concluida"
log = logging.getLogger("gestao.delegation")
_NOTE_TRIES = 4  # o banco pode estar ocupado com a gravação do próprio pedido de delegar


def _open_kids(session, task: Task) -> list[Task]:
    rows = (
        session.query(Task)
        .filter(Task.parent_id == task.id, Task.deleted_at.is_(None), Task.status != DONE)
        .order_by(Task.created_at)
    )
    return list(rows)


def _sessions(request: Request) -> dict[str, dict[str, Any]]:
    """Tarefa -> a sessão mais recente dela e se está rodando."""
    runner = runner_of(request)
    found: dict[str, dict[str, Any]] = {}
    for chat in runner._store().list():  # noqa: SLF001 — a mesma loja das sessões
        task = chat.get("task")
        if task and task not in found:  # a lista vem da mais recente para a mais antiga
            found[task] = {
                "chat": chat["id"],
                "running": runner.running(chat["id"]),
                "agents": chat.get("delegated") or [],
            }
    return found


@router.get("/ai/tasks/sessions")
def task_sessions(request: Request) -> dict[str, dict[str, Any]]:
    return _sessions(request)


@router.post("/ai/tasks/{task_id}/delegate", dependencies=[Depends(same_origin)])
def delegate(request: Request, task_id: str, data: Payload) -> dict[str, Any]:
    built = agents.build_agents(request.app.state.settings)
    pool = ai_sheet.allowed("tarefa", built)
    wanted = [k for k in pool if k in (data.get("agents") or [])]
    if not wanted:
        raise HTTPException(422, "Escolha quem faz.")
    if len(wanted) != len(agents.pick_agents(built, wanted)):
        raise HTTPException(
            422, "Essas não trabalham juntas. Escolha uma, ou duas que façam dupla."
        )
    missing = [pool[k].label for k in wanted if not pool[k].available]
    if missing:
        raise HTTPException(422, f"{' e '.join(missing)} não está instalado nesta máquina.")
    runner = runner_of(request)
    store = runner._store()  # noqa: SLF001
    with request.app.state.db.session() as session:
        task = session.get(Task, task_id)
        if task is None or task.deleted_at is not None:
            raise HTTPException(404, "Tarefa não encontrada.")
        if task.status == DONE:
            raise HTTPException(409, "Esta tarefa já está concluída.")
        parent = session.get(Task, task.parent_id) if task.parent_id else None
        if parent is not None and parent.deleted_at is not None:
            parent = None
        main = parent or task
        project = session.get(Project, main.project_id) if main.project_id else None
        if project is not None and project.deleted_at is not None:
            project = None
        options = agents.default_options()
        options["mode"] = "auto"  # ninguém está na tela para aprovar cada edição
        if project is not None:
            options["project"] = project.id
            project_unity.settle(session, options, {})
        options = agents.clean_options(options)
        both = len(wanted) > 1
        name = str(project) if project is not None else ""

        known = _sessions(request)
        if known.get(task.id, {}).get("running"):
            raise HTTPException(409, "Esta tarefa já tem uma sessão trabalhando.")
        extra = {"task": task.id, "delegated": wanted, "task_pending": True}
        if parent is None:
            kids = _open_kids(session, task)
            text = delegation.brief(task, kids, name, both)
            chat = store.create(options, title=task.title[:80], extra=extra)
            parent_chat = ""
        else:
            # Subtarefa: a sessão da tarefa mãe guarda o conjunto; esta roda dentro dela.
            mother = known.get(parent.id, {}).get("chat")
            if not mother:
                mother = store.create(
                    options, title=parent.title[:80], extra={"task": parent.id, "delegated": []}
                )["id"]
            siblings = [k for k in _open_kids(session, parent) if k.id != task.id]
            kids = []
            text = delegation.child_brief(task, parent, siblings, name, both)
            chat = store.create(
                options,
                title=task.title[:80],
                # `manual`: quem pediu foi o usuário, então a mãe não é acordada no fim.
                extra={**extra, "parent": mother, "agent": wanted[0], "manual": True},
            )
            parent_chat = mother
        try:
            runner.start_turn(chat["id"], text, [pool[k] for k in wanted], meta={"auto": "tarefa"})
        except SessionError as error:
            raise HTTPException(409, str(error)) from None
        if task.status == "a_fazer":
            try:
                RecordService(session, author="Gestão").update(
                    collection_from_path("tarefas"), task.id, {"status": "em_andamento"}
                )
                session.commit()
            except RecordError:
                session.rollback()
    labels = [pool[k].label for k in wanted]
    return {
        "chat": chat["id"],
        "parent_chat": parent_chat,
        "url": f"/ia#{chat['id']}",
        **delegation.describe(parent is not None, len(kids), labels),
    }


def record_result(app, chat: dict[str, Any], state: str) -> None:
    """Sessão de uma tarefa delegada terminou: o app anota o resultado na tarefa."""
    task_id = chat.get("task")
    if not task_id or not chat.get("task_pending"):
        return
    replies = [m for m in chat["messages"] if m["role"] != "user"]
    answer = replies[-1]["text"] if replies else ""
    who = " e ".join(agents.agent_label(k) for k in chat.get("delegated") or []) or "Agente"
    block = delegation.result_note(who, chat["id"], answer, state, datetime.now())
    for attempt in range(1, _NOTE_TRIES + 1):
        with app.state.db.session() as session:
            task = session.get(Task, task_id)
            if task is None or task.deleted_at is not None:
                return
            try:
                RecordService(session, author="Gestão").update(
                    collection_from_path("tarefas"),
                    task.id,
                    {"notes": delegation.with_note(task.notes, block)},
                )
                session.commit()
                break
            except RecordError:
                session.rollback()
                return
            except Exception:  # noqa: BLE001 — banco ocupado ou linha mudada: tenta de novo
                session.rollback()
                if attempt == _NOTE_TRIES:
                    log.exception("tarefa %s: o resultado da sessão não foi anotado", task_id)
                    return
        time.sleep(0.25 * attempt)
    store = runner_of_app(app)._store()  # noqa: SLF001
    store.update(chat["id"], lambda fresh: fresh.pop("task_pending", None))


def runner_of_app(app):
    from types import SimpleNamespace

    return runner_of(SimpleNamespace(app=app))  # type: ignore[arg-type]
