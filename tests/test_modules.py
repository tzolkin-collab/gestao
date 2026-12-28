"""Marketplace: a página pede, o app da área de trabalho obedece e conta como ficou."""

import io
import json
import threading
import time

import pytest
from tests.test_desktop_shell import _Window

from gestao.desktop_shell import WALLPAPER, WIDGETS, Layout, Shell
from gestao.services import owner_gate
from gestao.services.modules import MODULES, Switchboard
from gestao.services.remote_control import _allowed_remote_path

SCREEN = {"origin": "http://testserver"}


@pytest.fixture
def shell(tmp_path):
    """Um app de mentira: as janelas só marcam que abriram."""
    shell = Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json"))
    shell.open_wallpaper = lambda: setattr(shell, "wallpaper", _Window())
    shell.close_wallpaper = lambda: setattr(shell, "wallpaper", None)
    shell.open_camera = lambda: setattr(shell, "camera", _Window())
    return shell


def _app(client, shell, stop):
    """O laço do app, falando com o servidor de teste."""
    while not stop.is_set():
        asked = client.post("/api/modules/app", json=shell.modules_state()).json()
        for name, on in asked.items():
            shell.set_module(name, on)
        time.sleep(0.02)


def test_the_page_turns_a_module_on_and_off(client, shell):
    stop = threading.Event()
    client.post("/api/modules/app", json=shell.modules_state())
    thread = threading.Thread(target=_app, args=(client, shell, stop), daemon=True)
    thread.start()
    try:
        for on in (True, False):
            said = client.post("/api/modules/wallpaper", json={"on": on}, headers=SCREEN)
            assert said.status_code == 200, said.text
            assert said.json()["on"]["wallpaper"] is on
            assert (shell.wallpaper is not None) is on
    finally:
        stop.set()
        thread.join()


def test_only_the_app_screen_changes_modules(client, shell):
    client.post("/api/modules/app", json=shell.modules_state())
    for headers in ({}, {"origin": "https://outro.site"}):
        assert (
            client.post("/api/modules/voz", json={"on": True}, headers=headers).status_code == 403
        )
    assert client.post("/api/modules/nada", json={"on": True}, headers=SCREEN).status_code == 404
    assert not _allowed_remote_path("/api/modules/voz")  # nem pelo túnel do celular


def test_without_the_app_nothing_is_asked(client):
    assert client.get("/api/modules").json()["app"] is False
    said = client.post("/api/modules/voz", json={"on": True}, headers=SCREEN)
    assert said.status_code == 409 and "não está aberto" in said.json()["detail"]
    page = client.get("/marketplace?aba=partes").text
    assert page.count('role="switch"') == len(MODULES) == page.count(" disabled")


def test_a_request_nobody_took_does_not_run_later():
    board = Switchboard()
    assert board.ask("voz", True, wait=0.05) is False
    assert board.report({}) == {}


def test_the_phone_only_sees_what_is_on(client):
    client.post("/api/modules/app", json={"wallpaper": True})
    page = client.get("/marketplace?aba=partes", headers=dict(owner_gate.mark_headers())).text
    assert 'role="switch"' not in page and "data-modules" not in page
    assert page.count(">Ligado<") == 1 and page.count(">Desligado<") == len(MODULES) - 1


def test_the_app_knows_every_module_of_the_page(shell):
    assert set(shell.modules_state()) == set(MODULES)
    assert WALLPAPER in MODULES and set(WIDGETS) <= set(MODULES)
    shell.set_module("camera", False)  # já estava desligada: não abre
    assert shell.camera is None
    shell.set_module("camera", True)
    assert shell.camera is not None


def test_the_app_tells_the_result_right_away(shell, monkeypatch):
    """Um módulo que falha não derruba os outros, e o app conta como ficou na mesma volta."""
    told, answers = [], [{"wallpaper": True, "camera": True}, {}]

    def broken():
        raise RuntimeError("sem câmera")

    def urlopen(request, timeout):
        assert request.full_url.startswith("http://127.0.0.1:")  # "localhost" custa 2 s
        told.append(json.loads(request.data))
        return io.BytesIO(json.dumps(answers[len(told) - 1]).encode())

    shell.open_camera = broken
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    shell.sync_modules()
    assert [(t["wallpaper"], t["camera"]) for t in told] == [(False, False), (True, False)]
