import json

from gestao.services import agents


def _chat_file(tmp_path, chat_id):
    return tmp_path / "cofre" / "Chats" / ".dados" / f"{chat_id}.json"


def test_sub_session_lives_under_the_mother_and_does_not_report(client, tmp_path):
    mother = client.post("/api/ai/chats", json={"options": {"cwd": str(tmp_path)}}).json()
    kid = client.post("/api/ai/chats", json={"parent": mother["id"]}).json()
    assert kid["parent"] == mother["id"] and kid["manual"] is True
    assert kid["options"]["cwd"] == str(tmp_path)  # herda a pasta da mãe
    assert kid["title"].startswith("Sub-sessão de")
    listed = {c["id"]: c for c in client.get("/api/ai/chats").json()}
    assert listed[kid["id"]]["parent"] == mother["id"] and listed[kid["id"]]["manual"]
    assert not listed[mother["id"]]["manual"]
    assert client.post("/api/ai/chats", json={"parent": "nao-existe"}).status_code == 404


def test_session_notes_list_what_the_agents_touched(client, tmp_path):
    chat = client.post("/api/ai/chats", json={}).json()
    vault = tmp_path / "cofre"
    (vault / "Ideias").mkdir(parents=True)
    (vault / "Ideias" / "Loja.md").write_text("# Loja\n", encoding="utf-8")
    (vault / "Com Espaço").mkdir()
    (vault / "Com Espaço" / "log.md").write_text("x", encoding="utf-8")
    (vault / "CLAUDE.md").write_text("x", encoding="utf-8")
    data = json.loads(_chat_file(tmp_path, chat["id"]).read_text(encoding="utf-8"))
    data["messages"] = [
        {"role": "user", "text": "oi"},
        {
            "role": "claude",
            "text": "feito",
            "steps": [
                {"name": "Read", "detail": str(vault / "Ideias" / "Loja.md")},
                {"name": "Read", "detail": str(vault / "Ideias" / "Sumiu.md")},
                {"name": "Bash", "detail": "cat C:/fora/do/cofre.md"},
                {"name": "Bash", "detail": f'tail -3 "{vault / "Com Espaço" / "log.md"}"'},
                {"name": "Read", "detail": str(vault / "CLAUDE.md")},
            ],
        },
    ]
    _chat_file(tmp_path, chat["id"]).write_text(json.dumps(data), encoding="utf-8")
    notes = client.get(f"/api/ai/chats/{chat['id']}/notes").json()
    assert notes["touched"] == [
        {"path": "Ideias/Loja.md", "title": "Loja"},
        {"path": "Com Espaço/log.md", "title": "log"},
    ]
    assert notes["base"] == "" and notes["notes"] == []
    assert notes["vault"] == str(vault.resolve())


def test_delete_moves_the_session_to_the_trash(client, tmp_path):
    chat = client.post("/api/ai/chats", json={}).json()
    assert client.delete(f"/api/ai/chats/{chat['id']}").json() == {"ok": True}
    assert not _chat_file(tmp_path, chat["id"]).exists()
    assert (tmp_path / "cofre" / ".lixeira" / "chats" / f"{chat['id']}.json").exists()
    assert chat["id"] not in {c["id"] for c in client.get("/api/ai/chats").json()}


def test_chat_note_finds_the_markdown(tmp_path):
    (tmp_path / "Chats").mkdir()
    (tmp_path / "Chats" / "2026-12-09 Teste abcdef12.md").write_text("x", encoding="utf-8")
    assert agents.chat_note(tmp_path, "abcdef12ffff").name.endswith("abcdef12.md")
    assert agents.chat_note(tmp_path, "00000000") is None


def test_sidebar_groups_by_project_then_folder_then_general(client, tmp_path):
    loose = tmp_path / "solta"
    loose.mkdir()
    client.post("/api/ai/chats", json={"options": {"cwd": str(loose)}})
    client.post("/api/ai/chats", json={})
    listed = client.get("/api/ai/chats").json()
    assert {(c["project"], c["group"]) for c in listed} == {
        ("solta", f"pasta:{loose}"),
        ("Geral", ""),
    }
