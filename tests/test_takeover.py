"""O usuário manda no mouse: a pausa, o Esc duas vezes e o destaque na tela. O ponteiro e o
teclado são de mentira: nenhum teste toca nos de verdade."""

import io
import threading

import pytest

from gestao.services import desktop, desktop_tools
from gestao.services.desktop import Desktop, DesktopError
from gestao.services.takeover import GRACE, IDLE, OUTSIDE, Held, Takeover


class Hand:
    def __init__(self):
        self.at, self.esc, self.now, self.log = (100, 100), False, 0.0, []
        self.guard = Takeover(
            lambda: self.at,
            lambda: self.esc,
            lambda: self.log.append("faixa"),
            lambda: self.log.append("livre"),
            lambda chats: self.log.append(chats),
            clock=lambda: self.now,
            thread=False,
        )

    def look(self, seconds=0.03):
        self.now += seconds
        return self.guard.look()

    def tap_esc(self):
        self.esc = True
        self.look()
        self.esc = False
        self.look()


def test_agent_moves_do_not_pause_and_the_user_does():
    hand = Hand()
    hand.guard.begin("a")
    hand.guard.place(lambda: setattr(hand, "at", (900, 500)))  # o agente foi clicar
    assert hand.look() and hand.guard.state("a") == ""
    hand.at = (910, 505)  # a mesa tremeu
    hand.look()
    assert hand.guard.state("a") == ""
    hand.at = (960, 505)
    hand.look()
    assert hand.guard.state("a") == "paused" and hand.log == ["faixa"]
    with pytest.raises(Held, match="mexeu no mouse"):
        hand.guard.begin("a")
    hand.guard.begin("b")  # outra conversa não foi pausada


def test_resume_gives_time_to_let_go_of_the_mouse():
    hand = Hand()
    hand.guard.begin("a")
    hand.at = (400, 100)
    hand.look()
    hand.guard.resume()
    assert hand.log[-1] == "livre"
    hand.guard.begin("a")
    hand.at = (700, 100)  # a mão ainda saindo do botão
    hand.look()
    assert hand.guard.state("a") == ""
    hand.look(GRACE + 1)
    hand.at = (900, 100)
    hand.look()
    assert hand.guard.state("a") == "paused"


def test_escape_twice_ends_and_only_a_new_request_frees():
    hand = Hand()
    hand.guard.begin("a")
    hand.tap_esc()
    hand.look(2)
    hand.tap_esc()  # devagar demais: foram dois Esc soltos
    assert hand.guard.state("a") == ""
    hand.tap_esc()
    assert hand.guard.state("a") == "ended" and hand.log[-1] == ["a"]
    hand.guard.resume()  # Continuar não desfaz o encerrar
    assert hand.guard.state("a") == "ended"
    hand.guard.resume("a")  # ele escreveu na conversa
    assert hand.guard.state("a") == ""


def test_the_agents_own_escape_does_not_count():
    hand = Hand()
    hand.guard.begin("a")
    for _ in range(2):
        with hand.guard.quiet():
            hand.esc = True
            hand.look()
            hand.esc = False
        hand.look()
    assert hand.guard.state("a") == ""


def test_watch_stops_when_the_agent_leaves():
    hand = Hand()
    hand.guard.begin("a")
    hand.at = (500, 500)
    assert hand.look(IDLE + 1) is False  # ninguém no controle: o mouse é só dele
    assert hand.guard.state("a") == "" and hand.log == []


def test_outside_chats_do_not_stay_blocked():
    hand = Hand()
    hand.guard.begin("")
    hand.guard.end()
    assert hand.guard.state("") == "ended" and hand.log[-1] == []
    hand.now += OUTSIDE + 1
    assert hand.guard.state("") == ""


def test_wait_returns_when_the_user_gives_it_back():
    hand = Hand()
    hand.guard.begin("a")
    hand.guard.pause()
    threading.Timer(0.05, hand.guard.resume).start()
    assert hand.guard.wait("a", 5) is True
    hand.guard.pause()
    with pytest.raises(Held):
        hand.guard.wait("a", 0.01)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(desktop, "_physical", lambda: None)
    monkeypatch.setattr(desktop, "_monitors", lambda: [(0, 0, 1920, 1080)])
    monkeypatch.setattr(desktop, "_cursor", lambda: (10, 10))
    found = Desktop(tmp_path)
    found.enable(True)
    found.guard = Takeover(lambda: (10, 10), lambda: False, thread=False)
    return found


def test_paused_actions_are_refused_and_the_owner_is_not(desk, monkeypatch):
    done = []
    monkeypatch.setattr(desk, "_do_type", lambda text: done.append(text) or {})
    desk.call("type", {"text": "um"}, chat="a")
    desk.guard.pause()
    with pytest.raises(DesktopError, match="pausado"):
        desk.call("type", {"text": "dois"}, chat="a")
    desk.call("type", {"text": "do celular"}, owner=True)
    desk.guard.resume("a")
    desk.call("type", {"text": "três"}, chat="a")
    assert done == ["um", "do celular", "três"]


def test_typing_stops_in_the_middle(desk, monkeypatch):
    sent = []

    def send(*keys):
        sent.append(keys)
        if len(sent) == 3:
            desk.guard.pause()

    monkeypatch.setattr(desktop, "_send", send)
    monkeypatch.setattr(desktop, "_key", lambda *a, **k: a)
    monkeypatch.setattr(desk, "_keyboard", lambda what: None)
    with pytest.raises(DesktopError, match="pausado"):
        desk.call("type", {"text": "texto comprido"}, chat="a")
    assert len(sent) == 3


def test_point_draws_without_taking_the_mouse(desk, monkeypatch):
    shown = []

    class Shown:
        def poll(self):
            return 0

        stdout = io.StringIO("clicou\n")

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(desktop, "_overlay", lambda data: shown.append(data) or Shown())
    with pytest.raises(DesktopError, match="captura"):
        desk.call("point", {"x": 1, "y": 1, "text": "aqui"})
    desk._frame = (0, 0, 1920, 1080, 0.5)
    said = desk.call(
        "point",
        {"x": 100, "y": 50, "text": "Clique  aqui", "width": 40, "height": 20, "wait": True},
    )
    assert "Ele clicou lá" in said["feito"] and "esperar" not in said
    assert shown[0]["alvo"] == [160, 80, 80, 40] and shown[0]["texto"] == "Clique aqui"
    assert desk.guard._active == {}  # apontar não assume o controle
    assert "computador_apontar" in desktop_tools.NAMES


def test_escape_stops_the_turn_and_a_message_frees(client, monkeypatch):
    from gestao.api import computer

    stopped = []
    monkeypatch.setattr(computer.agents, "stop", stopped.append)
    head = {"x-gestao-token": ""}
    client.get("/api/browser/status")
    head["x-gestao-token"] = client.app.state.browser_bridge.token()
    client.post("/api/computer/call", json={"action": "windows", "chat": "abc"}, headers=head)
    guard = client.app.state.desktop.guard
    guard._cursor, guard._esc, guard._thread = (lambda: (0, 0)), (lambda: False), False
    guard.begin("abc")
    guard.end()
    assert stopped == ["abc"]
    assert client.get("/api/computer/controle/abc").json() == {"state": "ended"}
    computer.user_wrote(type("R", (), {"app": client.app})(), "abc")
    assert client.get("/api/computer/controle/abc").json() == {"state": ""}
