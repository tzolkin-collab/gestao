"""Sub-itens como no Notion: a tabela em árvore, os modos de ver e as subtarefas."""

import re

ROW = re.compile(r'<tr data-id="([^"]+)"(?: data-depth="(\d+)")?')


def _rows(html: str) -> list[tuple[str, int | None]]:
    return [(i, int(d) if d else None) for i, d in ROW.findall(html)]


def _new(client, slug, **data):
    response = client.post(f"/api/c/{slug}", json=data)
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def test_projects_table_nests_children_under_their_parent(client):
    top = _new(client, "projetos", name="Tzolkin 2027")
    loose = _new(client, "projetos", name="Avulso")
    service = _new(client, "projetos", name="Criativos", parent_id=top)
    client_ = _new(client, "projetos", name="Rafael", parent_id=service)

    page = client.get("/c/projetos").text
    # Ordem da visão (por nome), cada filho logo abaixo do pai.
    assert _rows(page) == [(loose, 0), (top, 0), (service, 1), (client_, 2)]
    assert page.count("data-tree-toggle") == 2  # só quem tem filhos ganha a seta
    assert 'data-prop="parent_id" data-default-hidden' in page
    assert 'name="f_parent_id"' not in page  # a árvore substitui o filtro “Dentro de”
    assert "data-row-grip" in page and 'class="child-btn"' in page
    assert f'"parent_id": "{top}"' in page  # o “+” da linha cria dentro dela

    client.cookies.set("subitens_projetos", "lista")
    flat = client.get("/c/projetos").text
    assert [i for i, _ in _rows(flat)] == [loose, service, client_, top]
    assert "data-tree-toggle" not in flat and "selected>Lista corrida" in flat

    client.cookies.set("subitens_projetos", "principais")
    tops = client.get("/c/projetos").text
    assert [i for i, _ in _rows(tops)] == [loose, top]

    client.cookies.set("subitens_projetos", "qualquer-coisa")  # valor estranho: aninhados
    assert _rows(client.get("/c/projetos").text)[2] == (service, 1)


def test_filtered_out_parent_leaves_child_at_the_top(client):
    top = _new(client, "projetos", name="Pai", status="proposta")
    child = _new(client, "projetos", name="Filho", status="ativo", parent_id=top)
    page = client.get("/c/projetos?f_status=ativo").text
    assert _rows(page) == [(child, 0)]


def test_subtasks_nest_inherit_project_and_refuse_cycles(client):
    project = _new(client, "projetos", name="Site")
    task = _new(client, "tarefas", title="Lançar site", project_id=project)
    sub = _new(client, "tarefas", title="Revisar textos", parent_id=task)
    saved = {t["id"]: t for t in client.get("/api/c/tarefas").json()}
    assert saved[sub]["project_id"] == project

    refused = client.patch(f"/api/c/tarefas/{task}", json={"parent_id": sub})
    assert refused.status_code == 422
    assert "subtarefa" in refused.json()["detail"]
    assert client.patch(f"/api/c/tarefas/{task}", json={"parent_id": task}).status_code == 422

    table = client.get("/c/tarefas?view=todas").text
    assert _rows(table) == [(task, 0), (sub, 1)]
    assert "Nova subtarefa" in table

    peek = client.get(f"/c/tarefas/{task}/peek").text
    assert "Subtarefas" in peek and "Revisar textos" in peek and "Nova subtarefa" in peek
    assert f'"project_id": "{project}"' in peek  # a subtarefa nova já nasce no projeto

    # Quadro e lista por prazo não mudam: sub-itens são coisa da tabela.
    board = client.get("/c/tarefas?view=quadro").text
    assert "data-depth" not in board and "data-nest-choice" not in board

    # Tirar de dentro: o pai vazio devolve a tarefa ao primeiro nível.
    assert client.patch(f"/api/c/tarefas/{sub}", json={"parent_id": None}).status_code == 200
    assert _rows(client.get("/c/tarefas?view=todas").text) == [(task, 0), (sub, 0)]


def test_family_totals_are_not_summed_twice(client):
    top = _new(client, "projetos", name="Pai", contract_value_cents="1000")
    _new(client, "projetos", name="Filho", contract_value_cents="200", parent_id=top)
    page = client.get("/c/projetos").text
    sums = page[page.index('class="sums"') :]
    assert "R$ 1.200,00" in sums  # contratado: 1.000 + 200; com subprojetos: só o Pai
    assert "R$ 1.400,00" not in sums


def test_parent_contract_is_the_sum_of_its_subprojects(client):
    top = _new(client, "projetos", name="Mentoria")
    _new(client, "projetos", name="João", contract_value_cents="200", parent_id=top)
    _new(client, "projetos", name="Ana", contract_value_cents="300", parent_id=top)
    page = client.get("/c/projetos").text
    row = page[page.index(f'<tr data-id="{top}"') :]
    cell = row[row.index('data-prop="contract_value_cents"') :][:300]
    assert "R$ 500,00" in cell and 'data-field="contract_value_cents"' not in cell
    sums = page[page.index('class="sums"') :]
    assert "R$ 500,00" in sums and "R$ 1.000,00" not in sums  # o pai não soma em dobro


def test_transactions_total_subtracts_expenses(client):
    _new(client, "lancamentos", description="Cliente", kind="receita", amount_cents="1000")
    _new(client, "lancamentos", description="Contador", kind="despesa", amount_cents="300")
    page = client.get("/c/lancamentos").text
    sums = page[page.index('class="sums"') :]
    assert "Saldo" in sums and "R$ 700,00" in sums and "R$ 1.300,00" not in sums


def test_subcontacts_nest_like_subprojects(client):
    acme = _new(client, "contatos", name="Aurora (empresa)")
    carol = _new(client, "contatos", name="Carol", parent_id=acme)
    page = client.get("/c/contatos").text
    assert _rows(page) == [(acme, 0), (carol, 1)]
    assert "Novo subcontato" in page and f'"parent_id": "{acme}"' in page

    refused = client.patch(f"/api/c/contatos/{acme}", json={"parent_id": carol})
    assert refused.status_code == 422 and "subcontato" in refused.text
    peek = client.get(f"/c/contatos/{acme}/peek").text
    assert "Carol" in peek  # a ficha da empresa lista os subcontatos


def test_nested_table_does_not_reuse_the_notes_tree_class(client):
    # ".tree" é a árvore de arquivos das Notas (display: flex): na tabela, desalinhava
    # o cabeçalho das linhas.
    _new(client, "projetos", name="Pai")
    page = client.get("/c/projetos").text
    assert 'class="db-table db-tree"' in page and 'class="db-table tree"' not in page


def test_columns_follow_the_order_you_dragged(client):
    import re

    def heads():
        html = client.get("/c/contatos").text
        thead = html.split("<thead>")[1].split("</thead>")[0]
        return re.findall(r'<th scope="col" data-prop="([^"]+)"', thead)

    before = heads()
    assert before[0] == "name"
    client.cookies.set("colunas_contatos", "email,nao-existe,role")
    after = heads()
    assert after[0] == "name"  # o título fica sempre na frente
    assert after[1:3] == ["email", "role"]
    assert sorted(after) == sorted(before)  # nenhuma coluna some nem repete


def test_subtask_copies_deadline_project_and_priority(client):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    parent = client.post(
        "/api/c/tarefas",
        json={
            "title": "Finalizar CRM",
            "project_id": project["id"],
            "priority": "alta",
            "due_on": "2026-12-20",
            "due_time": "9h30",
        },
    ).json()
    assert parent["due_time"] == "09:30"  # hora é hora, não texto solto

    # Nasce com o que é da tarefa de cima.
    kid = client.post("/api/c/tarefas", json={"title": "Passo 1", "parent_id": parent["id"]}).json()
    assert (kid["project_id"], kid["priority"], kid["due_on"], kid["due_time"]) == (
        project["id"],
        "alta",
        "2026-12-20",
        "09:30",
    )
    # Uma que já existia, ao entrar na tarefa, recebe o que tinha vazio.
    loose = client.post("/api/c/tarefas", json={"title": "Passo 2", "priority": "baixa"}).json()
    moved = client.patch(f"/api/c/tarefas/{loose['id']}", json={"parent_id": parent["id"]}).json()
    assert moved["priority"] == "baixa" and moved["due_on"] == "2026-12-20"

    # A tarefa de cima muda o prazo: quem estava igual acompanha; quem tinha outro, não.
    other = client.post(
        "/api/c/tarefas",
        json={"title": "Passo 3", "parent_id": parent["id"], "due_on": "2026-12-15"},
    ).json()
    client.patch(
        f"/api/c/tarefas/{parent['id']}", json={"due_on": "2026-12-22", "priority": "media"}
    )
    tasks = {t["id"]: t for t in client.get("/api/c/tarefas").json()}
    assert tasks[kid["id"]]["due_on"] == "2026-12-22" and tasks[kid["id"]]["priority"] == "media"
    assert tasks[other["id"]]["due_on"] == "2026-12-15"
    assert tasks[loose["id"]]["priority"] == "baixa"  # a escolha própria fica


def test_time_field_rejects_nonsense(client):
    task = client.post("/api/c/tarefas", json={"title": "Ligar"}).json()
    bad = client.patch(f"/api/c/tarefas/{task['id']}", json={"due_time": "amanhã"})
    assert bad.status_code == 422 or bad.status_code == 400
    assert (
        client.patch(f"/api/c/tarefas/{task['id']}", json={"due_time": "1415"}).json()["due_time"]
        == "14:15"
    )


def test_board_puts_subtasks_inside_the_parent_card(client):
    parent = client.post("/api/c/tarefas", json={"title": "Finalizar CRM"}).json()
    for title in ("Passo A", "Passo B"):
        client.post("/api/c/tarefas", json={"title": title, "parent_id": parent["id"]})
    page = client.get("/c/tarefas", params={"view": "quadro"}).text
    assert page.count('class="card"') >= 1
    assert 'class="sub-count">0/2<' in page
    # Dentro do cartão, não como cartão solto: o quadro tem um cartão só.
    assert page.count('<article class="card"') == 1
    assert 'class="sub-link" data-open>Passo A<' in page
    assert '<article class="card" draggable="true" tabindex="0" data-id="' + parent["id"] in page


def test_board_shows_a_subtask_in_its_own_column_when_status_differs(client):
    parent = client.post(
        "/api/c/tarefas", json={"title": "Finalizar CRM", "status": "em_andamento"}
    ).json()
    client.post("/api/c/tarefas", json={"title": "Passo A", "parent_id": parent["id"]})
    page = client.get("/c/tarefas", params={"view": "quadro"}).text
    # O passo está "A fazer": é um cartão daquela coluna, com o nome do pai.
    assert page.count('<article class="card"') == 2
    assert 'class="sub-parent">' in page and "Finalizar CRM</span>" in page
    assert 'class="sub-count">0/1<' in page  # o pai continua mostrando o progresso


def test_subtask_has_its_own_icon_and_keeps_its_assignee(client):
    parent = client.post("/api/c/tarefas", json={"title": "Finalizar CRM", "assignee": "eu"}).json()
    step = client.post(
        "/api/c/tarefas", json={"title": "Passo A", "parent_id": parent["id"]}
    ).json()
    assert not step.get("assignee")  # o responsável não é copiado
    from gestao.domain.auto_icons import auto_icon
    from gestao.models import Task

    with client.app.state.db.session() as session:
        assert auto_icon(session.get(Task, step["id"])) == "corner-down-right"
        assert auto_icon(session.get(Task, parent["id"])) is None
