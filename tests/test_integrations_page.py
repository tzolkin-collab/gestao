"""Integrações em três abas: cada coisa aparece numa aba só."""

import re
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr


@pytest.fixture
def with_cloud(client):
    client.app.state.settings.remote_url = "https://nuvem.test"
    client.app.state.settings.remote_token = SecretStr("tzg_x")
    return client


def _tab(client, name: str) -> str:
    response = client.get("/integracoes", params={"aba": name} if name else {})
    assert response.status_code == 200
    return response.text


def test_each_tab_shows_only_its_part(with_cloud):
    marks = {
        "apis": "APIs conectadas",
        "ia": "data-gemini-form",
        "ambientes": "data-wake-form",
    }
    for tab, mine in marks.items():
        page = _tab(with_cloud, tab)
        assert mine in page
        assert not any(other in page for key, other in marks.items() if key != tab)
        assert page.count('aria-current="page">') >= 1
        assert f'class="tab active" href="?aba={tab}"' in page


def test_opens_on_apis_and_ignores_unknown_tabs(client):
    for name in ("", "nao-existe"):
        assert "APIs conectadas" in _tab(client, name)


def test_environments_are_apart(with_cloud):
    page = _tab(with_cloud, "ambientes")
    cloud, pc, phone = (page.index(f"<h2>{name}</h2>") for name in ("Nuvem", "PC", "Telefone"))
    assert cloud < pc < phone
    assert pc < page.index("data-wake") < phone
    for piece in ("Conectar aparelho", "data-gemini-cloud", "Avisos no celular", "Widget na tela"):
        assert page.index(piece) > phone


def test_environments_without_a_cloud_say_so(client):
    page = _tab(client, "ambientes")
    assert "Não configurada" in page
    assert page.count("depende da nuvem") == 2


def test_every_item_has_an_icon_and_every_field_is_folded(with_cloud):
    for tab in ("apis", "ia", "ambientes"):
        page = _tab(with_cloud, tab)
        items = re.findall(
            r'<li class="integration".*?(?=<li class="integration"|</section>)', page, re.S
        )
        assert items
        for item in items:
            assert re.search(r'class="mark"><(img|span) class="glyph', item)
        folded = "".join(re.findall(r"<details.*?</details>", page, re.S))
        assert page.count('class="key-form"') == folded.count('class="key-form"')
        assert not re.search(r"<details[^>]*data-acc[^>]* open", page)


def test_times_from_the_database_are_shown_in_local_time():
    from gestao.web.pages import local_time

    aware = datetime(2026, 12, 23, 20, 14, tzinfo=UTC)
    here = aware.astimezone().strftime("%d/%m/%Y %H:%M")
    assert local_time(aware) == local_time(aware.replace(tzinfo=None)) == here


def test_agents_say_if_they_are_installed(client):
    client.app.state.settings.ai_antigravity_command = "cli-que-nao-existe {prompt}"
    page = _tab(client, "ia")
    assert "Claude Code" in page and "Antigravity" in page
    assert "Não encontrado" in page


def test_guides_open_in_the_language_of_the_screen(with_cloud):
    page = _tab(with_cloud, "ambientes")
    assert "docs/widgets.md" in page and "docs/alexa.md" in page
    english = {"accept-language": "en-US"}
    page = with_cloud.get("/integracoes?aba=ambientes", headers=english).text
    assert "docs/widgets.en.md" in page and "docs/alexa.en.md" in page
