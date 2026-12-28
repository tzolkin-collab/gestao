"""Recortes de data usados pelos filtros das visões: “este mês”, “atrasados”…"""

from datetime import date, timedelta

from gestao.i18n import ui

PERIODS = ui(
    {
        "hoje": "Hoje",
        "semana": "Próximos 7 dias",
        "este-mes": "Este mês",
        "proximo-mes": "Próximo mês",
        "mes-passado": "Mês passado",
        "este-ano": "Este ano",
        "atrasados": "Antes de hoje",
        "futuro": "De hoje em diante",
        "sem-data": "Sem data",
    }
)
# Só usados por visões fixas, sem aparecer no menu.
_HIDDEN = {"passado"}


def _month(day: date, shift: int) -> date:
    index = day.year * 12 + day.month - 1 + shift
    return date(index // 12, index % 12 + 1, 1)


def bounds(key: str | None, today: date) -> tuple[date | None, date | None] | None:
    """Início e fim (inclusivos) do recorte. `(None, None)` quer dizer “sem data”;
    `None` quer dizer recorte desconhecido, que não filtra nada."""
    if key not in PERIODS and key not in _HIDDEN:
        return None
    first = today.replace(day=1)
    match key:
        case "hoje":
            return today, today
        case "semana":
            return today, today + timedelta(days=7)
        case "este-mes":
            return first, _month(today, 1) - timedelta(days=1)
        case "proximo-mes":
            return _month(today, 1), _month(today, 2) - timedelta(days=1)
        case "mes-passado":
            return _month(today, -1), first - timedelta(days=1)
        case "este-ano":
            return date(today.year, 1, 1), date(today.year, 12, 31)
        case "atrasados" | "passado":
            return date.min, today - timedelta(days=1)
        case "futuro":
            return today, date.max
    return None, None
