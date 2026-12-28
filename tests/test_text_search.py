"""A busca do Ctrl K acha palavras dentro das páginas, como o WhatsApp acha mensagens."""

from gestao.services import text_search
from gestao.services.vault import Vault


def _vault(tmp_path):
    vault = Vault(tmp_path / "cofre")
    vault.ensure()
    vault.write(
        "Reuniões/Call Carol.md",
        "---\nregistro: reunioes:1\n---\n# Call com a Carol\n\n"
        "**Carol** · 04:29\nA Reunião de quinta ficou para sexta.\n"
        "Fatura 2041 paga, fatura 2042 em aberto.\n",
    )
    vault.write("Diário/hoje.md", "Nada de reunião hoje.\n")
    return vault


def _text(hit):
    return "".join(piece for piece, _ in hit["pieces"])


def test_words_without_accents_in_any_order(tmp_path):
    hits = text_search.search(_vault(tmp_path), "sexta reuniao")
    assert [h["path"] for h in hits] == ["Reuniões/Call Carol.md"]
    hit = hits[0]
    assert hit["line"] == 4  # contada sem o topo, como o editor abre a nota
    assert "Reunião de quinta ficou para sexta" in _text(hit)
    assert ["Reunião", True] in hit["pieces"] and ["sexta", True] in hit["pieces"]


def test_one_word_finds_every_page(tmp_path):
    paths = {h["path"] for h in text_search.search(_vault(tmp_path), "Reunião")}
    assert paths == {"Reuniões/Call Carol.md", "Diário/hoje.md"}


def test_regex_between_slashes(tmp_path):
    hits = text_search.search(_vault(tmp_path), r"/fatura 20\d\d em aberto/")
    assert len(hits) == 1 and ["fatura 2042 em aberto", True] in hits[0]["pieces"]
    assert text_search.search(_vault(tmp_path), "/(sem fechar/") == []  # regex quebrada


def test_regex_that_only_finds_the_indent_is_no_result(tmp_path):
    vault = _vault(tmp_path)
    vault.write("Recuo.md", "    texto\n")
    assert text_search.search(vault, "/^ +/") == []


def test_front_matter_is_not_searched(tmp_path):
    assert text_search.search(_vault(tmp_path), "registro") == []


def test_api_and_long_lines_are_cut_around_the_word(client):
    vault = client.app.state.settings.vault_dir
    Vault(vault).write("Longa.md", "a" * 300 + " palavra " + "b" * 300)
    hits = client.get("/api/vault/text", params={"q": "palavra"}).json()
    hit = next(h for h in hits if h["path"] == "Longa.md")
    text = _text(hit)
    assert text.startswith("…") and text.endswith("…") and len(text) < 220
