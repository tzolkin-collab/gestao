"""Controle nativo do computador: as travas (chave geral, aprovação por programa, lista
proibida) e o caminho das ferramentas. Nenhum teste mexe no mouse ou no teclado."""

import os
import struct
import zlib

import pytest

from gestao.services import desktop, desktop_tools
from gestao.services.desktop import Desktop, DesktopError


def test_png_is_a_valid_image():
    blue_red = bytes([255, 0, 0, 0, 0, 0, 255, 0])  # BGRA: um pixel azul, um vermelho
    data = desktop.png(blue_red, 2, 1)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", data[16:24]) == (2, 1)
    size = struct.unpack(">I", data[33:37])[0]
    assert zlib.decompress(data[41 : 41 + size]) == b"\x00" + bytes([0, 0, 255, 255, 0, 0])


def test_switch_and_approvals(tmp_path):
    asked = []
    answers = iter(["deny", "timeout", "once", "always"])

    def ask(app, what):
        asked.append((app, what))
        return next(answers)

    desk = Desktop(tmp_path, ask=ask)
    assert desk.status()["enabled"] is False and desk.status()["apps"] == []
    if desktop.WINDOWS:
        with pytest.raises(DesktopError, match="desligado"):
            desk.call("screenshot", {})
    desk.enable(True)
    assert Desktop(tmp_path).status()["enabled"] is True  # fica guardado

    with pytest.raises(DesktopError, match="própria Gestão"):
        desk._allowed(os.getpid(), "python.exe", "clicar")
    with pytest.raises(DesktopError, match="sistema"):
        desk._allowed(1, "", "clicar")
    with pytest.raises(DesktopError, match="senhas"):
        desk._allowed(1, "keepass.exe", "digitar")
    assert asked == []  # nada disso chega a perguntar

    with pytest.raises(DesktopError, match="negou"):
        desk._allowed(1, "notepad.exe", "digitar")
    with pytest.raises(DesktopError, match="não respondeu"):
        desk._allowed(1, "notepad.exe", "digitar")
    desk._allowed(1, "notepad.exe", "digitar")  # só desta vez
    desk._allowed(1, "notepad.exe", "clicar")  # não pergunta de novo
    desk._allowed(1, "calc.exe", "clicar")  # sempre
    assert [a for a, _ in asked] == ["notepad.exe"] * 3 + ["calc.exe"]
    assert desk.status()["apps"] == ["calc.exe"] and desk.status()["session"] == ["notepad.exe"]
    assert Desktop(tmp_path).status()["session"] == []  # "só desta vez" não fica guardado

    desk.forget("calc.exe")
    desk.enable(False)
    assert desk.status() == {
        "enabled": False,
        "apps": [],
        "session": [],
        "supported": desktop.WINDOWS,
    }


def test_a_click_is_refused_when_the_screen_changed_there(tmp_path, monkeypatch):
    width, height = 200, 100
    blank = bytes(width * height * 4)
    popup = bytearray(blank)
    for row in range(20, 80):  # um aviso abriu na metade direita
        at = (row * width + 100) * 4
        popup[at : at + 400] = b"\xff" * 400
    desk = Desktop(tmp_path)
    desk._frame, desk._seen = (0, 0, width, height, 1.0), blank
    monkeypatch.setattr(desktop, "_pixels", lambda _: (bytes(popup), width, height))
    with pytest.raises(DesktopError, match="tela mudou"):
        desk._still_there(150, 50)
    desk._still_there(20, 50)  # do outro lado nada mudou
    desk._seen = None  # toque do dono, sem captura
    desk._still_there(150, 50)


def test_routes(client):
    assert client.get("/api/computer/status").json()["enabled"] is False
    call = {"action": "windows", "params": {}}
    assert client.post("/api/computer/call", json=call).status_code == 403
    client.get("/api/browser/status")
    token = client.app.state.browser_bridge.token()
    head = {"x-gestao-token": token}
    off = client.post("/api/computer/call", json=call, headers=head).json()
    assert off["ok"] is False
    # A chave só liga pela tela (um POST do navegador traz a origem); um comando solto não.
    assert client.post("/api/computer/enable", json={"enabled": True}).status_code == 403
    evil = {"origin": "https://site-qualquer.com"}
    assert (
        client.post("/api/computer/enable", json={"enabled": True}, headers=evil).status_code == 403
    )
    mine = {"origin": "http://testserver"}
    on = client.post("/api/computer/enable", json={"enabled": True}, headers=mine)
    assert on.status_code == 200 and on.json()["enabled"] is True
    bad = client.post(
        "/api/computer/call", json={"action": "click", "params": {"z": 1}}, headers=head
    ).json()
    assert bad["ok"] is False


def test_tools_translate(monkeypatch, tmp_path):
    sent = {}

    def ask_app(area, action, mapping, args, port, state_dir):
        sent.update(area=area, action=action, params={mapping[k]: v for k, v in args.items()})
        return {"feito": "Clique em (10, 20).", "janela": "Sem título", "app": "notepad.exe"}

    monkeypatch.setattr(desktop_tools, "ask_app", ask_app)
    text = desktop_tools.call(
        "computador_clicar", {"x": 10, "y": 20, "duplo": True}, 8400, tmp_path
    )
    assert sent == {
        "area": "computer",
        "action": "click",
        "params": {"x": 10, "y": 20, "double": True, "see": True},  # a tela volta junto
    }
    assert "Clique em (10, 20)." in text and "Em foco: Sem título (notepad.exe)" in text
