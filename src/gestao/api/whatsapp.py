"""WhatsApp da central de comunicações, por conta ("pessoal" ou "oficial"): conectar,
listar conversas, ler, enviar e, na oficial, cadastrar automações."""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from gestao.api.browser import agent_only
from gestao.db import get_session
from gestao.integrations import build_evolution
from gestao.integrations.evolution import Evolution, EvolutionProblem
from gestao.models.whatsapp import WaAutomation, WaMessage
from gestao.services import attachments, owner_gate, whatsapp, whatsapp_agents, whatsapp_media
from gestao.services import whatsapp_automations as automations

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])
SessionDep = Annotated[Session, Depends(get_session)]

ACCOUNTS = {"pessoal": "WhatsApp pessoal", "oficial": "WhatsApp oficial"}
_MAX_MEDIA = 64 * 1024 * 1024  # do celular passam uns 22 MB (limite da nuvem)


def _evolution(request: Request, account: str) -> Evolution:
    if account not in ACCOUNTS:
        raise HTTPException(404, "Conta desconhecida.")
    return build_evolution(request.app.state.settings, account)


def _problem(problem: EvolutionProblem) -> JSONResponse:
    return JSONResponse({"ok": False, "kind": problem.kind, "message": str(problem)}, 409)


def _qr(data: dict) -> dict:
    """O QR vem em lugares diferentes conforme a rota e a versão da Evolution."""
    inner = data.get("qrcode") if isinstance(data.get("qrcode"), dict) else data
    image = str(inner.get("base64") or "")
    if image and not image.startswith("data:"):
        image = "data:image/png;base64," + image
    return {"image": image, "pairing": str(inner.get("pairingCode") or "")}


def owner_only(request: Request) -> None:
    """Enviar e liberar conversa são do usuário: um agente no PC não passa por aqui."""
    if not owner_gate.trusted(request.headers):
        raise HTTPException(403, "Só a tela da Gestão faz isto.")


_owner = [Depends(owner_only)]
_pace = whatsapp_agents.Pace()


class AgentCall(BaseModel):
    action: str
    params: dict = {}
    chat: str = ""


@router.post("/agentes/call", dependencies=[Depends(agent_only)])
def agent_call(request: Request, session: SessionDep, body: AgentCall) -> dict:
    """O que as ferramentas `whatsapp_*` e `avisar_celular` pedem. Nada aqui envia."""
    params = body.params
    try:
        if body.action == "list":
            text = whatsapp_agents.list_text(session, bool(params.get("waiting")))
        elif body.action == "read":
            text = whatsapp_agents.read_text(
                session, str(params.get("name") or ""), int(params.get("limit") or 40)
            )
        elif body.action == "propose":
            view, draft = whatsapp_agents.propose_by_name(
                session,
                str(params.get("name") or ""),
                str(params.get("text") or ""),
                str(params.get("why") or ""),
                str(params.get("author") or ""),
            )
            session.commit()
            told = _tell(request, whatsapp_agents.notice(view, draft.why or draft.text, True))
            text = f"Resposta para {view['name']} esperando a aprovação do usuário. {told}"
        elif body.action == "notify":
            title = str(params.get("title") or "").strip()
            if not title:
                raise whatsapp_agents.AgentAccessError("Dê um título ao aviso.")
            url = f"/ia#{body.chat}" if body.chat else "/"
            note = {"kind": "agente", "title": title[:80], "url": url}
            note["body"] = str(params.get("text") or "")[:400]
            text = _tell(request, note)
        else:
            raise whatsapp_agents.AgentAccessError("Ação desconhecida.")
    except (whatsapp_agents.AgentAccessError, TypeError, ValueError) as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, "data": {"texto": text}}


def _tell(request: Request, note: dict[str, str]) -> str:
    from gestao.sync import build_remote

    remote = build_remote(request.app.state.settings)
    if remote is None:
        return "O celular não foi avisado: a nuvem não está configurada."
    if not _pace.take():
        return "O celular não foi avisado: já foram muitos avisos na última hora."
    try:
        found = remote.notify(note)
    except Exception:  # noqa: BLE001 — o agente recebe o motivo, o resto segue
        return "O celular não foi avisado: a nuvem não respondeu."
    return (
        "O celular foi avisado."
        if found.get("delivered", 1)
        else "Nenhum celular está com os avisos ligados."
    )


@router.get("/changes")
def changes() -> dict:
    return {"version": whatsapp.version()}


@router.get("/{account}/status")
def status(request: Request, account: str):
    evolution = _evolution(request, account)
    base = {"mode": evolution.mode, "instance": evolution.instance}
    if not evolution.configured:
        return {"configured": False, "state": "config", **base}
    try:
        state = evolution.state()
    except EvolutionProblem as problem:
        return {
            "configured": True,
            "state": "problem",
            "kind": problem.kind,
            "message": str(problem),
            **base,
        }
    return {
        "configured": True,
        "state": state,
        # Conta oficial ainda sem instância: quais dados da Meta faltam no .env.
        "missing": evolution.missing_meta if state == "missing" else [],
        "version": whatsapp.version(),
        **base,
    }


@router.post("/{account}/connect")
def connect(request: Request, account: str):
    """Pessoal: cria a instância se preciso e devolve o QR code. Oficial: cria a
    instância na Evolution com os dados da Meta (não há QR)."""
    evolution = _evolution(request, account)
    try:
        state = evolution.state()
        if state == "open":
            return {"ok": True, "state": "open"}
        if evolution.mode == "oficial":
            if state == "missing":
                evolution.create()
            return {"ok": True, "state": evolution.state()}
        data = evolution.create() if state == "missing" else evolution.connect()
        qr = _qr(data)
        if state == "missing" and not qr["image"]:
            qr = _qr(evolution.connect())
    except EvolutionProblem as problem:
        return _problem(problem)
    return {"ok": True, "state": "connecting", **qr}


@router.post("/{account}/disconnect")
def disconnect(request: Request, account: str):
    try:
        _evolution(request, account).logout()
    except EvolutionProblem as problem:
        return _problem(problem)
    return {"ok": True}


@router.get("/{account}/chats")
def chats(request: Request, session: SessionDep, account: str, q: str = "") -> dict:
    _evolution(request, account)
    found = whatsapp.chats(session, account, q)
    open_to, ready = (
        whatsapp_agents.allowed(session, account),
        whatsapp_agents.pending(session, account),
    )
    for chat in found:
        chat["agents"], chat["draft"] = chat["jid"] in open_to, chat["jid"] in ready
    return {
        "chats": found,
        "people": whatsapp.people(session, q, found),
        "version": whatsapp.version(),
    }


@router.get("/{account}/contacts")
def contacts(request: Request, session: SessionDep, account: str, q: str = "", tipo: str = ""):
    """A agenda do WhatsApp conectado: pessoas e grupos, para ver e abrir conversa."""
    try:
        return whatsapp.directory_view(_evolution(request, account), session, q, tipo)
    except EvolutionProblem as problem:
        return _problem(problem)


@router.get("/{account}/groups")
def groups(request: Request, account: str):
    """As mensagens de grupo estão ligadas na Evolution? Quem mais as receberia?"""
    evolution = _evolution(request, account)
    try:
        on = evolution.groups_on()
        return {"on": on, "listeners": [] if on else evolution.listeners()}
    except EvolutionProblem as problem:
        return _problem(problem)


class Groups(BaseModel):
    on: bool


@router.post("/{account}/groups")
def set_groups(request: Request, account: str, body: Groups):
    evolution = _evolution(request, account)
    try:
        evolution.set_groups(body.on)
        return {"ok": True, "on": evolution.groups_on()}
    except EvolutionProblem as problem:
        return _problem(problem)


@router.get("/{account}/chats/{jid}/messages")
def messages(request: Request, session: SessionDep, account: str, jid: str) -> dict:
    evolution = _evolution(request, account)
    problem = ""
    if evolution.configured:
        try:
            whatsapp.fill(evolution, session, jid)
        except EvolutionProblem as failure:  # sem a Evolution, mostra o que já está guardado
            problem = str(failure)
    whatsapp.mark_read(session, account, jid)
    session.commit()
    return {
        "messages": whatsapp.messages(session, account, jid),
        "agents": jid in whatsapp_agents.allowed(session, account),
        "draft": whatsapp_agents.draft_view(whatsapp_agents.draft_of(session, account, jid)),
        "version": whatsapp.version(),
        "problem": problem,
    }


class Outgoing(BaseModel):
    text: str = ""
    # Anexo: o conteúdo em base64, o tipo e o nome do arquivo.
    base64: str = ""
    mime: str = ""
    name: str = ""
    voice: bool = False  # gravado no microfone: vai como áudio de voz


class Access(BaseModel):
    on: bool


@router.post("/{account}/chats/{jid}/agentes", dependencies=_owner)
def set_agents(request: Request, session: SessionDep, account: str, jid: str, body: Access) -> dict:
    """Libera ou fecha uma conversa para os agentes."""
    _evolution(request, account)
    whatsapp_agents.set_access(session, account, jid, body.on)
    from gestao.integrations import gemini
    from gestao.models import Credential

    credential = session.get(Credential, gemini.PROVIDER)
    judge = whatsapp_agents.gemini_judge(dict(credential.data) if credential else {})
    session.commit()
    return {"ok": True, "on": body.on, "triage": judge is not None}


@router.post("/{account}/chats/{jid}/rascunho/ignorar", dependencies=_owner)
def ignore_draft(request: Request, session: SessionDep, account: str, jid: str) -> dict:
    _evolution(request, account)
    whatsapp_agents.close_draft(session, account, jid, "ignored")
    session.commit()
    return {"ok": True}


@router.post("/{account}/chats/{jid}/send", dependencies=_owner)
def send(request: Request, session: SessionDep, account: str, jid: str, body: Outgoing):
    evolution = _evolution(request, account)
    text = body.text.strip()
    if not text and not body.base64:
        raise HTTPException(422, "Escreva a mensagem ou anexe um arquivo.")
    # Grupo e pessoa sem número à vista (@lid) vão pelo identificador inteiro.
    number = jid if jid.endswith(("@g.us", "@lid")) else whatsapp.digits(jid.split("@")[0])
    if not number:
        raise HTTPException(422, "Conversa inválida.")
    raw = b""
    try:
        if body.base64:
            content = body.base64.split(",")[-1]
            try:
                raw = base64.b64decode(content, validate=True)
            except (binascii.Error, ValueError) as failure:
                raise HTTPException(422, "Anexo inválido.") from failure
            if len(raw) > _MAX_MEDIA:
                raise HTTPException(422, "O anexo passa de 64 MB.")
            if body.voice:
                ready = whatsapp_media.voice_note(raw)
                raw = ready or raw
                sent = evolution.send_voice(
                    number, base64.b64encode(raw).decode(), ready is not None
                )
            else:
                mime = whatsapp_media.mime_of(body.mime, body.name)
                kind = whatsapp_media.send_kind(mime)
                sent = evolution.send_media(number, content, mime, body.name, text, kind)
        else:
            sent = evolution.send_text(number, text)
    except EvolutionProblem as problem:
        return _problem(problem)
    full = whatsapp.to_jid(jid)
    # A resposta já é o registro da mensagem: entra na conversa sem esperar a próxima volta.
    if isinstance(sent, dict) and sent.get("key"):
        sent["key"]["remoteJid"] = full
        whatsapp.ingest(session, account, [sent])
        if raw:
            folder = request.app.state.settings.media_dir
            whatsapp_media.keep(session, account, folder, str(sent["key"].get("id")), raw)
    whatsapp.mark_read(session, account, full)
    whatsapp_agents.close_draft(session, account, full, "sent")
    session.commit()
    return {"ok": True, "messages": whatsapp.messages(session, account, full)}


@router.get("/{account}/media/{message_id}")
def media(request: Request, session: SessionDep, account: str, message_id: str, formato: str = ""):
    evolution = _evolution(request, account)
    try:
        found = whatsapp.media_file(
            evolution, session, request.app.state.settings.media_dir, message_id
        )
        session.commit()
    except EvolutionProblem as problem:
        session.rollback()
        return _problem(problem)
    if found is None:
        raise HTTPException(404, "Arquivo não encontrado.")
    path, mime = found
    if formato == "mp3" and mime.startswith("audio/") and (copy := whatsapp_media.as_mp3(path)):
        path, mime = copy, "audio/mpeg"
    message = session.get(WaMessage, (account, message_id))
    return FileResponse(
        path, media_type=mime, headers=whatsapp_media.headers(mime, message.file_name)
    )


@router.post("/{account}/media/{message_id}/transcrever")
def transcribe(request: Request, session: SessionDep, account: str, message_id: str):
    """O que foi falado num áudio, pelo Whisper desta máquina: o áudio não sai daqui."""
    settings = request.app.state.settings
    if not attachments.available(settings.whisper_python):
        raise HTTPException(422, "Transcrição indisponível (faster-whisper ou ffmpeg).")
    whisper = (settings.whisper_python, settings.whisper_model)
    try:
        text = whatsapp_media.transcribe(
            _evolution(request, account), session, settings.media_dir, message_id, whisper
        )
    except EvolutionProblem as problem:
        session.rollback()
        return _problem(problem)
    return {"ok": True, "text": text}


# -- automações (só na conta oficial) ------------------------------------------------


def _official(account: str) -> None:
    if account != "oficial":
        raise HTTPException(422, "As automações ficam na conta oficial.")


def _automation(session: Session, account: str, automation_id: int) -> WaAutomation:
    automation = session.get(WaAutomation, automation_id)
    if automation is None or automation.account != account:
        raise HTTPException(404, "Automação não encontrada.")
    return automation


@router.get("/{account}/automations")
def list_automations(session: SessionDep, account: str) -> dict:
    _official(account)
    return {
        "automations": [automations.view(a) for a in automations.listing(session, account)],
        "triggers": automations.TRIGGERS,
    }


class Trial(BaseModel):
    text: str = ""
    name: str = "Maria"
    first: bool = False


@router.post("/{account}/automations/try")
def try_automations(session: SessionDep, account: str, body: Trial) -> dict:
    """Ensaio: qual automação ligada responderia a esta mensagem, e com que texto.
    Não manda nada para ninguém."""
    _official(account)
    message = {
        "jid": "5500000000000@s.whatsapp.net",
        "from_me": False,
        "text": body.text,
        "first": body.first,
        "at": datetime.now(UTC),
    }
    automation = automations.pick(session, account, message)
    if automation is None:
        return {"automation": None, "reply": ""}
    return {
        "automation": automations.view(automation),
        "reply": automations.render(automation.reply, body.name),
    }


@router.post("/{account}/automations")
def create_automation(session: SessionDep, account: str, body: dict[str, Any]) -> dict:
    _official(account)
    try:
        automation = automations.save(session, account, body)
    except automations.AutomationError as error:
        session.rollback()
        raise HTTPException(422, str(error)) from error
    session.commit()
    return automations.view(automation)


@router.put("/{account}/automations/{automation_id}")
def update_automation(
    session: SessionDep, account: str, automation_id: int, body: dict[str, Any]
) -> dict:
    _official(account)
    automation = _automation(session, account, automation_id)
    try:
        automations.save(session, account, body, automation)
    except automations.AutomationError as error:
        session.rollback()
        raise HTTPException(422, str(error)) from error
    session.commit()
    return automations.view(automation)


@router.delete("/{account}/automations/{automation_id}")
def delete_automation(session: SessionDep, account: str, automation_id: int) -> dict:
    _official(account)
    session.delete(_automation(session, account, automation_id))
    session.commit()
    return {"ok": True}


@router.get("/{account}/automations/{automation_id}/runs")
def automation_runs(session: SessionDep, account: str, automation_id: int) -> dict:
    _official(account)
    _automation(session, account, automation_id)
    return {"runs": automations.history(session, automation_id)}
