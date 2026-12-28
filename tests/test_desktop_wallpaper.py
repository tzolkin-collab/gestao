"""O wallpaper 3D: o cursor que chega à cena e a pausa quando uma janela cobre a tela. A
camada da área de trabalho de verdade não é tocada nos testes."""

import threading
import time

from gestao import desktop_wallpaper
from gestao.desktop_wallpaper import Driver


class _Api:
    def __init__(self, x, y):
        self.x, self.y = x, y

    def GetCursorPos(self, point):  # noqa: N802 — nome da função do Windows
        point._obj.x, point._obj.y = self.x, self.y
        return True


def test_cursor_is_relative_to_the_monitor(monkeypatch):
    monitor = (1920, 0, 3840, 1080)  # o segundo monitor, à direita
    monkeypatch.setattr(desktop_wallpaper, "_api", lambda: _Api(2880, 540))
    assert desktop_wallpaper.cursor(monitor) == (0.0, 0.0)
    monkeypatch.setattr(desktop_wallpaper, "_api", lambda: _Api(1920, 0))
    assert desktop_wallpaper.cursor(monitor) == (-1.0, 1.0)  # canto de cima à esquerda
    monkeypatch.setattr(desktop_wallpaper, "_api", lambda: _Api(100, 500))
    assert desktop_wallpaper.cursor(monitor) is None  # em outro monitor: os olhos param


class _Window:
    def __init__(self):
        self.scripts = []

    def evaluate_js(self, script):
        self.scripts.append(script)


def _run(driver, seconds=0.45):
    thread = threading.Thread(target=driver.run)
    thread.start()
    time.sleep(seconds)
    driver.stop()
    thread.join(2)


def test_driver_sends_the_cursor_only_when_it_moves(monkeypatch):
    monkeypatch.setattr(desktop_wallpaper, "covered", lambda monitor, mine: False)
    monkeypatch.setattr(desktop_wallpaper, "cursor", lambda monitor: (0.25, -0.5))
    window = _Window()
    _run(Driver(window, (0, 0, 1920, 1080), set()))
    assert window.scripts == [
        "window.wallpaperPause?.(false)",
        "window.wallpaperCursor?.(0.25, -0.5)",
    ]


def test_driver_pauses_the_scene_under_a_full_screen_window(monkeypatch):
    monkeypatch.setattr(desktop_wallpaper, "covered", lambda monitor, mine: True)
    monkeypatch.setattr(desktop_wallpaper, "cursor", lambda monitor: (0.1, 0.1))
    window = _Window()
    _run(Driver(window, (0, 0, 1920, 1080), set()))
    assert window.scripts == ["window.wallpaperPause?.(true)"]  # pausado, nem o cursor vai


def test_pointer_event_is_relative_and_wheel_like_the_browser():
    monitor = (0, 0, 1920, 1080)
    assert desktop_wallpaper.pointer_event("down", 960, 540, monitor) == {
        "type": "down",
        "x": 0.5,
        "y": 0.5,
    }
    assert desktop_wallpaper.pointer_event("down", -5, 10, monitor) is None  # outro monitor
    up = desktop_wallpaper.pointer_event("wheel", 0, 0, monitor, 120 << 16)  # roda para a frente
    down = desktop_wallpaper.pointer_event("wheel", 0, 0, monitor, (-120 & 0xFFFF) << 16)
    assert up["delta"] == -120 and down["delta"] == 120


def test_pointer_only_passes_on_what_starts_on_the_desktop(monkeypatch):
    import queue

    free = {"spot": True}
    monkeypatch.setattr(desktop_wallpaper, "on_desktop", lambda x, y, mine: free["spot"])
    out = queue.Queue()
    pointer = desktop_wallpaper.Pointer((0, 0, 1000, 1000), {1}, out)

    pointer.handle("down", 500, 500)
    free["spot"] = False  # arrastou por cima de uma janela: continua sendo do wallpaper
    pointer.handle("move", 600, 500)
    pointer.handle("up", 700, 500)
    assert [e["type"] for e in out.queue] == ["down", "move", "up"]

    out.queue.clear()
    pointer.handle("down", 500, 500)  # clique numa janela: não é com o wallpaper
    pointer._last_move = 0
    pointer.handle("move", 510, 500)
    pointer.handle("up", 520, 500)
    pointer.handle("wheel", 520, 500, 120 << 16)
    assert list(out.queue) == []


class _PointerWindow:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def evaluate_js(self, script):
        self.calls.append(script)
        return self.answer if "wallpaperPointer" in script else None


def test_driver_sends_the_mouse_and_runs_what_the_page_asks():
    import json
    import queue

    events = queue.Queue()
    for event in (
        {"type": "move", "x": 0.1, "y": 0.1},
        {"type": "move", "x": 0.2, "y": 0.2},
        {"type": "up", "x": 0.2, "y": 0.2},
    ):
        events.put(event)
    window = _PointerWindow({"open": "/ia/notas?nota=a.md"})
    actions = []
    driver = Driver(window, (0, 0, 100, 100), set(), events=events, on_action=actions.append)
    driver.pointer()
    sent = [json.loads(call[call.index("(") + 1 : call.rindex(")")]) for call in window.calls]
    assert [e["x"] for e in sent] == [0.2, 0.2]  # os dois movimentos seguidos viram o último
    assert actions == [{"open": "/ia/notas?nota=a.md"}] * 2


def test_widgets_on_the_monitor_become_room_for_the_scene():
    monitor = (0, 0, 2000, 1000)
    rects = [(1600, 100, 1900, 500), (-800, 0, -100, 400)]  # um à direita; outro no outro monitor
    assert desktop_wallpaper.relative_rects(rects, monitor) == [[0.8, 0.1, 0.95, 0.5]]


def test_wallpaper_never_stays_on_top_when_it_cannot_go_behind_the_icons(monkeypatch):
    calls = []
    place = {"pinned": False, "pin_works": False}
    monkeypatch.setattr(desktop_wallpaper, "still_pinned", lambda hwnd: place["pinned"])

    def pin(hwnd, monitor):
        calls.append("pin")
        place["pinned"] = place["pin_works"]
        return place["pin_works"]

    monkeypatch.setattr(desktop_wallpaper, "pin_behind_icons", pin)
    monkeypatch.setattr(desktop_wallpaper, "hide", lambda hwnd: calls.append("hide"))
    driver = Driver(_Window(), (0, 0, 100, 100), set(), hwnd=7)

    driver.keep_in_place()  # o Explorer caiu: não volta, então esconde
    assert calls == ["pin", "hide"] and not driver.placed

    place["pin_works"] = True  # o Explorer voltou: põe de volta atrás dos ícones
    calls.clear()
    driver.keep_in_place()
    assert calls == ["pin"] and driver.placed

    calls.clear()
    driver.keep_in_place()  # no lugar: não mexe
    assert calls == []
