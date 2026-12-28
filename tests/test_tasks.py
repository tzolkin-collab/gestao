from datetime import date, timedelta


def test_tasks_by_deadline_filters_and_summary(client):
    today = date.today()
    for title, due, extra in (
        ("Cobrar cliente", today - timedelta(days=2), {"assignee": "eu"}),
        ("De hoje", today, {"assignee": "equipe"}),
        ("Futura", today + timedelta(days=30), {}),
        ("Entregue", today, {"status": "concluida"}),
    ):
        client.post("/api/c/tarefas", json={"title": title, "due_on": due.isoformat(), **extra})

    page = client.get("/c/tarefas").text  # visão padrão: por prazo, sem as concluídas
    assert page.index("Atrasadas") < page.index("Hoje") < page.index("Depois")
    # a concluída não vira linha (só aparece nas opções de "Subtarefa de")
    assert 'value="Entregue"' not in page and "Em aberto" in page
    assert "Entregue" in client.get("/c/tarefas?view=concluidas").text

    filtered = client.get("/c/tarefas?view=todas&f_assignee=equipe").text
    assert (
        "De hoje" in filtered
        and 'value="Cobrar cliente"' not in filtered
        and "Limpar filtros" in filtered
    )
    assert (
        "Cobrar cliente" in client.get("/c/tarefas?view=todas&f_assignee=ninguem").text
    )  # filtro inválido é ignorado
