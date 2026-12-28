"""Geometria dos gráficos do financeiro: escalas, colunas e linha, em porcentagens.

O template só posiciona; nenhuma conta de pixel acontece no navegador.
"""

from dataclasses import dataclass
from math import ceil, floor, log10

from gestao.domain.formats import compact_brl, format_brl
from gestao.i18n import t
from gestao.services.finance import MonthTotals, Overview

_STEPS = (1, 2, 2.5, 5, 10)
_MIN_SPAN = 100_00  # R$ 100: evita eixo degenerado quando tudo é zero


@dataclass(frozen=True, slots=True)
class Tick:
    label: str
    pct: float
    zero: bool


@dataclass(frozen=True, slots=True)
class Scale:
    low: int
    high: int
    ticks: list[Tick]

    def pct(self, cents: int) -> float:
        return round((cents - self.low) / (self.high - self.low) * 100, 2)


@dataclass(frozen=True, slots=True)
class Column:
    month: MonthTotals
    income_pct: float
    expense_pct: float
    tip: dict


@dataclass(frozen=True, slots=True)
class Point:
    month: MonthTotals
    x: float
    y: float
    tip: dict


@dataclass(frozen=True, slots=True)
class Charts:
    flow_scale: Scale
    columns: list[Column]
    balance_scale: Scale
    points: list[Point]
    line: str
    area: str
    projection: str

    @property
    def last(self) -> Point:
        """Último mês real; depois dele vêm os previstos."""
        return next(p for p in reversed(self.points) if not p.month.forecast)


def nice_scale(low: int, high: int, steps: int = 4) -> Scale:
    """Eixo com passos redondos que contém [low, high] e sempre inclui o zero."""
    low, high = min(low, 0), max(high, 0)
    if high - low < _MIN_SPAN:
        high = low + _MIN_SPAN
    raw = (high - low) / steps
    magnitude = 10 ** floor(log10(raw))
    step = int(next(s for s in _STEPS if s * magnitude >= raw) * magnitude)
    low, high = floor(low / step) * step, ceil(high / step) * step
    scale = Scale(low, high, [])
    ticks = [Tick(compact_brl(v), scale.pct(v), v == 0) for v in range(low, high + 1, step)]
    return Scale(low, high, ticks)


_MIN_MONTHS = 3  # meses reais que o gráfico sempre mostra, mesmo sem movimento


def _drawn(months: list) -> list:
    """Os meses que valem desenhar: sem os do começo da janela em que não houve lançamento
    nem caixa (o app é novo, e "12 meses" virava dez colunas vazias e duas barras
    espremidas no canto). Fica um mês vazio antes do primeiro com movimento, de respiro."""
    first = next(
        (i for i, m in enumerate(months) if m.income_cents or m.expense_cents or m.balance_cents),
        len(months),
    )
    start = max(0, min(first - 1, len(months) - _MIN_MONTHS))
    return months[start:]


def build_charts(overview: Overview) -> Charts:
    shown = _drawn(overview.series)
    actual = len(shown)
    series = shown + overview.forecast
    flow = nice_scale(0, max(max(m.income_cents, m.expense_cents) for m in series))
    balances = [m.balance_cents for m in series]
    balance = nice_scale(min(balances), max(balances))

    columns = [
        Column(
            m,
            flow.pct(m.income_cents),
            flow.pct(m.expense_cents),
            _tip(
                m,
                [
                    [
                        t("A receber" if m.forecast else "Receitas"),
                        format_brl(m.income_cents),
                        "income",
                    ],
                    [
                        t("A pagar" if m.forecast else "Despesas"),
                        format_brl(m.expense_cents),
                        "expense",
                    ],
                    [
                        t("Resultado previsto" if m.forecast else "Resultado"),
                        format_brl(m.result_cents),
                        "",
                    ],
                ],
            ),
        )
        for m in series
    ]
    points = [
        Point(
            m,
            round((i + 0.5) / len(series) * 100, 2),
            balance.pct(m.balance_cents),
            _tip(
                m,
                [
                    [
                        t("Caixa previsto" if m.forecast else "Caixa no fim do mês"),
                        format_brl(m.balance_cents),
                        "balance",
                    ],
                    [
                        t("Resultado previsto" if m.forecast else "Resultado do mês"),
                        format_brl(m.result_cents),
                        "",
                    ],
                ],
            ),
        )
        for i, m in enumerate(series)
    ]
    # Coordenadas SVG: y cresce para baixo.
    trace = lambda items: " L ".join(f"{p.x},{round(100 - p.y, 2)}" for p in items)  # noqa: E731
    path = trace(points[:actual])
    base = round(100 - balance.pct(0), 2)
    return Charts(
        flow_scale=flow,
        columns=columns,
        balance_scale=balance,
        points=points,
        line=f"M {path}",
        area=f"M {points[0].x},{base} L {path} L {points[actual - 1].x},{base} Z",
        projection=f"M {trace(points[actual - 1 :])}",
    )


def _tip(month: MonthTotals, rows: list[list[str]]) -> dict:
    suffix = t(" · previsto") if month.forecast else ""
    title = t("{mes} de {ano}", mes=month.name, ano=month.month.year)
    return {"title": f"{title}{suffix}", "rows": rows}
