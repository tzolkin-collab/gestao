from sqlalchemy import select

from gestao.models import Change
from gestao.sync import SyncEngine


def test_record_lifecycle_feeds_the_change_log(client):
    task = client.post("/api/c/tarefas", json={"title": "Escrever proposta"}).json()
    assert task["status"] == "a_fazer"

    updated = client.patch(
        f"/api/c/tarefas/{task['id']}", json={"status": "concluida", "due_on": "2026-12-31"}
    )
    assert updated.json()["due_on"] == "2026-12-31"

    assert client.delete(f"/api/c/tarefas/{task['id']}").status_code == 204
    assert client.get("/api/c/tarefas").json() == []
    assert client.get(f"/c/tarefas/{task['id']}/peek").status_code == 404

    session = client.app.state.db.session()
    assert session.scalars(select(Change.op).order_by(Change.seq)).all() == [
        "create",
        "update",
        "delete",
    ]
    assert SyncEngine(session, remote=None).status().pending == 3


def test_invalid_values_are_rejected(client):
    task = client.post("/api/c/tarefas", json={}).json()
    url = f"/api/c/tarefas/{task['id']}"
    assert client.patch(url, json={"status": "inventado"}).status_code == 422
    assert client.patch(url, json={"status": ""}).status_code == 422
    assert client.patch(url, json={"project_id": "nao-existe"}).status_code == 422
    assert client.patch(url, json={"created_at": "2020-01-01"}).status_code == 422
    assert client.post("/api/c/projetos", json={"received_cents": 10}).status_code == 422


def test_project_rollup_counts_only_paid_income(client):
    project = client.post(
        "/api/c/projetos", json={"name": "Site", "contract_value_cents": "10.000,00"}
    ).json()
    for status, amount in (("pago", "2.500,00"), ("pendente", "4.000,00")):
        client.post(
            "/api/c/lancamentos",
            json={
                "description": "Parcela",
                "status": status,
                "amount_cents": amount,
                "project_id": project["id"],
            },
        )
    page = client.get("/c/projetos").text
    assert "R$ 2.500,00" in page and "R$ 7.500,00" in page and "25%" in page
