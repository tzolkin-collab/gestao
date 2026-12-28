"""O seletor de relação e de opção cria e edita de onde a pessoa estiver: a ficha diz ao
menu qual coleção fica do outro lado, e as rotas de sempre fazem o resto."""


def test_relation_fields_tell_the_menu_what_to_create(client):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    html = client.get(f"/c/projetos/{project['id']}/peek").text
    assert 'data-target="contatos"' in html and 'data-target-title="name"' in html
    assert 'data-target-label="contato"' in html
    contact = client.post("/api/c/contatos", json={"name": "Carol"}).json()
    html = client.get(f"/c/contatos/{contact['id']}/peek").text
    assert 'data-target="projetos"' in html and 'data-target-label="projeto"' in html
    task = client.post("/api/c/tarefas", json={"title": "Enviar"}).json()
    assert 'data-target="projetos"' in client.get(f"/c/tarefas/{task['id']}/peek").text


def test_created_from_the_menu_gets_linked_both_ways(client):
    """O que o menu faz ao criar: POST na coleção do outro lado e PATCH no campo."""
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    contact = client.post("/api/c/contatos", json={"name": "Novo contato"}).json()
    client.patch(f"/api/c/projetos/{project['id']}", json={"contact_ids": [contact["id"]]})
    assert "Aurora" in client.get(f"/c/contatos/{contact['id']}/peek").text
    other = client.post("/api/c/projetos", json={"name": "Site novo"}).json()
    both = [project["id"], other["id"]]
    client.patch(f"/api/c/contatos/{contact['id']}", json={"project_ids": both})
    assert "Novo contato" in client.get(f"/c/projetos/{other['id']}/peek").text


def test_catalog_fields_carry_the_catalog_and_options_can_be_edited(client):
    entry = client.post("/api/c/lancamentos", json={"description": "Hospedagem"}).json()
    assert 'data-catalog="categorias"' in client.get(f"/c/lancamentos/{entry['id']}/peek").text
    option = client.get("/api/catalogs").json()
    choice = next(c for c in option if c["name"] == "categorias")["options"][0]
    done = client.patch(f"/api/choices/{choice['id']}", json={"label": "Infra", "color": "green"})
    assert done.json()["label"] == "Infra" and done.json()["color"] == "green"
