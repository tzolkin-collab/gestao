"""Parceiro do Marketplace: o aceite dos termos, o perfil e trazer uma página pronta."""

import base64
import json

import httpx
import pytest

from gestao.domain.packages import PackageError, parse
from gestao.services import creator, page_import

SCREEN = {"origin": "http://testserver"}
ANA = {"nome": "Ana", "usuario": "@Ana-Lima", "bio": "Faço apps.", "links": ["site.com", ""]}
JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0foto").decode()


@pytest.fixture(autouse=True)
def _open(request, monkeypatch):
    """O programa está guardado; aqui ele fica à vista, menos no teste que confere isso."""
    if "hidden" not in request.node.name:
        shown = {**creator.program(), "visivel": True}
        monkeypatch.setattr(creator, "program", lambda: shown)


def test_the_partner_program_is_hidden_for_now(client):
    assert "Seja parceiro" not in client.get("/marketplace").text
    for page in ("parceiro", "termos", "perfil"):
        answer = client.get(f"/marketplace/{page}", follow_redirects=False)
        assert answer.headers["location"] == "/marketplace"
    assert _save(client, aceito=creator.program()["versao"]).status_code == 422
    assert "Perfil de parceiro" not in client.get("/ia").text
    assert client.get("/marketplace/importar").status_code == 200


def _save(client, **changes):
    return client.put("/api/packages/perfil", json={**ANA, **changes}, headers=SCREEN)


def test_nobody_becomes_a_partner_without_the_terms(client):
    version = creator.program()["versao"]
    assert client.put("/api/packages/perfil", json=ANA).status_code == 403  # só pela tela
    assert "aceite os termos" in _save(client).json()["detail"]
    assert _save(client, aceito="0.0").status_code == 422
    assert "Seja parceiro" in client.get("/marketplace").text
    saved = _save(client, aceito=version, foto=JPEG).json()
    assert saved["usuario"] == "ana-lima" and saved["links"] == ["https://site.com"]
    assert saved["aceite"]["versao"] == version and saved["aceite"]["em"]
    page = client.get("/marketplace").text
    assert "Seja parceiro" not in page and "creator-chip" in page
    assert client.get("/marketplace/perfil/foto").content.startswith(b"\xff\xd8\xff")
    assert client.get("/marketplace/parceiro", follow_redirects=False).status_code == 303
    assert 'data-config-section="parceiro"' in client.get("/ia").text


def test_the_profile_changes_later_but_not_the_user_name(client):
    first = _save(client, aceito=creator.program()["versao"]).json()
    changed = _save(client, bio="Outra bio").json()
    assert changed["bio"] == "Outra bio" and changed["aceite"] == first["aceite"]
    assert "não muda" in _save(client, usuario="outra").json()["detail"]


def test_new_terms_ask_again(client, monkeypatch):
    _save(client, aceito=creator.program()["versao"])
    newer = {**creator.program(), "versao": "9"}
    monkeypatch.setattr(creator, "program", lambda: newer)
    assert "Os termos mudaram" in client.get("/marketplace/parceiro").text
    assert _save(client).status_code == 422
    assert _save(client, aceito="9").status_code == 200


@pytest.mark.parametrize(
    "wrong",
    [{"usuario": "a"}, {"usuario": "ana lima"}, {"links": ["javascript:x"]}, {"foto": "data:x"}],
)
def test_a_wrong_profile_is_refused(client, wrong):
    assert _save(client, aceito=creator.program()["versao"], **wrong).status_code == 422


def test_a_sale_is_split_without_losing_a_cent():
    for price in (5, 19.9, 100):
        for level in creator.program()["niveis"]:
            sale = creator.split(price, level["taxa"])
            assert round(sale["seu"] + sale["taxa"] + sale["stripe"], 2) == price
    assert creator.split(100, 20) == {"preco": 100, "stripe": 4.49, "taxa": 19.1, "seu": 76.41}


def _net(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if path == "/fora":
        return httpx.Response(302, headers={"location": "https://ruim.example/x.js"})
    if host == "fonts.googleapis.com":
        css = "/* greek */ @font-face { src: url(https://fonts.gstatic.com/g) }\n"
        css += "/* latin */ @font-face { src: url(https://fonts.gstatic.com/l) }"
        return httpx.Response(200, text=css)
    if host == "fonts.gstatic.com":
        assert path == "/l"  # os outros alfabetos ficam de fora
        return httpx.Response(200, content=b"fonte", headers={"content-type": "font/woff2"})
    return httpx.Response(200, text='var chart = "</script><img src=x>";')


def _bring(html, name=""):
    return page_import.bring(html, name, httpx.MockTransport(_net))


PAGE = """<!DOCTYPE html><html><head><title>Meu &amp; painel</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js"></script></head>
<body><img alt="a" src="https://site.com/a.png"><script>let a = 1;</script></body></html>"""


def test_a_page_brings_its_libraries_and_fonts_inside():
    found = _bring(PAGE)
    assert found["nome"] == "Meu & painel"
    assert "https://" not in found["html"] and "data:font/woff2;base64," in found["html"]
    assert "<\\/script>" in found["html"]  # a biblioteca não fecha a etiqueta antes da hora
    assert "chart.umd.js" in found["notas"][0] and "imagem" in found["notas"][1]
    spec = parse({"nome": "X", "pagina": {"html": found["html"], "completa": True}})
    assert spec["pagina"]["completa"] is True


@pytest.mark.parametrize(
    ("html", "said"),
    [
        ("https://claude.ai/artifact/abc", "endereço do artefato"),
        ("import React from 'react';\nexport default function A() { return <div/>; }", "React"),
        ('<p>a</p><script src="https://ruim.example/x.js"></script>', "ruim.example"),
        ('<p>a</p><script src="https://unpkg.com/fora"></script>', "ruim.example"),
        ('<p>a</p><script src="app.js"></script>', "outro arquivo"),
        ('<p>a</p><script type="module">import x from "https://esm.sh/x"</script>', "módulos"),
        ("só um texto", "Não encontrei"),
    ],
)
def test_a_page_that_cannot_come_says_why(html, said):
    with pytest.raises(page_import.ImportProblem, match=said):
        _bring(html)


def test_an_imported_page_waits_for_the_yes_and_keeps_its_own_look(client):
    html = "<!DOCTYPE html><html><head><title>Hábitos</title></head><body><p>Oi</p></body></html>"
    assert client.post("/api/packages/importar", json={"html": html}).status_code == 403
    said = client.post("/api/packages/importar", json={"html": html}, headers=SCREEN).json()
    assert said["key"] == "habitos-2"  # nunca troca o app que já vem com o gestão
    screen = client.get("/marketplace/habitos-2/tela").text
    assert "<p>Oi</p>" in screen and "--font-display" not in screen and "window.gestao" in screen
    assert client.get("/pagina/habitos-2").status_code == 404
    client.post("/api/packages/habitos-2/install", headers=SCREEN)
    assert client.get("/pagina/habitos-2").status_code == 200
    assert client.get("/api/packages/habitos-2.html").text == html


def test_a_whole_page_still_cannot_reach_the_internet():
    with pytest.raises(PackageError, match="internet"):
        parse(
            {
                "nome": "X",
                "pagina": {"html": '<script src="https://a.b/x"></script>', "completa": True},
            }
        )
    json.dumps(creator.program())
