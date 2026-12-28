"""Logos com uma versão para cada tema."""

from gestao.services import logo_variants

BLACK = '<svg viewBox="0 0 10 10"><path fill="#000000" d="M0 0h10v10z"/></svg>'
TWO_TONE = '<svg><path fill="#28183b" d="M0"/><path fill="#a88a58" d="M1"/></svg>'
WHITE = '<svg><path fill="white" d="M0"/></svg>'
BOXED = '<svg><rect fill="#000" width="10" height="10"/><path fill="#fff" d="M1"/></svg>'
BARE = '<svg viewBox="0 0 10 10"><path d="M0 0h10v10z"/></svg>'


def test_recolor_only_logos_without_their_own_contrast():
    assert "#f2f2f2" in logo_variants.recolor(BLACK, "dark")
    assert logo_variants.recolor(BLACK, "light") is None
    aurora = logo_variants.recolor(TWO_TONE, "dark")
    assert "#f2f2f2" in aurora and "#a88a58" in aurora  # o dourado fica
    assert "#1f1f1f" in logo_variants.recolor(WHITE, "light")
    assert logo_variants.recolor(BOXED, "dark") is None  # quadrado preto com letra branca
    assert 'fill="#f2f2f2"' in logo_variants.recolor(BARE, "dark")  # sem cor = preto


def _upload(client, name, content, kind="image/svg+xml"):
    response = client.post("/api/media", files={"file": (name, content, kind)})
    assert response.status_code == 201
    return response.json()["url"]


def test_uploaded_black_logo_gets_a_dark_theme_copy(client):
    url = _upload(client, "marca.svg", BLACK.encode())
    media = client.app.state.settings.media_dir
    assert logo_variants.variants(media, url) == {"dark": url.replace(".svg", ".dark.svg")}
    gallery = [image["url"] for image in client.get("/api/media").json()]
    assert url in gallery and not any(".dark." in item for item in gallery)


def test_row_shows_one_logo_per_theme(client):
    url = _upload(client, "marca.svg", BLACK.encode())
    project = client.post("/api/c/projetos", json={"name": "Marca", "icon": url}).json()["id"]
    page = client.get("/c/projetos").text
    dark = url.replace(".svg", ".dark.svg")
    assert f'class="glyph theme-light " src="{url}"' in page
    assert f'class="glyph theme-dark " src="{dark}"' in page
    assert project


def test_upload_and_remove_a_version_for_a_theme(client):
    url = _upload(client, "foto.svg", BOXED.encode())
    media = client.app.state.settings.media_dir
    assert logo_variants.variants(media, url) == {}
    sent = client.post(
        "/api/media/variant",
        data={"of": url, "theme": "dark"},
        files={"file": ("claro.svg", WHITE.encode(), "image/svg+xml")},
    )
    assert sent.status_code == 201
    assert client.get(f"/api/media/variant?of={url}").json() == {"dark": sent.json()["url"]}
    wrong = client.post(
        "/api/media/variant",
        data={"of": url, "theme": "light"},
        files={"file": ("x.png", b"\x89PNG", "image/png")},
    )
    assert wrong.status_code == 422  # tipo diferente do logo
    assert client.post(
        "/api/media/variant",
        data={"of": "/media/../segredo.svg", "theme": "dark"},
        files={"file": ("x.svg", WHITE.encode(), "image/svg+xml")},
    ).status_code in (404, 422)
    client.delete(f"/api/media/variant?of={url}&theme=dark")
    assert client.get(f"/api/media/variant?of={url}").json() == {}


def test_backfill_creates_versions_for_existing_logos(tmp_path):
    (tmp_path / "antigo.svg").write_text(BLACK, encoding="utf-8")
    (tmp_path / "colorido.svg").write_text(BOXED, encoding="utf-8")
    assert logo_variants.backfill(tmp_path) == 1
    assert (tmp_path / "antigo.dark.svg").is_file()
    assert logo_variants.backfill(tmp_path) == 0  # não refaz nem cria cópia da cópia


def test_brand_logo_uses_the_dark_version_from_the_catalog():
    from gestao.services import logos
    from gestao.web.pages import glyph

    saved = dict(logos._index)
    logos._index.update(
        by_key={
            "stripe": {
                "title": "Stripe",
                "light": "https://svgl.app/s.svg",
                "dark": "https://svgl.app/s-d.svg",
            }
        }
    )
    try:
        html = str(glyph("https://svgl.app/s.svg"))
        assert 'theme-dark " src="https://svgl.app/s-d.svg"' in html
    finally:
        logos._index.clear()
        logos._index.update(saved)


def test_task_with_a_time_goes_to_the_day_grid(client):
    task = client.post(
        "/api/c/tarefas", json={"title": "Ligar para a Carol", "due_on": "2026-12-11"}
    ).json()["id"]
    page = client.get("/calendario?visao=dia&dia=2026-12-11").text
    loose = page.split('class="dv-scroll"')[0]
    assert "Ligar para a Carol" in loose  # sem hora: no "Dia todo"
    client.patch(f"/api/c/tarefas/{task}", json={"due_time": "14:30"})
    page = client.get("/calendario?visao=dia&dia=2026-12-11").text
    grid = page.split('class="dv-scroll"')[1]
    assert "Ligar para a Carol" in grid  # com hora: na grade
    assert "top: calc(var(--hour) * 870 / 60)" in grid
    client.patch(f"/api/c/tarefas/{task}", json={"due_time": ""})
    page = client.get("/calendario?visao=dia&dia=2026-12-11").text
    assert "Ligar para a Carol" in page.split('class="dv-scroll"')[0]
