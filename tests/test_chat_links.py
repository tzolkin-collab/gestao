"""O chat fala a língua da Gestão: [[referências]] que o agente recebe resolvidas e
comandos do usuário que rodam na hora, pelas mesmas funções das ferramentas."""

from gestao.services import agents, chat_links


def _project(client, name="Aurora"):
    return client.post("/api/c/projetos", json={"name": name}).json()


def _run(client, chat, text):
    return client.post(f"/api/ai/chats/{chat['id']}/command", json={"text": text})


def test_commands_are_listed_for_the_composer(client):
    names = [c["name"] for c in client.get("/api/ai/commands").json()]
    assert {"tarefa", "concluir", "buscar", "panorama", "desfazer", "ajuda"} <= set(names)


def test_task_command_creates_links_and_stays_in_the_chat(client):
    _project(client)
    chat = client.post("/api/ai/chats").json()
    done = _run(client, chat, "/tarefa Enviar a proposta [[Aurora]] até 2026-12-20").json()
    assert not done["failed"] and "Tarefa criada" in done["reply"]
    project = client.get("/api/c/projetos").json()[0]
    task = client.get("/api/c/tarefas").json()[0]
    assert task["title"] == "Enviar a proposta"
    assert task["due_on"] == "2026-12-20" and task["project_id"] == project["id"]
    # Fica na conversa, e o agente lê como comando já executado (não como pedido).
    saved = client.get(f"/api/ai/chats/{chat['id']}").json()
    assert saved["messages"][-1]["auto"] == "gestao"
    assert "Gestão (comando do usuário, já executado" in agents.transcript(saved)
    # Concluir pelo título e desfazer pelo número.
    assert "Tarefa concluída" in _run(client, chat, "/concluir Enviar a proposta").json()["reply"]
    seq = _run(client, chat, "/linha 1").json()
    assert not seq["failed"]


def test_read_commands_and_errors(client):
    _project(client)
    chat = client.post("/api/ai/chats").json()
    assert "Aurora" in _run(client, chat, "/listar projetos").json()["reply"]
    assert "/tarefa" in _run(client, chat, "/ajuda").json()["reply"]
    # Erro de digitação não entra na conversa e diz como escrever.
    before = len(client.get(f"/api/ai/chats/{chat['id']}").json()["messages"])
    wrong = _run(client, chat, "/tarefa").json()
    assert wrong["failed"] and "título" in wrong["reply"]
    assert _run(client, chat, "/xyz").json()["failed"]
    assert len(client.get(f"/api/ai/chats/{chat['id']}").json()["messages"]) == before
    assert _run(client, chat, "sem barra").status_code == 422


def test_references_tell_the_agent_what_each_link_is(client):
    project = _project(client)
    with client.app.state.db.session() as session:
        from gestao.services.vault import Vault

        vault = Vault(client.app.state.settings.vault_dir)
        lines = chat_links.references(session, vault, "veja [[Aurora]] e [[Não existe]]")
    assert f"projetos:{project['id']}" in lines[0]
    assert "não existe" in lines[1]
    chat = {"messages": [{"role": "user", "text": "veja [[Aurora]]", "refs": lines}]}
    assert f"projetos:{project['id']}" in agents.transcript(chat)
