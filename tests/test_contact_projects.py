"""Um contato em vários projetos, e a coluna Empresa fora da tabela."""

import re
import sqlite3

from gestao.db import Database


def _ids(html):
    return re.findall(r'<tr data-id="([^"]+)"', html)


def _projects(client, contact_id):
    found = {c["id"]: c for c in client.get("/api/c/contatos").json()}
    return found[contact_id]["project_ids"]


def _new(client, slug, **data):
    response = client.post(f"/api/c/{slug}", json=data)
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def test_contact_belongs_to_many_projects(client):
    site = _new(client, "projetos", name="Aurora - Site")
    office = _new(client, "projetos", name="Aurora - Home Office")
    sub = _new(client, "projetos", name="Fase 2", parent_id=site)
    carol = _new(client, "contatos", name="Carol", project_ids=[site, office])
    other = _new(client, "contatos", name="Outra pessoa", project_ids=[sub])

    page = client.get("/c/contatos").text
    assert "Aurora - Site" in page and "Aurora - Home Office" in page
    assert ">Empresa<" not in page  # a empresa agora é o contato pai

    # Filtrar por projeto acha quem está nele (e nos subprojetos dele).
    assert _ids(client.get(f"/c/contatos?f_project_ids={office}").text) == [carol]
    assert set(_ids(client.get(f"/c/contatos?f_project_ids={site}").text)) == {carol, other}

    # A ficha de cada projeto lista a Carol; um contato novo dali entra no projeto.
    peek = client.get(f"/c/projetos/{office}/peek").text
    assert "Carol" in peek and f'"project_ids": ["{office}"]' in peek

    # Tirar um projeto, e recusar um que não existe.
    assert (
        client.patch(f"/api/c/contatos/{carol}", json={"project_ids": [office]}).status_code == 200
    )
    assert _ids(client.get(f"/c/contatos?f_project_ids={site}").text) == [other]
    bad = client.patch(f"/api/c/contatos/{carol}", json={"project_ids": ["nao-existe"]})
    assert bad.status_code == 422

    # O subcontato entra nos mesmos projetos do pai.
    assert f'"project_ids": ["{office}"]' in client.get("/c/contatos").text


def test_old_single_project_moves_into_the_list(tmp_path):
    from gestao.models import Contact, Project

    path = tmp_path / "antigo.db"
    database = Database(f"sqlite:///{path.as_posix()}")
    database.create_schema()
    with database.session() as session:
        project = Project(name="X")
        session.add(project)
        session.flush()
        session.add(Contact(name="Carol", project_id=project.id, project_ids=None))
        session.commit()
        pid = project.id
    Database(f"sqlite:///{path.as_posix()}").create_schema()  # abrir de novo migra
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT project_ids, project_id FROM contacts").fetchone()
        assert row == (f'["{pid}"]', None)  # o antigo some: tirar todos não o traz de volta


def test_gallery_lists_images_already_in_the_app(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    first = client.post("/api/media", files={"file": ("Logo Aurora.png", png, "image/png")})
    second = client.post("/api/media", files={"file": ("foto carol.png", png, "image/png")})
    assert first.status_code == second.status_code == 201

    images = client.get("/api/media").json()
    urls = [i["url"] for i in images]
    assert first.json()["url"] in urls and second.json()["url"] in urls
    assert {i["name"] for i in images} >= {"logo aurora", "foto carol"}


def test_project_contacts_column_is_the_same_list_seen_from_the_other_side(client):
    site = _new(client, "projetos", name="Site")
    carol = _new(client, "contatos", name="Carol")
    joao = _new(client, "contatos", name="João", project_ids=[site])

    # No projeto, a coluna Contatos já mostra o João, que foi ligado pelo contato.
    assert ">João<" in client.get(f"/c/projetos/{site}/peek").text

    # Marcar a Carol pelo projeto liga a Carol ao projeto (e tirar o João o desliga).
    response = client.patch(f"/api/c/projetos/{site}", json={"contact_ids": [carol]})
    assert response.status_code == 200, response.text
    assert _projects(client, carol) == [site]
    assert _projects(client, joao) == []

    # Um projeto novo já criado com contatos.
    novo = _new(client, "projetos", name="Novo", contact_ids=[carol])
    assert set(_projects(client, carol)) == {site, novo}

    # Filtrar projetos por contato mostra os projetos daquela pessoa.
    assert set(_ids(client.get(f"/c/projetos?view=todos&f_contact_ids={carol}").text)) >= {
        site,
        novo,
    }
    assert client.get("/c/projetos?sort=contact_ids").status_code == 200


def test_filters_can_pick_the_empty_ones(client):
    site = _new(client, "projetos", name="Site")
    _new(client, "projetos", name="Sozinho")
    carol = _new(client, "contatos", name="Carol", project_ids=[site], role="Cliente")
    solto = _new(client, "contatos", name="Solto")

    page = client.get("/c/contatos").text
    assert '<option value="_vazio"' in page and "Sem projetos" in page

    assert _ids(client.get("/c/contatos?f_project_ids=_vazio").text) == [solto]
    assert set(_ids(client.get("/c/contatos?f_tags=_vazio").text)) == {carol, solto}
    names = client.get("/c/projetos?view=todos&f_contact_ids=_vazio").text
    assert "Sozinho" in names and ">Site<" not in names
    # Um campo de texto também: "sem papel".
    picks = client.get("/c/contatos?f_project_ids=_vazio").text
    assert 'value="_vazio" selected' in picks
