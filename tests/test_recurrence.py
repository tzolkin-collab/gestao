from datetime import date

from gestao.services import recurrence


def _alive(client):
    rows = client.get("/api/c/lancamentos").json()
    return sorted((r["due_on"] or "", r["status"]) for r in rows)


def test_monthly_repeat_creates_and_stop_removes_later_months(client):
    record = client.post(
        "/api/c/lancamentos",
        json={
            "description": "Contador",
            "kind": "despesa",
            "amount_cents": "195",
            "status": "pago",
            "due_on": "2026-01-31",
        },
    ).json()
    url = f"/api/c/lancamentos/{record['id']}"

    assert client.patch(url, json={"recurrence": "mensal"}).status_code == 200
    rows = _alive(client)
    assert len(rows) == 12
    assert rows[:3] == [
        ("2026-01-31", "pago"),
        ("2026-02-28", "pendente"),
        ("2026-03-31", "pendente"),
    ]
    amounts = {r["amount_cents"] for r in client.get("/api/c/lancamentos").json()}
    assert amounts == {19_500}  # as cópias guardam o mesmo valor, em centavos
    client.patch(url, json={"recurrence": "mensal"})  # repetir de novo não duplica
    assert len(_alive(client)) == 12

    april = next(r for r in client.get("/api/c/lancamentos").json() if r["due_on"] == "2026-04-30")
    client.patch(f"/api/c/lancamentos/{april['id']}", json={"recurrence": None})
    assert [d for d, _ in _alive(client)] == [
        "2026-01-31",
        "2026-02-28",
        "2026-03-31",
        "2026-04-30",
    ]
    assert "Repetir todo mês" in client.get(f"/c/lancamentos/{april['id']}/peek").text


def test_repeat_needs_a_date_and_series_extend(client):
    undated = client.post("/api/c/lancamentos", json={"description": "Sem data"}).json()
    response = client.patch(f"/api/c/lancamentos/{undated['id']}", json={"recurrence": "mensal"})
    assert response.status_code == 422

    client.post(
        "/api/c/lancamentos",
        json={
            "description": "Assinatura",
            "kind": "despesa",
            "due_on": "2026-01-10",
            "recurrence": "mensal",
        },
    )
    assert len(_alive(client)) == 1 + 12  # o sem data e a série
    session = client.app.state.db.session()
    assert recurrence.extend(session, date(2026, 6, 1)) == 5  # até mai/2027
    session.commit()
    assert max(d for d, _ in _alive(client) if d) == "2027-05-10"
