"""Pacotes do Marketplace: propor, instalar, usar as listas, desligar e remover."""

import copy
import json

import pytest
from sqlalchemy import func, select

from gestao.domain.collections import COLLECTIONS, CORE
from gestao.domain.formats import format_number, parse_number
from gestao.domain.packages import PackageError, parse
from gestao.mcp_server import INSTRUCTIONS, TOOLS, Gestao, handle
from gestao.models import Change, Package, PackageRecord
from gestao.services import owner_gate, package_page, packages, webhooks
from gestao.services.remote_control import _allowed_remote_path
from gestao.sync import SyncEngine

SCREEN = {"origin": "http://testserver"}
VIAGENS = {
    "nome": "Viagens",
    "listas": [
        {
            "nome": "Viagens",
            "singular": "viagem",
            "campos": [
                {"nome": "Status", "tipo": "status", "opcoes": ["Ideia", "Marcada", "Feita"]},
                {"nome": "Data", "tipo": "data"},
                {"nome": "Custo", "tipo": "dinheiro"},
                {"nome": "Dias", "tipo": "numero"},
                {"nome": "Quem vai", "tipo": "contato"},
                {"nome": "Projeto", "tipo": "projeto"},
                {"nome": "Etiquetas", "tipo": "etiquetas"},
            ],
            "visoes": [
                {"nome": "Todas", "ordem": "-Data"},
                {"nome": "Quadro", "tipo": "quadro"},
                {"nome": "Por data", "tipo": "prazo", "esconder": {"Status": "Feita"}},
            ],
            "concluido": "Feita",
        }
    ],
    "instrucoes": "Viagem sem data fica em Ideia.",
}


@pytest.fixture(autouse=True)
def _only_the_core_after():
    """As listas moram na memória do processo: cada teste devolve só as do gestão."""
    yield
    for key in list(packages._loaded):
        for item in packages._loaded.pop(key)["listas"]:
            packages.collections.unregister(item["chave"])
    assert tuple(COLLECTIONS) == CORE


@pytest.fixture
def trips(client):
    assert client.post("/api/packages", json=VIAGENS, headers=SCREEN).status_code == 200
    said = client.post("/api/packages/viagens/install", headers=SCREEN)
    assert said.status_code == 200, said.text
    return client


def _new(client, **fields):
    said = client.post("/api/c/viagens", json={"title": "Recife", **fields})
    assert said.status_code == 201, said.text
    return said.json()


def test_a_package_waits_for_the_person_and_then_joins_the_menu(client):
    client.post("/api/packages", json=VIAGENS, headers=SCREEN)
    page = client.get("/marketplace").text
    assert "Espera o seu sim" in page and "Viagem sem data fica em Ideia." in page
    assert client.get("/c/viagens").status_code == 404
    client.post("/api/packages/viagens/install", headers=SCREEN)
    assert 'href="/c/viagens"' in client.get("/").text
    for view in ("todas", "quadro", "por-data"):
        assert client.get(f"/c/viagens?view={view}").status_code == 200


def test_an_agent_cannot_install(client):
    for path in ("", "/conteudo/install", "/conteudo/remove", "/conteudo/discard"):
        assert client.post(f"/api/packages{path}", json=VIAGENS).status_code == 403


def test_the_paired_phone_installs_but_does_not_send_files(client):
    phone = dict(owner_gate.mark_headers())
    page = client.get("/marketplace", headers=phone).text
    assert 'data-package-do="install"' in page and "/marketplace/importar" not in page
    for path, body in (("install", None), ("switch", {"on": False}), ("remove", None)):
        assert _allowed_remote_path(f"/api/packages/conteudo/{path}")
        said = client.post(f"/api/packages/conteudo/{path}", json=body, headers=phone)
        assert said.status_code == 200, said.text
    for path in ("", "/importar", "/perfil", "/conteudo.json", "/a/../importar", "/a/b/install"):
        assert not _allowed_remote_path(f"/api/packages{path}")


def test_records_keep_every_kind_of_field(trips):
    project = trips.post("/api/c/projetos", json={"name": "Aurora"}).json()["id"]
    person = trips.post("/api/c/contatos", json={"name": "Ana Souza"}).json()["id"]
    record = _new(
        trips,
        data="2027-02-10",
        custo="1.234,50",
        dias="3,5",
        contact_id=person,
        project_id=project,
        tags=["cliente"],
        notes="Levar o contrato.",
    )
    assert record["status"] == "ideia"  # o primeiro status, sem ninguém escolher
    assert (record["custo"], record["dias"], record["data"]) == (123450, 3.5, "2027-02-10")
    page = trips.get("/c/viagens").text
    for shown in ("Recife", "R$ 1.234,50", "3,5", "Ana Souza", "Aurora", "Cliente"):
        assert shown in page
    peek = trips.get(f"/c/viagens/{record['id']}/peek")
    assert peek.status_code == 200 and "Levar o contrato." in peek.text


def test_filters_sorting_and_search_work_like_in_the_other_lists(trips):
    project = trips.post("/api/c/projetos", json={"name": "Aurora"}).json()["id"]
    _new(trips, title="Depois", data="2027-05-01", dias=10, project_id=project)
    _new(trips, title="Antes", data="2027-01-05", dias=9, status="feita", tags=["cliente"])
    _new(trips, title="Sem data")

    def titles(query):
        page = trips.get(f"/c/viagens?{query}").text
        found = [t for t in ("Depois", "Antes", "Sem data") if f'value="{t}"' in page]
        return sorted(found, key=lambda t: page.index(f'value="{t}"'))

    assert titles("") == ["Depois", "Antes", "Sem data"]
    assert titles("sort=data&dir=asc") == ["Antes", "Depois", "Sem data"]
    assert titles("sort=dias&dir=asc") == ["Antes", "Depois", "Sem data"]  # 9 antes de 10
    assert titles("f_status=feita") == ["Antes"]
    assert titles(f"f_project_id={project}") == ["Depois"]
    assert titles("f_project_id=_vazio") == ["Antes", "Sem data"]
    assert titles("f_tags=cliente") == ["Antes"]
    assert titles("q=depo") == ["Depois"]
    by_date = trips.get("/c/viagens?view=por-data").text
    assert ">Depois<" in by_date and ">Antes<" not in by_date  # a feita fica de fora
    hits = trips.get("/api/search?q=depois").json()
    assert [h["collection"] for h in hits] == ["viagens"]


def test_undo_brings_the_old_values_back(trips):
    record = _new(trips, dias=2)
    changed = trips.patch(f"/api/c/viagens/{record['id']}", json={"dias": "5"}).json()
    assert changed["dias"] == 5
    said = trips.post(f"/api/changes/{changed['mudanca']}/undo", headers=SCREEN)
    assert said.status_code == 200, said.text
    now = trips.get("/api/c/viagens").json()[0]
    assert now["dias"] == 2 and now["title"] == "Recife"


def test_duplicate_delete_and_wrong_values(trips):
    record = _new(trips, custo="10,00", dias=2)
    copy_ = trips.post(f"/api/c/viagens/{record['id']}/duplicate")
    assert copy_.status_code == 201, copy_.text
    assert (copy_.json()["custo"], copy_.json()["dias"]) == (1000, 2)
    for wrong in ({"dias": "muitos"}, {"status": "voando"}, {"data": "ontem"}, {"nada": 1}):
        assert trips.post("/api/c/viagens", json={"title": "X", **wrong}).status_code == 422
    assert trips.delete(f"/api/c/viagens/{record['id']}").status_code == 204
    assert record["id"] not in {r["id"] for r in trips.get("/api/c/viagens").json()}


def test_nothing_from_a_package_goes_to_the_cloud(trips):
    _new(trips)
    with trips.app.state.db.session() as session:
        waiting = session.scalars(select(Change).where(Change.synced_at.is_(None))).all()
        assert "viagens" not in {c.entity for c in waiting}
        SyncEngine(session, None).enqueue_unlogged()
        waiting = session.scalars(select(Change).where(Change.synced_at.is_(None))).all()
        assert "viagens" not in {c.entity for c in waiting}


def test_turning_off_keeps_the_records_and_removing_leaves_nothing(trips):
    _new(trips)
    off = trips.post("/api/packages/viagens/switch", json={"on": False}, headers=SCREEN)
    assert "guardados" in off.json()["message"]
    assert trips.get("/c/viagens").status_code == 404
    assert 'href="/c/viagens"' not in trips.get("/marketplace").text
    trips.post("/api/packages/viagens/switch", json={"on": True}, headers=SCREEN)
    assert "Recife" in trips.get("/c/viagens").text

    assert "1 registro será apagado" in trips.get("/marketplace").text
    trips.post("/api/packages/viagens/remove", headers=SCREEN)
    with trips.app.state.db.session() as session:
        for table in (Package, PackageRecord.__table__):
            assert session.scalar(select(func.count()).select_from(table)) == 0
        assert not session.scalar(
            select(func.count()).select_from(Change).where(Change.entity == "viagens")
        )
    assert trips.get("/linha-do-tempo").status_code == 200
    # O mesmo nome volta com outros campos, sem lembrar dos antigos.
    other = {"nome": "Viagens", "listas": [{"nome": "Viagens", "campos": [{"nome": "Hotel"}]}]}
    trips.post("/api/packages", json=other, headers=SCREEN)
    trips.post("/api/packages/viagens/install", headers=SCREEN)
    assert trips.post("/api/c/viagens", json={"title": "A", "dias": 1}).status_code == 422
    assert trips.post("/api/c/viagens", json={"title": "A", "hotel": "Sol"}).status_code == 201


def test_an_update_keeps_the_records(trips):
    _new(trips, dias=4)
    newer = copy.deepcopy(VIAGENS) | {"versao": "2.0"}
    newer["listas"][0]["campos"].append({"nome": "Hotel", "tipo": "texto"})
    trips.post("/api/packages", json=newer, headers=SCREEN)
    assert "Atualização" in trips.get("/marketplace").text
    assert "Hotel" not in trips.get("/c/viagens").text  # só depois do sim
    trips.post("/api/packages/viagens/install", headers=SCREEN)
    page = trips.get("/c/viagens").text
    assert "Hotel" in page and "Recife" in page
    assert trips.post("/api/packages", json=newer, headers=SCREEN).status_code == 422  # igual

    renamed = copy.deepcopy(newer)
    renamed["listas"][0]["chave"] = "passeios"
    trips.post("/api/packages", json=renamed, headers=SCREEN)
    said = trips.post("/api/packages/viagens/install", headers=SCREEN)
    assert said.status_code == 422 and "1 registro" in said.text
    trips.post("/api/packages/viagens/discard", headers=SCREEN)
    assert "Recife" in trips.get("/c/viagens").text


def test_two_packages_cannot_own_the_same_list(trips):
    other = copy.deepcopy(VIAGENS) | {"nome": "Turismo"}
    said = trips.post("/api/packages", json=other, headers=SCREEN)
    assert said.status_code == 422 and "Viagens" in said.json()["detail"]


def test_the_downloaded_file_installs_again(trips):
    file = trips.get("/api/packages/viagens.json")
    assert "attachment" in file.headers["content-disposition"]
    assert parse(file.json()) == file.json() == parse(VIAGENS)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"listas": []}, "precisa de uma lista"),
        ({"codigo": "import os"}, "não conheço “codigo”"),
        ({"icone": "<svg>"}, "Lucide"),
        ({"nome": "x" * 41}, "passa de 40"),
        ({"listas": [{"nome": "Tarefas", "campos": []}]}, "já é usado"),
        ({"listas": [{"nome": "A", "campos": [{"nome": "B", "tipo": "mapa"}]}]}, "tipo “mapa”"),
        ({"listas": [{"nome": "A", "campos": [{"nome": "B", "tipo": "opcao"}]}]}, "opcoes"),
        ({"listas": [{"nome": "A", "campos": [{"nome": "B"}, {"nome": "b"}]}]}, "repetido"),
        ({"listas": [{"nome": "A", "visoes": [{"nome": "V", "tipo": "quadro"}]}]}, "agrupar"),
        ({"listas": [{"nome": "A", "visoes": [{"nome": "V", "ordem": "C"}]}]}, "campo “C”"),
        ({"listas": "todas"}, "precisa ser uma lista"),
        ({"pacote": 9}, "mais nova"),
    ],
)
def test_a_wrong_package_says_where(change, said):
    with pytest.raises(PackageError, match=said):
        parse({**VIAGENS, **change})


def test_a_field_name_never_breaks_the_record():
    names = ["Id", "Data", "Stored", "Metadata", "Project", "Title", "Notes", "2ª via", "Registry"]
    fields = [{"nome": n} for n in names]
    keys = [
        f["chave"]
        for f in parse({"nome": "X", "listas": [{"nome": "Lote", "campos": fields}]})["listas"][0][
            "campos"
        ]
    ]
    assert len(set(keys)) == len(names)
    assert not {"id", "stored", "metadata", "project", "title", "notes", "registry"} & set(keys)


def test_the_packages_that_come_with_the_app_work(client):
    assert {"conteudo", "foco", "propostas"} <= set(packages.bundled())
    for key, spec in packages.bundled().items():
        assert client.post(f"/api/packages/{key}/install", headers=SCREEN).status_code == 200
        for item in spec["listas"]:
            for view in item["visoes"]:
                page = client.get(f"/c/{item['chave']}?view={view['chave']}")
                assert page.status_code == 200
        if "html" in spec.get("pagina", {}):
            screen = client.get(f"/pagina/{key}/tela").text
            assert "<i data-icone" not in screen  # todo ícone da tela existe e foi desenhado
            assert 'aria-hidden="true"></svg>' not in screen


def _tool(gestao, name, **args):
    params = {"name": name, "arguments": args}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    result = handle(gestao, message)["result"]
    return result["content"][0]["text"], result["isError"]


def test_the_ai_proposes_and_then_uses_the_list(client, tmp_path):
    gestao = Gestao(client.app.state.settings, tmp_path / "indice.db", client.app.state.db)
    text, error = _tool(gestao, "pacote_propor", pacote=json.dumps(VIAGENS))
    assert not error and "NÃO instalada" in text
    text, error = _tool(gestao, "criar", colecao="viagens", campos={"Título": "Recife"})
    assert error  # proposta não é pacote instalado
    client.post("/api/packages/viagens/install", headers=SCREEN)

    begin = handle(gestao, {"id": 1, "method": "initialize", "params": {}})["result"]
    assert "- `viagens`: Viagens (`viagens`)" in begin["instructions"]
    tools = handle(gestao, {"id": 2, "method": "tools/list"})["result"]["tools"]
    listing = next(t for t in tools if t["name"] == "listar")
    assert "viagens" in listing["inputSchema"]["properties"]["colecao"]["enum"]
    making = next(t for t in tools if t["name"] == "criar")
    assert VIAGENS["instrucoes"] in making["inputSchema"]["properties"]["campos"]["description"]

    fields = {"Título": "Recife", "Status": "Marcada", "Dias": "4", "Data": "2027-03-01"}
    text, error = _tool(gestao, "criar", colecao="viagens", campos=fields)
    assert not error, text
    text, _ = _tool(gestao, "listar", colecao="viagens", status="Marcada")
    assert "Recife" in text and "Marcada" in text and VIAGENS["instrucoes"] in text
    text, _ = _tool(gestao, "buscar", texto="Recife")
    assert "viagens:" in text
    text, error = _tool(gestao, "concluir", colecao="viagens", registro="Recife")
    assert not error and "Feita" in text

    client.post("/api/packages/viagens/switch", json={"on": False}, headers=SCREEN)
    tools = handle(gestao, {"id": 3, "method": "tools/list"})["result"]["tools"]
    listing = next(t for t in tools if t["name"] == "listar")
    assert "viagens" not in listing["inputSchema"]["properties"]["colecao"]["enum"]
    text, _ = _tool(gestao, "buscar", texto="Recife")
    assert "viagens:" not in text


def test_a_webhook_of_a_removed_list_says_so(trips):
    hook = {"id": "x", "collection": "nao-existe", "label": "Site"}
    with trips.app.state.db.session() as session:
        ok, said = webhooks.receive(session, None, hook, "{}")
    assert not ok and "pacote" in said


@pytest.mark.parametrize(
    ("raw", "value", "text"),
    [("1.234,5", 1234.5, "1.234,5"), ("1.500", 1500, "1.500"), ("1.5", 1.5, "1,5"),
     ("-0,5", -0.5, "-0,5"), (0, 0, "0"), ("-12", -12, "-12"), (0.1, 0.1, "0,1")],
)  # fmt: skip
def test_numbers_in_portuguese(raw, value, text):
    assert parse_number(raw) == value
    assert format_number(value) == text
    assert parse_number(text) == value


def test_a_number_that_is_not_one():
    for raw in ("dez", "nan", "1e999", "1,2,3"):
        with pytest.raises(ValueError):
            parse_number(raw)


# -- tela própria ----------------------------------------------------------------------


PAINEL = {
    "nome": "Painel",
    "listas": [{"nome": "Marcas", "campos": [{"nome": "Peso", "tipo": "numero"}]}],
    "pagina": {
        "html": '<h1><i data-icone="bar-chart-3"></i><i data-icone="nada-disso"></i>'
        'Painel</h1><script>gestao.listar("metas")</script>',
        "ler": ["metas", "marcas"],
        "escrever": ["tarefas"],
    },
}


@pytest.fixture
def panel(client):
    assert client.post("/api/packages", json=PAINEL, headers=SCREEN).status_code == 200
    assert client.post("/api/packages/painel/install", headers=SCREEN).status_code == 200
    return client


def _ask(client, op, lista, **parts):
    return client.post("/api/telas/painel", json={"op": op, "lista": lista, **parts})


def test_a_page_runs_isolated_inside_the_app(panel):
    outside = panel.get("/pagina/painel")
    assert 'sandbox="allow-scripts allow-forms"' in outside.text  # nunca allow-same-origin
    assert outside.headers["content-security-policy"] == "frame-src 'self'"
    assert 'href="/pagina/painel"' in panel.get("/").text

    inside = panel.get("/pagina/painel/tela?tema=dark")
    policy = inside.headers["content-security-policy"]
    assert (
        policy.startswith("sandbox allow-scripts allow-forms;") and "default-src 'none'" in policy
    )
    assert "connect-src" not in policy and "allow-same-origin" not in policy
    assert 'data-theme="dark"' in inside.text and "--accent" in inside.text
    assert "window.gestao" in inside.text
    # O nome antigo de um ícone ainda vale; o que não existe some, sem deixar um buraco.
    assert inside.text.count("<svg") == 1 and 'aria-hidden="true"></svg>' not in inside.text
    # A moldura tem origem vazia: se ela chamar a API sozinha, é recusada.
    ask = {"op": "listar", "lista": "metas"}
    assert panel.post("/api/telas/painel", json=ask, headers={"origin": "null"}).status_code == 403


def test_a_page_only_reaches_what_it_declared(panel):
    assert _ask(panel, "listar", "metas").json()["registros"] == []
    assert _ask(panel, "criar", "metas", dados={"title": "X"}).status_code == 403
    for hidden in ("contatos", "lancamentos", "nada", None):
        assert _ask(panel, "listar", hidden).status_code == 403
    assert _ask(panel, "excluir", "tarefas").status_code == 422

    own = _ask(panel, "criar", "marcas", dados={"title": "A", "peso": 2})  # as suas não declara
    assert own.json()["valores"]["peso"] == 2


def test_a_page_reads_and_writes_with_its_name_on_it(panel, client):
    made = _ask(panel, "criar", "tarefas", dados={"title": "Ligar", "status": "Em andamento"})
    task = made.json()
    assert task["valores"]["status"] == "em_andamento" and task["criado"].endswith("+00:00")
    listed = _ask(panel, "listar", "tarefas", dados={"abertos": True}).json()
    assert [r["textos"]["status"] for r in listed["registros"]] == ["Em andamento"]
    status = next(f for f in listed["campos"] if f["chave"] == "status")
    assert status["opcoes"][0] == {"valor": "a_fazer", "nome": "A fazer", "cor": "gray"}

    done = _ask(panel, "editar", "tarefas", id=task["id"], dados={"status": "Concluída"})
    assert done.status_code == 200
    assert _ask(panel, "listar", "tarefas", dados={"abertos": True}).json()["registros"] == []
    # Só pelo id: um título não pode acertar outro registro.
    assert _ask(panel, "editar", "tarefas", id="Ligar", dados={}).status_code == 404
    assert _ask(panel, "criar", "tarefas", dados={"nada": 1}).status_code == 422
    with panel.app.state.db.session() as session:
        assert set(session.scalars(select(Change.author))) == {"pacote-painel"}


def test_a_page_goes_away_with_its_package(panel):
    panel.post("/api/packages/painel/switch", json={"on": False}, headers=SCREEN)
    assert panel.get("/pagina/painel").status_code == 404
    assert panel.get("/pagina/painel/tela").status_code == 404
    assert _ask(panel, "listar", "metas").status_code == 404


def test_the_person_reads_the_access_before_installing(panel):
    more = copy.deepcopy(PAINEL)
    more["pagina"]["escrever"] = ["metas"]
    more["pagina"]["ler"] = ["tarefas"]
    panel.post("/api/packages", json=more, headers=SCREEN)
    html = panel.get("/marketplace").text
    assert "Lê e muda Metas" in html and "Só lê Tarefas" in html
    with panel.app.state.db.session() as session:
        item = next(p for p in packages.listing(session) if p["key"] == "painel")
    # Mudar metas é novo; ler tarefas, ele já podia (até mudava).
    assert [(a["list"].slug, a["write"], a["new"]) for a in item["access"]] == [
        ("metas", True, True),
        ("tarefas", False, False),
    ]


def test_a_page_is_used_from_the_phone_but_installed_on_the_pc():
    assert _allowed_remote_path("/pagina/foco/tela")
    assert _allowed_remote_path("/api/telas/foco")
    assert not _allowed_remote_path("/api/packages/importar")


@pytest.mark.parametrize(
    ("page", "said"),
    [
        ({"html": ""}, "falta o “html”"),
        ({"html": "x", "ler": ["segredos"]}, "não é uma lista"),
        ({"html": '<script src="https://x.test/a.js"></script>'}, "não alcança a internet"),
        ({"html": "<img alt='' src='/media/a.png'>"}, "não alcança a internet"),
        ({"html": "x" * 300_001}, "passa de 300 mil"),
        ({"html": "x", "apagar": ["tarefas"]}, "não conheço “apagar”"),
    ],
)
def test_a_wrong_page_says_why(page, said):
    with pytest.raises(PackageError, match=said):
        parse({"nome": "Só tela", "pagina": page})


def _site(address, **page):
    return {
        "pacote": 1,
        "chave": "fora",
        "nome": "Fora",
        "versao": "1",
        "pagina": {"endereco": address, **page},
    }


def test_a_page_by_address_opens_a_site_and_nothing_else(client):
    assert (
        client.post(
            "/api/packages", json=_site("https://app.exemplo.com/pt"), headers=SCREEN
        ).status_code
        == 200
    )
    assert "Abre app.exemplo.com" in client.get("/marketplace").text  # antes de instalar
    client.post("/api/packages/fora/install", headers=SCREEN)
    page = client.get("/pagina/fora")
    assert page.headers["content-security-policy"] == "frame-src https://app.exemplo.com"
    assert 'src="https://app.exemplo.com/pt"' in page.text and "allow-top-nav" not in page.text
    assert client.get("/pagina/fora/tela").status_code == 404
    ask = {"op": "listar", "lista": "tarefas"}
    assert client.post("/api/telas/fora", json=ask, headers=SCREEN).status_code == 403


@pytest.mark.parametrize(
    "address",
    [
        "http://app.exemplo.com",
        "https://127.0.0.1:8400",
        "https://localhost",
        "https://gestao.tzolkin.cloud",
        "https://eu:senha@app.exemplo.com",
        "javascript:alert(1)",
    ],
)
def test_a_page_by_address_must_be_another_site(address):
    with pytest.raises(PackageError, match="site https"):
        parse(_site(address))


def test_a_page_by_address_cannot_ask_for_lists():
    with pytest.raises(PackageError, match="não alcança o gestão"):
        parse(_site("https://app.exemplo.com", ler=["tarefas"]))


def test_a_package_can_be_only_a_page():
    spec = parse({"nome": "Só tela", "pagina": {"html": '<img src = "data:image/png;base64,AA">'}})
    assert spec["listas"] == [] and spec["pagina"]["nome"] == "Só tela"
    assert "pagina" not in parse(VIAGENS)  # um pacote de antes continua igual ao instalado


def test_the_ai_can_read_how_to_make_a_page(client, tmp_path):
    # O Claude Code corta a descrição de uma ferramenta, e as instruções do servidor, perto
    # de 2 mil letras.
    assert max(len(tool["description"]) for tool in TOOLS) < 2000
    for key in packages.bundled():
        client.post(f"/api/packages/{key}/install", headers=SCREEN)
    assert "a tela “Foco”" in packages.instructions()
    assert len(INSTRUCTIONS + packages.instructions()) < 2000
    gestao = Gestao(client.app.state.settings, tmp_path / "indice.db", client.app.state.db)
    guide, failed = _tool(gestao, "pacotes", guia="tela")
    assert not failed and "gestao.abrir" in guide and '"pagina"' in guide


def test_an_exported_app_carries_examples_and_never_the_records(trips):
    _new(trips, title="Segredo do banco")
    file = trips.get("/api/packages/viagens.html")
    assert file.status_code == 200 and "attachment" in file.headers["content-disposition"]
    assert "Segredo do banco" not in file.text and "export function" not in file.text
    assert "http://" not in file.text and "<script src" not in file.text


def test_text_in_an_exported_app_does_not_close_the_script():
    spec = parse(copy.deepcopy(VIAGENS) | {"nome": "</script><b>", "autor": "<i>"})
    html = package_page.standalone(spec, lambda name: "")
    assert "</script><b>" not in html and "<i>" not in html


def test_an_app_with_a_screen_is_one_entry_in_the_menu(client):
    client.post("/api/packages/habitos/install", headers=SCREEN)
    home = client.get("/").text
    assert 'href="/pagina/habitos"' in home
    assert 'href="/c/habitos"' not in home and 'href="/c/habitos-marcas"' not in home
    assert "/c/habitos" not in client.get("/buscar").text
    # A tabela continua de pé, e leva de volta à tela.
    assert '<a href="/pagina/habitos">Abrir Hábitos</a>' in client.get("/c/habitos-marcas").text
    client.post("/api/packages/propostas/install", headers=SCREEN)  # sem tela, fica a lista
    assert 'href="/c/propostas"' in client.get("/").text


def test_trying_an_update_shows_the_new_screen(client, monkeypatch):
    client.post("/api/packages/habitos/install", headers=SCREEN)
    ours = packages.bundled()
    page = {**ours["habitos"]["pagina"], "html": "<p>tela nova</p>"}
    newer = {**ours, "habitos": {**ours["habitos"], "versao": "9.0", "pagina": page}}
    monkeypatch.setattr(packages, "bundled", lambda: newer)
    assert "Versão 9.0" in client.get("/marketplace").text
    assert "tela nova" in client.get("/marketplace/habitos/tela").text
    assert "tela nova" not in client.get("/pagina/habitos/tela").text  # até a pessoa atualizar
