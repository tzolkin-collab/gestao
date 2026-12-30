"""Integrações, sincronização e o carimbo de versão que mantém a tela em dia."""

import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.api.workbench import same_origin
from gestao.db import get_session
from gestao.integrations import build_connectors, gemini, run_connector, wake
from gestao.models import Change, IntegrationRun
from gestao.services import icon_words, notices, slowness, writes
from gestao.sync import RemoteError, SyncEngine, build_remote

router = APIRouter(tags=["sistema"])
SessionDep = Annotated[Session, Depends(get_session)]

_PACKAGE = Path(__file__).resolve().parents[1]
_WATCHED = {".html", ".css", ".js"}
# Código Python só vale depois que o servidor reinicia; por isso o carimbo dele é
# a hora em que este processo subiu, e não a data do arquivo. Assim a tela nunca
# recarrega no meio do reinício nem fica presa numa versão antiga.
_BOOT = time.time_ns()


@router.get("/avisos")
def app_notices(session: SessionDep) -> list[dict[str, Any]]:
    """A faixa do topo: cota perto do fim, Google desconectado, dado de contato achado."""
    return notices.current(session=session)


@router.post("/sistema/lentidao", dependencies=[Depends(same_origin)])
def screen_slowness(data: Annotated[dict, Body()]) -> dict[str, int]:
    """O que travou nas telas (lentidao.js), para o registro de lentidão."""
    items = data.get("itens") if isinstance(data.get("itens"), list) else []
    for item in items[:50]:
        if isinstance(item, dict):
            try:
                ms = float(item.get("ms") or 0)
            except (TypeError, ValueError):
                continue
            slowness.screen(str(item.get("pagina") or ""), ms, str(item.get("oque") or ""))
    return {"anotados": len(items[:50])}


@router.get("/icones/palavras")
def icon_words_pt() -> dict[str, str]:
    """As palavras em português de cada ícone, para a busca do seletor."""
    return icon_words.words_by_icon()


@router.post("/icones/preencher", dependencies=[Depends(same_origin)])
def fill_icons(
    session: Annotated[Session, Depends(get_session)], simular: bool = False
) -> dict[str, Any]:
    """Ícone pelo assunto nas tarefas, projetos e metas que ainda não têm (o histórico
    registra cada um como mudança do Claude, e `desfazer` volta)."""
    done = writes.fill_icons(session, None if simular else "claude", dry_run=simular)
    return {"total": len(done), "itens": done}


@router.get("/version")
def version(session: SessionDep) -> dict[str, int]:
    """`code` muda quando o app muda (reinício ou arquivo de tela); `data`, a cada
    escrita no banco ou execução de integração."""
    files = (f.stat().st_mtime_ns for f in _PACKAGE.rglob("*") if f.suffix in _WATCHED)
    code = max(_BOOT, *files)
    # Escritas locais e execuções de integração (eventos novos, conta conectada).
    changes = session.scalar(select(func.max(Change.seq))) or 0
    runs = session.scalar(select(func.max(IntegrationRun.id))) or 0
    return {"code": code, "data": changes * 1_000_000 + runs}


@router.post("/integrations/{name}/run")
def run_integration(name: str, request: Request, session: SessionDep) -> dict[str, bool | str]:
    connector = build_connectors(request.app.state.settings).get(name)
    if connector is None:
        raise HTTPException(404, f"Integração desconhecida: {name}.")
    result = run_connector(connector, session)
    message = result.message
    if name == "google" and result.ok:  # contatos, convidados, Meet e páginas, como no automático
        from gestao.services import google_sync
        from gestao.services.vault import Vault

        settings = request.app.state.settings
        message += " " + google_sync.after_calendar(connector, session, Vault(settings.vault_dir))
    return {"ok": result.ok, "message": message}


class GeminiKeyIn(BaseModel):
    key: str = Field(min_length=10, max_length=200)
    paid: bool = False


@router.post("/integrations/gemini/key")
def save_gemini_key(body: GeminiKeyIn, request: Request, session: SessionDep) -> dict[str, str]:
    """Testa a chave antes de guardar: chave que o Google recusa não fica salva."""
    key = body.key.strip()
    result = gemini.check(key, getattr(request.app.state, "gemini_transport", None))
    if not result.ok:
        raise HTTPException(422, result.message)
    gemini.save(session, key, body.paid, result.models)
    session.commit()
    cloud = gemini.share(session, build_remote(request.app.state.settings))
    if not body.paid:
        return {"message": result.message + " Guardada, mas a gestão só usa depois do faturamento."}
    return {"message": f"{result.message} Guardada neste computador. {cloud}".strip()}


@router.post("/integrations/gemini/test")
def test_gemini_key(request: Request, session: SessionDep) -> dict[str, bool | str]:
    key = gemini.key_of(session)
    if key is None:
        raise HTTPException(409, "Nenhuma chave do Gemini guardada.")
    result = gemini.check(key, getattr(request.app.state, "gemini_transport", None))
    if result.ok:
        gemini.mark_checked(session, result.models)
        session.commit()
        cloud = gemini.share(session, build_remote(request.app.state.settings))
        return {"ok": True, "message": f"{result.message} {cloud}".strip()}
    return {"ok": result.ok, "message": result.message}


@router.post("/integrations/gemini/paid")
def mark_gemini_paid(request: Request, session: SessionDep) -> dict[str, str]:
    """A pessoa confirma que ligou o faturamento, sem precisar colar a chave de novo."""
    if not gemini.mark_paid(session):
        raise HTTPException(409, "Nenhuma chave do Gemini guardada.")
    session.commit()
    cloud = gemini.share(session, build_remote(request.app.state.settings))
    return {"message": f"Pronto: a gestão já pode usar esta chave. {cloud}".strip()}


@router.post("/integrations/gemini/forget")
def forget_gemini_key(request: Request, session: SessionDep) -> dict[str, str]:
    gemini.forget(session)
    session.commit()
    cloud = gemini.share(session, build_remote(request.app.state.settings))
    return {"message": f"Chave do Gemini apagada deste computador. {cloud}".strip()}


@router.get("/integrations/gemini/cloud")
def gemini_in_the_cloud(request: Request) -> dict:
    """Se o chat da nuvem (celular com o PC desligado) está pronto e, se não, por quê."""
    return gemini.cloud_status(build_remote(request.app.state.settings))


# -- ligar o PC pela Alexa (integrations/wake.py) ----------------------------------


class WakeKeyIn(BaseModel):
    token: str = Field(min_length=8, max_length=500)
    trigger: str = Field(min_length=1, max_length=100)


def _cloud(request: Request):
    remote = build_remote(request.app.state.settings)
    if remote is None:
        raise HTTPException(409, "Este PC não está ligado a uma nuvem.")
    return remote


@router.get("/integrations/wake/status")
def wake_status(request: Request) -> dict[str, Any]:
    """O endereço da placa deste PC e se a nuvem já consegue ligá-lo."""
    info: dict[str, Any] = {"mac": wake.mac_address(), "ready": False, "reason": ""}
    try:
        info.update(_cloud(request).wake_status())
    except RemoteError as error:
        info["reason"] = str(error)
    return info


@router.post("/integrations/wake/key")
def save_wake_key(body: WakeKeyIn, request: Request) -> dict[str, str]:
    try:
        _cloud(request).wake_key(body.token.strip(), body.trigger.strip())
    except RemoteError as error:
        raise HTTPException(422, str(error)) from error
    return {"message": "Guardado na nuvem, cifrado. Agora toque em Testar."}


class SkillIn(BaseModel):
    client_id: str = Field(min_length=8, max_length=200)
    client_secret: str = Field(min_length=8, max_length=500)
    mac: str = Field(min_length=12, max_length=20)
    name: str = Field(min_length=1, max_length=60)


@router.post("/integrations/wake/skill")
def save_skill(body: SkillIn, request: Request) -> dict[str, str]:
    """A skill da própria pessoa. O código volta uma vez só, para ela colar no Lambda."""
    skill = {key: value.strip() for key, value in body.model_dump().items()}
    if not skill["client_id"].startswith("amzn1.application-oa2-client."):
        raise HTTPException(422, "Cole o Alexa Client Id, de Permissions. Não é o Skill ID.")
    try:
        code = _cloud(request).alexa_save(skill)["code"]
    except RemoteError as error:
        raise HTTPException(422, str(error)) from error
    return {"message": "Guardado na nuvem, cifrado. Agora cole o código no Lambda.", "code": code}


@router.post("/integrations/wake/skill/forget")
def forget_skill(request: Request) -> dict[str, str]:
    try:
        _cloud(request).alexa_forget()
    except RemoteError as error:
        raise HTTPException(502, str(error)) from error
    return {"message": "Skill apagada da nuvem. Apague também no console da Amazon."}


@router.post("/integrations/wake/test")
def test_wake(request: Request) -> dict[str, bool | str]:
    """Com o PC ligado, prova o caminho até a Alexa: a rotina tem que rodar."""
    try:
        _cloud(request).wake()
    except RemoteError as error:
        return {"ok": False, "message": str(error)}
    return {
        "ok": True,
        "message": "A Alexa recebeu o pedido. Veja no app dela, em Mais → Atividade, "
        "se a rotina rodou.",
    }


@router.post("/integrations/wake/forget")
def forget_wake_key(request: Request) -> dict[str, str]:
    try:
        _cloud(request).wake_forget()
    except RemoteError as error:
        raise HTTPException(502, str(error)) from error
    return {"message": "Ligação com a Alexa apagada da nuvem."}


@router.post("/sync/push")
def push_changes(request: Request, session: SessionDep) -> dict[str, int | bool]:
    engine = SyncEngine(session, build_remote(request.app.state.settings))
    return {"remote_configured": engine.remote is not None, "pushed": engine.push_pending()}


@router.post("/sync/pair")
def pair_device(request: Request) -> dict[str, str]:
    """Pede à nuvem um código para conectar outro aparelho (o celular). O código
    fica na memória do app até vencer, para a tela de Integrações mostrar."""
    remote = build_remote(request.app.state.settings)
    if remote is None:
        raise HTTPException(409, "A nuvem não está configurada.")
    try:
        pairing = remote.pair()
    except RemoteError as error:
        raise HTTPException(502, str(error)) from error
    request.app.state.pairing = pairing
    return {"message": f"Código para o celular: {pairing['code']}. Vale 10 minutos."}
