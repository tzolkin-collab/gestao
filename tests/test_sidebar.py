"""A barra lateral: as seções, a arrumação da pessoa e as telas que viraram apps."""

import pytest

from gestao.domain.packages import PackageError, parse
from gestao.services import packages, sidebar

SCREEN = {"origin": "http://testserver"}


def _keys(client, group):
    groups = sidebar.build(client.get("/api/preferencias").json()["values"]["barra"])
    return [i["key"] for g in groups if g["key"] == group for i in g["items"]]


def test_the_three_screens_come_installed_and_leave_without_losing_data(client):
    made = client.post("/api/c/contatos", json={"name": "Ana Prado"}).json()
    assert _keys(client, "apps")[:3] == ["comunicacoes", "contatos", "drive"]
    assert "Já vêm com o gestão" in client.get("/marketplace").text
    for key in ("contatos", "comunicacoes", "drive"):
        assert client.post(f"/api/packages/{key}/remove").status_code == 403  # só pela tela
        assert client.post(f"/api/packages/{key}/remove", headers=SCREEN).status_code == 200
        away = client.get(packages.SCREENS[key], follow_redirects=False)
        assert away.headers["location"] == f"/marketplace#{key}"
    assert _keys(client, "apps") == []
    assert 'href="/drive"' not in client.get("/").text
    assert 'href="/comunicacoes"' not in client.get("/buscar").text
    # O registro continua, e o projeto dele ainda o abre.
    assert "Ana Prado" in client.get(f"/c/contatos/{made['id']}/peek").text
    assert client.get(f"/c/contatos?open={made['id']}").status_code == 200
    assert client.post("/api/packages/contatos/install", headers=SCREEN).status_code == 200
    assert "Ana Prado" in client.get("/c/contatos").text


def test_switching_off_and_on_keeps_it_installed(client):
    assert client.post("/api/packages/drive/switch", json={"on": False}, headers=SCREEN).is_success
    assert "drive" not in _keys(client, "apps")
    assert 'data-package="drive"' in client.get("/marketplace?aba=instalados").text
    assert client.post("/api/packages/drive/switch", json={"on": True}, headers=SCREEN).is_success
    assert client.get("/drive").status_code == 200


def test_a_package_from_outside_never_takes_their_place(client):
    page = {"html": "<h1>Oi</h1>"}
    with pytest.raises(PackageError):
        parse({"nome": "Meu", "pagina": {"tela": "drive"}})
    said = client.post("/api/packages", json={"nome": "Drive", "pagina": page}, headers=SCREEN)
    assert said.status_code == 422 and "já é um app" in said.json()["detail"]


def test_the_layout_is_kept_and_new_apps_find_a_place(client):
    asked = {"topo": ["drive", "tarefas"], "mais": ["projetos", "sumiu"]}
    assert client.patch("/api/preferencias", json={"barra": asked}).status_code == 403
    done = client.patch("/api/preferencias", json={"barra": asked}, headers=SCREEN)
    assert done.status_code == 200
    assert _keys(client, "topo") == ["drive", "tarefas", "calendario"]
    assert _keys(client, "mais")[0] == "projetos" and "sumiu" not in _keys(client, "mais")
    client.post("/api/packages/semana/install", headers=SCREEN)
    assert _keys(client, "apps")[-1] == "pagina:semana"
    for wrong in ({"outra": []}, {"topo": ["a", "a"]}, {"topo": "a"}, {"topo": [1]}):
        said = client.patch("/api/preferencias", json={"barra": wrong}, headers=SCREEN)
        assert said.status_code == 422


def test_what_is_open_never_hides_in_a_closed_section():
    opened = {g["key"]: g["open"] for g in sidebar.build({}, "pc", "trabalho")}
    assert opened["mais"] and not opened["trabalho"]
    assert not {g["key"]: g["open"] for g in sidebar.build({})}["mais"]
    assert {g["key"]: g["open"] for g in sidebar.build({}, "", "mais")}["mais"]


def test_finance_says_its_name_away_from_its_section():
    first = sidebar.build({"topo": ["financeiro"]})[0]["items"][0]
    assert first["label"] == "Financeiro"
