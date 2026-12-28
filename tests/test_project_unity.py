from gestao.services import project_unity


def _company(tmp_path):
    root = tmp_path / "empresa"
    (root / "Interno").mkdir(parents=True)
    site = root / "Projetos" / "site 2027"
    site.mkdir(parents=True)
    (site / "package.json").write_text("{}", encoding="utf-8")
    loja = root / "Projetos" / "cliente" / "loja"
    loja.mkdir(parents=True)
    (loja / "pyproject.toml").write_text("", encoding="utf-8")
    return root


def test_likeness_ignores_filler_words():
    assert project_unity.likeness("Tzolkin 2027", "site 2027") == 1.0
    assert project_unity.likeness("Aurora - Site + CRM", "aurora") == 1.0
    assert project_unity.likeness("Oficina", "educare") == 0.0


def test_code_folders_go_one_level_into_client_folders(tmp_path):
    root = _company(tmp_path)
    names = [f.name for f in project_unity.code_folders(root)]
    assert names == ["loja", "site 2027"]


def test_new_project_is_born_whole_and_check_finds_loose_parts(client, tmp_path, monkeypatch):
    root = _company(tmp_path)
    monkeypatch.setattr(project_unity, "company_root", lambda: root)
    made = client.post(
        "/api/ai/projects/new", json={"name": "Tzolkin 2027", "create_folder": False}
    ).json()
    assert made["notes"].startswith("Projetos/Tzolkin 2027/")
    vault = tmp_path / "cofre"
    (vault / "Planos Tzolkin 2027.md").write_text("Plano do Tzolkin 2027", encoding="utf-8")

    report = client.get("/api/ai/projects/check").json()
    (item,) = report["projects"]
    assert item["missing"] == ["código"]
    actions = {(s["action"], s["path"]) for s in item["suggestions"]}
    assert ("link_code", str(root / "Projetos" / "site 2027")) in actions
    assert ("move_note", "Planos Tzolkin 2027.md") in actions
    assert {c["name"] for c in report["loose_code"]} == {"site 2027", "loja"}

    def unify(**data):
        response = client.post("/api/ai/projects/unify", json=data)
        assert response.status_code == 200, response.text
        return response.json()

    unify(action="link_code", project_id=made["id"], path=str(root / "Projetos" / "site 2027"))
    unify(action="move_note", project_id=made["id"], path="Planos Tzolkin 2027.md")
    assert (vault / "Projetos" / "Tzolkin 2027" / "Planos Tzolkin 2027.md").exists()
    unify(action="create_from_code", path=str(root / "Projetos" / "cliente" / "loja"))

    report = client.get("/api/ai/projects/check").json()
    assert all(not p["missing"] for p in report["projects"])
    assert {p["name"] for p in report["projects"]} == {"Tzolkin 2027", "loja"}
    assert report["loose_code"] == []


def test_loose_notes_folder_gets_a_record(client, tmp_path):
    vault = tmp_path / "cofre"
    (vault / "Projetos" / "Oficina").mkdir(parents=True)
    (vault / "Projetos" / "Oficina" / "ideias.md").write_text("x", encoding="utf-8")
    report = client.get("/api/ai/projects/check").json()
    assert report["loose_bases"] == [{"path": "Projetos/Oficina", "name": "Oficina"}]
    done = client.post(
        "/api/ai/projects/unify", json={"action": "create_from_base", "path": "Projetos/Oficina"}
    ).json()
    report = client.get("/api/ai/projects/check").json()
    assert report["loose_bases"] == []
    (item,) = report["projects"]
    assert item["id"] == done["id"] and item["base"] == "Projetos/Oficina"


def _project(client, name):
    return client.post("/api/ai/projects/new", json={"name": name}).json()


def test_entering_a_project_folder_joins_the_project(client, tmp_path):
    site, app = tmp_path / "site", tmp_path / "app"
    site.mkdir()
    app.mkdir()
    made = _project(client, "Loja")
    client.post(
        "/api/ai/projects/unify",
        json={"action": "link_code", "project_id": made["id"], "path": str(site)},
    )
    client.post(
        "/api/ai/projects/unify",
        json={"action": "link_code", "project_id": made["id"], "path": str(app)},
    )
    (projeto,) = [p for p in client.get("/api/ai/projects").json() if p["id"] == made["id"]]
    assert projeto["folders"] == [str(site.resolve()), str(app.resolve())]

    # Sessão nova numa subpasta da segunda pasta: entra no projeto sozinha.
    (app / "src").mkdir()
    chat = client.post("/api/ai/chats", json={"options": {"cwd": str(app / "src")}}).json()
    assert chat["options"]["project"] == made["id"]


def test_attaching_a_project_keeps_the_folder_and_saves_it(client, tmp_path):
    loose = tmp_path / "rascunho"
    loose.mkdir()
    made = _project(client, "Loja")
    chat = client.post("/api/ai/chats", json={"options": {"cwd": str(loose)}}).json()
    assert chat["options"]["project"] == ""
    saved = client.patch(
        f"/api/ai/chats/{chat['id']}",
        json={"options": {"cwd": str(loose), "project": made["id"]}},
    ).json()
    assert saved["options"]["cwd"] == str(loose.resolve())
    assert saved["settled"] and "rascunho" in saved["settled"][0]
    (projeto,) = [p for p in client.get("/api/ai/projects").json() if p["id"] == made["id"]]
    assert projeto["folder"] == str(loose.resolve())
    listed = {c["id"]: c for c in client.get("/api/ai/chats").json()}
    assert listed[chat["id"]]["project"] == "Loja"


def test_project_without_folder_in_session_goes_to_project_folder(client, tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    made = _project(client, "Loja")
    client.post(
        "/api/ai/projects/unify",
        json={"action": "link_code", "project_id": made["id"], "path": str(site)},
    )
    chat = client.post("/api/ai/chats", json={"options": {"project": made["id"]}}).json()
    assert chat["options"]["cwd"] == str(site.resolve())
    # Uma pasta não pode ser de dois projetos.
    other = _project(client, "Outra")
    refused = client.post(
        "/api/ai/projects/unify",
        json={"action": "link_code", "project_id": other["id"], "path": str(site)},
    )
    assert refused.status_code == 422
    client.post(
        "/api/ai/projects/unify",
        json={"action": "remove_folder", "project_id": made["id"], "path": str(site)},
    )
    (projeto,) = [p for p in client.get("/api/ai/projects").json() if p["id"] == made["id"]]
    assert projeto["folders"] == []


def test_agent_picks_the_project_of_a_new_session(client, tmp_path, monkeypatch):
    from gestao.api import project_unity as route

    loose = tmp_path / "rascunho"
    loose.mkdir()
    made = _project(client, "Tzolkin 2027")
    chat = client.post("/api/ai/chats", json={"options": {"cwd": str(loose)}}).json()

    class Fake:
        app = client.app

    listing = route._pick(Fake, chat["id"], "")
    assert "Tzolkin 2027" in listing and made["id"] in listing
    text = route._pick(Fake, chat["id"], "tzolkin 2027")
    assert text.startswith("Sessão ligada ao projeto Tzolkin 2027")
    saved = client.get(f"/api/ai/chats/{chat['id']}").json()
    assert saved["options"]["project"] == made["id"]
    assert saved["options"]["cwd"] == str(loose.resolve())  # a pasta virou do projeto
    # Sessão que já conversou e já tem projeto: não troca.
    other = _project(client, "Oficina")
    from gestao.services import agents

    store = agents.ChatStore(tmp_path / "cofre")
    data = store.get(chat["id"])
    data["messages"] = [{"role": "user", "text": "oi"}, {"role": "claude", "text": "olá"}]
    store.save(data)
    assert "não troquei" in route._pick(Fake, chat["id"], other["name"])


def test_bridge_answers_in_the_format_the_tool_expects(client):
    from gestao.api import project_unity as route

    class Fake:
        app = client.app

    answer = route.call(Fake, {"action": "pick", "params": {"chat": "x", "project": ""}})
    assert answer["ok"] is True and "texto" in answer["data"]
    assert route.call(Fake, {"action": "check"})["ok"] is True


def test_new_project_refuses_a_name_that_already_exists(client):
    """O formulário do chat não cria um segundo projeto com o mesmo nome."""
    first = client.post("/api/ai/projects/new", json={"name": "Loja Azul"})
    assert first.status_code == 200
    again = client.post("/api/ai/projects/new", json={"name": " loja azul "})
    assert again.status_code == 409 and "Já existe o projeto" in again.json()["detail"]
    names = [p["name"] for p in client.get("/api/ai/projects").json()]
    assert names.count("Loja Azul") == 1
