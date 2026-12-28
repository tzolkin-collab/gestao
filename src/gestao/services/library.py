"""A Biblioteca: conversas, notas, apps e agendados numa lista só, por data."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from itertools import groupby
from pathlib import Path
from typing import Any
from urllib.parse import quote

from gestao.i18n import Ui, t, ui

KINDS = ui(
    {
        "conversa": ("Conversas", "chat"),
        "nota": ("Notas", "file-text"),
        "app": ("Apps", "store"),
        "agendado": ("Agendados", "calendar-clock"),
    }
)
# As telas do gestão, para a busca. As listas (tarefas, projetos…) vêm de COLLECTIONS.
SCREENS = ui(
    (
        ("home", "Início", "/"),
        ("chat", "Comunicações", "/comunicacoes"),
        ("date", "Calendário", "/calendario"),
        ("timeline", "Linha do tempo", "/linha-do-tempo"),
        ("drive", "Drive", "/drive"),
        ("chart", "Financeiro", "/financeiro"),
        ("monitor", "PC", "/pc"),
        ("library", "Cadastros", "/cadastros"),
        ("plug", "Integrações", "/integracoes"),
        ("store", "Marketplace", "/marketplace"),
        ("settings-2", "Configurar", "/configurar"),
        ("sparkles", "IA", "/ia"),
        ("plus", "Criar", "/ia/criar"),
        ("library", "Biblioteca", "/ia/biblioteca"),
        ("notebook-pen", "Notas", "/ia/notas"),
        ("calendar-clock", "Agendados", "/ia/agendados"),
        ("puzzle", "Plugins", "/ia/plugins"),
    )
)
# Terminou de responder há pouco. "done" some quando a conversa é retomada ou o app reinicia.
_ENDED = ui(
    {"done": ("Respondeu", "blue"), "error": ("Falhou", "red"), "failed": ("Falhou", "red")}
)


def chat_item(chat: dict, status: dict) -> dict[str, Any]:
    state, tone = "", ""
    if chat["id"] in status.get("running", {}):
        state, tone = Ui("Trabalhando"), "green"
    elif ended := status.get("ended", {}).get(chat["id"]):
        state, tone = _ENDED.get(ended.get("state"), ("", ""))
    return {
        "kind": "conversa",
        "id": chat["id"],
        "title": chat["title"] or "Sem título",
        "href": f"/ia#{chat['id']}",
        "at": datetime.fromisoformat(chat["updated"]),
        "project": chat["project"],
        "folder": chat["cwd"],
        "state": state,
        "tone": tone,
    }


def note_item(note: Any) -> dict[str, Any]:
    return {
        "kind": "nota",
        "path": note.path,
        "title": note.title,
        "href": f"/ia/notas?nota={quote(note.path)}",
        "at": note.modified,
        "project": note.folder.rpartition("/")[2] or "Notas",
    }


def app_item(package: dict, at: datetime | None) -> dict[str, Any]:
    spec = package["spec"]
    screen = f"/pagina/{package['key']}" if "pagina" in spec else f"/c/{spec['listas'][0]['chave']}"
    return {
        "kind": "app",
        "id": package["key"],
        "title": spec["nome"],
        "href": screen if package["on"] else f"/marketplace#{package['key']}",
        "at": at,
        "project": "",
        "icon": spec["icone"],
        "state": "" if package["on"] else Ui("Desligado"),
        "tone": "gray",
    }


def schedule_item(item: dict) -> dict[str, Any]:
    last = item.get("last_run")
    state = (
        Ui("Trabalhando") if item.get("running") else "" if item.get("enabled") else Ui("Desligado")
    )
    return {
        "kind": "agendado",
        "title": item["title"],
        "href": f"/ia/agendados#agendada-{item['id']}",
        "at": datetime.fromisoformat(last) if last else None,
        "project": t("às {hora}", hora=item["time"]),
        "state": state,
        "tone": "green" if item.get("running") else "gray",
    }


def day_name(at: datetime | None, today: date) -> str:
    if at is None:
        return Ui("Sem data")
    gap = (today - at.date()).days
    if gap <= 0:
        return Ui("Hoje")
    if gap == 1:
        return Ui("Ontem")
    if at.date() >= today - timedelta(days=today.weekday()):
        return Ui("Esta semana")
    return Ui("Últimos 30 dias" if gap <= 30 else "Mais antigos")


def newest(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda i: _naive(i["at"]), reverse=True)


def by_day(items: list[dict], today: date) -> list[tuple[str, list[dict]]]:
    return [(k, list(g)) for k, g in groupby(newest(items), lambda i: day_name(i["at"], today))]


def _naive(at: datetime | None) -> datetime:
    return at.replace(tzinfo=None) if at else datetime.min


def folders(paths: list[str], git: Callable[..., str | None]) -> dict[str, dict[str, int]]:
    """Por pasta de trabalho: arquivos mudados sem commit e commits ainda não enviados."""

    def look(path: str) -> tuple[str, dict[str, int]] | None:
        folder = Path(path)
        if not folder.is_dir():
            return None
        changed = git(folder, "status", "--porcelain=v1", timeout=10)
        if changed is None:
            return None  # não é um repositório
        ahead = git(folder, "rev-list", "--count", "@{upstream}..HEAD", timeout=10)
        return path, {"changed": len(changed.splitlines()), "ahead": int((ahead or "0").strip())}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(found for found in pool.map(look, paths) if found)
