from datetime import date, timedelta

from gestao.services import finance


def test_finance_overview_metrics(client):
    today = date.today()
    project = client.post(
        "/api/c/projetos", json={"name": "Portal", "contract_value_cents": "10.000,00"}
    ).json()
    for description, kind, status, amount, due_on, extra in (
        ("Sinal", "receita", "pago", "3.000", today, {"project_id": project["id"]}),
        (
            "Parcela atrasada",
            "receita",
            "pendente",
            "2.000",
            today - timedelta(days=10),
            {"project_id": project["id"]},
        ),
        ("Parcela futura", "receita", "pendente", "1.000", today + timedelta(days=5), {}),
        ("Servidor", "despesa", "pago", "500", today, {"category": "infraestrutura"}),
        ("Imposto", "despesa", "pendente", "400", None, {"category": "impostos"}),
    ):
        client.post(
            "/api/c/lancamentos",
            json={
                "description": description,
                "kind": kind,
                "status": status,
                "amount_cents": amount,
                "due_on": due_on.isoformat() if due_on else "",
                **extra,
            },
        )

    o = finance.overview(client.app.state.db.session(), today)
    assert (o.current.result_cents, o.balance_cents) == (250_000, 250_000)
    assert (
        o.receivable.total_cents,
        o.receivable.overdue_cents,
        o.receivable.oldest_overdue_days,
    ) == (300_000, 200_000, 10)
    assert [s.label for s in o.receivable.slices] == ["Vencido", "Próximos 30 dias"]
    assert (o.payable.total_cents, o.payable.undated_count) == (40_000, 1)
    assert o.projected_balance_cents == 250_000 + 300_000 - 40_000
    assert [(s.label, s.cents) for s in o.expense_categories] == [("Infraestrutura", 50_000)]
    assert o.contracts[0].unscheduled_cents == 1_000_000 - 300_000 - 200_000
    assert len(o.alerts) == 3

    page = client.get("/financeiro").text
    assert "1 recebimento vencido de R$ 2.000,00" in page and "sem parcela lançada" in page


def test_finance_filters_and_period_numbers(client):
    today = date.today()
    project = client.post("/api/c/projetos", json={"name": "Loja"}).json()
    for description, kind, amount, extra in (
        ("Entrada", "receita", "4.000", {"project_id": project["id"]}),
        ("Avulso", "receita", "1.000", {}),
        ("Servidor", "despesa", "600", {"category": "infraestrutura"}),
        ("Imposto", "despesa", "900", {"category": "impostos"}),
    ):
        client.post(
            "/api/c/lancamentos",
            json={
                "description": description,
                "kind": kind,
                "status": "pago",
                "amount_cents": amount,
                "due_on": today.isoformat(),
                **extra,
            },
        )

    session = client.app.state.db.session()
    o = finance.overview(session, today, months=3)
    assert (o.period_income_cents, o.ticket_cents, o.income_count) == (500_000, 250_000, 2)
    assert [(s.label, s.cents) for s in o.income_sources] == [
        ("Loja", 400_000),
        ("Sem projeto", 100_000),
    ]
    assert [str(t) for t in o.top_expenses] == ["Imposto", "Servidor"]
    assert len(o.forecast) == 3 and not o.filtered

    by_project = finance.overview(session, today, project_id=project["id"])
    assert (by_project.balance_cents, by_project.filtered) == (400_000, True)
    by_category = finance.overview(session, today, category="impostos")
    assert (by_category.period_expense_cents, by_category.period_income_cents) == (90_000, 0)
    last_year = finance.overview(session, today, months=12, end=date(today.year - 1, 12, 1))
    assert (last_year.period_income_cents, last_year.forecast) == (0, [])
    assert last_year.current.income_cents == 500_000  # o mês corrente não depende da janela

    page = client.get(f"/financeiro?periodo=3&projeto={project['id']}").text
    assert "Saldo acumulado deste filtro" in page and "Limpar filtros" in page
    assert client.get("/financeiro?periodo=anterior&categoria=impostos").status_code == 200

    record = client.get("/api/c/lancamentos").json()[0]
    assert "data-options" in client.get(f"/c/lancamentos/{record['id']}/peek").text


def test_averages_skip_months_before_the_first_entry_and_runway_uses_booked_bills(client):
    from gestao.models import Transaction

    with client.app.state.db.session() as session:
        _check_averages(session, Transaction)


def _check_averages(session, Transaction):
    def add(kind, cents, day, status="pago", description="x"):
        session.add(
            Transaction(
                description=description, kind=kind, status=status, amount_cents=cents, due_on=day
            )
        )

    add("receita", 1200000, date(2026, 11, 15))
    add("despesa", 900000, date(2026, 11, 16))  # gasto único
    add("receita", 260000, date(2026, 12, 7))
    add("despesa", 20800, date(2026, 12, 5))
    for month in (12, 1, 2):  # contas fixas lançadas
        year = 2026 if month == 12 else 2027
        add("despesa", 50000, date(year, month, 20), status="pendente")
    session.commit()

    o = finance.overview(session, date(2026, 12, 10), months=12)
    assert len(o.active) == 2  # novembro e dezembro, não os 12 meses
    assert o.average_income_cents == (1200000 + 260000) // 2
    assert o.committed_expense_cents == round((20800 + 50000 * 3) / 3)
    assert o.burn_cents == o.committed_expense_cents
    assert round(o.runway_months, 1) == round(o.balance_cents / o.committed_expense_cents, 1)
    assert o.average_expense_cents == 900000  # só novembro conta, não set. e out. vazios


def test_charts_skip_the_empty_months_before_the_first_entry():
    """Janela de 12 meses num caixa que começou há dois: o gráfico começa um mês antes do
    primeiro lançamento, em vez de dez colunas vazias."""
    from datetime import date

    from gestao.services.finance import MonthTotals
    from gestao.web.charts import _drawn

    empty = [MonthTotals(date(2026, m, 1), 0, 0) for m in range(1, 11)]
    busy = [MonthTotals(date(2026, 11, 1), 100, 50, 50), MonthTotals(date(2026, 12, 1), 0, 0, 50)]
    assert [m.month.month for m in _drawn(empty + busy)] == [10, 11, 12]
    assert len(_drawn(empty)) == 3  # nada lançado: ainda desenha os três últimos meses
    assert _drawn(busy) == busy
