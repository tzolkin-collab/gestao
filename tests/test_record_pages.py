from gestao.services import record_pages


def test_front_matter_split_join_and_identity():
    text = "---\ngestao: projetos/abc-1\n---\n\nCorpo da página."
    front, body = record_pages.split_front(text)
    assert body == "Corpo da página."
    assert record_pages.identity(text) == ("projetos", "abc-1")
    assert (
        record_pages.join_front(front, "Novo corpo")
        == "---\ngestao: projetos/abc-1\n---\n\nNovo corpo"
    )
    assert record_pages.identity("Sem topo") is None
    assert record_pages.identity("---\ngestao: lancamentos/x\n---\n") is None  # sem páginas


def test_record_page_round_trip(client, tmp_path):
    # Projeto novo já nasce com página na pasta da coleção.
    project = client.post("/api/c/projetos", json={"name": "Aurora: CRM"}).json()
    catalog = client.get("/api/vault/catalog").json()
    entry = next(r for r in catalog["records"] if r["id"] == project["id"])
    assert (
        entry["path"] == "Projetos/Aurora CRM/Aurora CRM.md"
    )  # ":" não vai para o nome do arquivo

    page = {"collection": "projetos", "id": project["id"]}
    path = client.post("/api/vault/page", json=page).json()["path"]
    assert path == entry["path"]  # não cria outra

    note = client.get("/api/vault/note", params={"path": path}).json()
    assert not note["text"].startswith("---")  # o editor não vê a identidade
    assert note["record"]["title"] == "Aurora: CRM"
    assert note["record"]["url"].endswith(project["id"])

    client.put("/api/vault/note", json={"path": path, "text": "Cliente quer o CRM até março."})
    saved = (tmp_path / "cofre" / path).read_text(encoding="utf-8")
    assert saved.startswith(f"---\ngestao: projetos/{project['id']}\n---")
    assert saved.rstrip().endswith("Cliente quer o CRM até março.")

    # Campos editáveis no topo da página e o texto da página no painel da Gestão.
    props = client.get(f"/c/projetos/{project['id']}/props").text
    assert "data-props-url" in props and "data-options" in props
    peek = client.get(f"/c/projetos/{project['id']}/peek").text
    assert "Cliente quer o CRM até março." in peek

    # Ligação para a página vira chip na leitura.
    other = client.post("/api/vault/note", json={"folder": "", "title": "Reunião"}).json()["path"]
    body = {"path": other, "text": "Falar de [[Aurora CRM]]"}
    html = client.put("/api/vault/note", json=body).json()["html"]
    assert "record-chip" in html and "Aurora CRM" in html


def test_organize_moves_notes_into_pages(client, tmp_path):
    task = client.post("/api/c/tarefas", json={"title": "Proposta", "notes": "Mandar até sexta."})
    task = task.json()
    assert not (tmp_path / "cofre" / "Tarefas").exists()  # tarefa só tem página com texto

    result = client.post("/api/vault/pages/organize").json()
    assert result["moved"] == 1
    page = (tmp_path / "cofre" / "Tarefas" / "Proposta.md").read_text(encoding="utf-8")
    assert f"gestao: tarefas/{task['id']}" in page and "Mandar até sexta." in page
    saved = next(t for t in client.get("/api/c/tarefas").json() if t["id"] == task["id"])
    assert saved["notes"] == ""

    again = client.post("/api/vault/pages/organize").json()
    assert again == {"created": 0, "moved": 0, "projects": 0, "renamed": 0, "central": 0}


def test_page_for_unknown_record_is_refused(client):
    response = client.post("/api/vault/page", json={"collection": "projetos", "id": "nao-existe"})
    assert response.status_code == 422
