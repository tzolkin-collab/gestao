"""Os botões dos apps YouTube e Instagram. Responder, publicar e ligar regra é só pela tela
(PC ou celular pareado): um agente que chama a API não aprova nada."""

import re
import secrets
import webbrowser
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.integrations.social import SocialError
from gestao.integrations.youtube import YouTube
from gestao.models import SocialComment, SocialMedia, SocialPost, SocialRule
from gestao.services import app_keys, owner_gate, packages, social, social_rules, social_store

_VIDEO = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
_MAX_FILE = 20 * 1024**3
_MAX_COVER = 2 * 1024**2
_PNG = b"\x89PNG\r\n\x1a\n"


def _on_screen(request: Request) -> None:
    # Numa leitura o navegador não diz de que tela veio; ela não muda nada.
    if request.method != "GET" and not owner_gate.trusted(request.headers):
        raise HTTPException(403, "Responder e publicar é só pela tela do gestão.")


router = APIRouter(prefix="/redes", tags=["redes"], dependencies=[Depends(_on_screen)])
SessionDep = Annotated[Session, Depends(get_session)]
Payload = Annotated[dict[str, Any], Body()]


def _app(network: str) -> None:
    if network not in social.NETWORKS or packages.page_of(network) is None:
        raise HTTPException(404, "Este app não está ligado.")


def _network(session: SessionDep, network: str) -> str:
    """O código da conta (`instagram` ou `instagram:2`)."""
    name = social_store.kind(network)
    _app(name)
    if network != name and network not in social_store.slots(session, name):
        raise HTTPException(404, "Esta conta não está mais aqui. Recarregue a página.")
    return network


NetworkDep = Annotated[str, Depends(_network)]


def _one(session: Session, model: type, network: str, key: int) -> Any:
    row = session.get(model, key)
    if row is None or row.network != network:
        raise HTTPException(404, "Não está mais aqui. Recarregue a página.")
    return row


def _said(action, *args) -> Any:
    try:
        return action(*args)
    except social.SocialProblem as error:
        raise HTTPException(422, str(error)) from None


def _kick(request: Request, network: str) -> None:
    app = request.app
    with app.state.db.session() as session:
        social.sync(session, app.state.settings, network, app.state.social_notify, wait=600)


@router.post("/{network}/sincronizar")
def sync_now(request: Request, session: SessionDep, network: NetworkDep) -> dict[str, str]:
    state = request.app.state
    return {"message": social.sync(session, state.settings, network, state.social_notify)}


# -- conta do YouTube ----------------------------------------------------------------------


@router.post("/youtube/conectar")
def connect_youtube(request: Request, session: SessionDep) -> dict[str, str]:
    _app("youtube")
    keys = social.youtube_keys(session, request.app.state.settings)
    if keys is None:
        raise HTTPException(422, "Cole as chaves do YouTube em Integrações › Apps primeiro.")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    # O mesmo retorno da conta Google: um projeto que já funciona no gestão serve aqui.
    back = str(request.url_for("google_callback")).replace("//localhost:", "//127.0.0.1:")
    request.app.state.youtube_oauth = (state, back, verifier)
    client = YouTube(*keys)
    webbrowser.open(client.authorize_url(back, state, verifier))
    client.close()
    return {"message": "Abri o navegador. Escolha o canal, marque as permissões e volte para cá."}


def is_youtube(request: Request, state: str) -> bool:
    asked = getattr(request.app.state, "youtube_oauth", None)
    return bool(asked and state and secrets.compare_digest(state.encode(), asked[0].encode()))


def finish_youtube(request: Request, session: Session, code: str, error: str, page) -> HTMLResponse:
    """A volta do Google (api/google.py reconhece pelo `state`)."""
    _, back, verifier = request.app.state.youtube_oauth
    request.app.state.youtube_oauth = None
    keys = social.youtube_keys(session, request.app.state.settings)
    if error or not code or keys is None:
        return page("Não foi possível conectar", error or "Tente de novo pelo app.")
    client = YouTube(*keys)
    try:
        client.connect(code, back, verifier)
        account = client.account()
    except SocialError as failure:
        return page("Não foi possível conectar", str(failure))
    finally:
        client.close()
    social.welcome(session, "youtube", account, {"tokens": client.tokens})
    return page("Canal conectado", f"{account.name} está ligado ao app. Pode fechar esta aba.")


@router.post("/{network}/desconectar")
def disconnect(session: SessionDep, network: NetworkDep) -> dict[str, str]:
    name = social.title(session, network)
    social_store.disconnect(session, network)
    if social_store.kind(network) == "instagram":  # aqui a conexão é a própria chave
        app_keys.forget(session, network)
    session.commit()
    return {"message": f"{name} desconectado deste computador."}


@router.post("/instagram/contas")
def add_instagram(request: Request, session: SessionDep, data: Payload) -> dict[str, str]:
    _app("instagram")
    if not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "O token só se cola na tela do gestão, no PC.")
    code, name, new = _said(social.add_instagram, session, str(data.get("token") or ""))
    said = f"{name} conectada. A primeira leitura leva cerca de um minuto."
    return {"message": said if new else f"Acesso de {name} trocado.", "go": _screen(code)}


def _screen(code: str) -> str:
    return f"/pagina/{social_store.kind(code)}?conta={social_store.number(code)}"


@router.post("/{network}/remover")
def remove_account(request: Request, session: SessionDep, network: NetworkDep) -> dict[str, str]:
    name = social.title(session, network)
    _said(social.remove, session, request.app.state.settings, network)
    return {"message": f"{name} removida.", "go": f"/pagina/{social_store.kind(network)}"}


# -- comentários e regras ---------------------------------------------------------------------


@router.post("/{network}/comentarios/aprovar")
def approve_many(
    request: Request,
    session: SessionDep,
    network: NetworkDep,
    data: Payload,
    background: BackgroundTasks,
) -> dict[str, str]:
    count = _said(social.approve_many, session, network, data.get("items"))
    background.add_task(_kick, request, network)
    if count == 1:
        return {"message": "1 resposta aprovada. Sai em seguida."}
    return {"message": f"{count} respostas aprovadas. Saem em seguida."}


@router.post("/{network}/comentarios/{key}")
def decide(
    request: Request, session: SessionDep, network: NetworkDep, key: int, data: Payload
) -> dict[str, str]:
    comment = _one(session, SocialComment, network, key)
    return {"message": _said(social.decide, session, request.app.state.settings, comment, data)}


@router.post("/{network}/regras")
def add_rule(session: SessionDep, network: NetworkDep, data: Payload) -> dict[str, Any]:
    rule = _said(social.save_rule, session, network, data)
    return {"id": rule.id, "message": "Regra guardada, ainda desligada. Confira e ligue."}


@router.post("/{network}/regras/testar")
def try_rule(session: SessionDep, network: NetworkDep, data: Payload) -> dict[str, Any]:
    return _said(social_rules.rehearse, session, network, str(data.get("text") or "")[:1000])


@router.post("/{network}/regras/{key}/copiar/{target}")
def copy_rule(session: SessionDep, network: NetworkDep, key: int, target: str) -> dict[str, Any]:
    rule = _said(
        social_rules.copy,
        session,
        _one(session, SocialRule, network, key),
        _network(session, target),
    )
    return {"id": rule.id, "message": "Copiada, ainda desligada. Confira na outra conta e ligue."}


@router.post("/{network}/regras/{key}/modo")
def rule_mode(session: SessionDep, network: NetworkDep, key: int, data: Payload) -> dict[str, Any]:
    rule = _one(session, SocialRule, network, key)
    rule.auto = data.get("auto") is True
    session.commit()
    said = "Agora ela responde sozinha." if rule.auto else "Agora cada resposta espera o seu sim."
    return {"message": said}


@router.post("/{network}/regras/{key}")
def edit_rule(session: SessionDep, network: NetworkDep, key: int, data: Payload) -> dict[str, Any]:
    _said(social.save_rule, session, network, data, _one(session, SocialRule, network, key))
    return {"message": "Regra guardada."}


@router.post("/{network}/regras/{key}/ligar")
def switch_rule(
    session: SessionDep, network: NetworkDep, key: int, data: Payload
) -> dict[str, Any]:
    rule, on = _one(session, SocialRule, network, key), data.get("on") is True
    social.switch_rule(session, rule, on)
    said = (
        "Ligada. Vale para os comentários que chegarem a partir de agora." if on else "Desligada."
    )
    return {"on": on, "message": said}


@router.post("/{network}/regras/{key}/apagar")
def drop_rule(session: SessionDep, network: NetworkDep, key: int) -> dict[str, str]:
    session.delete(_one(session, SocialRule, network, key))
    session.commit()
    return {"message": "Regra apagada."}


async def _cover(request: Request) -> bytes:
    """A imagem escolhida na tela, conferida pelo conteúdo e não pelo nome."""
    data = b""
    async for piece in request.stream():
        data += piece
        if len(data) > _MAX_COVER:
            raise HTTPException(413, "A capa passa de 2 MB, o limite do YouTube.")
    if not data.startswith((_PNG, b"\xff\xd8\xff")):
        raise HTTPException(422, "Escolha uma imagem JPG ou PNG para a capa.")
    return data


# -- agenda e vídeos ------------------------------------------------------------------------------


@router.put("/youtube/arquivo")
async def receive_video(request: Request, nome: str = "") -> dict[str, str]:
    """O vídeo escolhido na tela, gravado aos pedaços: um arquivo grande não cabe na memória."""
    _app("youtube")
    suffix = Path(nome).suffix.lower()
    if suffix not in _VIDEO:
        raise HTTPException(422, "Escolha um vídeo (MP4, MOV, WebM, MKV ou AVI).")
    folder = social.media_folder(request.app.state.settings)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(nome).stem)[:40].strip("-") or "video"
    file = folder / f"{stem}-{secrets.token_hex(6)}{suffix}"
    size = 0
    try:
        with file.open("wb") as target:
            async for piece in request.stream():
                size += len(piece)
                if size > _MAX_FILE:
                    raise HTTPException(413, "O vídeo passa de 20 GB.")
                target.write(piece)
        if not size:
            raise HTTPException(422, "O arquivo está vazio.")
    except BaseException:
        file.unlink(missing_ok=True)
        raise
    return {"media": file.name}


@router.post("/{network}/agenda")
def add_post(
    request: Request, session: SessionDep, network: NetworkDep, data: Payload
) -> dict[str, Any]:
    post = _said(social.save_post, session, request.app.state.settings, network, data)
    return {"id": post.id, "message": "Rascunho guardado. Nada sai antes de você aprovar."}


@router.post("/{network}/agenda/{key}")
def edit_post(
    request: Request, session: SessionDep, network: NetworkDep, key: int, data: Payload
) -> dict[str, Any]:
    post = _one(session, SocialPost, network, key)
    _said(social.save_post, session, request.app.state.settings, network, data, post)
    return {"message": "Guardado. Aprove de novo para sair."}


@router.post("/{network}/agenda/{key}/aprovar")
def approve_post(
    request: Request, session: SessionDep, network: NetworkDep, key: int, after: BackgroundTasks
) -> dict[str, str]:
    said = _said(social.approve_post, session, _one(session, SocialPost, network, key))
    after.add_task(_kick, request, network)
    return {"message": said}


@router.post("/{network}/agenda/{key}/apagar")
def drop_post(
    request: Request, session: SessionDep, network: NetworkDep, key: int
) -> dict[str, str]:
    post = _one(session, SocialPost, network, key)
    return {"message": _said(social.drop_post, session, request.app.state.settings, post)}


@router.get("/{network}/videos/{key}")
def read_video(
    request: Request, session: SessionDep, network: NetworkDep, key: str
) -> dict[str, str]:
    """Título e descrição de agora, lidos do YouTube, para editar sem apagar nada."""
    client = _youtube(request, session, network)
    try:
        return client.details(key)
    except SocialError as error:
        raise HTTPException(422, str(error)) from None
    finally:
        client.close()


@router.post("/{network}/videos/{key}")
def edit_video(
    request: Request, session: SessionDep, network: NetworkDep, key: str, data: Payload
) -> dict[str, str]:
    row = session.get(SocialMedia, (network, key))
    title, text = str(data.get("title") or "").strip(), str(data.get("text") or "").strip()
    privacy = str(data.get("privacy") or "")
    if row is None:
        raise HTTPException(404, "Este vídeo não está na lista. Atualize a página.")
    if not title or len(title) > 100 or len(text) > 4900 or re.search(r"[<>]", title + text):
        raise HTTPException(
            422, "O título vai até 100 letras, e nem ele nem a descrição levam < ou >."
        )
    if privacy not in ("", "private", "unlisted", "public"):
        raise HTTPException(422, "Escolha quem pode ver.")
    client = _youtube(request, session, network)
    try:
        client.edit(key, title, text, privacy)
    except SocialError as error:
        raise HTTPException(422, str(error)) from None
    finally:
        client.close()
    row.title, row.privacy = title, privacy or row.privacy
    session.commit()
    return {"message": "Vídeo atualizado no YouTube."}


@router.put("/{network}/videos/{key}/capa")
def change_cover(
    request: Request,
    session: SessionDep,
    network: NetworkDep,
    key: str,
    data: Annotated[bytes, Depends(_cover)],
) -> dict[str, str]:
    if session.get(SocialMedia, (network, key)) is None:
        raise HTTPException(404, "Este vídeo não está na lista. Atualize a página.")
    client = _youtube(request, session, network)
    try:
        client.cover(key, data, "image/png" if data.startswith(_PNG) else "image/jpeg")
    except SocialError as error:
        raise HTTPException(422, str(error)) from None
    finally:
        client.close()
    return {"message": "Capa trocada no YouTube."}


def _youtube(request: Request, session: Session, network: str) -> YouTube:
    if social_store.kind(network) != "youtube":
        raise HTTPException(404, "Só os vídeos do YouTube mudam por aqui.")
    client = social.client_for(session, request.app.state.settings, network)
    if client is None:
        raise HTTPException(422, "Conecte o canal primeiro.")
    try:
        if client.fresh():
            state = {**social_store.state(session, network), "tokens": client.tokens}
            social_store.keep(session, network, state)
    except SocialError as error:
        client.close()
        raise HTTPException(422, str(error)) from None
    return client
