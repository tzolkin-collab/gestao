"""A marca de quem usa o app, trocada por arquivo."""

from gestao.services import agent_prompts, brand


def test_the_default_brand_keeps_the_app_as_it_was(client):
    page = client.get("/").text
    assert "/img/tzolkin.svg" in page and "tema.css" not in page and 'class="credit"' in page


def test_name_logo_and_theme_come_from_files(client, tmp_path):
    (tmp_path / "marca").mkdir()
    (tmp_path / "marca" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    text = '{"nome": "Acme", "dono": "Ana", "logo": "logo.svg"}'
    (tmp_path / "marca.json").write_text(text, encoding="utf-8")
    (tmp_path / "tema.css").write_text(":root{--accent:red}", encoding="utf-8")
    page = client.get("/").text
    assert "· Acme</title>" in page and "/marca/logo?v=" in page and 'class="credit"' in page
    assert page.index("/css/app.css") < page.index("/marca/tema.css")  # o tema vence
    logo = client.get("/marca/logo")
    assert logo.text == "<svg/>" and "sandbox" in logo.headers["content-security-policy"]
    assert "--accent:red" in client.get("/marca/tema.css").text
    assert brand.current().intro == "de Acme com Ana"
    assert 'class="about-credit"' in client.get("/sobre").text
    assert agent_prompts.brand is brand


def test_a_bad_file_never_breaks_the_screens(client, tmp_path):
    (tmp_path / "marca.json").write_text("{quebrado", encoding="utf-8")
    assert client.get("/").status_code == 200
    (tmp_path / "marca.json").write_text('{"logo": "../segredo.svg"}', encoding="utf-8")
    (tmp_path / "segredo.svg").write_text("x", encoding="utf-8")
    assert client.get("/marca/logo").status_code == 404
