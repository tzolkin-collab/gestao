from gestao.services import agent_defaults


def test_global_mode_applies_to_every_chat_but_plan(tmp_path):
    assert agent_defaults.effective({"mode": "edit"}, tmp_path) == {"mode": "edit"}
    agent_defaults.save(tmp_path, "auto")
    assert agent_defaults.effective({"mode": ""}, tmp_path)["mode"] == "auto"
    assert agent_defaults.effective({"mode": "edit"}, tmp_path)["mode"] == "auto"
    assert agent_defaults.effective({"mode": "plan"}, tmp_path)["mode"] == "plan"
    agent_defaults.save(tmp_path, "")
    assert agent_defaults.effective({"mode": "edit"}, tmp_path)["mode"] == "edit"


def test_only_the_app_screen_changes_the_permissions(client):
    assert client.get("/api/ai/permissoes").json()["mode"] == ""
    assert client.put("/api/ai/permissoes", json={"mode": "auto"}).status_code == 403
    sent = client.put(
        "/api/ai/permissoes", json={"mode": "auto"}, headers={"origin": "http://testserver"}
    )
    assert sent.status_code == 200 and sent.json()["mode"] == "auto"
    bad = client.put(
        "/api/ai/permissoes", json={"mode": "tudo"}, headers={"origin": "http://testserver"}
    )
    assert bad.status_code == 422
