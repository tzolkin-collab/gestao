"""Ícones automáticos por tipo de registro, troca em massa e a galeria do Drive."""

import httpx
from pydantic import SecretStr

from gestao.integrations.google import GoogleConnector
from gestao.models import Credential


def _new(client, slug, **data):
    response = client.post(f"/api/c/{slug}", json=data)
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def _row(html, record_id):
    start = html.index(f'data-id="{record_id}"')
    return html[start : html.index("</tr>", start)]


def test_each_kind_of_record_gets_its_own_icon(client):
    from gestao.domain.auto_icons import auto_icon
    from gestao.web.pages import lucide_svg

    meeting = _new(client, "reunioes", title="Call")
    income = _new(client, "lancamentos", description="Cliente", kind="receita")
    expense = _new(client, "lancamentos", description="Aluguel", kind="despesa")
    company = _new(client, "contatos", name="Aurora")
    person = _new(client, "contatos", name="Carol", parent_id=company)
    photo = _new(client, "contatos", name="Com foto", icon="/media/carol.jpg")

    reunioes = client.get("/c/reunioes?view=todas").text
    assert str(lucide_svg("phone")) in _row(reunioes, meeting)
    lancamentos = client.get("/c/lancamentos").text
    assert str(lucide_svg("file-plus")) in _row(lancamentos, income)
    assert str(lucide_svg("file-minus")) in _row(lancamentos, expense)
    contatos = client.get("/c/contatos").text
    assert str(lucide_svg("factory")) in _row(contatos, company)  # tem subcontato
    assert str(lucide_svg("user")) in _row(contatos, person)
    assert "/media/carol.jpg" in _row(contatos, photo)  # a foto escolhida ganha
    assert auto_icon(object()) is None


def test_bulk_bar_can_change_the_icon(client):
    page = client.get("/c/lancamentos").text
    bar = page[page.index("data-bulk hidden") :]
    assert 'data-icon-pick="icon" data-bulk-icon' in bar[: bar.index("</div>")]
    entry = _new(client, "lancamentos", description="Conta")
    assert client.patch(f"/api/c/lancamentos/{entry}", json={"icon": "rocket"}).status_code == 200


def _drive(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/drive/v3/files":
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "f1",
                            "name": "foto.jpg",
                            "mimeType": "image/jpeg",
                            "hasThumbnail": True,
                            "webViewLink": "https://drive.google.com/f1",
                        },
                        {
                            "id": "p1",
                            "name": "Clientes",
                            "mimeType": "application/vnd.google-apps.folder",
                        },
                    ]
                },
            )
        if path == "/drive/v3/files/f1":
            return httpx.Response(200, json={"thumbnailLink": "https://lh3.example/thumb=s220"})
        if path == "/drive/v3/files/p1":
            return httpx.Response(200, json={"id": "p1", "name": "Clientes", "parents": []})
        if request.url.host == "lh3.example":
            return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    return GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))


def test_drive_gallery_with_thumbnails_kinds_and_folders(client, monkeypatch):
    with client.app.state.db.session() as session:
        session.merge(
            Credential(
                provider="google",
                data={
                    "access_token": "a",
                    "refresh_token": "r",
                    "expires_at": 9999999999,
                    "email": "eu@tzolkin.com",
                },
            )
        )
        session.commit()
    seen = []
    monkeypatch.setattr("gestao.web.pages.build_google", lambda settings: _drive(seen))

    page = client.get("/drive").text
    assert 'class="drive-grid"' in page  # a galeria é o padrão
    assert 'src="/drive/miniatura/f1"' in page
    assert 'href="/drive?pasta=p1&' in page  # pasta abre aqui dentro
    # A foto abre na prévia do app (e não no Google); a pasta continua sendo um link comum.
    assert 'data-drive-open="image" data-drive-id="f1" data-drive-name="foto.jpg"' in page

    # Vinda do filtro "Pastas", ela abre com tudo o que tem dentro, e não só subpastas.
    assert 'href="/drive?pasta=p1&"' in client.get("/drive?tipo=pastas").text

    client.get("/drive?pasta=p1&tipo=imagens")
    listing = next(r for r in reversed(seen) if r.url.path == "/drive/v3/files")
    assert "'p1' in parents" in listing.url.params["q"]
    assert "image/" in listing.url.params["q"]

    thumb = client.get("/drive/miniatura/f1")
    assert thumb.status_code == 200 and thumb.content == b"JPEG"
    assert any(r.url.host == "lh3.example" and r.url.path.endswith("=s400") for r in seen)
    assert client.get("/drive/miniatura/nao-tem").status_code == 404
    # A segunda vez vem do disco: nenhuma ida nova ao Google.
    before = len(seen)
    again = client.get("/drive/miniatura/f1")
    assert again.status_code == 200 and again.content == b"JPEG" and len(seen) == before

    lista = client.get("/drive?visao=lista")
    assert 'class="rows"' in lista.text and lista.cookies.get("drive_visao") == "lista"


def test_hand_picked_person_icon_turns_automatic_so_companies_get_the_factory(tmp_path):
    from gestao.db import Database
    from gestao.models import Contact

    db = Database(f"sqlite:///{tmp_path / 'g.db'}")
    db.create_schema()
    with db.session() as session:
        company = Contact(name="Nelson", icon="user")
        session.add(company)
        session.flush()
        session.add(Contact(name="Sócio", icon="user", parent_id=company.id))
        session.commit()
    db.create_schema()
    with db.session() as session:
        assert {c.icon for c in session.query(Contact)} == {None}
        assert session.query(Contact).filter_by(name="Nelson").one().is_company


def test_svgl_gallery_lists_the_whole_catalog_with_categories(client):
    import json

    cache = client.app.state.settings.media_dir / "logos" / "svgl.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps(
            [
                {"title": "Notion", "category": ["Software"], "route": "https://svgl.app/n.svg"},
                {
                    "title": "Stripe",
                    "category": "Payment",
                    "route": {
                        "light": "https://svgl.app/s.svg",
                        "dark": "https://svgl.app/s-d.svg",
                    },
                },
                {
                    "title": "Figma",
                    "category": ["Design", "Software"],
                    "route": "https://svgl.app/f.svg",
                },
            ]
        ),
        encoding="utf-8",
    )
    # Simple Icons: completa com o que o svgl não tem; o que os dois têm fica com o svgl.
    (cache.parent / "simpleicons.json").write_text(
        json.dumps(
            [
                {
                    "title": "ElevenLabs",
                    "category": ["Simple Icons"],
                    "route": {
                        "light": "https://cdn.simpleicons.org/elevenlabs",
                        "dark": "https://cdn.simpleicons.org/elevenlabs/_/white",
                    },
                },
                {"title": "Notion", "category": ["Simple Icons"], "route": "https://x/notion"},
            ]
        ),
        encoding="utf-8",
    )
    data = client.get("/api/logos/catalog").json()
    titles = [logo["title"] for logo in data["logos"]]
    assert titles == ["ElevenLabs", "Figma", "Notion", "Stripe"]
    assert data["logos"][2]["light"] == "https://svgl.app/n.svg"
    assert data["categories"][0] == "Software"  # a categoria com mais logos primeiro
    stripe = data["logos"][3]
    assert stripe["dark"].endswith("s-d.svg") and stripe["category"] == ["Payment"]


def test_brand_logo_falls_back_to_simple_icons(tmp_path):
    from gestao.services import logos

    index = logos._by_key(
        logos.catalog(
            tmp_path / "svgl.json",
            fetch=lambda: [{"title": "Notion", "route": "https://svgl.app/n.svg"}],
            fetch_simple=lambda: [
                {
                    "title": "ElevenLabs",
                    "route": {"light": "https://cdn.simpleicons.org/elevenlabs"},
                }
            ],
        )
    )
    assert logos.brand(index, "ElevenLabs Starter") == "https://cdn.simpleicons.org/elevenlabs"
    assert logos.brand(index, "Notion - plano anual") == "https://svgl.app/n.svg"


def test_income_shows_the_logo_of_its_project(client):
    from gestao.web.pages import lucide_svg

    parent = _new(client, "projetos", name="Tzolkin 2027", icon="/media/tzolkin-logo.svg")
    child = _new(client, "projetos", name="Rafael", parent_id=parent)
    income = _new(
        client, "lancamentos", description="Rafael 1/12", kind="receita", project_id=child
    )
    loose = _new(client, "lancamentos", description="Avulsa", kind="receita")
    expense = _new(
        client, "lancamentos", description="Ferramenta", kind="despesa", project_id=child
    )

    page = client.get("/c/lancamentos").text
    assert "/media/tzolkin-logo.svg" in _row(page, income)  # subprojeto herda do de cima
    assert str(lucide_svg("file-plus")) in _row(page, loose)
    assert str(lucide_svg("file-minus")) in _row(page, expense)  # despesa não herda
