"""Números do financeiro, prontos para leitura: mês, caixa, prazos, previsão e contratos.

Regime de caixa: um lançamento entra no resultado quando está pago, no mês da
sua data. Pendentes aparecem em "a receber" e "a pagar".
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import TRANSACTIONS
from gestao.domain.formats import format_brl, month_label, month_name
from gestao.i18n import t
from gestao.models import Project, Transaction
from gestao.models.project import family_ids

_HORIZON_DAYS = 30
_RUNWAY_MONTHS = 3
_LOW_RUNWAY = 3.0
_FORECAST_MONTHS = 3


@dataclass(frozen=True, slots=True)
class MonthTotals:
    month: date
    income_cents: int
    expense_cents: int
    balance_cents: int = 0  # caixa no fechamento do mês
    forecast: bool = False  # mês futuro, montado com os pendentes

    @property
    def result_cents(self) -> int:
        return self.income_cents - self.expense_cents

    @property
    def label(self) -> str:
        return month_label(self.month)

    @property
    def name(self) -> str:
        return month_name(self.month)


@dataclass(frozen=True, slots=True)
class Slice:
    """Uma fatia de um total: faixa de prazo ou categoria."""

    label: str
    cents: int
    count: int
    pct: int = 0
    color: str = "gray"


@dataclass(frozen=True, slots=True)
class Pending:
    """Lançamentos pendentes de um tipo, repartidos por prazo."""

    total_cents: int
    overdue_cents: int
    overdue_count: int
    oldest_overdue_days: int
    undated_count: int
    slices: list[Slice]
    upcoming: list[Transaction]


@dataclass(frozen=True, slots=True)
class Contract:
    project: Project
    contracted_cents: int
    received_cents: int
    scheduled_cents: int

    @property
    def unscheduled_cents(self) -> int:
        """Parte do contrato que ainda não virou parcela lançada."""
        return max(self.contracted_cents - self.received_cents - self.scheduled_cents, 0)

    @property
    def progress_pct(self) -> int:
        return min(round(self.received_cents / self.contracted_cents * 100), 100)


@dataclass(frozen=True, slots=True)
class Alert:
    text: str
    href: str


@dataclass(frozen=True, slots=True)
class Overview:
    today: date
    current: MonthTotals
    previous: MonthTotals
    series: list[MonthTotals]
    forecast: list[MonthTotals]
    balance_cents: int
    receivable: Pending
    payable: Pending
    average_expense_cents: int
    expense_categories: list[Slice]
    contracts: list[Contract]
    income_sources: list[Slice] = field(default_factory=list)
    top_expenses: list[Transaction] = field(default_factory=list)
    income_count: int = 0
    expense_count: int = 0
    filtered: bool = False
    # Despesas já lançadas (pendentes e pagas) dos próximos meses, em média por mês:
    # as contas fixas e o que está combinado. É o ritmo que o caixa precisa cobrir.
    committed_expense_cents: int = 0

    # Atalhos usados também na página inicial.
    @property
    def received_month_cents(self) -> int:
        return self.current.income_cents

    @property
    def expenses_month_cents(self) -> int:
        return self.current.expense_cents

    @property
    def receivable_cents(self) -> int:
        return self.receivable.total_cents

    @property
    def upcoming(self) -> list[Transaction]:
        return self.receivable.upcoming

    @property
    def projected_balance_cents(self) -> int:
        """Caixa se tudo que está pendente até o fim da previsão for recebido e pago."""
        return self.balance_cents + self.receivable.total_cents - self.payable.total_cents

    @property
    def horizon_name(self) -> str:
        """Último mês que entra em "a receber", "a pagar" e caixa projetado."""
        return month_name(_shift(self.today.replace(day=1), _FORECAST_MONTHS))

    @property
    def active(self) -> list[MonthTotals]:
        """Os meses da janela a partir do primeiro com lançamento pago: os anteriores são
        de antes de o financeiro existir e puxariam as médias para baixo."""
        for index, month in enumerate(self.series):
            if month.income_cents or month.expense_cents:
                return self.series[index:]
        return self.series[-1:]

    @property
    def burn_cents(self) -> int:
        """Gasto por mês que o caixa precisa cobrir: as contas lançadas para os próximos
        meses; sem nenhuma, a média das despesas pagas."""
        return self.committed_expense_cents or self.average_expense_cents

    @property
    def period_income_cents(self) -> int:
        return sum(m.income_cents for m in self.series)

    @property
    def period_expense_cents(self) -> int:
        return sum(m.expense_cents for m in self.series)

    @property
    def period_result_cents(self) -> int:
        return self.period_income_cents - self.period_expense_cents

    @property
    def period_margin_pct(self) -> int | None:
        if not self.period_income_cents:
            return None
        return round(self.period_result_cents / self.period_income_cents * 100)

    @property
    def average_income_cents(self) -> int:
        return round(self.period_income_cents / len(self.active))

    @property
    def period_average_expense_cents(self) -> int:
        return round(self.period_expense_cents / len(self.active))

    @property
    def average_result_cents(self) -> int:
        return round(self.period_result_cents / len(self.active))

    @property
    def ticket_cents(self) -> int | None:
        """Valor médio de cada recebimento pago no período."""
        return round(self.period_income_cents / self.income_count) if self.income_count else None

    @property
    def best_month(self) -> MonthTotals | None:
        active = [m for m in self.series if m.income_cents or m.expense_cents]
        return max(active, key=lambda m: m.result_cents) if active else None

    @property
    def worst_month(self) -> MonthTotals | None:
        active = [m for m in self.series if m.income_cents or m.expense_cents]
        return min(active, key=lambda m: m.result_cents) if len(active) > 1 else None

    @property
    def overdue_share_pct(self) -> int | None:
        """Quanto do que há a receber já passou do vencimento."""
        if not self.receivable.total_cents:
            return None
        return round(self.receivable.overdue_cents / self.receivable.total_cents * 100)

    @property
    def result_delta_cents(self) -> int:
        """Quanto o resultado do mês está acima ou abaixo do mês anterior."""
        return self.current.result_cents - self.previous.result_cents

    @property
    def runway_months(self) -> float | None:
        """Quantos meses o caixa cobre no ritmo das contas lançadas."""
        if not self.burn_cents or self.balance_cents <= 0:
            return None
        return self.balance_cents / self.burn_cents

    @property
    def alerts(self) -> list[Alert]:
        """O que pede ação agora, em frases prontas."""
        return _alerts(self)

    @property
    def has_history(self) -> bool:
        return any(m.income_cents or m.expense_cents for m in self.series)


def overview(
    session: Session,
    today: date,
    months: int = 6,
    *,
    end: date | None = None,
    project_id: str | None = None,
    category: str | None = None,
) -> Overview:
    """Números do financeiro. `months` e `end` definem a janela dos gráficos e dos
    totais do período; `project_id` e `category` restringem todos os lançamentos."""
    family = set(family_ids(session, project_id)) if project_id else set()
    rows = [
        t
        for t in session.scalars(
            select(Transaction).where(Transaction.deleted_at.is_(None))
        ).unique()
        if (project_id is None or t.project_id in family)
        and (category is None or t.category == category)
    ]
    projects = [
        p
        for p in session.scalars(select(Project).where(Project.deleted_at.is_(None)))
        if project_id is None or p.id == project_id
    ]
    paid = [t for t in rows if t.status == "pago"]
    this_month = today.replace(day=1)
    # Pendências contam até o fim da janela de previsão: contas que se repetem
    # já estão lançadas um ano à frente e somariam doze meses de uma vez.
    until = _shift(this_month, _FORECAST_MONTHS + 1)
    pending = [t for t in rows if t.status == "pendente" and (t.due_on is None or t.due_on < until)]

    def total(kind: str, month: date | None = None) -> int:
        return sum(
            t.amount_cents
            for t in paid
            if t.kind == kind and (month is None or _same_month(t.due_on, month))
        )

    last = (end or today).replace(day=1)
    window = [_shift(last, -offset) for offset in range(months - 1, -1, -1)]

    def totals(month: date) -> MonthTotals:
        return MonthTotals(month, total("receita", month), total("despesa", month))

    balance = total("receita") - total("despesa")
    # Fechamento de cada mês, andando do saldo de hoje para trás.
    closing = balance - sum(
        t.amount_cents if t.kind == "receita" else -t.amount_cents
        for t in paid
        if t.due_on is not None and t.due_on >= _shift(last, 1)
    )
    series = []
    for month in reversed(window):
        item = totals(month)
        series.append(replace(item, balance_cents=closing))
        closing -= item.result_cents
    series.reverse()
    # Média das despesas pagas nos meses anteriores, só desde o primeiro mês com lançamento.
    started = min((t.due_on.replace(day=1) for t in paid if t.due_on), default=this_month)
    earlier = [
        total("despesa", month)
        for month in (_shift(this_month, -offset) for offset in range(1, _RUNWAY_MONTHS + 1))
        if month >= started
    ]
    ahead = [_shift(this_month, offset) for offset in range(_RUNWAY_MONTHS)]
    committed = sum(
        t.amount_cents
        for t in rows
        if t.kind == "despesa"
        and t.status in ("pago", "pendente")
        and t.due_on is not None
        and ahead[0] <= t.due_on < _shift(this_month, _RUNWAY_MONTHS)
    )
    paid_in_window = [
        t for t in paid if t.due_on is not None and window[0] <= t.due_on < _shift(last, 1)
    ]
    expenses = [t for t in paid_in_window if t.kind == "despesa"]
    incomes = [t for t in paid_in_window if t.kind == "receita"]

    return Overview(
        today=today,
        current=totals(this_month),
        previous=totals(_shift(this_month, -1)),
        series=series,
        forecast=_forecast(pending, this_month, series[-1].balance_cents)
        if last == this_month
        else [],
        balance_cents=balance,
        receivable=_pending([t for t in pending if t.kind == "receita"], today),
        payable=_pending([t for t in pending if t.kind == "despesa"], today),
        average_expense_cents=round(sum(earlier) / len(earlier)) if earlier else 0,
        expense_categories=_categories(expenses),
        contracts=_contracts(projects) if category is None else [],
        income_sources=_sources(incomes),
        top_expenses=sorted(expenses, key=lambda t: t.amount_cents, reverse=True)[:5],
        income_count=len(incomes),
        expense_count=len(expenses),
        filtered=project_id is not None or category is not None,
        committed_expense_cents=round(committed / _RUNWAY_MONTHS),
    )


def _forecast(pending: list[Transaction], this_month: date, balance: int) -> list[MonthTotals]:
    """Próximos meses pelos pendentes com data. O que está vencido ou vence ainda
    neste mês entra no primeiro mês previsto."""
    months = [_shift(this_month, offset) for offset in range(1, _FORECAST_MONTHS + 1)]
    forecast = []
    for index, month in enumerate(months):
        due = [
            t
            for t in pending
            if t.due_on is not None
            and (_same_month(t.due_on, month) or (index == 0 and t.due_on < month))
        ]
        income = sum(t.amount_cents for t in due if t.kind == "receita")
        expense = sum(t.amount_cents for t in due if t.kind == "despesa")
        balance += income - expense
        forecast.append(MonthTotals(month, income, expense, balance_cents=balance, forecast=True))
    return forecast


def _pending(items: list[Transaction], today: date) -> Pending:
    horizon = today + timedelta(days=_HORIZON_DAYS)
    groups: dict[str, list[Transaction]] = {"overdue": [], "soon": [], "later": [], "undated": []}
    for item in items:
        if item.due_on is None:
            groups["undated"].append(item)
        elif item.due_on < today:
            groups["overdue"].append(item)
        else:
            groups["soon" if item.due_on <= horizon else "later"].append(item)

    def amount(group: str) -> int:
        return sum(t.amount_cents for t in groups[group])

    peak = max((amount(g) for g in groups), default=0) or 1
    labels = (
        ("overdue", t("Vencido")),
        ("soon", t("Próximos {n} dias", n=_HORIZON_DAYS)),
        ("later", t("Depois")),
        ("undated", t("Sem data")),
    )
    overdue_dates = [t.due_on for t in groups["overdue"] if t.due_on]
    return Pending(
        total_cents=sum(t.amount_cents for t in items),
        overdue_cents=amount("overdue"),
        overdue_count=len(groups["overdue"]),
        oldest_overdue_days=(today - min(overdue_dates)).days if overdue_dates else 0,
        undated_count=len(groups["undated"]),
        slices=[
            Slice(label, amount(key), len(groups[key]), round(amount(key) / peak * 100), key)
            for key, label in labels
            if groups[key]
        ],
        upcoming=sorted(items, key=lambda t: (t.due_on is None, t.due_on or today))[:6],
    )


def _sources(incomes: list[Transaction]) -> list[Slice]:
    """Receita paga por projeto, da maior para a menor."""
    totals: dict[str, list[int]] = {}
    colors: dict[str, str] = {}
    for item in incomes:
        label = str(item.project) if item.project else t("Sem projeto")
        totals.setdefault(label, []).append(item.amount_cents)
        colors[label] = item.project.tone if item.project else "gray"
    peak = max((sum(values) for values in totals.values()), default=0) or 1
    slices = [
        Slice(label, sum(values), len(values), round(sum(values) / peak * 100), colors[label])
        for label, values in totals.items()
    ]
    return sorted(slices, key=lambda s: s.cents, reverse=True)


def _categories(expenses: list[Transaction]) -> list[Slice]:
    prop = TRANSACTIONS.prop("category")
    totals: dict[str | None, list[int]] = {}
    for item in expenses:
        totals.setdefault(item.category, []).append(item.amount_cents)
    peak = max((sum(values) for values in totals.values()), default=0) or 1

    slices = []
    for category, values in totals.items():
        option = prop.option(category)
        slices.append(
            Slice(
                option.label if option else t("Sem categoria"),
                sum(values),
                len(values),
                round(sum(values) / peak * 100),
                option.color if option else "gray",
            )
        )
    return sorted(slices, key=lambda s: s.cents, reverse=True)


def _contracts(projects: list[Project]) -> list[Contract]:
    return [
        Contract(p, p.contract_value_cents, p.received_cents, p.scheduled_cents)
        for p in sorted(projects, key=lambda p: p.name.lower())
        if p.contract_value_cents
    ]


def _alerts(o: Overview) -> list[Alert]:
    alerts: list[Alert] = []
    for pending, one, many, view in (
        (o.receivable, "1 recebimento vencido de", "{n} recebimentos vencidos somam", "a-receber"),
        (o.payable, "1 conta vencida de", "{n} contas vencidas somam", "despesas"),
    ):
        if pending.overdue_count:
            count = pending.overdue_count
            lead = t(one) if count == 1 else t(many, n=count)
            alerts.append(
                Alert(
                    f"{lead} {format_brl(pending.overdue_cents)}; "
                    + t(
                        "o atraso mais antigo é de {dias}.",
                        dias=_days(pending.oldest_overdue_days),
                    ),
                    f"/c/lancamentos?view={view}",
                )
            )
    for contract in o.contracts:
        if contract.unscheduled_cents and contract.project.status in ("ativo", "pausado"):
            alerts.append(
                Alert(
                    t(
                        "{projeto}: {valor} do contrato ainda sem parcela lançada.",
                        projeto=contract.project,
                        valor=format_brl(contract.unscheduled_cents),
                    ),
                    f"/c/projetos?open={contract.project.id}",
                )
            )
    undated = o.receivable.undated_count + o.payable.undated_count
    if undated:
        alerts.append(
            Alert(
                t("1 lançamento pendente sem data.")
                if undated == 1
                else t("{n} lançamentos pendentes sem data.", n=undated),
                "/c/lancamentos",
            )
        )
    if o.filtered:
        return alerts  # caixa e fôlego só fazem sentido sem filtro
    if o.balance_cents < 0:
        alerts.append(
            Alert(
                t("O caixa está negativo em {valor}.", valor=format_brl(-o.balance_cents)),
                "/c/lancamentos",
            )
        )
    elif o.runway_months is not None and o.runway_months < _LOW_RUNWAY:
        alerts.append(
            Alert(
                t(
                    "O caixa cobre {n} meses no ritmo atual de despesas.",
                    n=_decimal(o.runway_months),
                ),
                "/c/lancamentos?view=despesas",
            )
        )
    return alerts


def _days(count: int) -> str:
    return t("1 dia") if count == 1 else t("{n} dias", n=count)


def _decimal(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def _same_month(value: date | None, month: date) -> bool:
    return value is not None and (value.year, value.month) == (month.year, month.month)


def _shift(month: date, offset: int) -> date:
    index = month.year * 12 + (month.month - 1) + offset
    return date(index // 12, index % 12 + 1, 1)
