"""Páginas HTML. Cada rota monta o contexto e entrega a um template."""

import json
import posixpath
import re
import time
import zlib
from datetime import UTC, date, datetime, timedelta
from functools import cache, lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from gestao import i18n
from gestao.db import get_session
from gestao.domain.auto_icons import auto_icon
from gestao.domain.collections import (
    COLLECTIONS,
    CONTACTS,
    MEETINGS,
    PROJECTS,
    TASKS,
    TRANSACTIONS,
    Collection,
)
from gestao.domain.formats import format_brl, format_date, format_number
from gestao.domain.packages import TYPES
from gestao.domain.properties import Cell, read_cell
from gestao.i18n import Ui, current, t, ui
from gestao.integrations import build_connectors, build_google, gemini, wake
from gestao.integrations.base import last_run
from gestao.models import AgentRequest, SocialComment, SocialMedia, SocialPost, SocialRule
from gestao.models.project import family_ids
from gestao.services import (
    agent_engines,
    agents,
    ai_sheet,
    app_links,
    brand,
    calendar,
    catalog,
    contact_links,
    creator,
    finance,
    logo_variants,
    logos,
    my_ais,
    owner_gate,
    package_page,
    packages,
    record_pages,
    setup,
    sidebar,
    social,
    social_numbers,
    social_rules,
    social_store,
    tasks,
    webhooks,
)
from gestao.services.agent_actions import ACTIONS
from gestao.services.modules import MODULES, Module
from gestao.services.records import RecordService
from gestao.services.timeline import author_label
from gestao.services.vault import Vault
from gestao.sync import SyncEngine, build_remote
from gestao.web.charts import build_charts
from gestao.web.viewmodels import NESTS, build_view, project_levels, to_row

router = APIRouter(include_in_schema=False)

# Leva o que a janela guardou em 127.0.0.1 para localhost (uma vez) e abre o app lá.
# Os dois são o mesmo servidor, mas o navegador guarda as coisas de cada endereço à parte.
_ORIGIN_PAGE = """<!doctype html><meta charset="utf-8"><script>
var to = "http://localhost:" + location.port + "/";
if (location.hostname === "127.0.0.1" && !localStorage.getItem("moved-to-localhost")) {
  var data = {};
  for (var i = 0; i < localStorage.length; i++) {
    var k = localStorage.key(i);
    data[k] = localStorage.getItem(k);
  }
  localStorage.setItem("moved-to-localhost", "1");
  to += "#__ls=" + encodeURIComponent(JSON.stringify(data));
}
location.replace(to);
</script>"""


@router.get("/origem")
def origin_move() -> HTMLResponse:
    return HTMLResponse(_ORIGIN_PAGE)


SessionDep = Annotated[Session, Depends(get_session)]

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
_STATIC = Path(__file__).parent / "static"


def _asset_version() -> str:
    """Carimbo dos arquivos estáticos e dos dicionários; entra no endereço deles (ver
    `app.py`), com o idioma no fim quando não é o português: `123en`."""
    files = [*_STATIC.rglob("*"), *i18n.dictionaries()]
    stamp = max(f.stat().st_mtime_ns for f in files if f.is_file())
    return str(stamp) if i18n.current() == "pt" else f"{stamp}{i18n.current()}"


def translated_script(name: str, language: str | None) -> Response | None:
    """O módulo com os textos no idioma do endereço (`/static/v123en/js/app.js`)."""
    if language not in i18n.LANGUAGES or language == "pt":
        return None
    file = (_STATIC / name).resolve()
    if file.suffix != ".js" or file.parent != (_STATIC / "js").resolve() or not file.is_file():
        return None
    return Response(i18n.script(file, language), media_type="text/javascript")


_CSS_IMPORT = re.compile(r'^@import\s+"([\w.-]+\.css)";[ \t]*$', re.M)


def css_bundle() -> str:
    """`css/app.css` com cada `@import` trocado pelo arquivo: uma folha só.

    Com `@import` o navegador só descobre as 16 folhas depois de baixar a
    primeira; pelo túnel do celular isso é mais uma volta inteira antes de
    desenhar. As folhas ficam na mesma pasta, então os `url(...)` continuam valendo.
    """
    css = _STATIC / "css"

    def inline(match: re.Match[str]) -> str:
        name = match.group(1)
        return f"/* {name} */\n" + (css / name).read_text(encoding="utf-8")

    return _CSS_IMPORT.sub(inline, (css / "app.css").read_text(encoding="utf-8"))


# import ... from "./x.js", import "./x.js" e export ... from "./x.js", no começo da linha.
_JS_IMPORT = re.compile(r'^(?:import|export)\s(?:[^;"]*?\bfrom\s*)?"(\.{1,2}/[\w./-]+\.js)"', re.M)


@lru_cache(maxsize=4)
def module_preloads(version: int) -> tuple[str, ...]:
    """Todos os módulos que `js/app.js` importa direto ou indiretamente.

    O `base.html` avisa todos de uma vez (`modulepreload`); sem isso o navegador
    só vê o próximo nível de imports quando o anterior chega, numa cascata de
    5 níveis. `version` só separa o cache quando um arquivo muda.
    """
    del version
    found: list[str] = []
    pending = ["js/app.js"]
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.append(current)
        text = (_STATIC / current).read_text(encoding="utf-8")
        for spec in _JS_IMPORT.findall(text):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(current), spec))
            if (_STATIC / target).is_file():
                pending.append(target)
    return tuple(found[1:])


@cache
def _lucide() -> dict[str, list[str]]:
    """Ícones Lucide (licença ISC): nome → [desenho SVG, palavras de busca]."""
    return json.loads((_STATIC / "vendor" / "lucide.json").read_text(encoding="utf-8"))


def lucide_svg(name: str, class_: str = "") -> Markup:
    shape = _lucide().get(name, [""])[0]
    return Markup(
        f'<svg class="icon {escape(class_)}" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
        ' stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f"{shape}</svg>"
    )


_media: dict[str, Path | None] = {"dir": None}


def themed(value: str) -> dict[str, str]:
    """As versões de um logo por tema: {"light": ..., "dark": ...}, iguais se ele só tem uma."""
    found = logo_variants.variants(_media["dir"], value) if _media["dir"] else {}
    dark = found.get("dark") or logos.dark_of(value) or value
    return {"light": found.get("light", value), "dark": dark}


def glyph(value: str | None, class_: str = "") -> Markup:
    """O ícone de um registro: imagem enviada (logo, foto) ou ícone da biblioteca. Um logo
    com versão para cada tema vira duas imagens, e o CSS mostra a do tema atual."""
    if not value:
        return Markup("")
    if value.startswith(("/media/", "/static/", "https://")):
        pair = themed(value)
        if pair["light"] == pair["dark"]:
            return Markup(f'<img class="glyph {escape(class_)}" src="{escape(value)}" alt="">')
        images = (
            f'<img class="glyph theme-{t} {escape(class_)}" src="{escape(pair[t])}" alt="">'
            for t in ("light", "dark")
        )
        return Markup("".join(images))
    if value in _lucide():
        return Markup(f'<span class="glyph {escape(class_)}">{lucide_svg(value)}</span>')
    return Markup(f'<span class="glyph emoji {escape(class_)}">{escape(value)}</span>')


def brand_logo(text: Any) -> str | None:
    """Logo da marca que abre o título do registro ("Claude Pro"), se houver."""
    return logos.brand(logos._index["by_key"], str(text or ""))


def project_logo(project: Any) -> str | None:
    """O ícone do projeto; num subprojeto sem ícone, o do projeto de cima."""
    seen = set()
    while project is not None and project.id not in seen:
        seen.add(project.id)
        if project.icon or brand_logo(project):
            return project.icon or brand_logo(project)
        project = project.parent
    return None


def default_icon(record: Any) -> str | None:
    """Sem ícone escolhido: a receita leva o logo do projeto dela; os outros, o logo da
    marca do título ou o ícone do tipo de registro."""
    if getattr(record, "__tablename__", "") == "transactions" and record.kind == "receita":
        inherited = project_logo(record.project)
        if inherited:
            return inherited
    return brand_logo(record) or auto_icon(record)


def record_icon(record: Any, collection: Any = None) -> Markup:
    """Ícone escolhido para o registro; sem ele, o logo da marca ou o do tipo."""
    field = getattr(collection, "icon_field", None) if collection else None
    chosen = getattr(record, field, None) if field else getattr(record, "icon", None)
    return glyph(chosen or default_icon(record))


def _cell(record: Any, collection: str, prop: str) -> Cell:
    """Valor de uma propriedade fora de um banco de dados, com rótulo e cor."""
    return read_cell(record, COLLECTIONS[collection].prop(prop))


def local_time(moment: datetime, shape: str = "%d/%m/%Y %H:%M") -> str:
    """Data e hora daqui. O SQLite devolve o UTC sem fuso, e sem marcar isso antes a
    tela mostraria três horas a mais."""
    aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return aware.astimezone().strftime(shape)


def _sidebar(request: Request, active: str = "") -> list[dict[str, Any]]:
    """As seções da barra, com a arrumação da pessoa e o que está recolhido neste aparelho."""
    from gestao.services import preferences

    saved = preferences.load(request.app.state.settings.vault_dir)["barra"]
    return sidebar.build(saved, active, request.cookies.get(sidebar.COOKIE, ""))


templates.env.globals.update(
    sidebar=_sidebar,
    local_time=local_time,
    default_icon=default_icon,
    collections=COLLECTIONS,
    package_screen=packages.screen_of,
    brl=format_brl,
    long_date=format_date,
    asset_version=_asset_version,
    module_preloads=module_preloads,
    cell=_cell,
    lucide_svg=lucide_svg,
    glyph=glyph,
    brand_logo=brand_logo,
    record_icon=record_icon,
)
# Para um rótulo no meio de uma frase: "Uma conta" vira "uma conta", e "API" segue "API".
templates.env.filters["number"] = lambda n: "–" if n is None else format_number(n)
templates.env.filters["uncapitalize"] = lambda text: f"{text[:1].lower()}{text[1:]}"


@cache
def _templates_in(language: str) -> Jinja2Templates:
    if language == "pt":
        return templates
    folder = Path(__file__).parent / "templates"
    return Jinja2Templates(env=i18n.environment(folder, language, templates.env))


def render(request: Request, template: str, **context: Any) -> HTMLResponse:
    context["brand"] = brand.current()
    context["workspace"] = context["brand"].name
    logos.warm(request.app.state.settings.media_dir / "logos" / "svgl.json")
    _media["dir"] = request.app.state.settings.media_dir
    return _templates_in(i18n.current()).TemplateResponse(request, template, context)


def _collection(slug: str) -> Collection:
    if slug not in COLLECTIONS:
        raise HTTPException(404, "Página não encontrada.")
    return COLLECTIONS[slug]


def _greeting(now: datetime) -> str:
    if now.hour < 12:
        return t("Bom dia")
    return t("Boa tarde" if now.hour < 18 else "Boa noite")


@router.get("/marca/logo")
def brand_logo_file() -> FileResponse:
    """O logo de `data/marca/` (ver `services/brand.py`)."""
    file = brand.logo_file()
    if file is None:
        raise HTTPException(404, "Sem logo próprio.")
    return FileResponse(file)


@router.get("/marca/tema.css")
def brand_theme() -> Response:
    root = brand.folder()
    file = root / "tema.css" if root else None
    css = file.read_text(encoding="utf-8-sig") if file and file.is_file() else ""
    return Response(css, media_type="text/css")


@router.get("/sobre")
def about(request: Request) -> HTMLResponse:
    """Versão, licença, código-fonte e os créditos do que vem junto."""
    from gestao import __version__

    notices = sorted((_STATIC / "vendor").glob("LICENSE-*.txt"))
    return render(
        request,
        "about.html",
        active="sobre",
        version=__version__,
        source=request.app.state.settings.source_url,
        libraries=[(f.stem.removeprefix("LICENSE-"), f"/static/vendor/{f.name}") for f in notices],
    )


@router.get("/")
def home(request: Request, session: SessionDep) -> HTMLResponse:
    today = date.today()
    open_tasks = RecordService(session).find(
        TASKS, exclude={"status": "concluida"}, sort=("due_on", "asc")
    )
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.services import briefing

    brief = briefing.build(session, vault_of(request), today)
    return render(
        request,
        "home.html",
        active="home",
        greeting=_greeting(datetime.now()),
        today=today,
        tasks=open_tasks[:8],
        overview=brief.money,
        brief=brief,
        habits=app_links.habits(session, today),
        fresh=not open_tasks and not RecordService(session).find(PROJECTS),
    )


_WEEKDAYS = ui(("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"))
_MONTHS_FULL = ui((
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
))  # fmt: skip


def weekday_full(day: date) -> str:
    """ "segunda-feira" em português; nos outros idiomas o nome do dia já é completo."""
    name = _WEEKDAYS[day.weekday()]
    return t(name) if current() != "pt" or day.weekday() > 4 else f"{name}-feira"


def _day_label(day: date, today: date) -> str:
    if day == today + timedelta(days=1):
        return Ui("Amanhã")
    return f"{t(_WEEKDAYS[day.weekday()])}, {day.day}"


@router.get("/widgets/hoje")
def widget_today(request: Request, session: SessionDep, parte: str = "") -> HTMLResponse:
    """O widget Hoje da área de trabalho (desktop_shell.py): a agenda do dia, o que vence
    hoje ou atrasou e o que vem nos próximos dias. Com `parte=lista`, só o miolo, para o
    widget se redesenhar sem recarregar."""
    today = date.today()
    grid = calendar.month(session, today, today, day=today)
    agenda = [i for i in grid.weeks[0][0].items if i.kind in ("meeting", "event")]
    agenda.sort(key=lambda i: (bool(i.start), i.start))  # dia inteiro primeiro
    ahead: dict[date, list[Any]] = {}
    for task in tasks.coming(session, today):
        ahead.setdefault(task.due_on, []).append(task)
    template = "widgets/hoje_lista.html" if parte == "lista" else "widgets/hoje.html"
    return render(
        request,
        template,
        today=today,
        weekday=weekday_full(today),
        month_full=_MONTHS_FULL[today.month - 1],
        now=datetime.now().strftime("%H:%M"),
        agenda=agenda,
        tasks=tasks.due_by(session, today),
        ahead=[(_day_label(day, today), items) for day, items in ahead.items()],
    )


@router.get("/widgets/nova-tarefa")
def widget_new_task(request: Request) -> HTMLResponse:
    """A caixinha de nova tarefa que o widget Hoje do wallpaper abre junto do cursor."""
    return render(request, "widgets/nova_tarefa.html", today=date.today())


@router.get("/camera")
def camera(request: Request) -> HTMLResponse:
    """O modo câmera (desktop_shell.open_camera): a webcam ao fundo e os quadros do Atom
    por cima, movidos com as mãos. Para compartilhar numa chamada."""
    return render(request, "camera.html")


@router.get("/wallpaper")
def wallpaper(request: Request) -> HTMLResponse:
    """A cena 3D da área de trabalho (desktop_shell.py), que reage aos agentes. Com
    #trabalhando, #ouvindo ou #parado no endereço, mostra o estado sem agente rodando."""
    return render(request, "wallpaper.html")


@router.get("/widgets/fundo")
def widget_backdrop() -> dict[str, Any]:
    """Para o vidro dos widgets: cada monitor (pixels físicos) e a imagem que está nele."""
    from gestao.services import wallpaper

    shown = wallpaper.monitors()
    return {
        "fit": wallpaper.fit(),
        "monitors": [
            {
                "left": m.left,
                "top": m.top,
                "width": m.width,
                "height": m.height,
                # o endereço muda quando a imagem muda (slideshow): o cache nunca serve a velha
                "image": f"/widgets/fundo/{i}?v={zlib.crc32(str(m.image).encode())}"
                f"-{m.image.stat().st_mtime_ns}",
            }
            for i, m in enumerate(shown)
        ],
    }


@router.get("/widgets/fundo/{index}")
def widget_backdrop_image(index: int) -> Response:
    """A imagem do monitor `index`, só ela: nenhum outro arquivo sai por aqui."""

    from gestao.services import wallpaper

    shown = wallpaper.monitors()
    if not 0 <= index < len(shown):
        raise HTTPException(404, "Monitor não encontrado.")
    return FileResponse(
        shown[index].image, headers={"Cache-Control": "private, max-age=31536000, immutable"}
    )


def _period(today: date, key: str) -> tuple[dict[str, str], str, int, date | None]:
    """Opções de período e a janela (meses, mês final) da opção escolhida."""
    periods = {
        "3": t("3 meses"),
        "6": t("6 meses"),
        "12": t("12 meses"),
        "ano": str(today.year),
        "anterior": str(today.year - 1),
    }
    key = key if key in periods else "12"
    if key == "ano":
        return periods, key, today.month, None
    if key == "anterior":
        return periods, key, 12, date(today.year - 1, 12, 1)
    return periods, key, int(key), None


def _picked_project(projects: list[Any], projeto: str, raiz: str) -> str:
    """O projeto do filtro em dois níveis: `projeto` é o subprojeto (ou o endereço antigo,
    de um filtro só) e vale quando existe; senão vale `raiz`, o projeto de cima."""
    known = {p.id for p in projects}
    return projeto if projeto in known else raiz if raiz in known else ""


@router.get("/financeiro")
def finance_page(
    request: Request,
    session: SessionDep,
    periodo: str = "12",
    projeto: str = "",
    raiz: str = "",
    categoria: str = "",
) -> HTMLResponse:
    today = date.today()
    periods, period, months, end = _period(today, periodo)
    projects = RecordService(session).find(PROJECTS, sort=("name", "asc"))
    categories = [o for o in TRANSACTIONS.prop("category").choices if not o.archived]
    project = _picked_project(projects, projeto, raiz)
    category = categoria if any(c.value == categoria for c in categories) else ""
    overview = finance.overview(
        session,
        today,
        months=months,
        end=end,
        project_id=project or None,
        category=category or None,
    )
    return render(
        request,
        "finance.html",
        active="financeiro",
        overview=overview,
        charts=build_charts(overview),
        periods=periods,
        levels=project_levels(projects, project),
        categories=categories,
        filters={"periodo": period, "projeto": project, "categoria": category},
    )


def _schedules(request: Request) -> list[dict[str, Any]]:
    from gestao.services.schedules import ScheduleStore  # evita import circular

    return ScheduleStore(Vault(request.app.state.settings.vault_dir).root).list()


@router.get("/calendario")
def calendar_page(
    request: Request,
    session: SessionDep,
    mes: str | None = None,
    visao: str = "mes",
    dia: str | None = None,
    projeto: str = "",
    raiz: str = "",
) -> HTMLResponse:
    today = date.today()
    google = build_google(request.app.state.settings)
    projects = RecordService(session).find(PROJECTS, sort=("name", "asc"))
    project = _picked_project(projects, projeto, raiz)
    month = calendar.month(
        session,
        calendar.parse_month(mes, today),
        today,
        week=calendar.parse_day(dia, today) if visao == "semana" else None,
        day=calendar.parse_day(dia, today) if visao == "dia" else None,
        project_id=project or None,
        schedules=_schedules(request),
    )
    grid = calendar.day_grid(month.weeks[0][0].items) if month.day else None
    now = datetime.now()
    return render(
        request,
        "calendar.html",
        active="calendario",
        month=month,
        grid=grid,
        now_minutes=now.hour * 60 + now.minute,
        # Sem app com data ligado, o filtro "Apps" seria um botão que não faz nada.
        kinds={
            kind: label
            for kind, label in calendar.KIND_LABELS.items()
            if kind != "app" or calendar.app_lists()
        },
        app_lists=[[c.slug, c.singular, c.date_field] for c in calendar.app_lists()],
        kind_colors=calendar.KIND_COLORS,
        levels=project_levels(projects, project),
        project=project,
        weekdays=calendar.WEEKDAYS,
        today=today,
        google_account=google.account(session),
        google_run=last_run(session, google.name),
    )


_SPANS = ui({"7": "7 dias", "14": "14 dias", "30": "30 dias", "90": "90 dias"})


@router.get("/pc")
def pc_page(request: Request) -> HTMLResponse:
    """A tela PC: espelho da tela, toque, teclado, energia e pedidos ao Atom."""
    return render(request, "pc.html", active="pc")


@router.get("/linha-do-tempo")
def timeline_page(
    request: Request, session: SessionDep, dias: str = "14", projeto: str = "", raiz: str = ""
) -> HTMLResponse:
    from gestao.api.timeline import window
    from gestao.services import timeline

    projects = RecordService(session).find(PROJECTS, sort=("name", "asc"))
    project = _picked_project(projects, projeto, raiz)
    span = dias if dias in _SPANS else "14"
    start, end = window(int(span))
    vault = Vault(request.app.state.settings.vault_dir)
    return render(
        request,
        "timeline.html",
        active="linha",
        data=timeline.view(session, vault, start, end, project or None),
        levels=project_levels(projects, project),
        project=project,
        spans=_SPANS,
        span=span,
    )


_DRIVE_CACHE: dict[tuple, tuple[float, list, list]] = {}


def _taken_out(key: str) -> RedirectResponse | None:
    """Tela que a pessoa tirou da barra: o endereço leva ao Marketplace, onde ela volta."""
    return None if packages.ours_on(key) else RedirectResponse(f"/marketplace#{key}")


@router.get("/drive")
def drive_page(
    request: Request,
    session: SessionDep,
    q: str = "",
    pasta: str = "",
    tipo: str = "",
    visao: str = "",
) -> Response:
    if away := _taken_out("drive"):
        return away
    from gestao.integrations.google import DRIVE_KINDS
    from gestao.integrations.google import Expired as google_expired

    google = build_google(request.app.state.settings)
    account = google.account(session)
    files, error, trail, expired = [], "", [], False
    tipo = tipo if tipo in DRIVE_KINDS else ""
    # Galeria ou lista: a escolha fica lembrada num cookie.
    visao = visao or request.cookies.get("drive_visao", "galeria")
    visao = visao if visao in ("galeria", "lista") else "galeria"
    if account:
        try:
            key = (account, q, pasta, tipo)
            hit = _DRIVE_CACHE.get(key)
            if hit and time.monotonic() - hit[0] < 45:
                files, trail = hit[1], hit[2]
            else:
                files = google.files(session, q, limit=60, folder=pasta, kind=tipo)
                folder = pasta
                while folder and len(trail) < 6:  # o caminho até a pasta aberta
                    info = google.folder(session, folder)
                    trail.insert(0, info)
                    folder = info["parent"]
                session.commit()  # o token pode ter sido renovado
                _DRIVE_CACHE[key] = (time.monotonic(), files, trail)
        except Exception as failure:  # o Drive fora do ar não derruba a página
            session.rollback()
            error = str(failure)
            expired = isinstance(failure, google_expired)
    response = render(
        request,
        "drive.html",
        active="drive",
        account=account,
        configured=google.configured,
        files=files,
        error=error,
        expired=expired,
        q=q,
        pasta=pasta,
        tipo=tipo,
        visao=visao,
        trail=trail,
        kinds=ui(
            {
                "": "Tudo",
                "imagens": "Imagens",
                "videos": "Vídeos",
                "documentos": "Documentos",
                "pastas": "Pastas",
            }
        ),
    )
    if visao:
        response.set_cookie("drive_visao", visao, max_age=31536000, samesite="lax")
    return response


_THUMB_KEEP = 7 * 86400
_THUMB_KINDS = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


@router.get("/drive/miniatura/{file_id}")
def drive_thumbnail(request: Request, session: SessionDep, file_id: str) -> Response:
    """A miniatura de um arquivo do Drive, buscada com a conexão do Google.
    Fica guardada em disco por uma semana: buscar cada uma no Google leva segundos,
    e a galeria pede dezenas de uma vez."""
    settings = request.app.state.settings
    headers = {"Cache-Control": "private, max-age=86400"}
    if not re.fullmatch(r"[\w-]{1,120}", file_id):
        return Response(status_code=404)
    folder = Path(settings.media_dir) / "drive-miniaturas"
    for kept in folder.glob(f"{file_id}.*"):
        if time.time() - kept.stat().st_mtime < _THUMB_KEEP:
            kind = _THUMB_KINDS.get(kept.suffix, "image/jpeg")
            return Response(kept.read_bytes(), media_type=kind, headers=headers)
    google = build_google(settings)
    try:
        content, kind = google.thumbnail(session, file_id)
        session.commit()
    except Exception:  # sem miniatura ou Drive fora do ar: a tela mostra o ícone
        session.rollback()
        return Response(status_code=404)
    kind = kind.split(";")[0].strip()
    suffix = next((s for s, k in _THUMB_KINDS.items() if k == kind), ".jpg")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{file_id}.*"):
            old.unlink(missing_ok=True)
        (folder / f"{file_id}{suffix}").write_bytes(content)
    except OSError:  # disco cheio ou pasta travada: a miniatura só não fica guardada
        pass
    return Response(content, media_type=kind, headers=headers)


@router.get("/meet")
def meet_page() -> RedirectResponse:
    """O Meet agora mora nas Reuniões: cada chamada fica guardada na sua reunião."""
    return RedirectResponse("/c/reunioes?view=gravadas", status_code=307)


def _live_pairing(request: Request) -> dict | None:
    """O código de pareamento pedido há pouco, enquanto não venceu."""
    pairing = getattr(request.app.state, "pairing", None)
    if not pairing:
        return None
    expires = datetime.fromisoformat(pairing["expires_at"])
    if expires <= datetime.now(expires.tzinfo):
        return None
    return {"code": pairing["code"], "until": expires.astimezone().strftime("%H:%M")}


@router.get("/comunicacoes")
def communications_page(request: Request, conta: str = "") -> Response:
    """A central de comunicações; hoje, o WhatsApp em duas contas: a pessoal (QR code)
    e a oficial (API da Meta, com automações). Ver `static/js/whatsapp.js`."""
    if away := _taken_out("comunicacoes"):
        return away
    from gestao.api.whatsapp import ACCOUNTS

    # A conta aberta por último fica lembrada num cookie.
    conta = conta or request.cookies.get("wa_conta", "pessoal")
    conta = conta if conta in ACCOUNTS else "pessoal"
    response = render(
        request, "communications.html", active="comunicacoes", account=conta, accounts=ACCOUNTS
    )
    response.set_cookie("wa_conta", conta, max_age=31536000, samesite="lax")
    return response


# As abas de Integrações: o endereço (?aba=), o nome e o ícone.
INTEGRATION_TABS = ui(
    {
        "apis": ("APIs", "plug"),
        "ia": ("Inteligência artificial", "sparkles"),
        "apps": ("Apps", "store"),
        "ambientes": ("Ambientes", "monitor-smartphone"),
    }
)


def integration_mark(brand: str, symbol: str) -> Markup:
    """O logo da marca; sem marca (ou sem o catálogo de logos), um ícone de traço."""
    return glyph(brand_logo(brand) or symbol)


_AGENT_NOTES = ui(
    {
        "claude": "Usa a sua assinatura do Claude, pelo Claude Code instalado no PC.",
        "antigravity": "Usa a sua conta do Google, pelo Antigravity instalado no PC.",
    }
)


@router.get("/configurar")
def setup_page(request: Request) -> HTMLResponse:
    """O que falta para cada parte funcionar (services/setup.py)."""
    settings = request.app.state.settings
    code = setup.device_code(settings)
    return render(
        request,
        "setup.html",
        active="integracoes",
        rows=setup.overview(settings),
        code=code,
        remote_url=settings.remote_url or "",
        mark=integration_mark,
        on_phone=owner_gate.from_device(request.headers),
    )


@router.get("/integracoes")
def integrations_page(request: Request, session: SessionDep, aba: str = "") -> HTMLResponse:
    settings = request.app.state.settings
    connectors = build_connectors(settings).values()
    return render(
        request,
        "integrations.html",
        active="integracoes",
        tabs=INTEGRATION_TABS,
        tab=aba if aba in INTEGRATION_TABS else "apis",
        agents=agents.build_agents(settings).values(),
        agent_notes=_AGENT_NOTES,
        ais=my_ais.public(session) if aba == "ia" else [],
        abilities=ai_sheet.ABILITIES,
        role_names=ai_sheet.ROLES,
        ai_services=my_ais.SERVICES,
        app_keys=packages.with_keys(session) if aba == "apps" else [],
        instagram_accounts=sum(a["on"] for a in social.accounts(session, "instagram"))
        if aba == "apps"
        else 0,
        youtube_shared=bool(settings.google_client_id and settings.google_client_secret),
        on_phone=owner_gate.from_device(request.headers),
        hooks=webhooks.public(
            session, settings.remote_url or "", f"http://127.0.0.1:{settings.port}"
        )
        if aba in ("", "apis") or aba not in INTEGRATION_TABS
        else [],
        hook_bases=COLLECTIONS.values(),
        hook_ops=webhooks.OPS,
        mark=integration_mark,
        connectors=[
            (c, last_run(session, c.name), c.account(session) if hasattr(c, "account") else None)
            for c in connectors
        ],
        sync_minutes=settings.google_sync_minutes,
        sync=SyncEngine(session, build_remote(settings)).status(),
        remote_url=settings.remote_url,
        pairing=_live_pairing(request),
        gemini=gemini.status(session),
        gemini_key_page=gemini.KEY_PAGE,
        gemini_billing_page=gemini.BILLING_PAGE,
        wake=wake,
    )


def _covers() -> set[str]:
    return {path.stem for path in (_STATIC / "vitrine").glob("*.webp")}


def _shelves(shown: list[dict[str, Any]]) -> dict[str, Any]:
    """Os pacotes nas prateleiras da vitrine. O que veio de fora tem a dele."""
    plan, by_key = packages.showcase(), {p["key"]: p for p in shown}
    placed = {key for section in plan["secoes"] for key in section["apps"]}
    return {
        "waiting": [p for p in shown if p["waiting"]],
        "featured": [
            {**item, "app": by_key[item["app"]]}
            for item in plan["destaques"]
            if item["app"] in by_key
        ],
        "sections": [
            {**section, "apps": [by_key[key] for key in section["apps"] if key in by_key]}
            for section in plan["secoes"]
            if any(key in by_key for key in section["apps"])
        ],
        "yours": [p for p in shown if p["key"] not in placed and not p["waiting"]],
        "installed": [p for p in shown if p["installed"]],
    }


@router.get("/barra/organizar")
def sidebar_arrange(request: Request) -> HTMLResponse:
    """A janela de arrumar a barra (`static/js/sidebar.js`)."""
    return render(request, "partials/sidebar_arrange.html", groups=_sidebar(request))


@router.get("/marketplace/{key}/tela")
def marketplace_preview(session: SessionDep, key: str, tema: str = "") -> HTMLResponse:
    """A tela de um pacote para experimentar: isolada e só com dados de exemplo."""
    spec = packages.on_show(session, key)
    html = spec and package_page.preview(spec, tema == "dark", lucide_svg)
    if not html:
        raise HTTPException(404, "Página não encontrada.")
    return HTMLResponse(html, headers={"Content-Security-Policy": package_page.CSP})


@router.get("/marketplace/{key}/exemplos")
def marketplace_examples(session: SessionDep, key: str) -> dict[str, Any]:
    if (spec := packages.on_show(session, key)) is None:
        raise HTTPException(404, "Página não encontrada.")
    return package_page.examples(spec)


@router.get("/marketplace")
def marketplace_page(request: Request, session: SessionDep, aba: str = "") -> HTMLResponse:
    """A vitrine de apps e as partes do app que se liga e desliga. No celular, só mostra."""
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.api.modules import board_of

    shown = packages.listing(session)
    profile = creator.load(vault_of(request).root)
    signature = creator.signature(profile)

    board = board_of(request)
    groups: dict[str, list[Module]] = {}
    for module in MODULES.values():
        groups.setdefault(module.group, []).append(module)
    page = render(
        request,
        "marketplace.html",
        active="marketplace",
        aba=aba if aba in ("instalados", "partes") else "explorar",
        shelves=_shelves(shown),
        packages=shown,
        profile=profile,
        signature=signature,
        accepted=creator.accepted(profile),
        partners=creator.visible(),
        covers=_covers(),
        kinds=TYPES,
        groups=groups.items(),
        on=board.state(),
        running=board.running(),
        on_phone=owner_gate.from_device(request.headers),
        mark=integration_mark,
    )
    page.headers["Content-Security-Policy"] = package_page.HOST_CSP
    return page


def _partner(request: Request) -> dict[str, Any]:
    from gestao.api.ai import vault_of  # evita import circular

    profile = creator.load(vault_of(request).root)
    return {
        "profile": profile,
        "signature": creator.signature(profile),
        "accepted": creator.accepted(profile),
        "program": creator.program(),
        "partners": creator.visible(),
        "split": creator.split,
        "on_phone": owner_gate.from_device(request.headers),
    }


@router.get("/marketplace/parceiro", response_model=None)
def partner_page(request: Request) -> HTMLResponse | RedirectResponse:
    """O cadastro de parceiro. Quem já aceitou os termos de hoje vai para o próprio perfil."""
    partner = _partner(request)
    if not partner["partners"]:
        return RedirectResponse("/marketplace", 303)
    if partner["accepted"]:
        return RedirectResponse("/marketplace/perfil", 303)
    return render(request, "partner.html", active="marketplace", **partner)


@router.get("/marketplace/termos", response_model=None)
def partner_terms(request: Request) -> HTMLResponse | RedirectResponse:
    partner = _partner(request)
    if not partner["partners"]:
        return RedirectResponse("/marketplace", 303)
    return render(request, "partner_terms.html", active="marketplace", **partner)


@router.get("/marketplace/perfil", response_model=None)
def partner_profile(request: Request, session: SessionDep) -> HTMLResponse | RedirectResponse:
    partner = _partner(request)
    if not partner["partners"]:
        return RedirectResponse("/marketplace", 303)
    if not partner["signature"]:
        return RedirectResponse("/marketplace/parceiro", 303)
    shown = packages.listing(session)
    mine = [p for p in shown if p["spec"]["autor"] == partner["signature"]]
    return render(
        request,
        "partner_profile.html",
        active="marketplace",
        mine=mine,
        covers=_covers(),
        mark=integration_mark,
        **partner,
    )


@router.get("/marketplace/perfil/foto")
def partner_photo(request: Request) -> FileResponse:
    from gestao.api.ai import vault_of  # evita import circular

    if (file := creator.photo_file(vault_of(request).root)) is None:
        raise HTTPException(404, "Sem foto.")
    return FileResponse(file, media_type="image/jpeg")


@router.get("/marketplace/importar")
def import_page(request: Request) -> HTMLResponse:
    page = render(request, "import_page.html", active="marketplace", **_partner(request))
    page.headers["Content-Security-Policy"] = package_page.HOST_CSP
    return page


@router.get("/pagina/{key}")
def package_page_view(
    request: Request,
    session: SessionDep,
    key: str,
    aba: str = "",
    ver: str = "",
    conta: int = 0,
    regra: int = 0,
    video: str = "",
    dias: int = 28,
    ordem: str = "",
) -> HTMLResponse:
    """A tela própria de um pacote, dentro do gestão."""
    spec = packages.page_of(key)
    if spec is None:
        raise HTTPException(404, "Página não encontrada.")
    if network := spec["pagina"].get("nativa"):
        return _social_page(
            request, session, network, spec, aba, ver, conta, regra, video, dias, ordem
        )
    page = render(request, "package_page.html", active=f"pagina:{key}", key=key, spec=spec)
    page.headers["Content-Security-Policy"] = package_page.host_csp(spec["pagina"])
    return page


@router.get("/aprovacoes", response_class=HTMLResponse)
def approvals_page(request: Request, session: SessionDep) -> HTMLResponse:
    """O que as IAs pediram: decidir em cima, o que já foi embaixo."""
    rows = session.scalars(
        select(AgentRequest)
        .where(AgentRequest.state != "pending")
        .order_by(AgentRequest.id.desc())
        .limit(40)
    ).all()
    waiting = select(AgentRequest).where(AgentRequest.state == "pending")
    return render(
        request,
        "approvals.html",
        active="aprovacoes",
        waiting=session.scalars(waiting.order_by(AgentRequest.id)).all(),
        past=rows,
        label=lambda key: t(ACTIONS[key].label) if key in ACTIONS else key,
        who=author_label,
        states=REQUEST_STATES,
    )


REQUEST_STATES = ui(
    {
        "running": ("Rodando", "blue"),
        "done": ("Feito", "green"),
        "failed": ("Não deu certo", "red"),
        "refused": ("Recusado", "gray"),
        "expired": ("Venceu", "gray"),
    }
)
SOCIAL_TABS = ui(
    {
        "visao": "Resumo",
        "comentarios": "Comentários",
        "automacao": "Automação",
        "agenda": "Agenda",
    }
)
# O estado de um comentário e de uma publicação: o nome e a cor da etiqueta.
SOCIAL_STATES = ui(
    {
        "new": ("Sem resposta", "gray"),
        "pending": ("Espera o seu sim", "yellow"),
        "queued": ("Na fila", "blue"),
        "sending": ("Enviando", "blue"),
        "waiting": ("Esperando a pessoa", "blue"),
        "done": ("Respondido", "green"),
        "ignored": ("Deixado para lá", "gray"),
        "failed": ("Não saiu", "red"),
        "unsure": ("Confira na rede", "orange"),
        "expired": ("Prazo passou", "gray"),
    }
)
# Os passos de uma automação, do comentário ao link: com várias pessoas e com uma.
SOCIAL_STEPS = ui(
    {
        "asked": ("comentaram a palavra", "comentou a palavra"),
        "dm": ("receberam no direct", "recebeu no direct"),
        "public": ("tiveram resposta no comentário", "teve resposta no comentário"),
        "answer": ("responderam no direct", "respondeu no direct"),
        "handle": ("mandaram o Instagram", "mandou o Instagram"),
        "link": ("ganharam o link porque seguem", "ganhou o link porque segue"),
    }
)
# A automação lida em voz alta: "Quando alguém comentar… o gestão responde…".
SOCIAL_SAY = ui(
    {
        "asked": "Quando alguém comentar",
        "public": "Responder no comentário",
        "handle": "Se a pessoa mandar o @ do Instagram",
        "dm": "Mandar no direct",
        "answer": "Se ela responder",
        "link": "E já segue a conta, mandar",
        "dm+": "E responder no comentário",
        "link+": "Se ainda não segue, mandar",
    }
)
# A regra que a aba Automação mostra enquanto não há nenhuma: (passo, campo, texto).
SOCIAL_SAMPLE = {
    "youtube": (
        ("asked", "words", "link"),
        ("public", "public_text", "Oi, {nome}! O link está no perfil do canal."),
    ),
    "instagram": (
        ("asked", "words", "guia"),
        ("dm", "dm_text", "Oi, {nome}! Me segue e responde QUERO que eu te mando o link."),
        ("answer", "reply_words", "quero"),
        ("link", "link_text", "Aqui está: https://seusite.com/guia"),
    ),
}
SOCIAL_POSTS = ui(
    {
        "draft": ("Rascunho", "yellow"),
        "approved": ("Aprovado", "blue"),
        "sending": ("Enviando", "blue"),
        "scheduled": ("Agendado no YouTube", "green"),
        "done": ("Publicado", "green"),
        "failed": ("Não saiu", "red"),
        "late": ("Passou da hora", "orange"),
        "unsure": ("Confira na rede", "orange"),
    }
)
_ANSWERED = ("queued", "sending", "waiting", "done")


def _social_page(
    request: Request,
    session: Session,
    app: str,
    spec: dict[str, Any],
    tab: str,
    show: str,
    number: int,
    rule_id: int,
    video: str = "",
    days: int = 28,
    order: str = "",
) -> HTMLResponse:
    """A tela dos apps YouTube e Instagram (services/social.py), de uma conta por vez."""
    accounts = social.accounts(session, app)
    # Sem dizer qual, abre a primeira ligada.
    picked = next((a for a in accounts if a["number"] == number), None)
    picked = picked or next((a for a in accounts if a["on"]), accounts[0] if accounts else None)
    network = picked["code"] if picked else app
    here = {"conta": picked["number"]} if picked and len(accounts) > 1 else {}

    def url(aba: str = "", **more: Any) -> str:
        asked = {**here, **({"aba": aba} if aba and aba != "visao" else {}), **more}
        asked = {name: value for name, value in asked.items() if value}
        return f"/pagina/{app}" + ("?" + urlencode(asked) if asked else "")

    state = social_store.state(session, network)
    linked = social.connected(session, network)
    tab = tab if tab in SOCIAL_TABS else "visao"
    mine = select(SocialComment).where(SocialComment.network == network)
    if show == "todos":
        pass
    elif show == "respondidos":
        mine = mine.where(SocialComment.state.in_(_ANSWERED))
    elif show == "instagram":
        mine = mine.where(
            or_(*(SocialComment.last_message.contains(sign) for sign in ("@", "instagram.com/")))
        )
    else:
        mine = mine.where(SocialComment.state.in_(("pending", "new", "failed", "unsure")))
    if rule_id:
        mine = mine.where(SocialComment.rule_id == rule_id)
    if video:
        mine = mine.where(SocialComment.media_id == video)
    comments = []
    if tab == "comentarios":
        # Primeiro o que espera um sim; depois, do mais novo ao mais antigo.
        order = (SocialComment.state != "pending", SocialComment.at.desc())
        comments = session.scalars(
            mine.where(SocialComment.text != "").order_by(*order).limit(100)
        ).all()
    report = social.report(session, network) if linked and tab == "visao" else None
    clips = [row["media"] for row in report["rows"]] if report else []
    if report and order == "vistos":
        report["rows"].sort(key=lambda row: row["media"].views or 0, reverse=True)
    posts = select(SocialPost).where(SocialPost.network == network)
    settings = request.app.state.settings
    keys = social.youtube_keys(session, settings) if app == "youtube" else None
    return render(
        request,
        "social.html",
        active=f"pagina:{app}",
        network=network,
        app=app,
        url=url,
        accounts=accounts,
        number=picked["number"] if picked else 1,
        rule_id=rule_id,
        video=video,
        media={
            row.id: row
            for row in session.scalars(select(SocialMedia).where(SocialMedia.network == network))
        }
        if tab in ("comentarios", "agenda")
        else {},
        spec=spec,
        name=social.NETWORKS[app],
        tabs=SOCIAL_TABS,
        tab=tab,
        show=show if show in ("todos", "respondidos", "instagram") else "",
        handle=social.handle,
        linked=linked,
        has_keys=keys is not None,
        account=state.get("account") or {},
        state=state,
        synced=datetime.fromtimestamp(state["synced_at"]).astimezone()
        if state.get("synced_at")
        else None,
        report=report,
        live=social_numbers.live(state.get("account") or {}, clips) if report else None,
        period=social_numbers.period(state.get("stats"), days),
        order=order if order == "vistos" else "",
        per_video=lambda key: social_numbers.video(state.get("stats"), key),
        waiting=social.pending(session, network),
        comments=comments,
        states=SOCIAL_STATES,
        rules=social_rules.board(session, network)
        if linked and tab in ("automacao", "visao")
        else [],
        rule_name=session.scalar(select(SocialRule.name).where(SocialRule.id == rule_id))
        if rule_id
        else "",
        step_names=SOCIAL_STEPS,
        say=SOCIAL_SAY,
        sample=SOCIAL_SAMPLE[app],
        posts=session.scalars(posts.order_by(SocialPost.id.desc()).limit(60)).all()
        if tab == "agenda"
        else [],
        post_states=SOCIAL_POSTS,
        on_phone=owner_gate.from_device(request.headers),
        mark=integration_mark,
    )


@router.get("/pagina/{key}/tela")
def package_page_frame(key: str, tema: str = "") -> HTMLResponse:
    spec = packages.page_of(key)
    if spec is None or "html" not in spec["pagina"]:
        raise HTTPException(404, "Página não encontrada.")
    html = package_page.document(spec, tema == "dark", lucide_svg)
    return HTMLResponse(html, headers={"Content-Security-Policy": package_page.CSP})


@router.get("/c/{slug}")
def collection_page(
    request: Request,
    slug: str,
    session: SessionDep,
    view: str | None = None,
    q: str = "",
    sort: str | None = None,
    dir: str = "asc",
    periodo: str = "",
) -> Response:
    # Um contato aberto pelo projeto dele (`?open=`) continua abrindo.
    if slug == "contatos" and "open" not in request.query_params and (away := _taken_out(slug)):
        return away
    collection = _collection(slug)
    today = date.today()
    picked = {
        key.removeprefix("f_"): value
        for key, value in request.query_params.items()
        if key.startswith("f_") and value
    }
    # Filtro em dois níveis: p_ é o projeto, f_ o subprojeto, que vale quando escolhido.
    for key, value in request.query_params.items():
        if key.startswith("p_") and value:
            picked.setdefault(key.removeprefix("p_"), value)
    database = build_view(
        RecordService(session),
        collection,
        collection.view(view),
        query=q,
        sort=(sort, dir) if sort else None,
        picked=picked,
        today=today,
        period=periodo,
        # Aninhados, lista corrida ou só os principais: a escolha fica num cookie.
        nest=request.cookies.get(f"subitens_{slug}", ""),
        order=[n for n in request.cookies.get(f"colunas_{slug}", "").split(",") if n],
    )
    return render(
        request,
        "collection.html",
        active=slug,
        db=database,
        nests=NESTS,
        q=q,
        sort=sort,
        dir=dir,
        today=today,
        task_summary=tasks.summary(session, today) if collection is TASKS else None,
    )


@router.get("/c/{slug}/{record_id}/props")
def record_props(request: Request, slug: str, record_id: str, session: SessionDep) -> HTMLResponse:
    """Campos editáveis do registro, para o topo da página dele nas Notas."""
    collection = _collection(slug)
    service = RecordService(session)
    record = service.get(collection, record_id)
    return render(
        request,
        "partials/record_props.html",
        collection=collection,
        row=to_row(collection, record),
        options=service.options(collection),
    )


@router.get("/c/{slug}/{record_id}/peek")
def peek(request: Request, slug: str, record_id: str, session: SessionDep) -> HTMLResponse:
    collection = _collection(slug)
    service = RecordService(session)
    record = service.get(collection, record_id)
    related = []
    if collection.parent:  # sub-itens primeiro: subprojetos, subtarefas
        title = collection.title.name
        children = service.find(
            collection, filters={collection.parent: record.id}, sort=(title, "asc")
        )
        defaults = {collection.parent: record.id}
        if collection is TASKS and record.project_id:
            defaults["project_id"] = record.project_id
        if collection is CONTACTS and record.project_ids:
            defaults["project_ids"] = list(record.project_ids)
        show, label = {
            "projetos": (("status", "total_contract_cents"), Ui("Subprojetos")),
            "tarefas": (("status", "due_on"), Ui("Subtarefas")),
            "contatos": (("role", "email"), Ui("Subcontatos")),
        }[collection.slug]
        related.append(
            {
                "collection": collection,
                "rows": [to_row(collection, r) for r in children],
                "show": show,
                "label": label,
                "new_label": collection.child_label,
                "defaults": defaults,
            }
        )
    if collection is PROJECTS:  # o que está ligado ao projeto, como um rollup do Notion
        # Tarefas, lançamentos e reuniões já somam os dos subprojetos.
        for other, show in (
            (TASKS, ("status", "due_on")),
            (TRANSACTIONS, ("amount_cents", "due_on")),
            (MEETINGS, ("day", "status")),
            (CONTACTS, ("role", "email")),
        ):
            field_name = "project_ids" if other is CONTACTS else "project_id"
            rows = service.find(
                other, filters={field_name: record.id}, sort=(other.date_field or "", "desc")
            )
            section = {"collection": other, "rows": [to_row(other, r) for r in rows], "show": show}
            if other is CONTACTS:  # contato novo daqui já entra neste projeto
                section["defaults"] = {"project_ids": [record.id]}
            related.append(section)
    if collection is CONTACTS:  # as reuniões e calls em que a pessoa esteve
        meetings = contact_links.meetings_of(session, record)
        related.append(
            {
                "collection": MEETINGS,
                "rows": [to_row(MEETINGS, m) for m in meetings],
                "show": ("day", "recording_url"),
                "label": Ui("Reuniões e chamadas"),
                "defaults": {"attendees": record.name, "project_id": record.project_ids[0]}
                if record.project_ids
                else {"attendees": record.name},
            }
        )
    page = None  # o texto do registro mora na página dele nas Notas
    if slug in record_pages.FOLDERS:
        vault = Vault(request.app.state.settings.vault_dir)
        if found := record_pages.page_body(vault, slug, record.id):
            page = {"path": found[0], "html": vault.render(found[1]) if found[1] else ""}
    return render(
        request,
        "partials/peek.html",
        collection=collection,
        row=to_row(collection, record),
        options=service.options(collection),
        related=related,
        step=app_links.next_step(session, slug, record),
        page=page,
        has_page=slug in record_pages.FOLDERS,
    )


@router.get("/cadastros")
def catalogs_page(request: Request, session: SessionDep) -> HTMLResponse:
    return render(
        request,
        "catalogs.html",
        active="cadastros",
        catalogs=catalog.listing(session),
        colors=list(catalog.COLORS),
    )


_AI_TABS = {
    "chat": "",
    "cofre": "notas",
    "agendadas": "agendados",
    "plugins": "plugins",
    "contexto": "plugins",
}


@router.get("/ia")
def ai_page(request: Request, aba: str = "", nota: str = "") -> Response:
    # Endereços antigos (`/ia?aba=cofre`) seguem para as rotas novas.
    if aba:
        target = _AI_TABS.get(aba, "")
        query = f"?nota={quote(nota)}" if nota else ""
        return RedirectResponse(f"/ia/{target}{query}" if target else "/ia", status_code=307)
    return _ai(request, "chat")


@router.get("/ia/notas")
def ai_notes_page(request: Request, nota: str = "") -> Response:
    return _ai(request, "cofre", nota)


def _session_project(session: Session, project_id: str) -> Any:
    """O projeto da sessão, para as abas do painel (None se a sessão não tem)."""
    if not project_id:
        return None
    return next((p for p in RecordService(session).find(PROJECTS) if p.id == project_id), None)


@router.get("/ia/painel/tarefas")
def panel_tasks(
    request: Request, session: SessionDep, projeto: str = "", todas: bool = False
) -> HTMLResponse:
    """A aba Tarefas do painel da sessão: o que está aberto no projeto dela ou em tudo."""
    today = date.today()
    project = _session_project(session, projeto)
    scoped = project is not None and not todas
    return render(
        request,
        "partials/panel_tasks.html",
        today=today,
        project=project,
        scoped=scoped,
        groups=tasks.open_groups(
            session, today, family_ids(session, project.id) if scoped else None
        ),
        done=dict(TASKS.done or {"status": "concluida"}),
    )


@router.get("/ia/painel/calendario")
def panel_calendar(
    request: Request, session: SessionDep, dia: str = "", projeto: str = "", todas: bool = False
) -> HTMLResponse:
    """A aba Calendário do painel da sessão: o mês em miniatura e os dias a partir do
    escolhido."""
    today = date.today()
    picked = calendar.parse_day(dia, today)
    project = _session_project(session, projeto)
    scoped = project is not None and not todas
    only = project.id if scoped else None
    schedules = _schedules(request)
    month = calendar.month(
        session, picked.replace(day=1), today, project_id=only, schedules=schedules
    )
    ahead = calendar.between(
        session, picked, picked + timedelta(days=6), today, project_id=only, schedules=schedules
    )
    last = month.first - timedelta(days=1)
    following = month.first + timedelta(days=32)
    this_month = (today.year, today.month)
    return render(
        request,
        "partials/panel_calendar.html",
        today=today,
        picked=picked,
        project=project,
        scoped=scoped,
        month=month,
        weekdays=calendar.WEEKDAYS,
        # Trocar de mês cai em hoje, quando é o mês de hoje, ou no dia 1.
        previous=today if (last.year, last.month) == this_month else last.replace(day=1),
        following=today
        if (following.year, following.month) == this_month
        else following.replace(day=1),
        # O que não tem hora vem antes; depois, na ordem do relógio.
        agenda=[
            (
                day,
                Ui("Hoje") if day == today else _day_label(day, today),
                sorted(items, key=lambda i: (bool(i.start), i.start)),
            )
            for day, items in ahead.items()
            if items or day == picked
        ],
    )


def _library(request: Request, session: Session) -> tuple[list[dict], list[dict]]:
    """Conversas, notas, apps e agendados, para a Biblioteca e a busca; e só as conversas."""
    from gestao.api.ai import chat_list, vault_of  # evita import circular
    from gestao.api.sessions import runner_of
    from gestao.services import library, project_base, schedules

    vault = vault_of(request)
    chats = chat_list(request)
    status = runner_of(request).status()
    items = [library.chat_item(c, status) for c in chats]
    items += [
        library.note_item(n)
        for n in vault.notes()
        # A cópia legível de cada conversa já aparece como conversa.
        if not project_base.is_generated(n.path) and not n.path.startswith("Chats/")
    ]
    items += [library.app_item(p, p["at"]) for p in packages.listing(session) if p["installed"]]
    items += [library.schedule_item(s) for s in schedules.ScheduleStore(vault.root).list()]
    return library.newest(items), chats


@router.get("/ia/biblioteca")
def ai_library_page(request: Request, session: SessionDep) -> Response:
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.services import library, preferences

    items, chats = _library(request, session)
    pins = preferences.load(vault_of(request).root).get("fixadas") or []
    return _ai(
        request,
        "biblioteca",
        library=library.by_day(items, date.today()),
        library_kinds=library.KINDS,
        library_projects=sorted({c["project"] for c in chats}, key=str.casefold),
        library_pinned=[c for pin in pins for c in chats if c["id"] == pin],
        covers=_covers(),
    )


@router.get("/ia/criar")
def ai_create_page(request: Request, session: SessionDep) -> Response:
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.services import creations

    items, _ = _library(request, session)
    return _ai(
        request,
        "criar",
        create=creations,
        create_recent=creations.recent(items, vault_of(request).read),
        covers=_covers(),
    )


@router.get("/ia/recentes")
def ai_recent_cards(request: Request, session: SessionDep) -> HTMLResponse:
    """Só as miniaturas. A tela inicial da IA as pede depois de aberta, para não atrasá-la."""
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.services import creations

    items, _ = _library(request, session)
    return render(
        request,
        "partials/recent_cards.html",
        create_recent=creations.recent(items, vault_of(request).read, 3),
        covers=_covers(),
        mark=integration_mark,
    )


@router.get("/buscar")
def search_rows(request: Request, session: SessionDep) -> HTMLResponse:
    """As linhas da busca (Ctrl K) que não dependem do que se escreve: o que pede atenção,
    o que é recente, as telas e as ações. Os registros vêm de `/api/search`."""
    from gestao.api.ai import vault_of  # evita import circular
    from gestao.services import briefing, library

    records = RecordService(session)
    brief = briefing.build(session, vault_of(request), date.today())
    wanted = (
        ("tarefa", "tarefas", ("due_on", "asc")),
        ("projeto", "projetos", ("name", "asc")),
        ("contato", "contatos", ("name", "asc")),
    )
    lists = []
    for kind, slug, sort in wanted:
        collection = COLLECTIONS[slug]
        rows = records.find(collection, exclude=dict(collection.done or {}), sort=sort)
        lists.append((kind, collection.icon, slug, rows[:40]))
    own = [(s["icone"], s["nome"], f"/pagina/{s['key']}") for s in packages.pages()]
    gone = {href for key, href in packages.SCREENS.items() if not packages.ours_on(key)}
    listed = [
        (c.icon, c.label, f"/c/{c.slug}")
        for c in COLLECTIONS.values()
        if not packages.screen_of(c.slug) and f"/c/{c.slug}" not in gone
    ]
    return render(
        request,
        "partials/search.html",
        alerts=[a for a in brief.alerts if a.level != briefing.NOTE][:4],
        items=_library(request, session)[0],
        library_kinds=library.KINDS,
        lists=lists,
        screens=[*[s for s in library.SCREENS if s[2] not in gone], *listed, *own],
        collections=COLLECTIONS.values(),
    )


@router.get("/ia/agendados")
def ai_schedules_page(request: Request) -> Response:
    return _ai(request, "agendadas")


@router.get("/ia/plugins")
def ai_plugins_page(request: Request) -> Response:
    return _ai(request, "plugins")


def _ai(request: Request, tab: str, nota: str = "", **extra: Any) -> HTMLResponse:
    from gestao.api.ai import chat_list, vault_of  # evita import circular
    from gestao.services import preferences, schedules

    vault = vault_of(request)
    settings = request.app.state.settings
    from gestao.services import project_base

    notes = [n for n in vault.notes() if not project_base.is_generated(n.path)]
    recent = sorted(notes, key=lambda n: n.modified, reverse=True)[:6]
    return render(
        request,
        "ai.html",
        active="ia",
        tab=tab,
        tree=vault.tree() if tab == "cofre" else [],
        # Sem nota no endereço, o cofre abre na página inicial (como o Obsidian).
        note=nota or ("Início.md" if (vault.root / "Início.md").exists() else ""),
        vault_dir=str(vault.root.resolve()),
        prefs=preferences.load(vault.root),
        profile=creator.load(vault.root) if creator.visible() else creator.EMPTY,
        recent=recent,
        agents=agents.build_agents(settings),
        extras=agent_engines.EXTRAS,
        sheets={
            key: ai_sheet.public(agent)
            for key, agent in {**agents.build_agents(settings), **agent_engines.EXTRAS}.items()
        },
        abilities=ai_sheet.ABILITIES,
        role_names=ai_sheet.ROLES,
        agent_label=agent_engines.agent_label,
        gone_agents=agent_engines.GONE,
        mark=integration_mark,
        chats=chat_list(request) if tab == "chat" else [],
        modes=agents.MODES,
        efforts=agents.EFFORTS,
        claude_models=agents.CLAUDE_MODELS,
        schedules=schedules.ScheduleStore(vault.root).list() if tab == "agendadas" else [],
        days=schedules.DAYS,
        **extra,
    )
