"""Os números do YouTube como a tela mostra: o que vale agora e o período do relatório.

O relatório (Analytics) chega ao app com uns 3 dias de atraso; contagens de cada vídeo, na hora.
A tela separa os dois, e um canal que acabou de nascer não vira uma fileira de zeros.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from gestao.i18n import ui
from gestao.integrations.youtube import DAY
from gestao.models import SocialMedia

PERIODS = (7, 28)
_TOP = 6
SOURCES = ui(
    {
        "SHORTS": "Feed de Shorts",
        "SUBSCRIBER": "Página inicial e inscrições",
        "YT_CHANNEL": "Páginas de canal",
        "YT_SEARCH": "Busca do YouTube",
        "RELATED_VIDEO": "Vídeos sugeridos",
        "YT_OTHER_PAGE": "Outras páginas do YouTube",
        "EXT_URL": "Sites e apps de fora",
        "NOTIFICATION": "Notificações",
        "PLAYLIST": "Playlists",
        "END_SCREEN": "Tela final",
        "HASHTAGS": "Hashtags",
        "NO_LINK_OTHER": "Direto ou desconhecido",
        "ADVERTISING": "Anúncios",
        "OTHER": "Outros",
    }
)
_CARDS = ui(
    {
        "views": "Visualizações",
        "minutes": "Tempo assistido",
        "followers": "Inscritos",
        "likes": "Curtidas",
        "comments": "Comentários",
        "shares": "Compartilhamentos",
    }
)


def _sum(days: list[dict[str, Any]], key: str) -> int:
    if key == "followers":
        return sum(d["gained"] - d["lost"] for d in days)
    return sum(d[key] for d in days)


def length(minutes: float) -> str:
    """Minutos como se lê: 45 min, 8 h 15 min, 308 h."""
    hours, rest = divmod(round(minutes), 60)
    if hours >= 100:
        return f"{hours} h"
    return f"{hours} h {rest:02d} min" if hours else f"{rest} min"


def clock(seconds: float) -> str:
    return "{}:{:02d}".format(*divmod(round(seconds), 60))


def live(account: dict[str, Any], media: Sequence[SocialMedia]) -> dict[str, Any]:
    """O que o YouTube conta agora, sem esperar o relatório."""
    extra = account.get("extra") or {}
    total = extra.get("videos") or len(media)
    whole = total <= len(media)  # só lemos os 50 mais novos: soma parcial não se mostra
    return {
        "followers": account.get("followers"),
        "views": max(extra.get("views") or 0, sum(m.views or 0 for m in media)),
        "videos": total,
        "likes": sum(m.likes or 0 for m in media) if whole else None,
        "comments": sum(m.comments or 0 for m in media) if whole else None,
    }


def period(stats: dict[str, Any] | None, size: int) -> dict[str, Any] | None:
    """O período pedido e o anterior do mesmo tamanho. Nada, se o relatório ainda está vazio."""
    days = [dict(zip(DAY, row, strict=True)) for row in (stats or {}).get("days", [])]
    if not any(d["views"] for d in days):
        return None
    size = size if size in PERIODS else PERIODS[-1]
    last = date.fromisoformat(days[-1]["day"])
    start = (last - timedelta(days=size - 1)).isoformat()
    past = (last - timedelta(days=2 * size - 1)).isoformat()
    now = [d for d in days if d["day"] >= start]
    before = [d for d in days if past <= d["day"] < start]
    cards = []
    for key, label in _CARDS.items():
        value, old = _sum(now, key), _sum(before, key)
        change = None
        if key == "followers":
            shown = f"{value:+d}" if value else "0"
        else:
            shown = length(value) if key == "minutes" else value
            change = round((value - old) * 100 / old) if old else (None if value else 0)
        cards.append({"key": key, "label": label, "value": shown, "change": change})
    more = stats.get("periods", {}).get(str(size), {})
    top = max(d["views"] for d in now) or 1
    chart = [
        {"day": date.fromisoformat(d["day"]), "views": d["views"], "high": d["views"] * 100 / top}
        for d in now
    ]
    return {
        "size": size,
        "through": last,
        "start": date.fromisoformat(start),
        "cards": cards,
        "chart": chart,
        "top": top,
        "percent": more.get("percent"),
        "seconds": clock(more["seconds"]) if more.get("seconds") else None,
        "sources": _sources(more.get("sources", [])),
    }


def _sources(rows: list[list[Any]]) -> list[dict[str, Any]]:
    total = sum(views for _, views in rows)
    if not total:
        return []
    named: dict[str, int] = {}
    for kind, views in sorted(rows, key=lambda r: -r[1]):
        known = kind in SOURCES and (kind in named or len(named) < _TOP - 1)
        named[kind if known else "OTHER"] = named.get(kind if known else "OTHER", 0) + views
    return [
        {"label": SOURCES[k], "views": v, "share": round(v * 100 / total)}
        for k, v in named.items()
        if v
    ]


def video(stats: dict[str, Any] | None, media_id: str) -> dict[str, Any]:
    """O que o relatório diz de um vídeo desde que ele saiu."""
    row = (stats or {}).get("videos", {}).get(media_id)
    if not row:
        return {"seconds": None, "followers": None, "shares": None}
    _, seconds, _, gained, lost, shares = row
    return {"seconds": clock(seconds), "followers": gained - lost, "shares": shares}
