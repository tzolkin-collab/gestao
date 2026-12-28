"""Base por projeto: a pasta do projeto no cofre e a base que mora junto do código."""

import re
import shutil

import pytest

from gestao.mcp_server import Gestao
from gestao.services.knowledge import KnowledgeError


def _tool(client, tmp_path, name, **args):
    """Chama uma ferramenta do MCP sobre o mesmo banco (em memória) do aplicativo."""
    gestao = Gestao(client.app.state.settings, index_path=tmp_path / "indice.db")
    gestao.db = client.app.state.db
    return gestao.call(name, args)


def test_project_is_a_folder_and_its_records_live_inside(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    cofre = tmp_path / "cofre"
    assert (cofre / "Projetos" / "Aurora" / "Aurora.md").exists()

    # Reunião do projeto nasce na pasta dele; a sem projeto, na pasta central.
    inside = client.post(
        "/api/c/reunioes", json={"title": "Alinhamento", "project_id": project["id"]}
    ).json()
    client.post("/api/c/reunioes", json={"title": "Geral"})
    assert (cofre / "Projetos" / "Aurora" / "Reuniões" / "Alinhamento.md").exists()
    assert (cofre / "Reuniões" / "Geral.md").exists()

    # Tarefa do projeto: a página vai para a pasta do projeto quando é aberta.
    task = client.post("/api/c/tarefas", json={"title": "Proposta", "project_id": project["id"]})
    page = {"collection": "tarefas", "id": task.json()["id"]}
    path = client.post("/api/vault/page", json=page).json()["path"]
    assert path == "Projetos/Aurora/Tarefas/Proposta.md"

    # [[Aurora]] continua ligando para a página do projeto.
    note = client.post("/api/vault/note", json={"folder": "", "title": "Solta"}).json()["path"]
    html = client.put("/api/vault/note", json={"path": note, "text": "Ver [[Aurora]]"}).json()
    assert 'data-note="Projetos/Aurora/Aurora.md"' in html["html"]
    assert inside["project_id"] == project["id"]


def test_note_in_project_folder_inherits_the_project(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Oficina"}).json()
    client.post("/api/c/tarefas", json={"title": "Roteiro", "project_id": project["id"]})
    made = client.post("/api/vault/note", json={"folder": "Projetos/Oficina", "title": "Ideias"})
    path = made.json()["path"]

    # Caixa numa nota solta da pasta: a tarefa já nasce no projeto.
    saved = client.put("/api/vault/note", json={"path": path, "text": "- [ ] Gravar piloto"}).json()
    task_id = re.search(r"\^t-([0-9a-f-]{36})", saved["markers"][0]["suffix"])[1]
    task = next(t for t in client.get("/api/c/tarefas").json() if t["id"] == task_id)
    assert task["project_id"] == project["id"]

    # E `projeto:este` funciona nela.
    body = {"query": "tarefas abertas projeto:este", "path": path}
    html = client.post("/api/vault/block", json=body).json()["html"]
    assert "Roteiro" in html and "Gravar piloto" in html

    context = _tool(client, tmp_path, "contexto", nome="Oficina")
    assert "Base do projeto no cofre" in context and "Projetos/Oficina/Ideias.md" in context


def test_organize_turns_flat_pages_into_project_folders(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Antigo"}).json()
    meeting = client.post(
        "/api/c/reunioes", json={"title": "Kickoff", "project_id": project["id"]}
    ).json()
    cofre = tmp_path / "cofre"
    # Volta ao formato antigo: páginas soltas nas pastas das coleções.
    folder = cofre / "Projetos" / "Antigo"
    (folder / "Antigo.md").rename(cofre / "Projetos" / "Antigo.md")
    (cofre / "Reuniões").mkdir(exist_ok=True)
    (folder / "Reuniões" / "Kickoff.md").rename(cofre / "Reuniões" / "Kickoff.md")
    shutil.rmtree(folder)

    result = client.post("/api/vault/pages/organize").json()
    assert result["projects"] == 2 and result["central"] == 2
    assert (folder / "Antigo.md").read_text(encoding="utf-8").startswith("---\ngestao: projetos/")
    assert (folder / "Reuniões" / "Kickoff.md").exists()
    assert (cofre / "Empresa" / "Empresa.md").exists() and (cofre / "Fontes").exists()
    # A pasta do projeto ganhou a estrutura da base Karpathy.
    for name in ("raw", "decisions", "features", "architecture", "outputs"):
        assert (folder / name).is_dir(), name
    index = (folder / "index.md").read_text(encoding="utf-8")
    assert (
        "[Kickoff](Reuni%C3%B5es/Kickoff.md)" in index or "[Kickoff](Reuniões/Kickoff.md)" in index
    )
    assert (folder / "log.md").read_text(encoding="utf-8").startswith("# Log · Antigo")
    assert meeting["project_id"] == project["id"]

    again = client.post("/api/vault/pages/organize").json()
    assert again["projects"] == 0 and again["central"] == 0


def test_code_knowledge_base_reaches_the_agents(client, tmp_path):
    code = tmp_path / "codigo" / "aurora"
    wiki = code / "knowledge-base" / "wiki"
    (wiki / "features").mkdir(parents=True)
    (wiki / "overview.md").write_text("# Aurora\nCRM e site da Carol.", encoding="utf-8")
    (wiki / "features" / "funil.md").write_text(
        "# Funil\nO funil usa etapas com requisitos zarabatana.", encoding="utf-8"
    )
    (code / "knowledge-base" / "raw").mkdir()
    (code / "knowledge-base" / "raw" / "bruto.md").write_text("fora", encoding="utf-8")

    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    client.patch(f"/api/c/projetos/{project['id']}", json={"folder": str(code)})

    context = _tool(client, tmp_path, "contexto", nome="Aurora")
    assert "Base de conhecimento do código" in context and "CRM e site da Carol." in context
    assert "features/funil.md" in context

    found = _tool(client, tmp_path, "buscar", texto="zarabatana")
    assert "Funil" in found and "Base do código · Aurora" in found

    page = _tool(client, tmp_path, "ver_nota", caminho=str(wiki / "features" / "funil.md"))
    assert "requisitos zarabatana" in page
    # Só páginas de dentro de uma base de projeto são lidas por esse caminho.
    outside = tmp_path / "segredo.md"
    outside.write_text("não é da base", encoding="utf-8")
    with pytest.raises(KnowledgeError):
        _tool(client, tmp_path, "ver_nota", caminho=str(outside))
