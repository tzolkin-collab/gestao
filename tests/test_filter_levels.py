"""O filtro de projeto em dois níveis: projeto em cima, subprojeto dentro."""

import re

from gestao.domain.collections import get_collection
from gestao.web.viewmodels import Pick, _levels


def _pick(value: str = "") -> Pick:
    prop = get_collection("tarefas").prop("project_id")
    choices = [
        {"value": "a", "label": "Aurora"},
        {"value": "a1", "label": "Site", "parent": "a"},
        {"value": "b", "label": "Interno"},
        {"value": "b1", "label": "Mentoria", "parent": "b"},
        {"value": "b2", "label": "Bruno", "parent": "b1"},
    ]
    return _levels(Pick(prop, value, choices))


def test_projects_and_subprojects_are_separate_filters() -> None:
    pick = _pick()
    assert [o["value"] for o in pick.roots] == ["a", "b"]
    # Sem projeto escolhido, o subprojeto leva o nome do pai.
    assert [o["label"] for o in pick.subs] == [
        "Aurora › Site",
        "Interno › Mentoria",
        "Interno › Mentoria › Bruno",
    ]


def test_a_picked_subproject_shows_its_project_and_only_its_siblings() -> None:
    pick = _pick("b2")
    assert (pick.root_value, pick.sub_value) == ("b", "b2")
    assert [o["label"] for o in pick.subs] == ["Mentoria", "Mentoria › Bruno"]


def test_a_picked_project_has_no_subproject_selected() -> None:
    pick = _pick("a")
    assert (pick.root_value, pick.sub_value) == ("a", "")
    assert [o["value"] for o in pick.subs] == ["a1"]


def test_pages_outside_collections_get_the_same_two_filters(client) -> None:
    """Financeiro, Calendário e Linha do tempo: abrem, e o subprojeto escolhido marca o pai."""
    for path in ("/financeiro", "/calendario", "/linha-do-tempo"):
        page = client.get(path)
        assert page.status_code == 200, path
        assert 'name="raiz"' in page.text, path


def test_timeline_names_linked_records_instead_of_ids(client) -> None:
    """A linha do tempo mostrava "Projetos: ['30f16106-…'] → […]" na mudança de um contato."""
    project = client.post("/api/c/projetos", json={"name": "Valdemir"}).json()
    contact = client.post("/api/c/contatos", json={"name": "Daniela Barros"}).json()
    client.patch(f"/api/c/contatos/{contact['id']}", json={"project_ids": [project["id"]]})
    page = client.get("/linha-do-tempo").text
    details = " ".join(re.findall(r"<small>(.*?)</small>", page, re.S))
    assert "Projetos: vazio → Valdemir" in details and project["id"] not in details


def test_timeline_shortens_addresses_and_tucks_the_help_away(client) -> None:
    meeting = client.post("/api/c/reunioes", json={"title": "Meet com Valdemir"}).json()
    link = "https://docs.google.com/document/d/1mZmg8dDfIJBTlpDcaJfW4/edit"
    client.patch(f"/api/c/reunioes/{meeting['id']}", json={"transcript_url": link})
    page = client.get("/linha-do-tempo").text
    details = " ".join(re.findall(r"<small>(.*?)</small>", page, re.S))
    assert "vazio → link de docs.google.com" in details and "1mZmg8dDfIJBTlpDcaJfW4" not in details
    assert '<details class="tl-help">' in page
