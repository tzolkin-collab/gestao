"""Monta a aplicação: banco, rotas, arquivos estáticos e tratamento de erros."""

import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from gestao import __version__, api, i18n, logs
from gestao.api import preview_proxy
from gestao.config import Settings
from gestao.db import Database
from gestao.integrations import build_google, run_connector
from gestao.services import (
    brand,
    catalog,
    connector,
    contact_identity,
    known_host,
    logo_variants,
    preferences,
    pty_sessions,
    quota,
    recurrence,
    slowness,
)
from gestao.services.records import RecordError, RecordNotFound
from gestao.web import pages

_STATIC = Path(__file__).parent / "web" / "static"

log = logging.getLogger("gestao.app")
_last_failure: dict[str, str] = {}


@contextmanager
def _logged(what: str):
    """Um laço de fundo com erro não derruba o app, mas o erro fica no log. O mesmo
    erro repetido (sem internet, a cada volta) é anotado uma vez só."""
    try:
        yield
    except Exception as error:  # noqa: BLE001 — o laço continua na próxima volta
        seen = f"{type(error).__name__}: {error}"
        if _last_failure.get(what) != seen:
            _last_failure[what] = seen
            log.warning("%s falhou: %s", what, seen, exc_info=True)
    else:
        _last_failure.pop(what, None)


# logo-c41dcfb8.png: o nome muda junto com o conteúdo.
_HASHED_NAME = re.compile(r"-[0-9a-f]{8}\.[a-z0-9]+$")


def _media_cache(path: str) -> str:
    """Imagens de /media ficam guardadas no aparelho, em vez de irem ao PC a cada
    tela (pelo túnel, cada ida custa meio segundo). `private`: a nuvem e o
    Cloudflare nunca guardam uma cópia para outra pessoa."""
    if _HASHED_NAME.search(path):
        return "private, max-age=31536000, immutable"
    # Nome fixo (um logo pode ser trocado): usa a cópia e confere por trás.
    return "private, max-age=300, stale-while-revalidate=604800"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    logs.setup()
    database = Database(settings.database_url)
    database.create_schema()
    from gestao.services import (
        my_ais,
        packages,
        whatsapp,
    )  # importado aqui, como no laço do WhatsApp

    with database.session() as session:
        packages.load(session)  # as listas dos pacotes ligados no Marketplace
        catalog.ensure(session)  # opções cadastradas: categorias, etiquetas, áreas
        contact_identity.tidy(session)  # contatos repetidos viram subcontatos
        whatsapp.link_contacts(session)  # quem veio só com o nome ganha o telefone da conversa
        my_ais.load(session, settings)  # as IAs cadastradas em Integrações
        recurrence.extend(session, date.today())  # contas fixas sempre um ano à frente
        session.commit()
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    logo_variants.backfill(settings.media_dir)  # logos de uma cor ganham a versão do outro tema

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        tasks = [
            asyncio.create_task(_sync_forever(settings, database)),
            asyncio.create_task(_schedules_forever(settings, app)),
            asyncio.create_task(_timeline_forever(settings, database)),
            asyncio.create_task(_remote_forever(settings, database)),
            asyncio.create_task(_relay_forever(settings)),
            asyncio.create_task(_webhooks_forever(settings, database)),
            asyncio.create_task(_whatsapp_forever(settings, database)),
            asyncio.create_task(_whatsapp_triage_forever(settings, database)),
            asyncio.create_task(_awake_forever(settings, app)),
            asyncio.create_task(_social_forever(settings, database, app)),
        ]
        # O executor das sessões sobe com o app: é ele que marca como interrompido o
        # turno que o app anterior deixou rodando e retoma os relatórios por entregar.
        from gestao.api.delegation import runner_of_app

        with _logged("recuperação dos turnos"):
            runner_of_app(app)
        yield
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        pty_sessions.close_all()  # os shells do terminal da bancada fecham com o app
        # Agentes vivos não ficam órfãos gastando cota depois que o app fecha.
        with _logged("encerramento dos turnos"):
            await asyncio.to_thread(runner_of_app(app).shutdown)

    app = FastAPI(
        title=f"{settings.workspace_name} Gestão",
        version=__version__,
        docs_url="/api/docs",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = database
    app.state.connector = connector.Server(settings, database)
    app.state.social_notify = _social_notify(settings, app)
    quota.configure(settings.vault_dir / ".gestao" / "cota.json", settings.ai_antigravity_command)

    slowness.configure(Path(settings.vault_dir).parent / "lentidao.log")
    brand.configure(Path(settings.vault_dir).parent, settings.workspace_name)

    @app.middleware("http")
    async def revalidate(request: Request, call_next):
        """App local: a janela sempre confere se CSS, JS e páginas mudaram."""
        # /static/v123/js/app.js é o mesmo arquivo que /static/js/app.js: o número
        # muda quando um arquivo muda, e com ele o endereço de todos os módulos,
        # então nenhuma cópia antiga guardada pela janela volta a ser usada.
        path = request.scope["path"]
        versioned = re.match(r"/static/v\d+([a-z]{2})?/", path)  # e não /static/vendor/
        if not path.startswith("/static/"):
            asked = preferences.load(settings.vault_dir)["idioma"]
            i18n.use(i18n.choose(asked, request.headers.get("accept-language", "")))
        if versioned:
            request.scope["path"] = "/static/" + path.split("/", 3)[3]
            request.scope["raw_path"] = request.scope["path"].encode()
        started = time.perf_counter()
        translated = versioned and pages.translated_script(path.split("/", 3)[3], versioned[1])
        response = translated or await call_next(request)
        # Até a resposta começar (numa resposta em fluxo, até o primeiro byte).
        slowness.server(
            request.method, path, response.status_code, (time.perf_counter() - started) * 1000
        )
        if path.startswith("/api/") and i18n.current() != "pt":
            response = await _translated_json(response)
        response.headers["Cache-Control"] = "no-cache"
        if versioned and response.status_code == 200:
            response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        if path.startswith(("/media/", "/marca/logo")):  # um SVG enviado nunca roda script no app
            response.headers["Content-Security-Policy"] = "script-src 'none'; sandbox"
            if response.status_code == 200:
                response.headers["Cache-Control"] = _media_cache(path)
        return response

    # Entra por último para ficar por fora de tudo: vale para telas, API, mídia e prévias.
    app.add_middleware(
        known_host.KnownHost, names=[settings.host, *settings.allowed_hosts.split(",")]
    )

    @app.get("/static/css/app.css", include_in_schema=False)
    def stylesheet(request: Request) -> Response:
        """As folhas juntas numa só (ver `pages.css_bundle`); vem antes do /static."""
        body = pages.css_bundle()
        tag = '"' + hashlib.md5(body.encode(), usedforsecurity=False).hexdigest() + '"'
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers={"ETag": tag})
        return Response(body, media_type="text/css", headers={"ETag": tag})

    app.mount("/static", StaticFiles(directory=_STATIC), name="static")
    app.mount("/media", StaticFiles(directory=settings.media_dir, check_dir=False), name="media")
    app.include_router(api.router, prefix="/api")
    app.include_router(preview_proxy.router)  # a prévia vista do celular: /previa/<porta>/
    app.include_router(pages.router)

    @app.exception_handler(RecordError)
    def invalid_record(_: Request, error: RecordError) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(RecordNotFound)
    def missing_record(_: Request, error: RecordNotFound) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.exception_handler(HTTPException)
    async def refused(request: Request, error: HTTPException) -> Response:
        """Endereço que não existe, aberto numa tela: um aviso com a volta, não um JSON."""
        page = "text/html" in request.headers.get("accept", "")
        if error.status_code == 404 and page and not request.url.path.startswith("/api/"):
            return HTMLResponse(_MISSING_PAGE, status_code=404)
        return await http_exception_handler(request, error)

    @app.exception_handler(Exception)
    def crashed(request: Request, error: Exception) -> Response:
        """Erro inesperado: a API responde JSON; uma página mostra um aviso que se
        recarrega sozinho assim que o app volta a responder."""
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Erro interno."}, status_code=500)
        return HTMLResponse(_RECOVERY_PAGE, status_code=500)

    return app


_FIRST_SYNC_DELAY = 5


async def _translated_json(response: Response) -> Response:
    """Os rótulos e avisos que a API manda para a tela, no idioma dela."""
    if not response.headers.get("content-type", "").startswith("application/json"):
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    with suppress(ValueError):
        body = json.dumps(i18n.payload(json.loads(body)), ensure_ascii=False).encode()
    headers = {k: v for k, v in response.headers.items() if k != "content-length"}
    return Response(body, response.status_code, headers, background=response.background)


async def _sync_forever(settings: Settings, database: Database) -> None:
    """Sincroniza a agenda do Google sozinha: logo ao abrir e depois a cada
    `google_sync_minutes`. Sem conta conectada, não faz nada."""
    google = build_google(settings)
    if not google.configured:
        return
    await asyncio.sleep(_FIRST_SYNC_DELAY)
    while True:
        with _logged("sincronização do Google"):
            await asyncio.to_thread(_sync_once, google, database, settings)
        await asyncio.sleep(max(settings.google_sync_minutes, 1) * 60)


async def _whatsapp_forever(settings: Settings, database: Database) -> None:
    """Busca as mensagens novas do WhatsApp na Evolution a cada poucos segundos, nas
    duas contas (pessoal e oficial), e roda as automações sobre o que chegou. O app só
    roda nesta máquina, então não há webhook: é ele quem pergunta. Conta desconectada
    ou ainda sem instância só é conferida de vez em quando."""
    from gestao.integrations import build_evolution
    from gestao.services import whatsapp, whatsapp_automations

    accounts = [build_evolution(settings, account) for account in ("pessoal", "oficial")]
    if not accounts[0].configured:
        return
    open_now: dict[str, bool] = {}

    def once(evolution, turn: int) -> None:
        account = evolution.account
        # Quem não está conectado é conferido a cada 6 voltas, e não em todas.
        if not open_now.get(account) and turn % 6:
            return
        open_now[account] = evolution.state() == "open"
        if not open_now[account]:
            return
        with database.session() as session:
            arrived = whatsapp.sync(evolution, session)
            if arrived:
                whatsapp_automations.run(evolution, session, arrived)
            fresh_group = any(m["first"] and m["jid"].endswith("@g.us") for m in arrived)
            if turn % 60 == 0 or fresh_group:
                whatsapp.sync_names(evolution, session)
                whatsapp.link_contacts(session)  # contato sem telefone ganha o da conversa
            whatsapp.relearn(evolution, session)
            session.commit()

    await asyncio.sleep(_FIRST_SYNC_DELAY)
    turn = 0
    while True:
        for evolution in accounts:
            with _logged(f"sincronização do WhatsApp {evolution.account}"):
                await asyncio.to_thread(once, evolution, turn)
        turn += 1
        await asyncio.sleep(max(settings.whatsapp_sync_seconds, 2))


def _social_notify(settings: Settings, app: FastAPI):
    """O aviso dos apps de redes: no Windows e, com nuvem, no celular. Falhar não atrapalha."""
    from gestao.api.modules import board_of
    from gestao.sync import build_remote

    def notify(title: str, text: str, url: str) -> None:
        with _logged("aviso das redes"):
            board_of(SimpleNamespace(app=app)).tell(title, text)
            if remote := build_remote(settings):
                tag = f"redes-{url}"[:40]
                remote.notify(
                    {"kind": "ia", "title": title, "body": text[:400], "url": url, "tag": tag}
                )

    return notify


async def _social_forever(settings: Settings, database: Database, app: FastAPI) -> None:
    """Lê YouTube e Instagram a cada poucos minutos, só com o app ligado e a conta conectada."""
    from gestao.services import agent_actions, packages, social

    def tidy() -> None:
        with database.session() as session:
            agent_actions.sweep(session)

    def codes(network: str) -> list[str]:
        with database.session() as session:
            if not packages.page_of(network):
                return []
            return [a["code"] for a in social.accounts(session, network) if a["on"]]

    def once(code: str) -> None:
        with database.session() as session:
            social.sync(session, settings, code, app.state.social_notify)

    await asyncio.sleep(_FIRST_SYNC_DELAY * 2)
    while True:
        with _logged("pedidos das IAs"):
            await asyncio.to_thread(tidy)
        for network in social.NETWORKS:
            with _logged(f"contas do {network}"):
                for code in await asyncio.to_thread(codes, network):
                    with _logged(f"leitura do {code}"):  # uma conta com erro não para as outras
                        await asyncio.to_thread(once, code)
        await asyncio.sleep(social.EVERY)


async def _whatsapp_triage_forever(settings: Settings, database: Database) -> None:
    """Olha o que chegou nas conversas que o usuário liberou para os agentes e avisa no
    celular o que precisa dele, com a resposta preparada (`services/whatsapp_agents.py`)."""
    from gestao.integrations import build_evolution, gemini
    from gestao.models import Credential
    from gestao.services import attachments, whatsapp_agents, whatsapp_media
    from gestao.sync import build_remote

    remote, pace = build_remote(settings), whatsapp_agents.Pace()

    def notify(notice: dict[str, str]) -> None:
        if remote is None:
            raise RuntimeError("sem nuvem configurada")
        remote.notify(notice)

    whisper = (settings.whisper_python, settings.whisper_model)

    def hear(session, account: str, message_id: str) -> None:
        evolution = build_evolution(settings, account)
        whatsapp_media.transcribe(evolution, session, settings.media_dir, message_id, whisper)

    listen = hear if attachments.available(settings.whisper_python) else None

    def once() -> None:
        with database.session() as session:
            credential = session.get(Credential, gemini.PROVIDER)
            judge = whatsapp_agents.gemini_judge(dict(credential.data) if credential else {})
            if judge is not None:
                whatsapp_agents.triage(session, judge, notify, pace, listen=listen)

    while True:
        await asyncio.sleep(20)
        with _logged("triagem do WhatsApp"):
            await asyncio.to_thread(once)


async def _awake_forever(settings: Settings, app: FastAPI) -> None:
    """Com um agente trabalhando, o PC não dorme por falta de uso (Configurações › Geral)."""
    from gestao.api.delegation import runner_of_app
    from gestao.services import keep_awake

    while True:
        await asyncio.sleep(keep_awake.EVERY)
        with _logged("PC acordado"):
            busy = runner_of_app(app).status()["running"]
            if busy and preferences.load(settings.vault_dir)["manter_acordado"]:
                keep_awake.nudge()


async def _schedules_forever(settings: Settings, app: FastAPI) -> None:
    """A cada minuto, roda as tarefas agendadas dos agentes que chegaram na hora."""
    from gestao.api.ai_schedules import schedule_turn
    from gestao.services import agents, schedules

    store = schedules.ScheduleStore(settings.vault_dir)
    while True:
        await asyncio.sleep(60)
        with _logged("agendamentos"):  # um agendamento com erro não derruba os outros
            await asyncio.to_thread(
                schedules.run_due,
                store,
                agents.build_agents(settings),
                settings.ai_timeout_seconds,
                datetime.now(),
                schedule_turn(app),
            )


async def _remote_forever(settings: Settings, database: Database) -> None:
    """Manda a fila para a nuvem e traz o que os outros aparelhos mudaram: logo
    ao abrir e a cada `remote_sync_seconds`. Sem nuvem configurada, não faz nada; sem internet, a
    fila espera e vai na próxima volta."""
    from gestao.sync import build_remote

    remote = build_remote(settings)
    if remote is None:
        return
    await asyncio.sleep(_FIRST_SYNC_DELAY)
    next_key_check = 0.0
    while True:
        with _logged("sincronização com a nuvem"):
            await asyncio.to_thread(_remote_once, remote, database)
        if settings.remote_vault:
            with _logged("sincronização do cofre"):
                await asyncio.to_thread(_notes_once, remote, settings, database)
        if time.monotonic() >= next_key_check:
            settled = False
            with _logged("chave do Gemini na nuvem"):
                settled = await asyncio.to_thread(_gemini_key_once, remote, database)
            wait = _KEY_CHECK_SECONDS if settled else _KEY_RETRY_SECONDS
            next_key_check = time.monotonic() + wait
        await asyncio.sleep(max(settings.remote_sync_seconds, 5))


_HOOK_SECONDS = 5


async def _webhooks_forever(settings: Settings, database: Database) -> None:
    """Avisa os outros sistemas do que mudou e busca na nuvem o que eles mandaram."""
    from gestao.services import webhooks
    from gestao.services.vault import Vault
    from gestao.sync import RemoteError, build_remote

    remote, vault = build_remote(settings), Vault(settings.vault_dir)

    def out() -> None:
        with database.session() as session:
            webhooks.deliver(session)

    def into() -> None:
        with database.session() as session:
            if remote is None or not webhooks.cloud_matters(session):
                return
            try:
                webhooks.collect(session, vault, remote)
            except RemoteError:
                webhooks.cloud_ready = False  # sem internet, ou nuvem sem essa porta ainda

    await asyncio.sleep(_FIRST_SYNC_DELAY)
    turn = 0
    while True:
        with _logged("webhooks de saída"):
            await asyncio.to_thread(out)
        # Com a nuvem fora, pergunta de minuto em minuto.
        if turn % (2 if webhooks.cloud_ready else 12) == 0:
            with _logged("webhooks de entrada"):
                await asyncio.to_thread(into)
        turn += 1
        await asyncio.sleep(_HOOK_SECONDS)


_KEY_CHECK_SECONDS = 600  # a nuvem pode perder a chave num deploy ou troca de SECRET_KEY
_KEY_RETRY_SECONDS = 60


def _gemini_key_once(remote, database: Database) -> bool:
    from gestao.integrations import gemini

    with database.session() as session:
        return gemini.reconcile(session, remote)


_RELAY_RETRY_SECONDS = 20


async def _relay_forever(settings: Settings) -> None:
    """Entrega este app aos aparelhos pareados: busca na nuvem o que eles pedem,
    faz cada pedido aqui e devolve a resposta. Nada fica aberto para fora."""
    from concurrent.futures import ThreadPoolExecutor
    from functools import partial

    from gestao.services import remote_control
    from gestao.sync import build_remote

    remote = build_remote(settings)
    if remote is None or not settings.remote_control:
        return
    local = remote_control.local_client()

    def work(job: dict) -> None:
        with _logged("pedido pelo túnel"):
            send = partial(remote.relay_part, str(job.get("id")))
            remote_control.answer(job, local, settings.port, send)

    # Fila própria: uma página são dezenas de pedidos, e uma conversa aberta segura
    # uma thread pelo turno inteiro.
    pool = ThreadPoolExecutor(max_workers=48, thread_name_prefix="tunel")
    loop = asyncio.get_running_loop()
    await asyncio.sleep(_FIRST_SYNC_DELAY)
    try:
        while True:
            try:
                jobs = await asyncio.to_thread(remote.relay_next)
            except Exception:
                await asyncio.sleep(_RELAY_RETRY_SECONDS)  # sem internet, ou nuvem fora do ar
                continue
            for job in jobs:
                loop.run_in_executor(pool, work, job)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _remote_once(remote, database: Database) -> None:
    from gestao.sync import SyncEngine

    with database.session() as session:
        engine = SyncEngine(session, remote)
        engine.push_all()
        engine.pull_all()


def _notes_once(remote, settings: Settings, database: Database) -> None:
    from gestao.services.vault import Vault
    from gestao.sync.notes import NotesSync

    with database.session() as session:
        NotesSync(session, Vault(settings.vault_dir), remote).run()


_TIMELINE_MINUTES = 5


async def _timeline_forever(settings: Settings, database: Database) -> None:
    """Escreve o diário, os logs e os canvas dos projetos: logo ao abrir e a cada 5 min."""
    await asyncio.sleep(_FIRST_SYNC_DELAY)
    while True:
        with _logged("linha do tempo"):  # um erro aqui nunca derruba o app
            await asyncio.to_thread(_timeline_once, settings, database)
        await asyncio.sleep(_TIMELINE_MINUTES * 60)


def _timeline_once(settings: Settings, database: Database) -> None:
    from gestao.services import record_pages, timeline
    from gestao.services.vault import Vault

    with database.session() as session:
        vault = Vault(settings.vault_dir)
        # Páginas no nome e no lugar dos registros (renomeados, subprojetos movidos).
        record_pages.follow_all(session, vault)
        record_pages.sweep_deleted(session, vault)  # página vazia de quem foi apagado
        timeline.sync(session, vault)


def _sync_once(google, database: Database, settings: Settings) -> None:
    from gestao.services import google_sync
    from gestao.services.vault import Vault

    with database.session() as session:
        if google.account(session) is not None:
            run_connector(google, session, quiet=True)
            # Depois da agenda: contatos, convidados, chamadas do Meet e as páginas.
            with _logged("contatos e Meet do Google"):
                google_sync.after_calendar(google, session, Vault(settings.vault_dir))


_MISSING_PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Página não encontrada</title>
<style>body{margin:0;min-height:100vh;display:grid;place-content:center;gap:16px;padding:24px;
box-sizing:border-box;color-scheme:light dark;background:light-dark(#fff,#191919);
color:light-dark(#37352f,#e6e5e3);font:16px/1.5 ui-sans-serif,"Segoe UI",sans-serif}
h1{font-size:22px;margin:0}p{margin:0;max-width:44ch}a{color:inherit;padding:10px 0}</style>
<h1>Esta página não existe</h1>
<p>O endereço mudou ou o item foi apagado. O que você excluiu fica na Lixeira.</p>
<a href="/">Voltar ao início</a></html>"""

_RECOVERY_PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<title>Atualizando…</title>
<style>body{margin:0;height:100vh;display:grid;place-items:center;background:#191919;color:#a3a29e;
font:14px ui-sans-serif,"Segoe UI",sans-serif}</style>
<p>Atualizando o app… esta tela volta sozinha em instantes.</p>
<script>
setInterval(async () => {
  try { if ((await fetch(location.href, { cache: "no-store" })).ok) location.reload(); } catch {}
}, 1500);
</script></html>"""
