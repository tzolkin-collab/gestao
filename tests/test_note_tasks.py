import re

from gestao.services import live_blocks, note_tasks

MARK = re.compile(r"\^t-([0-9a-f-]{36})")


def _task(client, task_id):
    return next(t for t in client.get("/api/c/tarefas").json() if t["id"] == task_id)


def _tasks(client):
    return client.get("/api/c/tarefas").json()


def test_task_lines_skip_code_and_clean_links():
    body = "- [ ] Ligar para [[Carol|a Carol]]\n```\n- [ ] não é tarefa\n```\n* [x] Feita"
    lines = list(note_tasks.task_lines(body))
    assert [(line.number, line.checked) for line in lines] == [(0, False), (4, True)]
    assert note_tasks.plain(lines[0].text) == "Ligar para a Carol"
    assert not note_tasks.applies("AGENTS.md") and note_tasks.applies("Diário/hoje.md")


def test_checkbox_becomes_task_and_syncs_both_ways(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    path = "Projetos/Aurora/Aurora.md"
    before = len(_tasks(client))

    # Linha em edição (cursor nela) ainda não vira tarefa.
    text = "Plano:\n- [ ] Mandar proposta"
    saved = client.put("/api/vault/note", json={"path": path, "text": text, "editing": 1}).json()
    assert saved["markers"] == [] and len(_tasks(client)) == before

    saved = client.put("/api/vault/note", json={"path": path, "text": text}).json()
    assert len(saved["markers"]) == 1
    task_id = MARK.search(saved["markers"][0]["suffix"])[1]
    task = _task(client, task_id)
    assert task["title"] == "Mandar proposta" and task["status"] == "a_fazer"
    assert task["project_id"] == project["id"]  # nasceu na página do projeto
    on_disk = (tmp_path / "cofre" / path).read_text(encoding="utf-8")
    assert f"- [ ] Mandar proposta ^t-{task_id}" in on_disk
    assert on_disk.startswith("---\ngestao: projetos/")  # o topo continua lá

    # Marcar e renomear na nota vai para a Gestão (sem criar outra tarefa).
    done = f"Plano:\n- [x] Mandar proposta revisada ^t-{task_id}"
    assert client.put("/api/vault/note", json={"path": path, "text": done}).json()["markers"] == []
    task = _task(client, task_id)
    assert task["status"] == "concluida" and task["title"] == "Mandar proposta revisada"
    assert len(_tasks(client)) == before + 1

    # Reaberta e renomeada na Gestão: a nota acompanha ao abrir.
    client.patch(f"/api/c/tarefas/{task_id}", json={"status": "a_fazer", "title": "Proposta v2"})
    note = client.get("/api/vault/note", params={"path": path}).json()
    assert f"- [ ] Proposta v2 ^t-{task_id}" in note["text"]
    assert 'class="task-ref"' in note["html"] and "^t-" not in note["html"]


def test_lost_marker_is_reattached_instead_of_duplicating(client):
    path = client.post("/api/vault/note", json={"folder": "", "title": "Hoje"}).json()["path"]
    first = client.put("/api/vault/note", json={"path": path, "text": "- [ ] Pagar boleto"}).json()
    task_id = MARK.search(first["markers"][0]["suffix"])[1]
    count = len(_tasks(client))

    # O editor mandou o texto sem a marca (desfazer): a mesma tarefa volta para a linha.
    again = client.put("/api/vault/note", json={"path": path, "text": "- [ ] Pagar boleto"}).json()
    assert again["markers"][0]["suffix"] == f" ^t-{task_id}"
    assert len(_tasks(client)) == count


def test_agent_instruction_files_are_left_alone(client):
    text = "- [ ] exemplo de caixa"
    saved = client.put("/api/vault/note", json={"path": "AGENTS.md", "text": text}).json()
    assert saved["markers"] == []


def test_live_block_query_and_errors(client):
    project = client.post("/api/c/projetos", json={"name": "Oficina"}).json()
    client.post("/api/c/tarefas", json={"title": "Roteiro", "project_id": project["id"]})
    client.post("/api/c/tarefas", json={"title": "Antiga", "status": "concluida"})

    query = live_blocks.parse('tarefas abertas projeto:Oficina limite:5 status:"a fazer"')
    assert query.open_only and query.limit == 5 and query.filters == {"status": "a_fazer"}

    html = client.post("/api/vault/block", json={"query": "tarefas abertas"}).json()["html"]
    assert "Roteiro" in html and "Antiga" not in html and "data-gb-toggle" in html

    page = "Projetos/Oficina/Oficina.md"
    body = {"query": "tarefas projeto:este", "path": page}
    html = client.post("/api/vault/block", json=body).json()["html"]
    assert "Roteiro" in html and "Antiga" not in html

    for bad in (
        "",
        "planetas",
        "tarefas cor:azul",
        "tarefas status:talvez",
        "tarefas projeto:este",
    ):
        html = client.post("/api/vault/block", json={"query": bad}).json()["html"]
        assert "gb-error" in html, bad


def test_checkboxes_on_a_task_page_become_its_subtasks(client, tmp_path):
    parent = client.post("/api/c/tarefas", json={"title": "Finalizar CRM"}).json()
    path = "Tarefas/Finalizar CRM.md"
    page = tmp_path / "cofre" / path
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"---\ngestao: tarefas/{parent['id']}\n---\n\n", encoding="utf-8")

    # Caixa na página da tarefa é subtarefa dela; a recuada é subtarefa da de cima. O
    # título sai sem a marcação do Markdown.
    text = "- [ ] **Passo 1:** Incluir `ORIGINS` na Vercel\n  - [ ] Conferir o _deploy_"
    saved = client.put("/api/vault/note", json={"path": path, "text": text}).json()
    step, check = (MARK.search(m["suffix"])[1] for m in saved["markers"])
    assert _task(client, step)["parent_id"] == parent["id"]
    assert _task(client, step)["title"] == "Passo 1: Incluir ORIGINS na Vercel"
    assert _task(client, check)["parent_id"] == step
    assert _task(client, check)["title"] == "Conferir o deploy"


def test_opening_the_page_fixes_loose_subtasks(client, tmp_path):
    # Como estavam no banco: caixas da página da tarefa criadas soltas e com **.
    parent = client.post("/api/c/tarefas", json={"title": "Finalizar CRM"}).json()
    loose = client.post("/api/c/tarefas", json={"title": "**Passo 7:** Corrigir"}).json()
    path = "Tarefas/Finalizar CRM.md"
    page = tmp_path / "cofre" / path
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        f"---\ngestao: tarefas/{parent['id']}\n---\n\n"
        f"- [ ] **Passo 7:** Corrigir ^t-{loose['id']}\n",
        encoding="utf-8",
    )
    client.get("/api/vault/note", params={"path": path})
    task = _task(client, loose["id"])
    assert task["parent_id"] == parent["id"] and task["title"] == "Passo 7: Corrigir"
    # A linha da nota continua com a marcação que a pessoa escreveu.
    assert "**Passo 7:** Corrigir" in page.read_text(encoding="utf-8")


def test_missing_indexes_are_created_on_an_old_database(tmp_path):
    import sqlite3

    from gestao.db import Database

    url = f"sqlite:///{tmp_path / 'velho.db'}"
    Database(url).create_schema()
    con = sqlite3.connect(tmp_path / "velho.db")
    con.execute("DROP INDEX ix_tasks_parent_id")
    con.commit()
    Database(url).create_schema()
    names = {r[0] for r in con.execute("select name from sqlite_master where type='index'")}
    assert {"ix_tasks_parent_id", "ix_tasks_project_id", "ix_tasks_deleted_at"} <= names
