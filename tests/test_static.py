def test_versioned_assets_and_vendor_folder(client):
    """/static/v123/… é o mesmo arquivo de /static/…, mas /static/vendor/ não é uma versão."""
    assert client.get("/static/v7/js/note-editor.js").status_code == 200
    vendor = client.get("/static/vendor/codemirror.js")
    assert vendor.status_code == 200 and "EditorView" in vendor.text
    assert client.get("/static/v7/vendor/codemirror.js").status_code == 200


def test_stylesheet_is_one_file(client):
    """app.css chega com as folhas dentro, sem @import (cada um era mais uma volta
    pelo túnel do celular), e responde 304 quando nada mudou."""
    from gestao.web.pages import _STATIC

    sheet = client.get("/static/v7/css/app.css")
    assert sheet.status_code == 200 and sheet.headers["content-type"].startswith("text/css")
    assert "@import" not in sheet.text
    for name in ("tokens.css", "base.css", "medium.css", "small.css", "window-frame.css"):
        assert (_STATIC / "css" / name).read_text(encoding="utf-8") in sheet.text
    # A ordem é a do app.css: o que vem depois vence em empate.
    assert (
        sheet.text.index("/* tokens.css */")
        < sheet.text.index("/* medium.css */")
        < sheet.text.index("/* small.css */")
    )
    again = client.get("/static/v7/css/app.css", headers={"if-none-match": sheet.headers["etag"]})
    assert again.status_code == 304


def test_page_announces_every_module(client):
    """A página avisa todos os módulos que app.js puxa, não só o primeiro nível."""
    from gestao.web.pages import module_preloads

    modules = module_preloads(1)
    assert "js/shell.js" in modules and "js/core.js" in modules  # core vem de um import de import
    assert "js/app.js" not in modules
    assert "js/note-editor.js" not in modules  # só carregado quando abre o editor
    html = client.get("/").text
    assert html.count('rel="modulepreload"') == len(modules)
    assert "speculationrules" not in html  # só no celular, pela nuvem
    remote = client.get("/", headers={"x-tzolkin-remote": "1"}).text
    assert "speculationrules" in remote


def test_media_stays_on_the_device(client, tmp_path):
    """Imagens guardadas no aparelho, nunca numa cópia compartilhada (private)."""
    media = tmp_path / "media"
    media.mkdir(exist_ok=True)
    (media / "logo-c41dcfb8.png").write_bytes(b"png")
    (media / "assinatura.svg").write_text("<svg/>", encoding="utf-8")
    hashed = client.get("/media/logo-c41dcfb8.png").headers["cache-control"]
    assert hashed == "private, max-age=31536000, immutable"
    fixed = client.get("/media/assinatura.svg").headers["cache-control"]
    assert fixed.startswith("private, max-age=300")
    assert client.get("/media/nao-existe.png").headers["cache-control"] == "no-cache"


def test_notes_page_has_tabs_and_palette(client):
    html = client.get("/ia/notas").text
    assert "data-note-tabs" in html and "data-palette" in html
