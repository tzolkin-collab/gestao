"""A Biblioteca e a vitrine do Marketplace."""

import subprocess
from datetime import date, datetime

import pytest

from gestao.api.workbench import _git
from gestao.services import library, packages

SCREEN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _unload():
    yield
    for key in list(packages._loaded):
        for item in packages._loaded.pop(key)["listas"]:
            packages.collections.unregister(item["chave"])


def test_the_library_mixes_chats_notes_apps_and_schedules(client):
    chat = client.post("/api/ai/chats", json={"title": "Contrato novo"}).json()
    client.post("/api/packages/foco/install", headers=SCREEN)
    page = client.get("/ia/biblioteca").text
    assert f'data-chat="{chat["id"]}"' in page
    assert 'data-kind="app"' in page and 'href="/pagina/foco"' in page
    assert "Chats/" not in page  # a cópia legível da conversa não aparece como nota


def test_days_are_named_and_ordered():
    today = date(2026, 12, 30)  # quarta-feira
    stamps = {"a": 30, "b": 29, "c": 28, "d": 5}
    items = [{"id": k, "at": datetime(2026, 12, d, 9)} for k, d in stamps.items()]
    items.append({"id": "e", "at": None})
    got = [(day, [i["id"] for i in rows]) for day, rows in library.by_day(items[::-1], today)]
    assert got == [
        ("Hoje", ["a"]),
        ("Ontem", ["b"]),
        ("Esta semana", ["c"]),
        ("Últimos 30 dias", ["d"]),
        ("Sem data", ["e"]),
    ]


def test_folders_count_what_was_not_committed(tmp_path):
    repo, loose = tmp_path / "repo", tmp_path / "solta"
    repo.mkdir()
    loose.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("a")
    found = library.folders([str(repo), str(tmp_path / "sumiu")], _git)
    assert found == {str(repo): {"changed": 1, "ahead": 0}}


def test_every_showcase_app_can_be_tried_without_installing(client):
    plan = packages.showcase()
    keys = {key for section in plan["secoes"] for key in section["apps"]}
    # Um site à parte não entra nas prateleiras; todo app que se experimenta, sim.
    sites = {k for k, s in packages.bundled().items() if {"endereco"} & set(s.get("pagina", {}))}
    assert keys == set(packages.bundled()) - sites
    for key, spec in packages.bundled().items():
        screen = client.get(f"/marketplace/{key}/tela")
        if {"endereco", "nativa", "tela"} & set(spec.get("pagina", {})):
            assert screen.status_code == 404
            continue
        assert screen.status_code == 200
        assert "default-src 'none'" in screen.headers["content-security-policy"]
        for name, listed in client.get(f"/marketplace/{key}/exemplos").json().items():
            assert listed["registros"], f"{key}/{name} sem exemplos"
    assert 'href="/pagina/jardim"' not in client.get("/").text


def test_the_showcase_shows_covers_and_moves_what_is_installed(client):
    page = client.get("/marketplace").text
    assert "/static/vitrine/jardim.webp" in page and "https://claude.ai/explore" in page
    client.post("/api/packages/jardim/install", headers=SCREEN)
    assert 'id="pacote-jardim"' in client.get("/marketplace?aba=instalados").text


def test_a_hidden_app_shows_only_for_who_has_it(client):
    page = client.get("/marketplace").text
    assert "Para as suas redes" not in page and "YouTube" not in page and "Instagram" not in page
    assert "redes." not in client.get("/api/ai/permissoes/acoes").text
    client.post("/api/packages/youtube/install", headers=SCREEN)
    page = client.get("/marketplace").text
    assert "Para as suas redes" in page and "YouTube" in page and "Instagram" not in page
    assert client.get("/pagina/youtube").status_code == 200
    assert "redes." in client.get("/api/ai/permissoes/acoes").text


def test_the_search_brings_what_is_recent_and_what_to_do(client):
    chat = client.post("/api/ai/chats", json={"title": "Contrato"}).json()
    client.post("/api/c/tarefas", json={"title": "Ligar para o banco"})
    rows = client.get("/buscar").text
    assert f'data-chat="{chat["id"]}"' in rows and "Ligar para o banco" in rows
    assert 'href="/marketplace"' in rows and 'data-search-do="tarefa"' in rows


def test_the_search_can_look_in_one_list_only(client):
    client.post("/api/c/tarefas", json={"title": "Padaria: enviar proposta"})
    client.post("/api/c/projetos", json={"name": "Site da padaria"})
    for n in range(6):
        client.post("/api/c/tarefas", json={"title": f"Visita {n} à padaria"})
    client.post("/api/c/tarefas", json={"title": "Padaria"})
    assert client.get("/api/search?q=padaria").json()[0]["title"] == "Padaria"
    everywhere = client.get("/api/search?q=padaria").json()
    assert {hit["collection"] for hit in everywhere} == {"tarefas", "projetos"}
    only = client.get("/api/search?q=padaria&lista=projetos").json()
    assert [hit["title"] for hit in only] == ["Site da padaria"]
    assert client.get("/api/search?q=padaria&lista=segredos").status_code == 404
