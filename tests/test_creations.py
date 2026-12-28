"""A tela Criar: modelos que abrem a conversa ou o agendado, sem gravar nada."""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from gestao.api.ai import vault_of
from gestao.services import creations


def test_the_page_offers_models_and_recent_work(client):
    vault = vault_of(SimpleNamespace(app=client.app))
    vault.write("Ideia.md", "# Ideia\n\nVender **mais**")
    page = client.get("/ia/criar").text
    assert "Vender mais" in page
    cards = client.get("/ia/recentes").text
    assert "Vender mais" in cards and "<html" not in cards
    for model in (*creations.FEATURED, *creations.MORE, *creations.SCRATCH):
        assert f'data-model="{model.key}"' in page
    assert "/ia/criar" in client.get("/buscar").text


def test_a_model_that_repeats_opens_the_schedule_form():
    for model in (*creations.FEATURED, *creations.MORE, *creations.SCRATCH):
        url = urlsplit(model.href)
        query = parse_qs(url.query)
        if model.time:
            assert url.path == "/ia/agendados" and query["pedido"] == [model.ask]
            assert query["hora"] == [model.time] and query["dias"] == [model.days]
        else:
            assert (url.path, url.fragment) == ("/ia", "nova")
            assert query["escreva"][0].strip() == model.ask.strip()


def test_the_thumbnail_text_has_no_markdown():
    note = "---\ntags: x\n---\n# Título\n\n- [ ] Ver [[Notas/Casa|a casa]] e [site](https://a.b)\n"
    assert creations.excerpt(note) == "Título Ver a casa e site"


def test_recent_skips_chats_and_missing_notes():
    items = [
        {"kind": "conversa"},
        {"kind": "nota", "path": "Diário/2026-12-28.md"},
        {"kind": "nota", "path": "some.md"},
        {"kind": "nota", "path": "a.md"},
        {"kind": "app", "id": "foco"},
    ]

    def read(path):
        if path == "some.md":
            raise ValueError("Nota não encontrada.")
        return "texto"

    got = creations.recent(items, read)
    assert [i["kind"] for i in got] == ["nota", "app"] and got[0]["text"] == "texto"
