"""A mesa de trabalho do Atom (services/panel.py): o agente monta, o wallpaper mostra.

- `POST /api/panel/call`: as ferramentas `painel_*` do agente (com o segredo da ponte).
- `GET /api/atom/painel`: o wallpaper acompanha pela versão.
- `POST /api/atom/painel/evento`: o que o usuário fez num cartão, para o agente ler.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request

from gestao.api.browser import agent_only
from gestao.api.workbench import same_origin
from gestao.services.panel import Panel

router = APIRouter(tags=["atom"])
Payload = Annotated[dict[str, Any], Body()]


def panel_of(request: Request) -> Panel:
    panel = getattr(request.app.state, "panel", None)
    if panel is None:
        panel = request.app.state.panel = Panel()
    return panel


def _with_icons(snapshot: dict[str, Any]) -> dict[str, Any]:
    from gestao.web.pages import _lucide

    icons = _lucide()
    for box in snapshot["caixas"]:
        box["svg"] = icons.get(box["icone"], icons.get("circle-dot", [""]))[0]
    return snapshot


@router.post("/panel/call", dependencies=[Depends(agent_only)])
def call(request: Request, data: Payload) -> dict[str, Any]:
    from gestao.web.pages import _lucide

    panel = panel_of(request)
    action = str(data.get("action", ""))
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    try:
        if action == "show":
            caixas = params.get("caixas") if isinstance(params.get("caixas"), list) else []
            ligacoes = params.get("ligacoes") if isinstance(params.get("ligacoes"), list) else []
            state = panel.show(
                str(params.get("titulo") or ""),
                caixas,
                ligacoes,
                bool(params.get("acrescentar")),
                str(params.get("quem") or ""),
                set(_lucide()),
            )
        elif action == "mark":
            state = panel.mark(
                str(params.get("caixa") or ""),
                str(params.get("estado") or ""),
                str(params.get("nota") or ""),
            )
        elif action == "focus":
            state = panel.focus(str(params.get("caixa") or ""))
        elif action == "clear":
            state = panel.clear()
        elif action == "read":
            state = panel.read()
        elif action in ("draw", "document"):
            return {"ok": True, "data": _save_board(request, action, params)}
        elif action == "append":
            return {"ok": True, "data": _append_part(request, params)}
        elif action == "image":
            return {"ok": True, "data": _save_image(request, params)}
        elif action == "video":
            return {"ok": True, "data": _save_video(request, params)}
        elif action == "bring":
            from gestao.api.atom import bring_board

            chat_id = str(params.get("chat") or "")
            return {
                "ok": True,
                "data": bring_board(request, str(params.get("nome") or ""), chat_id),
            }
        elif action == "camera":
            from gestao.api.atom import desk_of

            return {
                "ok": True,
                "data": desk_of(request).ask_camera(params.get("abrir") is not False),
            }
        else:
            return {"ok": False, "error": "Ação desconhecida."}
    except ValueError as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, "data": state}


def _save_image(request: Request, params: dict[str, Any]) -> dict[str, Any]:
    """`painel_imagem`: baixa uma foto de referência e guarda na conversa. O quadro a cita
    como `q-img:nome`."""
    from gestao.api.ai import _chat, _store, vault_of
    from gestao.api.atom import desk_of
    from gestao.services import atom_desk

    chat_id = str(params.get("chat") or "") or desk_of(request).current
    if not chat_id:
        raise ValueError("Não sei de que conversa é: esta ferramenta roda dentro de uma sessão.")
    _chat(_store(request), chat_id)
    name = str(params.get("nome") or "").strip()
    if not name:
        raise ValueError("Dê um nome curto à foto (ex.: motor-merlin).")
    data = atom_desk.fetch_image(str(params.get("url") or ""))
    ref = atom_desk.save_image(vault_of(request).root, chat_id, name, data)
    return {"ref": ref, "bytes": len(data)}


def _save_video(request: Request, params: dict[str, Any]) -> dict[str, Any]:
    """`painel_video`: copia um vídeo do computador para a conversa. O quadro o cita como
    `q-video:nome`."""
    from gestao.api.ai import _chat, _store, vault_of
    from gestao.api.atom import desk_of
    from gestao.services import atom_desk

    chat_id = str(params.get("chat") or "") or desk_of(request).current
    if not chat_id:
        raise ValueError("Não sei de que conversa é: esta ferramenta roda dentro de uma sessão.")
    _chat(_store(request), chat_id)
    name = str(params.get("nome") or "").strip()
    if not name:
        raise ValueError("Dê um nome curto ao vídeo (ex.: onboarding).")
    return atom_desk.save_video(
        vault_of(request).root, chat_id, name, str(params.get("arquivo") or "")
    )


def _append_part(request: Request, params: dict[str, Any]) -> dict[str, Any]:
    """`painel_acrescentar`: mais uma parte no quadro que já está na conversa. Ela entra
    no arquivo e, se a janela está aberta no wallpaper, aparece na hora."""
    from gestao.api.ai import _chat, _store, vault_of
    from gestao.api.atom import desk_of
    from gestao.services import atom_desk

    store, root = _store(request), vault_of(request).root
    desk = desk_of(request)
    chat_id = str(params.get("chat") or "") or desk.current
    if not chat_id:
        raise ValueError("Não sei de que conversa é: esta ferramenta roda dentro de uma sessão.")
    title = " ".join(str(params.get("titulo") or "").split()).casefold()
    boards = [e for e in atom_desk.entries(_chat(store, chat_id)) if e.get("tipo") == "quadro"]
    same = [e for e in boards if str(e.get("titulo", "")).casefold() == title]
    if not same:
        names = ", ".join(sorted({str(e.get("titulo")) for e in boards})) or "nenhum ainda"
        raise ValueError(
            f"Não há quadro com esse título nesta conversa (há: {names}). "
            "Crie primeiro com painel_desenhar."
        )
    entry = same[-1]
    path = atom_desk.path_of(root, chat_id, entry)
    number = atom_desk.append_part(
        path,
        str(params.get("html") or ""),
        str(params.get("em") or ""),
        str(params.get("modo") or ""),
    )
    if not desk.showing(chat_id, entry["id"]):
        desk.show(chat_id, entry)  # ele fechou no meio: a parte nova reabre o quadro
    desk.version += 1
    return {**entry, "caminho": str(path), "parte": number + 1}


def _save_board(request: Request, action: str, params: dict[str, Any]) -> dict[str, Any]:
    """`painel_desenhar` e `painel_documento`: grava no cofre, anota na conversa e, no caso
    do quadro, abre no wallpaper."""
    from gestao.api.ai import _chat, _store, vault_of
    from gestao.api.atom import desk_of
    from gestao.services import atom_desk

    store, root = _store(request), vault_of(request).root
    chat_id = str(params.get("chat") or "") or desk_of(request).current
    if not chat_id:
        raise ValueError("Não sei de que conversa é: esta ferramenta roda dentro de uma sessão.")
    _chat(store, chat_id)
    title, by = str(params.get("titulo") or ""), str(params.get("quem") or "")
    if action == "draw":
        html = atom_desk.check_html(str(params.get("html") or ""))
        entry = atom_desk.save(store, root, chat_id, title, "quadro", "html", html.encode(), by)
        # Uma versão nova de um quadro que já está na tela entra no lugar dele (mesma
        # janela, mesmo tamanho, fixado ou não); as anteriores ficam nas setas da barra.
        family = atom_desk.versions(store.get(chat_id), entry)
        old = {v["id"] for v in family} - {entry["id"]}
        if not desk_of(request).swap(chat_id, old, entry):
            desk_of(request).show(chat_id, entry)
    else:
        kind = str(params.get("formato") or "pdf").lower().lstrip(".")
        body = str(params.get("conteudo") or "")
        if kind not in atom_desk.FORMATS:
            raise ValueError("Formato: " + ", ".join(sorted(atom_desk.FORMATS)) + ".")
        if not body.strip() or len(body) > atom_desk.MAX_TEXT:
            raise ValueError(
                "Faltou o conteúdo do documento (ou ele passa de 2 milhões de letras)."
            )
        if kind == "pdf":
            data = atom_desk.to_pdf(body, atom_desk.folder(root, chat_id))
        else:
            data = body.encode("utf-8-sig" if kind == "csv" else "utf-8")
        entry = atom_desk.save(store, root, chat_id, title, "documento", kind, data, by)
        desk_of(request).version += 1
    path = atom_desk.path_of(root, chat_id, entry)
    return {**entry, "caminho": str(path)}


@router.get("/atom/painel", dependencies=[Depends(same_origin)])
def board(request: Request, versao: int = -1) -> dict[str, Any]:
    panel = panel_of(request)
    if versao == panel.version:
        return {"versao": panel.version, "igual": True}
    return _with_icons(panel.snapshot())


@router.post("/atom/painel/evento", dependencies=[Depends(same_origin)])
def event(request: Request, data: Payload) -> dict[str, bool]:
    panel_of(request).event(
        str(data.get("tipo") or ""), str(data.get("caixa") or ""), str(data.get("titulo") or "")
    )
    return {"ok": True}
