"""Linha do tempo, barra lateral das notas, grafo por coleção e anexos do chat."""

from datetime import date

from gestao.services import agent_prompts, agents, attachments, note_side, timeline
from gestao.services.vault import Vault


def test_timeline_diary_log_and_canvas(client, tmp_path):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    task = client.post(
        "/api/c/tarefas", json={"title": "Proposta", "project_id": project["id"]}
    ).json()
    client.patch(f"/api/c/tarefas/{task['id']}", json={"status": "concluida"})

    data = client.get("/api/timeline?dias=3").json()
    today = next(d for d in data["days"] if d["today"])
    texts = [e["text"] for e in today["events"]]
    assert any("Proposta → Concluída" in t for t in texts)
    assert any(n["collection"] == "projetos" for n in data["nodes"])

    vault = Vault(tmp_path / "cofre")
    with client.app.state.db.session() as session:
        first = timeline.sync(session, vault)
        again = timeline.sync(session, vault)
    assert first["events"] and not again["events"]  # nada é escrito duas vezes
    diary = (vault.root / "Diário" / f"{date.today().isoformat()}.md").read_text(encoding="utf-8")
    assert "[TAREFA] Proposta → Concluída" in diary and "[[Aurora]]" in diary
    log = (vault.root / "Projetos" / "Aurora" / "log.md").read_text(encoding="utf-8")
    assert "tarefas | Proposta → Concluída" in log
    assert (vault.root / "Projetos" / "Aurora" / "tracking.canvas").exists()

    saved = client.post("/api/timeline/canvas", json={"dias": 7}).json()
    assert saved["path"] == "Linha do tempo.canvas"
    assert client.get("/linha-do-tempo").status_code == 200


def test_note_side_outline_links_gestao_and_authorship(client, tmp_path):
    client.post("/api/c/projetos", json={"name": "Aurora"})
    path = client.post("/api/vault/note", json={"folder": "", "title": "Plano"}).json()["path"]
    text = "# Plano\n\n## Fase 1\n\n```\n# não é título\n```\n\nVer [[Aurora]] e [[Nada]]"
    client.put("/api/vault/note", json={"path": path, "text": text})

    side = client.get(f"/api/vault/side?path={path}").json()
    assert [h["text"] for h in side["outline"]] == ["Plano", "Fase 1"]
    assert [o["title"] for o in side["outgoing"]] == ["Aurora"]
    assert side["missing"] == ["Nada"]
    assert side["gestao"][0]["title"] == "Aurora"
    assert side["authorship"]["who"] == "Editado aqui no app"

    (tmp_path / "cofre" / path).write_text("# Plano\n\nmudado por fora", encoding="utf-8")
    import os

    os.utime(tmp_path / "cofre" / path, ns=(1, 10**18))
    assert note_side.authorship(Vault(tmp_path / "cofre"), path)["kind"] == "outside"


def test_graph_groups_by_collection(client):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    client.post("/api/c/reunioes", json={"title": "Alinhamento", "project_id": project["id"]})
    nodes = {n["title"]: n for n in client.get("/api/vault/graph").json()["nodes"]}
    assert nodes["Aurora"]["group"] == "projetos"
    assert nodes["Alinhamento"]["group"] == "reunioes"
    assert "index" not in nodes and "log" not in nodes
    edges = client.get("/api/vault/graph").json()["edges"]
    assert any(e.get("relation") for e in edges)  # reunião → projeto, vindo da Gestão


def test_chat_attachments_are_saved_and_reach_the_prompt(client, tmp_path):
    files = [
        ("files", ("print.png", b"\x89PNG fake", "image/png")),
        ("files", ("a.ogg", b"x", "audio/ogg")),
    ]
    saved = client.post("/api/ai/attachments", files=files).json()
    assert [s["kind"] for s in saved] == ["image", "audio"]
    assert saved[0]["path"].startswith("Anexos/")
    assert (
        client.get(f"/api/ai/attachments/file?path={saved[0]['path']}").content == b"\x89PNG fake"
    )
    assert client.get("/api/ai/attachments/file?path=AGENTS.md").status_code == 404

    vault = tmp_path / "cofre"
    items = attachments.clean(vault, saved + [{"path": "../fora.txt"}])
    assert len(items) == 2
    chat = {"messages": [{"role": "user", "text": "olha", "attachments": items}], "options": {}}
    prompt = agent_prompts._prompt(
        chat, agents.Agent("claude", "Claude Code", "x"), [], vault, vault
    )
    assert str((vault / saved[0]["path"]).resolve()) in prompt
    assert "não consegue ouvir" in prompt
