"""IA: o cofre de notas, o chat com Claude Code e Antigravity, plugins e configurações."""

import asyncio
import json
import queue
import threading
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from gestao.api.screen import from_screen
from gestao.config import PROJECT_ROOT
from gestao.services import (
    agent_engines,
    agents,
    ai_sheet,
    attachments,
    chat_links,
    chat_text,
    plugins,
    voice_fast,
)
from gestao.services import catalog as choice_catalog
from gestao.services.vault import Vault, VaultError

router = APIRouter(tags=["ia"])
Payload = Annotated[dict[str, Any], Body()]

# Pasta de trabalho da Tzolkin (onde estão os CLAUDE.md dos projetos).
WORKSPACE = next((p for p in PROJECT_ROOT.parents if (p / "CLAUDE.md").exists()), PROJECT_ROOT)


def vault_of(request: Request) -> Vault:
    vault = Vault(request.app.state.settings.vault_dir)
    vault.ensure()
    return vault


def _vault_call(action):
    try:
        return action()
    except VaultError as error:
        raise HTTPException(422, str(error)) from None


# -- o que a IA vê (as mesmas ferramentas do servidor MCP gestao) ----------------


@router.get("/ai/gestao")
def gestao_tools(request: Request) -> dict:
    from gestao import mcp_server

    return {
        "tools": [{"name": t["name"], "description": t["description"]} for t in mcp_server.TOOLS],
        "connected": plugins.gestao_registered(),
    }


@router.post("/ai/gestao/{tool}")
def gestao_call(tool: str, request: Request, payload: Payload) -> dict:
    from gestao import mcp_server
    from gestao.services import knowledge

    gestao = getattr(request.app.state, "gestao", None)
    if gestao is None:
        gestao = request.app.state.gestao = mcp_server.Gestao(request.app.state.settings)
    try:
        return {"text": gestao.call(tool, payload)}
    except (knowledge.KnowledgeError, TypeError) as error:
        raise HTTPException(422, str(error)) from None


# -- chat --------------------------------------------------------------------


def _store(request: Request) -> agents.ChatStore:
    return agents.ChatStore(vault_of(request).root)


def workspace_of(request: Request) -> Path:
    return request.app.state.settings.ai_workspace or WORKSPACE


def _options(data: Any) -> dict[str, Any]:
    try:
        return agents.clean_options(data)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def _chat(store: agents.ChatStore, chat_id: str) -> dict:
    try:
        return store.get(chat_id)
    except (LookupError, ValueError) as error:
        raise HTTPException(404, str(error)) from None


def chat_list(request: Request) -> list[dict]:
    """As sessões, cada uma no grupo do projeto dela (o mesmo de Gestão > Projetos).
    Sem projeto, o grupo é a pasta; sem pasta também, "Geral" (o índice do sistema)."""
    from gestao.api.workbench import project_names

    chats = _store(request).list()
    names = project_names(request) if any(c["project_id"] for c in chats) else {}
    for chat in chats:
        if chat["project_id"] not in names:
            chat["project_id"] = ""
        if chat["project_id"]:
            chat["project"], chat["group"] = names[chat["project_id"]], chat["project_id"]
        elif chat["cwd"]:
            chat["project"], chat["group"] = Path(chat["cwd"]).name, f"pasta:{chat['cwd']}"
        else:
            chat["project"], chat["group"] = "Geral", ""
    return chats


@router.get("/ai/chats")
def list_chats(request: Request) -> list[dict]:
    return chat_list(request)


@router.post("/ai/chats", status_code=201)
def new_chat(request: Request, data: Annotated[dict[str, Any] | None, Body()] = None) -> dict:
    data = data or {}
    store = _store(request)
    extra: dict[str, Any] = {}
    if parent := str(data.get("parent") or ""):
        # Sub-sessão aberta pelo usuário: fica debaixo da mãe, na mesma pasta e projeto.
        mother = _chat(store, parent)
        extra = {"parent": parent, "manual": True}
        options = _options({**mother.get("options", {}), **(data.get("options") or {})})
        title = str(data.get("title") or "").strip()[:80] or f"Sub-sessão de {mother['title'][:50]}"
        return store.create(options, title, extra)
    options = _options(data.get("options"))
    settle_options(request, options)
    return store.create(options)


def settle_options(request: Request, options: dict, before: dict | None = None) -> list[str]:
    """Projeto e pasta de acordo (entrar na pasta de um projeto liga a sessão a ele)."""
    from gestao.services import project_unity

    with request.app.state.db.session() as session:
        done = project_unity.settle(session, options, before)
        session.commit()
    return done


@router.get("/ai/chats/{chat_id}")
def get_chat(request: Request, chat_id: str, leve: bool = False) -> dict:
    """A conversa inteira. Com `leve`, sem a saída e os argumentos longos dos passos
    (quase todo o peso, e ficam recolhidos): a tela pede os de uma mensagem ao abrir."""
    from gestao.api.sessions import runner_of

    store = _store(request)
    # O Runner sabe do turno desde antes de a mensagem ser gravada: sem corrida com a tela.
    runner = runner_of(request)
    busy = runner.running(chat_id)
    chat = agents.recover(store, _chat(store, chat_id), busy)
    # O turno mais recente, gravado: a tela acompanha (ou relê) pelos eventos dele.
    last = runner.turn_log().latest(chat_id)
    turn = {k: last.get(k) for k in ("id", "state", "events", "started", "ended")} if last else None
    if leve:
        chat = {**chat, "messages": [chat_text.light(m) for m in chat["messages"]]}
    return {**chat, "running": busy, "turn": turn}


@router.get("/ai/chats/{chat_id}/passos/{index}")
def message_steps(request: Request, chat_id: str, index: int) -> list[dict[str, Any]]:
    """Os passos completos de uma mensagem (a de número `index` da conversa)."""
    messages = _chat(_store(request), chat_id)["messages"]
    if not 0 <= index < len(messages):
        raise HTTPException(404, "Mensagem não encontrada.")
    return messages[index].get("steps") or []


@router.get("/ai/chats/{chat_id}/turnos")
def chat_turns(request: Request, chat_id: str) -> list[dict[str, Any]]:
    """As fichas dos turnos guardados da conversa, do mais antigo ao mais novo."""
    from gestao.api.sessions import runner_of

    _chat(_store(request), chat_id)
    return runner_of(request).turn_log().list(chat_id)


_BEAT = 10.0  # de quanto em quanto a resposta parada dá sinal de vida (ai-turn.js)


@router.get("/ai/chats/{chat_id}/turnos/{turn_id}/eventos")
def turn_events(
    request: Request, chat_id: str, turn_id: str, desde: int = 0, seguir: bool = True
) -> StreamingResponse:
    """Os eventos do turno a partir do número `desde` (o último que a tela já tem), uma
    linha NDJSON por evento. Se o turno ainda roda, segue ao vivo até o evento de fim.
    Recarregar a página, reconectar e abrir depois leem todos daqui."""
    from gestao.api.sessions import runner_of

    log_ = runner_of(request).turn_log()
    try:
        log_.get(chat_id, turn_id)
    except (LookupError, ValueError) as error:
        raise HTTPException(404, str(error)) from None

    def lines() -> Iterator[str]:
        events = (
            log_.follow(chat_id, turn_id, max(desde, 0), beat=_BEAT)
            if seguir
            else log_.events(chat_id, turn_id, max(desde, 0))
        )
        for event in events:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@router.patch("/ai/chats/{chat_id}")
def update_chat(request: Request, chat_id: str, data: Payload) -> dict:
    store = _store(request)
    _chat(store, chat_id)
    options = _options(data["options"]) if "options" in data else None
    title = str(data.get("title", "")).strip()[:80]

    def change(chat: dict) -> None:
        if options is not None:
            before = chat.get("options", {})
            chat["options"] = options
            chat["settled"] = settle_options(request, options, before)
            chat["options_rev"] = chat.get("options_rev", 0) + 1
        if title:
            chat["title"] = title
            chat["title_rev"] = chat.get("title_rev", 0) + 1

    # Com um turno rodando, a mudança entra na conversa que ele tem em mãos.
    return store.update(chat_id, change)


@router.get("/ai/chats/{chat_id}/notes")
def chat_notes(request: Request, chat_id: str) -> dict[str, Any]:
    """As notas de uma sessão: as que os agentes mexeram nela, a base do projeto dela e a
    própria conversa em Markdown. Caminhos relativos ao cofre."""
    store = _store(request)
    chat = _chat(store, chat_id)
    vault = vault_of(request)
    root = vault.root.resolve()

    notes = vault.notes()
    titles = {n.path: n.title for n in notes}
    touched = chat_text.touched_notes(chat, root, set(titles))
    project_id = chat["options"].get("project", "")
    base, project = "", ""
    if project_id:
        from gestao.api.workbench import project_context

        context = project_context(request, project_id) or {}
        project = context.get("name", "")
        if context.get("notes"):
            with suppress(ValueError):
                base = Path(context["notes"]).resolve().relative_to(root).as_posix()
    unity: dict[str, Any] = {}
    code_docs: list[dict[str, str]] = []
    if project_id:
        from gestao.services import project_unity

        with request.app.state.db.session() as session:
            unity = next(
                (
                    p
                    for p in project_unity.check(session, vault)["projects"]
                    if p["id"] == project_id
                ),
                {},
            )
        if unity.get("code"):
            code_docs = project_unity.code_docs(Path(unity["code"]))
    in_base = [
        {"path": n.path, "title": n.title, "folder": n.folder, "modified": n.modified.isoformat()}
        for n in notes
        if base and (n.path.startswith(f"{base}/"))
    ]
    own = agents.chat_note(root, chat_id)
    return {
        "project": project,
        "base": base,
        "touched": [{"path": p, "title": titles.get(p, Path(p).stem)} for p in touched[-30:]],
        "notes": sorted(in_base, key=lambda n: n["modified"], reverse=True)[:200],
        "conversation": own.relative_to(root).as_posix() if own else "",
        "vault": str(root),
        "unity": unity,
        "code_docs": code_docs,
    }


@router.delete("/ai/chats/{chat_id}", dependencies=[Depends(from_screen)])
def delete_chat(request: Request, chat_id: str) -> dict[str, bool]:
    """Some da lista; os arquivos vão para a lixeira do cofre (nada é apagado de vez)."""
    from gestao.api.sessions import runner_of

    store = _store(request)
    _chat(store, chat_id)
    if runner_of(request).running(chat_id):
        raise HTTPException(409, "Esta sessão está trabalhando; pare o turno antes de excluir.")
    store.trash(chat_id)
    return {"ok": True}


@router.post("/ai/chats/{chat_id}/messages")
def send_message(request: Request, chat_id: str, data: Payload) -> Response:
    """Abre um turno. Com `"stream": false` devolve só o id dele e a tela acompanha pelos
    eventos gravados (o caminho único); sem isso, repassa as linhas do turno na própria
    resposta, como sempre fez (celular e extensão ainda usam)."""
    text = str(data.get("text", "")).strip()
    settings = request.app.state.settings
    files = attachments.clean(settings.vault_dir, data.get("attachments"))
    if not text and not files:
        raise HTTPException(422, "Escreva uma mensagem.")
    available = agents.build_agents(settings)
    chosen = agents.pick_agents(available, list(data.get("agents", ["claude"])))
    if not chosen and data.get("voice"):  # a IA que respondia ao Atom foi apagada
        chosen = [available["claude"]]
    if not chosen:
        raise HTTPException(422, "Escolha ao menos um agente.")
    store = _store(request)
    _chat(store, chat_id)
    if agents.turn_active(chat_id):
        raise HTTPException(409, "Esta sessão está trabalhando; espere terminar ou pare o turno.")
    if "options" in data:
        fresh = _options(data["options"])
        store.update(chat_id, lambda c: c.update(options=fresh))
    text = text or "(veja os anexos)"
    from gestao.api.computer import user_wrote
    from gestao.api.sessions import runner_of
    from gestao.services.child_sessions import SessionError

    # O turno roda em segundo plano: sair da tela no meio não perde a resposta. Esta
    # resposta só repassa o que ele vai escrevendo para quem está olhando.
    lines: queue.Queue[str | None] = queue.Queue()
    # Clique numa opção: a pergunta respondida vai junto, para o agente não receber um
    # rótulo solto (e não tomar a resposta como sendo para outra pergunta).
    question = str(data.get("answers") or "").strip()[:300]
    meta: dict[str, Any] = {"answers": question} if question else {}
    if data.get("voice"):  # pedido falado ("Atom"): a resposta também vai ser falada
        meta["voice"] = True
        meta["recent"] = chat_text.recent_voice_chats(store.list(), chat_id)
        if first := " ".join(str(data.get("first") or "").split())[:600]:
            meta["first"] = first  # o que o modelo rápido já disse a ele em voz alta
    with request.app.state.db.session() as session:  # o que cada [[ ]] é na Gestão
        if refs := chat_links.references(session, vault_of(request), text):
            meta["refs"] = refs
    direct = data.get("stream") is not False
    # Quem responde primeiro é o modelo rápido (services/first_voice.py). A voz já passou
    # por ele; no chat escrito ele entra aqui, para texto simples: anexo, clique numa
    # opção e os clientes antigos (resposta em fluxo) vão direto ao executor.
    # Quem escolheu uma IA cadastrada quer a resposta dela, não a do modelo rápido.
    mine = chosen[0].key not in agents.AGENTS
    if not (direct or files or question or mine or data.get("voice")):
        from gestao.api.atom import first_of

        first = first_of(request, store.get(chat_id), text)
        if first and not first["repassa"]:  # conversa: ele mesmo respondeu e gravou
            return JSONResponse({"turn": "", "flash": first["fala"]})
        if first:
            meta["first"] = first["fala"]
    user_wrote(request, chat_id)  # se ele tinha pausado o computador, está devolvendo
    try:
        turn_id = runner_of(request).start_turn(
            chat_id, text, chosen, files, meta=meta or None, listener=lines if direct else None
        )
    except SessionError as error:
        raise HTTPException(409, str(error)) from error
    if not direct:
        body = {"turn": turn_id, **({"first": meta["first"]} if meta.get("first") else {})}
        return JSONResponse(body, headers={"X-Turn-Id": turn_id})

    def follow() -> Iterator[str]:
        while (line := lines.get()) is not None:
            yield line

    # O id do turno vai no cabeçalho: se esta resposta cair, a tela retoma pelos eventos.
    return StreamingResponse(
        follow(), media_type="application/x-ndjson", headers={"X-Turn-Id": turn_id}
    )


@router.get("/ai/ias")
def list_ais(request: Request) -> list[dict[str, Any]]:
    """As IAs à disposição e a ficha de cada uma (services/ai_sheet.py)."""
    pool = {**agents.build_agents(request.app.state.settings), **agent_engines.EXTRAS}
    return [ai_sheet.public(agent) for agent in pool.values() if agent.available]


@router.get("/ai/commands")
def chat_commands() -> list[dict[str, str]]:
    """Os comandos da caixa do chat (o que aparece ao digitar "/")."""
    return [command.to_dict() for command in chat_links.COMMANDS]


@router.post("/ai/chats/{chat_id}/command")
def run_command(request: Request, chat_id: str, data: Payload) -> dict[str, Any]:
    """Um comando do usuário (/tarefa, /buscar…): roda na hora pelas mesmas funções das
    ferramentas dos agentes e fica na conversa, para eles saberem o que já foi feito."""
    from gestao.mcp_server import Gestao

    text = str(data.get("text", "")).strip()
    if not chat_links.is_command(text):
        raise HTTPException(422, "Comandos começam com /. Digite /ajuda.")
    store = _store(request)
    chat = _chat(store, chat_id)
    state = request.app.state
    # O índice de busca mora ao lado do cofre (o mesmo arquivo que os agentes usam).
    index = Path(state.settings.vault_dir).parent / "indice.db"
    gestao = Gestao(state.settings, index)
    gestao.db = state.db  # o mesmo banco do app (nos testes, o de memória)
    failed = False
    with state.db.session() as session:
        choice_catalog.reload(session)
        gestao.session = session
        try:
            reply = chat_links.run(
                gestao, session, vault_of(request), text, chat["options"].get("project") or None
            )
        except chat_links.CommandError as error:
            session.rollback()
            reply, failed = str(error), True
    if not failed:  # o que deu certo fica na conversa; erro de digitação, não
        note = {
            "role": "user",
            "auto": "gestao",
            "text": f"`{text}`\n\n{reply}",
            "at": datetime.now().isoformat(timespec="seconds"),
        }

        def record(chat: dict) -> None:
            # Com os agentes trabalhando, a linha entra na conversa que o turno tem em
            # mãos: eles a veem na próxima resposta e ela não some quando o turno grava.
            chat["messages"].append(note)
            if chat["title"] == "Nova conversa":
                chat["title"] = text[:60]

        store.update(chat_id, record)
    return {"reply": reply, "failed": failed}


@router.post("/ai/chats/{chat_id}/mesa")
def write_mesa(request: Request, chat_id: str, data: Payload) -> dict[str, Any]:
    """Recado do usuário no meio do turno: vai para a mesa, e os agentes recebem depois da
    próxima ação. Sem turno rodando, a tela manda como mensagem comum."""
    from gestao.services import mesa

    if not mesa.is_open(chat_id):
        raise HTTPException(409, "Não há turno rodando: mande como mensagem.")
    try:
        note = mesa.write(chat_id, mesa.USER, str(data.get("text", "")))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    from gestao.api.computer import user_wrote

    user_wrote(request, chat_id)
    return note


@router.get("/ai/chats/{chat_id}/mesa")
def read_mesa(chat_id: str) -> dict[str, Any]:
    """A mesa do turno que está rodando, para a tela mostrar a coordenação ao vivo."""
    from gestao.services import mesa

    return {"open": mesa.is_open(chat_id), "notes": mesa.notes(chat_id)}


@router.post("/ai/chats/{chat_id}/stop")
def stop_turn(chat_id: str, request: Request) -> dict[str, bool]:
    """Interrompe o agente que está respondendo; o que ele já escreveu fica na conversa.
    Uma gravação da tela que ele deixou aberta fecha junto (e o que foi gravado fica)."""
    from gestao.api.computer import close_recording

    stopped = agents.stop(chat_id)
    threading.Thread(target=close_recording, args=(request.app,), daemon=True).start()
    return {"ok": stopped}


@router.post("/ai/attachments")
async def upload_attachments(request: Request, files: list[UploadFile]) -> list[dict[str, Any]]:
    """Guarda no cofre (Anexos/) os arquivos colados, arrastados ou escolhidos no chat."""
    vault = vault_of(request).root
    saved = []
    for upload in files:
        data = await upload.read()
        try:
            item = await asyncio.to_thread(
                attachments.save, vault, upload.filename or "", data, _whisper(request)
            )
        except attachments.AttachmentError as error:
            raise HTTPException(422, f"{upload.filename}: {error}") from error
        saved.append(item)
    return saved


def _whisper(request: Request) -> tuple[str, str] | None:
    settings = request.app.state.settings
    if not attachments.available(settings.whisper_python):
        return None
    return settings.whisper_python, settings.whisper_model


@router.post("/ai/dictate")
async def dictate(request: Request, file: UploadFile) -> dict[str, str]:
    """Ditado: o áudio gravado no microfone vira texto (não fica guardado)."""
    import tempfile

    whisper = _whisper(request)
    if whisper is None:
        raise HTTPException(422, "Transcrição indisponível (faster-whisper ou ffmpeg).")
    data = await file.read()
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "ditado.webm"
        source.write_bytes(data)
        text = await asyncio.to_thread(attachments.transcribe, source, *whisper)
    return {"text": voice_fast.clean(text)}


@router.get("/ai/attachments/file")
def attachment_file(request: Request, path: str) -> FileResponse:
    try:
        target = attachments.resolve(vault_of(request).root, path)
    except attachments.AttachmentError as error:
        raise HTTPException(404, str(error)) from error
    headers = {"Content-Security-Policy": "script-src 'none'; sandbox"}
    return FileResponse(target, headers=headers)
