"""Os apps do Marketplace ligados ao Calendário, ao Início e ao Financeiro."""

from datetime import date, timedelta

import pytest

from gestao.services import packages

SCREEN = {"origin": "http://testserver"}
TODAY = date.today()


@pytest.fixture(autouse=True)
def _apps(client):
    yield
    for key in ("propostas", "conteudo", "habitos", "preco-certo"):
        client.post(f"/api/packages/{key}/remove", headers=SCREEN)


def _install(client, *keys):
    for key in keys:
        assert client.post(f"/api/packages/{key}/install", headers=SCREEN).status_code == 200


def _new(client, slug, **fields):
    made = client.post(f"/api/c/{slug}", json=fields)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_dates_of_the_apps_show_in_the_calendar(client):
    assert 'data-kind-toggle="app"' not in client.get("/calendario").text
    _install(client, "conteudo", "habitos")
    page = client.get("/calendario").text
    assert 'data-kind-toggle="app"' in page and "habitos-marcas" not in page
    campos = packages.bundled()["conteudo"]["listas"][0]["campos"]
    fields = {field["tipo"]: field["chave"] for field in campos}
    day, hour = fields["data"], fields["hora"]
    project = _new(client, "projetos", name="Aurora")
    _new(
        client,
        "conteudo",
        **{"title": "Reels da loja", day: TODAY.isoformat(), hour: "14:30", "project_id": project},
    )
    for view in ("", "?visao=semana", "?visao=dia"):
        assert "Reels da loja" in client.get(f"/calendario{view}").text
    assert f'data-date-field="{day}" data-time-field="{hour}"' in client.get("/calendario").text
    assert "Reels da loja" in client.get(f"/calendario?projeto={project}").text
    other = _new(client, "projetos", name="Outro")
    assert "Reels da loja" not in client.get(f"/calendario?projeto={other}").text
    assert "Reels da loja" in client.get("/ia/painel/calendario").text


def test_todays_habits_are_marked_from_the_home(client):
    assert "Hábitos de hoje" not in client.get("/").text
    _install(client, "habitos")
    assert "Hábitos de hoje" not in client.get("/").text  # ligado, mas sem nenhum hábito
    habit = _new(client, "habitos", title="Ler")
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    _new(client, "habitos-marcas", title="Ler", dia=yesterday, feito="sim")
    page = client.get("/").text
    assert f'data-habit="{habit}" aria-pressed="false"' in page and "1 dia seguido" in page

    for done in (True, True):  # dois toques não criam duas marcas
        assert client.post(f"/api/ligacoes/habitos/{habit}", json={"feito": done}).is_success
    page = client.get("/").text
    assert f'data-habit="{habit}" aria-pressed="true"' in page and "2 dias seguidos" in page
    marks = [m for m in client.get("/api/c/habitos-marcas").json() if m["dia"] == str(TODAY)]
    assert [(m["feito"], m["codigo"]) for m in marks] == [("sim", habit)]

    client.post(f"/api/ligacoes/habitos/{habit}", json={"feito": False})
    assert f'data-habit="{habit}" aria-pressed="false"' in client.get("/").text


def test_an_accepted_proposal_becomes_one_entry(client):
    _install(client, "propostas")
    project = _new(client, "projetos", name="Padaria")
    deal = _new(client, "propostas", title="Site", valor=6800, project_id=project)
    step = f"/api/ligacoes/propostas/{deal}/passo"
    assert "data-next-step" not in client.get(f"/c/propostas/{deal}/peek").text
    assert client.post(step).status_code == 422  # ainda não foi aceita

    client.patch(f"/api/c/propostas/{deal}", json={"status": "aceita"})
    assert client.get("/api/c/lancamentos").json() == []  # aceitar não lança sozinho
    assert "Lançar a receber" in client.get(f"/c/propostas/{deal}/peek").text
    first, again = client.post(step).json(), client.post(step).json()
    assert first["id"] == again["id"] and first["aviso"] and not again["aviso"]
    (entry,) = client.get("/api/c/lancamentos").json()
    assert (entry["description"], entry["kind"], entry["status"]) == ("Site", "receita", "pendente")
    assert (entry["amount_cents"], entry["project_id"]) == (680000, project)
    assert "Ver o lançamento" in client.get(f"/c/propostas/{deal}/peek").text

    client.delete(f"/api/c/lancamentos/{entry['id']}", headers=SCREEN)
    assert client.post(step).json()["id"] != entry["id"]  # apagou: pode lançar de novo


def test_a_price_becomes_one_proposal(client):
    _install(client, "preco-certo")
    price = _new(client, "precos", title="Vídeo", valor="3950,50", horas=26)
    peek = f"/c/precos/{price}/peek"
    assert "data-next-step" not in client.get(peek).text  # sem o app Propostas não há para onde ir
    _install(client, "propostas")
    assert "Criar proposta" in client.get(peek).text
    made = [client.post(f"/api/ligacoes/precos/{price}/passo").json()["id"] for _ in range(2)]
    (deal,) = client.get("/api/c/propostas").json()
    assert made == [deal["id"]] * 2
    assert (deal["title"], deal["valor"], deal["status"]) == ("Vídeo", 395050, "conversa")
    client.patch(f"/api/c/propostas/{deal['id']}", json={"title": "Vídeo novo"})
    assert "Ver a proposta" in client.get(peek).text  # editar a proposta não perde a ligação
