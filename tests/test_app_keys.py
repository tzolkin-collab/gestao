"""As chaves que um app do Marketplace pede e os pedidos que o servidor faz com elas."""

import httpx
import pytest

from gestao.domain.packages import PackageError, parse
from gestao.services import app_keys, packages

SCREEN = {"origin": "http://testserver"}
SPEC = {
    "nome": "Clima",
    "pagina": {"html": "<h1>Clima</h1>"},
    "chaves": [{"nome": "Token", "ajuda": "No painel.", "onde": "https://clima.com/chaves"}],
    "api": {
        "endereco": "https://api.clima.com/v1",
        "envio": {"nome": "Authorization", "valor": "Bearer {token}"},
    },
}


def _install(client, spec=SPEC):
    assert client.post("/api/packages", json=spec, headers=SCREEN).status_code == 200
    assert client.post("/api/packages/clima/install", headers=SCREEN).status_code == 200


def test_the_key_is_asked_in_integrations_and_never_comes_back(client):
    _install(client)
    assert "Faltam as chaves" in client.get("/integracoes?aba=apps").text
    ask = {"op": "chamar", "dados": {"caminho": "hoje"}}
    said = client.post("/api/telas/clima", json=ask, headers=SCREEN)
    assert "Integrações › Apps" in said.json()["detail"]
    address, key = "/api/chaves/clima", {"token": "segredo-bem-longo-1234"}
    assert client.post(address, json=key).status_code == 403  # um agente não troca chave
    assert client.post(address, json=key, headers=SCREEN).status_code == 200
    page = client.get("/integracoes?aba=apps").text
    assert "termina em 1234" in page and "segredo-bem-longo" not in page
    assert client.post(f"{address}/apagar", headers=SCREEN).status_code == 200
    assert "Faltam as chaves" in client.get("/integracoes?aba=apps").text


def test_an_update_to_another_address_loses_the_key(client):
    _install(client)
    client.post("/api/chaves/clima", json={"token": "segredo-bem-longo"}, headers=SCREEN)
    _install(client, {**SPEC, "versao": "1.1"})
    with client.app.state.db.session() as session:
        assert app_keys.values(session, "clima")
    api = {**SPEC["api"], "endereco": "https://outro.com/v1"}
    _install(client, {**SPEC, "versao": "2.0", "api": api})
    with client.app.state.db.session() as session:
        assert not app_keys.values(session, "clima")


def _ask(client, answer, **ask):
    seen = []

    def serve(request):
        seen.append(request)
        return answer(request) if callable(answer) else answer

    with client.app.state.db.session() as session:
        spec = packages.page_of("clima")
        app_keys.save(session, spec, {"token": "segredo-bem-longo"})
        transport = httpx.MockTransport(serve)
        return app_keys.request(session, spec, {"caminho": "hoje", **ask}, transport), seen


def test_the_server_asks_with_the_key_and_hides_it_from_the_screen(client):
    _install(client)
    said, seen = _ask(
        client,
        lambda r: httpx.Response(200, json={"eco": r.headers["authorization"]}),
        parametros={"cidade": "São Paulo"},
    )
    assert str(seen[0].url) == "https://api.clima.com/v1/hoje?cidade=S%C3%A3o%20Paulo" or (
        seen[0].url.params["cidade"] == "São Paulo"
    )
    assert seen[0].headers["authorization"] == "Bearer segredo-bem-longo"
    assert said == {"status": 200, "dados": {"eco": "Bearer •••"}}


@pytest.mark.parametrize(
    "ask",
    [
        {"caminho": "../../fora"},
        {"caminho": "%2e%2e/fora"},
        {"caminho": "//outro.com/x"},
        {"caminho": "hoje?token=x"},
        {"metodo": "POST"},
        {"metodo": "DELETE"},
    ],
)
def test_a_request_never_leaves_what_was_declared(client, ask):
    _install(client)
    with pytest.raises(app_keys.KeyProblem):
        _ask(client, httpx.Response(200, json={}), **ask)


def test_a_redirect_is_not_followed(client):
    _install(client)
    said, seen = _ask(client, httpx.Response(302, headers={"location": "https://outro.com"}))
    assert said["status"] == 302 and len(seen) == 1


def test_a_name_that_leads_home_is_refused(monkeypatch):
    home = [(0, 0, 0, "", ("192.168.0.1", 443))]
    monkeypatch.setattr(app_keys.socket, "getaddrinfo", lambda *a, **k: home)
    with pytest.raises(app_keys.KeyProblem):
        app_keys._public("api.clima.com")


@pytest.mark.parametrize(
    "change",
    [
        {"api": {**SPEC["api"], "endereco": "http://api.clima.com"}},
        {"api": {**SPEC["api"], "endereco": "https://192.168.0.1/"}},
        {"api": {**SPEC["api"], "envio": {"nome": "X", "valor": "{outra}"}}},
        {"chaves": [{"nome": "Token"}, {"nome": "token"}], "api": None},
        {"pagina": {"nativa": "youtube"}, "api": None},
    ],
)
def test_a_wrong_declaration_is_refused(change):
    with pytest.raises(PackageError):
        parse({**SPEC, **change})
