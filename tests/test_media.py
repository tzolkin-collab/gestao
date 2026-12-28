"""Mídia do Atom: o que o modelo devolve, a leitura da página e a rota."""

from gestao.services import media


def test_items_are_checked_and_videos_are_recognized():
    answer = """```json
    {"itens": [
      {"tipo": "site", "url": "https://youtu.be/dYA5O1FMkbE", "titulo": "Vídeo"},
      {"tipo": "imagem", "url": "https://exemplo.com/cristo", "titulo": "Foto"},
      {"tipo": "qualquer", "url": "https://exemplo.com/artigo", "titulo": "Artigo"},
      {"tipo": "site", "url": "javascript:alert(1)", "titulo": "Ruim"},
      {"tipo": "site", "url": "https://exemplo.com/artigo", "titulo": "Repetido"}
    ]}
    ```"""
    items = media.parse(answer)
    assert [i["tipo"] for i in items] == ["video", "imagem", "site"]
    assert [i["url"] for i in items][2] == "https://exemplo.com/artigo"
    assert media.parse("sem json") == []


def test_youtube_addresses():
    assert media.youtube_id("https://www.youtube.com/watch?v=oq-2m2diCy8&t=3") == "oq-2m2diCy8"
    assert media.youtube_id("https://youtu.be/dYA5O1FMkbE") == "dYA5O1FMkbE"
    assert media.youtube_id("https://www.youtube.com/shorts/abcDEF12345") == "abcDEF12345"
    assert media.youtube_id("https://exemplo.com/watch?v=abc") == ""


def test_a_page_preview_reads_title_image_and_icon():
    html = """<html><head><title>Título da aba</title>
    <meta property="og:title" content="Cristo Redentor">
    <meta property="og:description" content="O santuário no alto do Corcovado.">
    <meta property="og:image" content="/img/capa.jpg">
    <link rel="icon" href="/favicon-32.png">
    <link rel="apple-touch-icon" href="/apple.png"></head><body>…"""
    page = media.read_page("https://www.santuario.com.br/visite", html)
    assert page["titulo"] == "Cristo Redentor"
    assert page["imagem"] == "https://www.santuario.com.br/img/capa.jpg"
    assert page["favicon"] == "https://www.santuario.com.br/apple.png"
    assert page["site"] == "santuario.com.br"
    bare = media.read_page("https://exemplo.com/a", "<title>Só o título</title>")
    assert bare["titulo"] == "Só o título" and bare["favicon"] == "https://exemplo.com/favicon.ico"


def test_the_media_route_needs_a_search(client):
    assert client.post("/api/atom/midia", json={}).status_code == 422


def test_pages_on_this_machine_are_never_fetched():
    assert not media._public("http://127.0.0.1:8400/api/version")
    assert not media._public("http://192.168.0.1/")
