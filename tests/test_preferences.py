"""IA › Configurações: cada opção é guardada, e quem devia obedecer obedece."""

import json

import pytest
from tests.test_desktop_shell import _Window
from tests.test_phone_notice import _chat

from gestao import desktop_shell
from gestao.config import Settings
from gestao.desktop_shell import Layout, Shell
from gestao.services import claude_settings, phone_notice, preferences
from gestao.services.modules import SPEAKERS, VOICE_AGENTS, Switchboard

SCREEN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _no_registry(monkeypatch):
    """Nenhum teste liga o app no Windows de verdade."""
    state = {"on": False}
    monkeypatch.setattr(desktop_shell, "autostart_enabled", lambda: state["on"])
    monkeypatch.setattr(desktop_shell, "set_autostart", lambda on: state.update(on=on))


def test_factory_values_are_what_the_app_already_did(tmp_path):
    assert preferences.load(tmp_path) == preferences.DEFAULTS
    assert preferences.DEFAULTS["aviso_segundos"] == phone_notice.SLOW_SECONDS


def test_saves_one_key_and_ignores_a_damaged_file(tmp_path):
    preferences.save(tmp_path, {"enviar": "ctrl"})
    preferences.save(tmp_path, {"aviso_segundos": 180})
    assert preferences.load(tmp_path)["enviar"] == "ctrl"
    file = tmp_path / ".gestao" / preferences.FILE
    file.write_text('{"enviar": "sinal de fumaça", "aviso_segundos": 30}', encoding="utf-8")
    assert preferences.load(tmp_path) == {**preferences.DEFAULTS, "aviso_segundos": 30}
    file.write_text("{quebrado", encoding="utf-8")
    assert preferences.load(tmp_path) == preferences.DEFAULTS


@pytest.mark.parametrize(
    "bad",
    [
        {"nada": 1},
        {"enviar": "x"},
        {"aviso_segundos": True},
        {"modelo_antigravity": "a b; rm"},
        {"fixadas": ["../x"]},
    ],
)
def test_refuses_what_it_does_not_know(tmp_path, bad):
    with pytest.raises(ValueError):
        preferences.save(tmp_path, bad)


def test_pinned_chats_stay_in_order(tmp_path):
    pins = ["b" * 32, "a" * 32]
    preferences.save(tmp_path, {"fixadas": pins})
    assert preferences.load(tmp_path)["fixadas"] == pins


def test_only_the_owner_screen_changes_them(client):
    assert client.patch("/api/preferencias", json={"enviar": "ctrl"}).status_code == 403
    said = client.patch("/api/preferencias", json={"enviar": "ctrl"}, headers=SCREEN)
    assert said.json()["values"]["enviar"] == "ctrl"
    assert client.get("/api/preferencias").json()["values"]["enviar"] == "ctrl"
    assert "&#34;enviar&#34;: &#34;ctrl&#34;" in client.get("/ia").text  # a conversa já abre assim
    assert client.patch("/api/preferencias", json={"x": 1}, headers=SCREEN).status_code == 422


def test_start_with_windows_only_at_the_pc(client):
    assert client.post("/api/preferencias/iniciar", json={"on": True}).status_code == 403
    said = client.post("/api/preferencias/iniciar", json={"on": True}, headers=SCREEN)
    assert said.json() == {"on": True}
    assert client.get("/api/preferencias").json()["app"]["iniciar"] is True


def test_notices_follow_the_preferences(tmp_path):
    settings = Settings(vault_dir=tmp_path, remote_notify_ai=True)
    phone, windows = [], []

    def finish(seconds):
        thread = phone_notice.ai_finished(
            settings, _chat(), "done", seconds, phone.append, lambda *said: windows.append(said)
        )
        if thread:
            thread.join()

    finish(40)
    assert not phone and not windows
    preferences.save(tmp_path, {"aviso_segundos": 30, "aviso_celular": False})
    finish(40)
    assert not phone and windows[0][0] == "A IA terminou"
    preferences.save(tmp_path, {"aviso_windows": False, "aviso_celular": True})
    finish(40)
    assert len(phone) == len(windows) == 1


def test_the_app_shows_the_notice_only_out_of_focus(tmp_path, monkeypatch):
    shell = Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json"))
    shown = []
    shell._tray = type("Tray", (), {"notify": lambda _self, text, title: shown.append(title)})()
    board = Switchboard()
    board.tell("Cedo demais", "o app nem abriu")
    board.report(shell.app_state())
    board.tell("A IA terminou", "Proposta")
    asked = board.report(shell.app_state())
    assert board.report(shell.app_state()) == {}  # cada aviso vai uma vez só
    for front in (True, False):
        monkeypatch.setattr(desktop_shell, "in_front", lambda front=front: front)
        for name, value in asked.items():
            shell.obey(name, value)
    assert shown == ["A IA terminou"]


def test_the_app_changes_voice_and_who_answers(tmp_path):
    from gestao.desktop_voice import VOICES

    assert VOICES == SPEAKERS and tuple(VOICE_AGENTS) == desktop_shell.VOICE_AGENTS
    shell = Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json"))
    shell.obey("falante", "pf_dora")
    shell.obey("respondente", "antigravity")
    shell.obey("respondente", "outro")
    state = shell.app_state()
    assert (state["falante"], state["respondente"]) == ("pf_dora", "antigravity")
    board = Switchboard()
    board.report(state)
    assert board.extra("falante") == "pf_dora"


def test_atom_options_need_the_app_open(client):
    said = client.post("/api/preferencias/atom", json={"falante": "pf_dora"}, headers=SCREEN)
    assert said.status_code == 409


def test_claude_code_keys(tmp_path):
    file = claude_settings.path_of(tmp_path)
    file.parent.mkdir()
    file.write_text('{"permissions": {"allow": ["x"]}, "attribution": {"sessionUrl": false}}')
    assert claude_settings.view(claude_settings.read(tmp_path))["assinatura"] is True
    changes = {"language": "portuguese", "cleanupPeriodDays": 365, "assinatura": False}
    data = claude_settings.patch(tmp_path, changes)
    assert data["permissions"] == {"allow": ["x"]}  # o resto do arquivo não muda
    assert data["attribution"] == {"sessionUrl": False, "commit": "", "pr": ""}
    assert claude_settings.view(data)["assinatura"] is False
    data = claude_settings.patch(tmp_path, {"language": "", "assinatura": True})
    assert "language" not in data and data["attribution"] == {"sessionUrl": False}
    for bad in ({"cleanupPeriodDays": 1}, {"cleanupPeriodDays": True}, {"language": "klingon"}):
        with pytest.raises(claude_settings.SettingsError):
            claude_settings.patch(tmp_path, bad)
    assert json.loads(file.read_text(encoding="utf-8"))["cleanupPeriodDays"] == 365


def test_the_screen_has_a_control_for_each_option(client):
    page = client.get("/ia").text
    for key in preferences.DEFAULTS.keys() - {"fixadas", "barra"}:  # cada uma no próprio lugar
        assert f'data-pref="{key}"' in page
    for key in claude_settings.view({}):
        assert f'data-config-key="{key}"' in page
    assert "data-autostart" in page and 'data-atom="falante"' in page
    away = client.get("/ia", headers={"x-tzolkin-remote": "1"}).text
    for only_pc in ("data-autostart", "data-atom-ear", '"atom"'):
        assert only_pc not in away


def test_the_menu_names_no_single_ai(client, monkeypatch):
    """O app aceita qualquer IA: o menu diz "IAs", e a lista sai das que existem."""
    from gestao.services import agent_engines as engines

    mine = engines.Agent("ia-1", "Meu Llama", "x", motor="porta", model="llama", brand="Ollama")
    monkeypatch.setattr(engines, "EXTRAS", {"ia-1": mine})
    page = client.get("/ia").text
    menu = page.split('class="config-nav"')[1].split("</nav>")[0]
    assert "<span>IAs</span>" in menu
    assert not any(name in menu for name in engines.AGENTS.values())
    ais = page.split('class="config-ais"')[1].split("</section>")[0]
    assert "Meu Llama" in ais and "Adicionar outra IA" in ais
    for key, label in engines.AGENTS.items():
        assert label in ais
        assert f'data-config-section="ia-{key}"' in page
