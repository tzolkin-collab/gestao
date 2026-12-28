from sqlalchemy import func, select

from gestao.models import Change
from gestao.seed import seed


def test_pages_render_with_seed_data(client):
    assert seed(client.app.state.db) is True
    assert seed(client.app.state.db) is False
    for path in (
        "/",
        "/financeiro",
        "/integracoes",
        "/marketplace",
        "/c/tarefas",
        "/c/tarefas?view=quadro",
        "/c/lancamentos?view=a-receber&sort=amount_cents&dir=desc",
        "/c/projetos?view=por-status",
    ):
        assert client.get(path).status_code == 200, path
    assert client.get("/c/nada").status_code == 404
    version = client.get("/api/version").json()
    assert version["data"] == 15_000_000 and version["code"] > 0
    assert client.get("/api/search", params={"q": "parcela"}).json()

    session = client.app.state.db.session()
    assert session.scalar(select(func.count()).select_from(Change)) == 15


def test_origin_page_moves_the_window_to_localhost(client):
    # A janela abre em localhost (mesmo site dos projetos em localhost, para o cookie do
    # admin valer na aba Navegador) e leva junto o que estava guardado em 127.0.0.1.
    page = client.get("/origem").text
    assert '"http://localhost:" + location.port' in page and "__ls=" in page
    assert "moved-to-localhost" in page
    assert "#__ls=" in client.get("/").text  # quem chega recebe as preferências
