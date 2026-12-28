"""O que o Atom desenha no wallpaper: a explicação visual de uma pergunta falada."""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from gestao.api.workbench import same_origin
from gestao.services import agents, atom_desk, explain, media

log = logging.getLogger(__name__)
router = APIRouter(tags=["atom"], dependencies=[Depends(same_origin)])


@router.post("/atom/diagrama")
def diagram(request: Request, data: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """{"pergunta": "...", "foco": "título da caixa aberta (opcional)"} → o diagrama, com o
    desenho de cada ícone, para o wallpaper não precisar baixar a lista inteira."""
    from gestao.web.pages import _lucide

    question = str(data.get("pergunta") or "").strip()
    if not question:
        raise HTTPException(422, "Faltou a pergunta.")
    claude = agents.build_agents(request.app.state.settings)["claude"]
    try:
        result = explain.diagram(claude.program, question, str(data.get("foco") or ""))
    except RuntimeError as error:
        log.warning("diagrama do Atom não saiu: %s", error)  # o motivo fica no log
        raise HTTPException(502, str(error)) from error
    icons = _lucide()
    for box in result["caixas"]:
        box["svg"] = icons.get(box["icone"], icons.get("circle-dot", [""]))[0]
    return result


@router.post("/atom/midia")
def find_media(request: Request, data: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """{"busca": "...", "tipos": ["video", "imagem", "site"]} → vídeos, fotos e sites de
    verdade, cada um com a prévia (título, resumo, imagem e ícone do site)."""
    query = str(data.get("busca") or "").strip()
    if not query:
        raise HTTPException(422, "Faltou o que buscar.")
    kinds = data.get("tipos") if isinstance(data.get("tipos"), list) else None
    claude = agents.build_agents(request.app.state.settings)["claude"]
    try:
        return media.find(claude.program, query, kinds)
    except RuntimeError as error:
        raise HTTPException(502, str(error)) from error


# -- A conversa da voz e os quadros dela (services/atom_desk.py) --------------------------

Payload = Annotated[dict[str, Any], Body()]


def desk_of(request: Request) -> atom_desk.Desk:
    desk = getattr(request.app.state, "atom_desk", None)
    if desk is None:
        apps = Path(request.app.state.settings.vault_dir) / ".gestao" / "atom-apps.json"
        desk = request.app.state.atom_desk = atom_desk.Desk(apps)
    return desk


def _chat_or_404(request: Request, chat_id: str) -> dict[str, Any]:
    from gestao.api.ai import _chat, _store

    return _chat(_store(request), chat_id)


def _peek(request: Request, chat_id: str) -> dict[str, Any]:
    """A conversa só para ler (o widget consulta a cada 2 s): não relê o que não mudou."""
    from gestao.api.ai import _store

    try:
        return _store(request).peek(chat_id)
    except ValueError:
        raise LookupError("Conversa inválida.") from None


def first_of(request: Request, chat: dict, text: str, voice: bool = False) -> dict[str, Any] | None:
    """Quem responde primeiro a um pedido, falado ou escrito: o modelo rápido. Devolve
    {"fala", "repassa", "modelo", "ms"}; com `repassa` falso, a pergunta e a resposta já
    ficam gravadas na conversa. None sem chave paga do Gemini (a gestão só manda dados a
    chave paga) ou sem resposta a tempo: o pedido segue ao executor, como antes."""
    from datetime import datetime

    from gestao.api.ai import _store
    from gestao.api.workbench import project_names
    from gestao.integrations import gemini
    from gestao.models import Credential
    from gestao.services import first_voice

    with request.app.state.db.session() as session:
        credential = session.get(Credential, gemini.PROVIDER)
        info = dict(credential.data) if credential else {}
    if not info.get("key") or not info.get("paid"):
        return None
    project = project_names(request).get(chat.get("options", {}).get("project") or "", "")
    found = first_voice.answer(
        info["key"],
        first_voice.pick_models(list(info.get("models") or [])),
        text,
        first_voice.context_of(chat, project),
    )
    if found is None or found["repassa"]:
        return found
    now = datetime.now().isoformat(timespec="seconds")

    def record(fresh: dict) -> None:
        asked = {"role": "user", "text": text, "at": now}
        if voice:
            asked["voice"] = True
        said = {"role": "flash", "text": found["fala"], "at": now, "flash": found["modelo"]}
        fresh["messages"] += [asked, said]
        if fresh.get("title") == "Nova conversa":
            fresh["title"] = text.strip().splitlines()[0][:60] or "Nova conversa"

    _store(request).update(chat["id"], record)
    return found


@router.post("/atom/primeiro")
def first_answer(request: Request, data: Payload) -> dict[str, Any]:
    """{"texto", "chat"} → a primeira resposta a um pedido falado: {"fala", "repassa"}. Sem
    o modelo rápido, repassa sem fala."""
    text = str(data.get("texto") or "").strip()
    chat_id = str(data.get("chat") or "")
    nothing = {"fala": "", "repassa": True}
    if not text or not chat_id:
        return nothing
    return first_of(request, _chat_or_404(request, chat_id), text, voice=True) or nothing


@router.get("/atom/sessao")
def session_state(request: Request) -> dict[str, Any]:
    """O que o widget de sessão mostra: a conversa do Atom, as últimas faladas, os
    projetos para onde ela pode ir e o que foi desenhado nela."""
    from gestao.api.ai import chat_list
    from gestao.api.workbench import project_names

    desk = desk_of(request)
    names = project_names(request)
    chats = sorted(chat_list(request), key=lambda c: str(c.get("updated", "")), reverse=True)
    # A conversa em foco: a escolhida, a da voz, a do quadro aberto ou a última falada.
    target = desk.target() or (desk.open or {}).get("chat", "")
    if not target and desk.chosen is None:
        target = next((c["id"] for c in chats if c.get("atom")), "")
    shown = [c for c in chats if c.get("atom") or c["id"] == target][:12]
    boards: list[dict[str, Any]] = []
    if target and any(c["id"] == target for c in chats):
        boards = atom_desk.entries(_peek(request, target))
    return {
        "versao": desk.version,
        "atual": desk.current,
        "escolhida": desk.chosen,
        "alvo": target,
        "sessoes": [
            {
                "id": c["id"],
                "titulo": c.get("title", ""),
                "projeto": c.get("project_id", ""),
                "projeto_nome": names.get(c.get("project_id", ""), "Geral"),
                "pasta": c.get("project", ""),  # a pasta do projeto no cofre (o grafo usa)
                "quando": c.get("updated", ""),
            }
            for c in shown
        ],
        "projetos": [
            {"id": pid, "nome": name}
            for pid, name in sorted(names.items(), key=lambda p: p[1].lower())
        ],
        "quadros": _latest(boards),
        "aberto": _with_versions(request, desk.open),
        # Os quadros fixados na tela; o último fica por cima.
        "apps": [_with_versions(request, app) for app in desk.apps],
    }


def _latest(boards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Os quadros da conversa, o mais novo primeiro, uma linha por título: as versões
    anteriores ficam guardadas atrás da última (`versoes` diz quantas são)."""
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for e in reversed(boards):
        key = (str(e.get("tipo", "")), str(e.get("titulo", "")).casefold())
        if key in seen:
            seen[key]["versoes"] += 1
            continue
        seen[key] = {k: e.get(k, "") for k in ("id", "titulo", "tipo", "ext", "quando")}
        seen[key]["versoes"] = 1
    return list(seen.values())


def _with_versions(request: Request, item: dict[str, Any] | None) -> dict[str, Any] | None:
    """A janela com a lista das versões do quadro dela (ids, da primeira à última)."""
    if not item:
        return item
    ids, entry = [item["id"]], None
    try:
        chat = _peek(request, item["chat"])
        entry = next((e for e in atom_desk.entries(chat) if e["id"] == item["id"]), None)
        if entry:
            ids = [v["id"] for v in atom_desk.versions(chat, entry)]
    except LookupError:
        pass
    parts = 0
    with contextlib.suppress(LookupError, ValueError):
        from gestao.api.ai import vault_of

        if entry:
            path = atom_desk.path_of(vault_of(request).root, item["chat"], entry)
            parts = atom_desk.count_parts(path)
    return {**item, "versoes": ids, "partes": parts}


@router.post("/atom/sessao")
def choose_session(request: Request, data: Payload) -> dict[str, Any]:
    """O usuário escolheu no widget onde o próximo pedido falado entra: uma conversa, ou
    `""` para uma nova, ou `null` para desfazer a escolha."""
    if "chat" in data and data["chat"] is None:
        desk_of(request).choose(None)
        return {"ok": True}
    chat_id = str(data.get("chat") or "")
    if chat_id:
        _chat_or_404(request, chat_id)
    desk_of(request).choose(chat_id)
    return {"ok": True}


@router.post("/atom/sessao/atual")
def current_session(request: Request, data: Payload) -> dict[str, Any]:
    """O app de desktop avisa em que conversa a voz está."""
    desk_of(request).set_current(str(data.get("chat") or ""))
    return {"ok": True}


@router.post("/atom/sessao/pegar")
def take_session(request: Request) -> dict[str, Any]:
    """A voz pega, uma vez, o que foi escolhido no widget."""
    chosen = desk_of(request).take()
    return {"tem": chosen is not None, "chat": chosen or ""}


@router.post("/atom/sessao/projeto")
def move_session(request: Request, data: Payload) -> dict[str, Any]:
    """Passa uma conversa para outro projeto (`""` = Geral), como o seletor da tela de IA."""
    from gestao.api.ai import _options, _store, settle_options

    chat_id = str(data.get("chat") or "")
    before = _chat_or_404(request, chat_id).get("options", {})
    options = _options({**before, "project": str(data.get("projeto") or "")})
    done = settle_options(request, options, before)

    def change(chat: dict) -> None:
        chat["options"] = options
        chat["settled"] = done
        chat["options_rev"] = chat.get("options_rev", 0) + 1

    _store(request).update(chat_id, change)
    desk_of(request).version += 1
    return {"ok": True, "projeto": options.get("project", ""), "feito": done}


def _entry(request: Request, chat_id: str, board_id: str) -> tuple[dict[str, Any], Any]:
    from gestao.api.ai import vault_of

    chat = _chat_or_404(request, chat_id)
    entry = next((e for e in atom_desk.entries(chat) if e["id"] == board_id), None)
    if entry is None:
        raise HTTPException(404, "Esse quadro não está nesta conversa.")
    try:
        return entry, atom_desk.path_of(vault_of(request).root, chat_id, entry)
    except (LookupError, ValueError) as error:
        raise HTTPException(404, str(error)) from error


@router.get("/atom/quadro/{chat_id}/{board_id}")
def board_page(request: Request, chat_id: str, board_id: str) -> Any:
    """O quadro para a moldura do wallpaper (ou uma aba do navegador): isolado, sem rede."""
    from fastapi.responses import FileResponse, HTMLResponse

    entry, path = _entry(request, chat_id, board_id)
    if entry.get("ext") != "html":
        return FileResponse(path, filename=path.name)
    html = atom_desk.embed(path.read_text(encoding="utf-8", errors="replace"), path.parent)
    page = atom_desk.framed(html)
    return HTMLResponse(page, headers={"Content-Security-Policy": atom_desk.FRAME_CSP})


@router.get("/atom/quadro/video/{chat_folder}/{key}")
def board_video(request: Request, chat_folder: str, key: str) -> Any:
    """Um vídeo guardado na conversa (painel_video), para o quadro tocar. Aceita pedido de
    trecho (Range), que é como o navegador avança e volta."""
    from fastapi.responses import FileResponse

    from gestao.api.ai import vault_of

    try:
        path = atom_desk.video_file(vault_of(request).root, chat_folder, key)
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    return FileResponse(path, media_type=atom_desk.VIDEO_TYPES[path.suffix.lstrip(".")])


@router.get("/atom/quadro/partes/{chat_id}/{board_id}")
def board_parts(request: Request, chat_id: str, board_id: str, desde: int = 0) -> dict[str, Any]:
    """As partes que o agente acrescentou ao quadro desde a de número `desde`: a janela
    aberta pede e mostra cada uma na hora, sem recarregar a página."""
    _entry_, path = _entry(request, chat_id, board_id)
    found = atom_desk.parts(path, desde)
    return {"partes": [{**p, "html": atom_desk.embed(p["html"], path.parent)} for p in found]}


@router.post("/atom/quadro/abrir")
def open_board(request: Request, data: Payload) -> dict[str, Any]:
    """Abre de novo um quadro no wallpaper; um documento abre no programa dele no Windows."""
    import os

    chat_id, board_id = str(data.get("chat") or ""), str(data.get("id") or "")
    entry, path = _entry(request, chat_id, board_id)
    if entry.get("tipo") == "quadro":
        desk_of(request).show(chat_id, entry)
    elif hasattr(os, "startfile"):
        os.startfile(path)  # noqa: S606 — arquivo do cofre, achado pela conversa
    return {"ok": True}


@router.get("/atom/camera")
def camera_state(request: Request) -> dict[str, Any]:
    """O último pedido de abrir ou fechar o modo câmera (o app confere e obedece)."""
    return dict(desk_of(request).camera)


@router.post("/atom/camera")
def camera_ask(request: Request, data: Payload) -> dict[str, Any]:
    """{"abrir": true|false}: pede ao app que abra ou feche a janela do modo câmera."""
    return desk_of(request).ask_camera(bool(data.get("abrir", True)))


def boards_everywhere(request: Request, limit: int = 60) -> list[dict[str, Any]]:
    """Os quadros das conversas mais recentes, o mais novo primeiro, um por título e
    conversa (a última versão). É onde o Atom procura o que já foi desenhado."""
    from gestao.api.ai import chat_list

    chats = sorted(chat_list(request), key=lambda c: str(c.get("updated", "")), reverse=True)
    found: list[dict[str, Any]] = []
    for chat in chats[:limit]:
        try:
            entries = atom_desk.entries(_peek(request, chat["id"]))
        except (LookupError, OSError, ValueError):
            continue
        boards = [b for b in _latest(entries) if b.get("tipo") == "quadro"]
        found += [{**b, "chat": chat["id"], "conversa": chat.get("title", "")} for b in boards]
    return sorted(found, key=lambda b: str(b.get("quando", "")), reverse=True)


def bring_board(request: Request, name: str, chat_id: str = "") -> dict[str, Any]:
    """Traz para a tela um quadro que já existe, pelo nome, sem redesenhar. Procura
    primeiro na conversa dada, depois nas outras. Sem achar, devolve os que existem."""
    boards = boards_everywhere(request)
    scored = [(atom_desk.match(name, b["titulo"]), b["chat"] == chat_id, b) for b in boards]
    good = [s for s in scored if s[0] >= 0.5]
    titles = list(dict.fromkeys(b["titulo"] for b in boards))[:12]
    if not good:
        return {"achou": False, "existem": titles}
    # O melhor casamento; no empate, o desta conversa e depois o mais novo (a ordem da lista).
    _score, _here, best = max(good, key=lambda s: (s[0], s[1]))
    entry, _path = _entry(request, best["chat"], best["id"])
    desk_of(request).show(best["chat"], entry)
    return {"achou": True, "titulo": best["titulo"], "chat": best["chat"], "id": best["id"]}


@router.post("/atom/quadro/trazer")
def bring_board_route(request: Request, data: Payload) -> dict[str, Any]:
    """{"nome"}: abre o quadro já desenhado que casa com o nome (a voz usa na hora)."""
    return bring_board(request, str(data.get("nome") or ""), desk_of(request).current)


@router.post("/atom/camera/registro")
def camera_log(request: Request, data: Payload) -> dict[str, Any]:
    """As medidas das mãos que o modo câmera viu (só números), uma linha por envio, em
    data/camera-gestos.jsonl: é com elas que os limites dos gestos são calibrados."""
    import json
    from datetime import datetime

    path = Path(request.app.state.settings.vault_dir).parent / "camera-gestos.jsonl"
    samples = [s for s in data.get("amostras") or [] if isinstance(s, list)][:400]
    line = {
        "quando": datetime.now().isoformat(timespec="seconds"),
        **{k: data.get(k) for k in ("leituras", "custo", "placa", "tela_qps", "tela", "video")},
        "amostras": samples,
    }
    try:
        if path.exists() and path.stat().st_size > 4_000_000:
            path.unlink()  # só calibragem: recomeça em vez de crescer para sempre
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        return {"ok": False}
    return {"ok": True}


@router.post("/atom/quadro/fechar")
def close_board(request: Request) -> dict[str, Any]:
    desk_of(request).show("", None)
    return {"ok": True}


@router.post("/atom/quadro/versao")
def board_version(request: Request, data: Payload) -> dict[str, Any]:
    """{"chat", "id", "para"}: mostra outra versão do mesmo quadro, na mesma janela."""
    chat_id, board_id = str(data.get("chat") or ""), str(data.get("id") or "")
    entry, _path = _entry(request, chat_id, str(data.get("para") or ""))
    family = {v["id"] for v in atom_desk.versions(_chat_or_404(request, chat_id), entry)}
    if board_id not in family:
        raise HTTPException(422, "Essa não é uma versão deste quadro.")
    return {"ok": desk_of(request).swap(chat_id, {board_id}, entry)}


@router.post("/atom/quadro/mover")
def place_board(request: Request, data: Payload) -> dict[str, Any]:
    """{"chat", "id", "x", "y", "w", "h"} (frações da tela): onde ele deixou a janela."""
    box = atom_desk.box_of(data)
    if box is None:
        raise HTTPException(422, "Faltou a posição.")
    moved = desk_of(request).place(str(data.get("chat") or ""), str(data.get("id") or ""), box)
    return {"ok": moved}


@router.post("/atom/quadro/fixar")
def pin_board(request: Request, data: Payload) -> dict[str, Any]:
    """Fixa um quadro na tela como app, na posição e no tamanho em que está."""
    chat_id, board_id = str(data.get("chat") or ""), str(data.get("id") or "")
    entry, _path = _entry(request, chat_id, board_id)
    if entry.get("tipo") != "quadro":
        raise HTTPException(422, "Só um quadro vira app na tela.")
    box = atom_desk.box_of(data) or {"x": 0.04, "y": 0.08, "w": 0.3, "h": 0.4}
    desk_of(request).pin(chat_id, entry, box)
    return {"ok": True}


@router.post("/atom/quadro/soltar")
def unpin_board(request: Request, data: Payload) -> dict[str, Any]:
    """Tira o app da tela. Com `abrir`, ele volta a ser o quadro aberto, no mesmo lugar."""
    chat_id, board_id = str(data.get("chat") or ""), str(data.get("id") or "")
    desk = desk_of(request)
    desk.unpin(chat_id, board_id)
    if data.get("abrir"):
        entry, _path = _entry(request, chat_id, board_id)
        desk.show(chat_id, entry)
        if box := atom_desk.box_of(data):
            desk.place(chat_id, board_id, box)
    return {"ok": True}
