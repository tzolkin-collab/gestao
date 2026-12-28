"""O que a pessoa cadastra em Integrações: outras IAs e webhooks."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.services import ai_sheet, my_ais, webhooks
from gestao.services.vault import Vault
from gestao.sync import RemoteError, build_remote

router = APIRouter(tags=["integrações"])
SessionDep = Annotated[Session, Depends(get_session)]
Payload = Annotated[dict[str, Any], Body()]


@router.post("/integrations/ias")
def add_ai(data: Payload, request: Request, session: SessionDep) -> dict[str, Any]:
    """Testa antes de guardar, pelo caminho de verdade do chat."""
    settings = request.app.state.settings
    try:
        item = my_ais.draft(data)
        ok, said = my_ais.try_out(my_ais.agent_of(item, settings))
        if not ok:
            raise HTTPException(422, f"Não guardei: {said}")
        my_ais.add(session, {**item, "facts": ai_sheet.look_up(item)})
    except my_ais.AiError as error:
        raise HTTPException(422, str(error)) from error
    session.commit()
    my_ais.load(session, settings)
    return {"ok": True, "message": said, "id": item["id"]}


@router.post("/integrations/ias/{key}/test")
def test_ai(key: str, request: Request, session: SessionDep) -> dict[str, Any]:
    """A pergunta de teste e, se respondeu, a ficha dela conferida de novo."""
    agent = my_ais.engines.EXTRAS.get(key)
    if agent is None:
        raise HTTPException(404, "Essa IA não está mais cadastrada.")
    ok, said = my_ais.try_out(agent)
    if ok:
        my_ais.learn(session, key)
        session.commit()
        my_ais.load(session, request.app.state.settings)
    return {"ok": ok, "message": said}


@router.post("/integrations/ias/{key}/forget")
def forget_ai(key: str, request: Request, session: SessionDep) -> dict[str, str]:
    try:
        label = my_ais.forget(session, key)
    except my_ais.AiError as error:
        raise HTTPException(404, str(error)) from error
    session.commit()
    my_ais.load(session, request.app.state.settings)
    return {"message": f"{label} saiu do gestão, e a chave foi apagada deste computador."}


# -- webhooks ---------------------------------------------------------------------------


def _collect(request: Request, session: Session) -> str:
    """Conta à nuvem quais portas valem agora. Devolve o aviso, se ela não aceitou."""
    settings = request.app.state.settings
    remote = build_remote(settings)
    if remote is None:
        return " Sem nuvem, o endereço só recebe de programas deste PC."
    try:
        webhooks.collect(session, Vault(settings.vault_dir), remote)
    except RemoteError:
        return " A nuvem não aceitou agora: por enquanto o endereço só recebe deste PC."
    return ""


@router.post("/integrations/webhooks")
def add_webhook(data: Payload, request: Request, session: SessionDep) -> dict[str, Any]:
    settings = request.app.state.settings
    cloud = str(settings.remote_url or "").split("://")[-1].strip("/")
    own = (cloud, f"127.0.0.1:{settings.port}", f"localhost:{settings.port}")
    try:
        item = webhooks.add(session, data, own)
    except webhooks.HookError as error:
        raise HTTPException(422, str(error)) from error
    session.commit()
    if item["way"] == "saida":
        return {"id": item["id"], "message": "Webhook criado. Toque em Testar para conferir."}
    return {"id": item["id"], "message": "Endereço criado." + _collect(request, session)}


@router.post("/integrations/webhooks/{key}/test")
def test_webhook(key: str, session: SessionDep) -> dict[str, Any]:
    try:
        ok, said = webhooks.ping(session, key)
    except webhooks.HookError as error:
        raise HTTPException(404, str(error)) from error
    return {"ok": ok, "message": said}


@router.post("/integrations/webhooks/{key}/resume")
def resume_webhook(key: str, session: SessionDep) -> dict[str, str]:
    try:
        label = webhooks.resume(session, key)
    except webhooks.HookError as error:
        raise HTTPException(404, str(error)) from error
    session.commit()
    return {"message": f"{label} voltou a mandar, de onde parou."}


@router.post("/integrations/webhooks/{key}/forget")
def forget_webhook(key: str, request: Request, session: SessionDep) -> dict[str, str]:
    try:
        way = webhooks._get(session, key)["way"]
        label = webhooks.forget(session, key)
    except webhooks.HookError as error:
        raise HTTPException(404, str(error)) from error
    session.commit()
    if way == "entrada":
        _collect(request, session)
    return {"message": f"{label} apagado."}


@router.post("/webhooks/{token}", status_code=202)
async def receive(token: str, request: Request) -> dict[str, Any]:
    """A porta de entrada para programas deste PC. Os de fora entram pela nuvem."""
    from starlette.concurrency import run_in_threadpool

    body = await request.body()
    if len(body) > webhooks.MAX_BODY:
        raise HTTPException(413, "Passou de 256 KB.")
    state = request.app.state

    def work() -> tuple[bool, str] | None:
        with state.db.session() as session:
            hook = webhooks.by_token(session, token)
            if hook is None:
                return None
            text = body.decode("utf-8", errors="replace")
            kind = request.headers.get("content-type", "")
            return webhooks.receive(session, Vault(state.settings.vault_dir), hook, text, kind)

    done = await run_in_threadpool(work)
    if done is None:
        raise HTTPException(404, "Webhook desconhecido.")
    if not done[0]:
        raise HTTPException(422, done[1])
    return {"ok": True}
