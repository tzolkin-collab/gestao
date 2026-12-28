from datetime import date


def test_projects_get_distinct_colors_and_show_them(client):
    first = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    second = client.post("/api/c/projetos", json={"name": "Oficina"}).json()
    chosen = client.post("/api/c/projetos", json={"name": "Escolhido", "color": "green"}).json()
    assert (first["color"], second["color"], chosen["color"]) == ("blue", "purple", "green")

    today = date.today().isoformat()
    client.post(
        "/api/c/tarefas",
        json={
            "title": "Gerar nota",
            "due_on": today,
            "project_id": first["id"],
            "priority": "alta",
        },
    )
    client.post(
        "/api/c/lancamentos",
        json={
            "description": "Contador",
            "kind": "despesa",
            "category": "contabilidade",
            "due_on": today,
            "amount_cents": "195",
        },
    )

    assert 'class="rel tag-blue"' in client.get("/c/tarefas?view=todas").text
    home = client.get("/").text
    assert 'class="rel tag-blue"' in home and 'tag tag-red">Alta' in home
    assert "cal-item tag-blue" in client.get("/calendario").text  # tarefa na cor do projeto
    assert "cal-item tag-yellow" in client.get("/calendario").text  # conta: cor da categoria
    assert 'tag tag-yellow">Contabilidade' in client.get("/financeiro").text
