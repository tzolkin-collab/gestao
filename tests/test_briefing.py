"""O briefing do dia: alertas por gravidade, o que tem hoje e o que mudou."""

from datetime import date, timedelta

from gestao.services import briefing
from gestao.services.vault import Vault


def _build(client):
    with client.app.state.db.session() as session:
        brief = briefing.build(session, Vault(client.app.state.settings.vault_dir), date.today())
        return brief, briefing.text(brief)


def test_quiet_day_says_so(client):
    brief, text = _build(client)
    assert brief.quiet and "Nada pede atenção hoje" in text


def test_alerts_are_ranked_by_severity(client):
    today = date.today()
    day = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    project = client.post("/api/c/projetos", json={"name": "Aurora", "status": "ativo"}).json()
    client.post("/api/c/projetos", json={"name": "Parado", "status": "ativo"})
    post = lambda **v: client.post("/api/c/tarefas", json=v)  # noqa: E731
    post(title="Urgente", due_on=day(1), priority="alta", project_id=project["id"])
    post(title="Velha", due_on=day(20))
    post(title="Recente", due_on=day(2))
    post(title="De hoje", due_on=today.isoformat())
    brief, text = _build(client)
    levels = [a.level for a in brief.alerts]
    assert levels == sorted(levels, key=["critico", "atencao", "aviso"].index)
    assert brief.count("critico") == 2  # a de prioridade alta e a de mais de uma semana
    by_text = {a.text: a for a in brief.alerts}
    assert any("prioridade alta" in t and by_text[t].detail == ("Urgente",) for t in by_text)
    assert any("há mais de uma semana" in t and "20 dias" in t for t in by_text)
    idle = next(a for a in brief.alerts if "sem nenhuma tarefa aberta" in a.text)
    assert idle.level == "atencao" and idle.detail == ("Parado",)
    assert [str(t) for t in brief.tasks] == ["De hoje"]
    assert "## Crítico (2)" in text and "- Tarefa · De hoje" in text
    assert brief.changed and brief.changed[0].startswith("Você: ")  # o que mudou, por autor


def test_briefing_reaches_home_chat_and_agents(client):
    client.post("/api/c/tarefas", json={"title": "Velha", "due_on": "2020-01-01"})
    home = client.get("/").text
    assert "Hoje pede atenção" in home and "brief-critico" in home
    chat = client.post("/api/ai/chats").json()
    done = client.post(f"/api/ai/chats/{chat['id']}/command", json={"text": "/briefing"}).json()
    assert not done["failed"] and "# Briefing de" in done["reply"] and "Velha" in done["reply"]


def test_deleting_a_record_takes_its_shell_from_the_vault(client):
    """Casca no cofre: página só com o que o app gerou e base sem projeto vão para a
    lixeira do cofre; o que tem texto seu fica."""
    from gestao.services import record_pages

    vault = Vault(client.app.state.settings.vault_dir)
    root = vault.root
    meeting = client.post("/api/c/reunioes", json={"title": "Meet vazio"}).json()
    kept = client.post("/api/c/reunioes", json={"title": "Meet com nota"}).json()
    front = "---\ngestao: reunioes/{}\n---\n\n"
    call = "## Chamada no Meet\n\n- **Quando:** 02/12/2026\n<!-- meet:fim -->\n"
    (root / "Reuniões").mkdir(parents=True, exist_ok=True)
    (root / "Reuniões/Meet vazio.md").write_text(front.format(meeting["id"]) + call, "utf-8")
    (root / "Reuniões/Meet com nota.md").write_text(
        front.format(kept["id"]) + call + "\nDecidimos o preço.\n", "utf-8"
    )
    shell = root / "Projetos/Sem título 2"
    (shell / "raw").mkdir(parents=True)
    for name in ("index.md", "log.md", "tracking.canvas"):
        (shell / name).write_text("gerado", "utf-8")
    project = client.post("/api/c/projetos", json={"name": "Vivo"}).json()
    assert record_pages.shell_folders(vault) == ["Projetos/Sem título 2"]
    client.delete(f"/api/c/reunioes/{meeting['id']}")
    client.delete(f"/api/c/reunioes/{kept['id']}")
    assert not (root / "Reuniões/Meet vazio.md").exists()
    assert (root / "Reuniões/Meet com nota.md").exists()  # tem texto seu
    assert not shell.exists()
    assert list((root / ".lixeira").rglob("Sem título 2/index.md"))  # nada apagado de vez
    index = record_pages.page_index(vault)
    assert record_pages.project_folder(vault, project["id"], index)  # a base viva fica
