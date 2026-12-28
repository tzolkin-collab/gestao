from gestao.services import record_pages
from gestao.services.vault import Vault


def _project(client, **fields):
    response = client.post("/api/c/projetos", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


def test_subproject_lives_inside_parent_and_parent_sums_money(client, tmp_path):
    cofre = tmp_path / "cofre"
    top = _project(client, name="Tzolkin 2027")
    service = _project(client, name="Criativos", parent_id=top["id"])
    rafael = _project(
        client, name="Rafael", parent_id=service["id"], contract_value_cents="1200,00"
    )

    # A base de cada subprojeto fica dentro da do pai.
    assert (cofre / "Projetos/Tzolkin 2027/Criativos/Criativos.md").is_file()
    assert (cofre / "Projetos/Tzolkin 2027/Criativos/Rafael/Rafael.md").is_file()
    index = (cofre / "Projetos/Tzolkin 2027/index.md").read_text(encoding="utf-8")
    assert "## Subprojetos" in index and "Criativos/Criativos.md" in index
    assert "Rafael" not in index  # as notas do neto ficam no índice do filho

    rows = {p["id"]: p for p in client.get("/api/c/projetos").json()}
    assert rows[rafael["id"]]["contract_value_cents"] == 120000
    assert rows[top["id"]]["contract_value_cents"] == 0
    from gestao.models import Project

    loaded = client.app.state.db.session().get(Project, top["id"])
    assert loaded.total_contract_cents == 120000 and loaded.total_outstanding_cents == 120000
    assert [p.name for p in loaded.family] == ["Tzolkin 2027", "Criativos", "Rafael"]
    table = client.get("/c/projetos").text
    assert "Com subprojetos" in table and "Dentro de" in table

    # Uma tarefa do neto aparece quando se filtra pelo projeto de cima.
    task = client.post(
        "/api/c/tarefas", json={"title": "Mandar a grade", "project_id": rafael["id"]}
    ).json()
    session = client.app.state.db.session()
    from gestao.domain.collections import COLLECTIONS
    from gestao.services.records import RecordService

    found = RecordService(session).find(COLLECTIONS["tarefas"], filters={"project_id": top["id"]})
    assert [t.id for t in found] == [task["id"]]

    # A ficha do pai lista os subprojetos; o contexto das IAs também.
    peek = client.get(f"/c/projetos/{top['id']}/peek").text
    assert "Subprojetos" in peek and "Criativos" in peek and "Novo subprojeto" in peek
    from datetime import date

    from gestao.services import knowledge

    index = knowledge.Index(tmp_path / "indice.db", session, Vault(cofre))
    text = knowledge.context_text(session, index, "Rafael", date.today())
    assert "Subprojeto de: Tzolkin 2027 › Criativos › Rafael" in text
    text = knowledge.context_text(session, index, "Tzolkin 2027", date.today())
    assert "## Subprojetos (1)" in text and "Com os subprojetos: contratado R$ 1.200,00" in text


def test_project_cannot_go_inside_itself(client):
    top = _project(client, name="Mãe")
    child = _project(client, name="Filha", parent_id=top["id"])
    for parent in (top["id"], child["id"]):
        answer = client.patch(f"/api/c/projetos/{top['id']}", json={"parent_id": parent})
        assert answer.status_code == 422
        assert "dentro dele mesmo" in answer.json()["detail"]


def test_rename_and_new_parent_move_the_base_and_fix_links(client, tmp_path):
    cofre = tmp_path / "cofre"
    old = _project(client, name="Loja")
    other = _project(client, name="Agência")
    note = cofre / "Ideias.md"
    note.write_text("Ver [[Loja]] e [[Loja|a loja]].\n", encoding="utf-8")
    (cofre / "Projetos/Loja/features").mkdir(parents=True, exist_ok=True)
    (cofre / "Projetos/Loja/features/checkout.md").write_text("# Checkout\n", encoding="utf-8")

    client.patch(f"/api/c/projetos/{old['id']}", json={"name": "Loja Nova"})
    assert not (cofre / "Projetos/Loja").exists()
    assert (cofre / "Projetos/Loja Nova/Loja Nova.md").is_file()
    assert (cofre / "Projetos/Loja Nova/features/checkout.md").is_file()  # a base vai junto
    assert note.read_text(encoding="utf-8") == "Ver [[Loja Nova]] e [[Loja Nova|a loja]].\n"
    index = (cofre / "Projetos/Loja Nova/index.md").read_text(encoding="utf-8")
    assert "# Índice · Loja Nova" in index
    log = (cofre / "Projetos/Loja Nova/log.md").read_text(encoding="utf-8")
    assert "`Projetos/Loja` para `Projetos/Loja Nova`" in log

    # Passar a ser subprojeto leva a pasta para dentro do pai.
    client.patch(f"/api/c/projetos/{old['id']}", json={"parent_id": other["id"]})
    assert (cofre / "Projetos/Agência/Loja Nova/features/checkout.md").is_file()
    # E voltar para a raiz traz de volta.
    client.patch(f"/api/c/projetos/{old['id']}", json={"parent_id": None})
    assert (cofre / "Projetos/Loja Nova/Loja Nova.md").is_file()


def test_old_pages_catch_up_and_same_name_is_left_alone(client, tmp_path):
    cofre = tmp_path / "cofre"
    contact = client.post("/api/c/contatos", json={"name": ""}).json()
    assert (cofre / "Contatos/Sem título.md").is_file()
    # Nome dado por um caminho que não avisa o cofre (o caso do "Sem título" do Rafael).
    session = client.app.state.db.session()
    from gestao.models import Contact

    session.get(Contact, contact["id"]).name = "Rafael"
    session.commit()
    vault = Vault(cofre)
    assert record_pages.follow_all(session, vault) == 1
    assert (cofre / "Contatos/Rafael.md").is_file()
    assert record_pages.follow_all(session, vault) == 0  # nada a fazer na segunda vez

    # Dois com o mesmo nome: o segundo fica "Rafael 2" e não é renomeado de novo.
    twin = client.post("/api/c/contatos", json={"name": "Rafael"}).json()
    assert (cofre / "Contatos/Rafael 2.md").is_file()
    assert record_pages.follow(session, vault, "contatos", twin["id"]).endswith("Rafael 2.md")
