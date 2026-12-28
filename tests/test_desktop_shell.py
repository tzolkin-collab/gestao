"""A casca da área de trabalho: onde os widgets ficam, fechar para a bandeja e o
comando de abrir com o Windows. As janelas de verdade não abrem nos testes."""

import json
import subprocess
import sys
import uuid

import pytest

from gestao import desktop_shell
from gestao.desktop_shell import BACKGROUND_FLAG, Layout, Shell, _WidgetApi


class _Event:
    def __init__(self) -> None:
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self, *args):
        return [handler(*args) for handler in self.handlers]


class _Window:
    def __init__(self) -> None:
        self.events = type("Events", (), {"closing": _Event()})()
        self.hidden = self.shown = self.destroyed = False
        self.url = None

    def hide(self):
        self.hidden = True

    def show(self):
        self.shown = True

    def load_url(self, url):
        self.url = url

    def destroy(self):
        self.destroyed = True


def test_layout_remembers_where_each_widget_is(tmp_path):
    file = tmp_path / "desktop.json"
    layout = Layout(file)
    assert layout.is_open("hoje")  # widget novo começa aberto
    layout.update("hoje", x=100, y=40)
    layout.update("hoje", width=360, open=False)
    layout.save()

    again = Layout(file)
    assert again.widget("hoje") == {"x": 100, "y": 40, "width": 360, "open": False}
    assert not again.is_open("hoje")

    # Guardado com a janela minimizada (a caixinha de 160x28): volta ao canto padrão.
    layout.update("hoje", x=160, y=1004, width=160, height=28, open=True)
    assert layout.widget("hoje") == {"open": True}

    file.write_text("não é json", encoding="utf-8")
    assert Layout(file).widgets == {}  # arquivo estragado não derruba o app


def test_first_spot_is_the_top_right_corner():
    spot = desktop_shell.default_spot("hoje", 1920)
    assert spot["x"] + spot["width"] + 24 == 1920 and spot["y"] == 24


def test_closing_the_window_hides_it_until_quit(tmp_path):
    window = _Window()
    shell = Shell("http://localhost:8400/", window, Layout(tmp_path / "d.json"))
    assert window.events.closing.fire() == [False]  # False cancela o fechamento
    assert window.hidden and not window.destroyed

    shell.show_main("/c/tarefas?open=1")
    assert window.shown and window.url == "http://localhost:8400/c/tarefas?open=1"

    shell.quit()
    assert window.destroyed and window.events.closing.fire() == [True]
    assert json.loads((tmp_path / "d.json").read_text(encoding="utf-8")) == {"widgets": {}}


def test_widget_opens_only_paths_of_the_app(tmp_path):
    window = _Window()
    api = _WidgetApi(Shell("http://localhost:8400", window, Layout(tmp_path / "d.json")))
    assert not api.abrir_no_app("https://exemplo.com")
    assert not api.abrir_no_app("//exemplo.com/x")
    assert window.url is None
    assert api.abrir_no_app("/c/tarefas")
    assert window.url == "http://localhost:8400/c/tarefas"


def test_autostart_opens_in_the_background():
    command = desktop_shell.autostart_command()
    assert command.endswith(BACKGROUND_FLAG) and command.startswith('"')


@pytest.mark.skipif(sys.platform != "win32", reason="mutex do Windows")
def test_second_app_opened_at_the_same_time_does_not_start(monkeypatch):
    monkeypatch.setattr(desktop_shell, "_WAKE_WAIT", 0.1)
    monkeypatch.setattr(desktop_shell, "_instance_lock", None)
    title = f"Teste Gestão {uuid.uuid4().hex}"  # nenhuma janela com esse nome
    assert desktop_shell.wake_running_app(title) is False  # o primeiro sobe
    assert desktop_shell.wake_running_app(title) is True  # o segundo desiste


class _WallpaperWindow(_Window):
    def __init__(self) -> None:
        super().__init__()
        names = ("shown", "closed", "before_show", "minimized", "moved", "resized")
        self.events = type("Events", (), {name: _Event() for name in names})()
        self.scripts = []

    def destroy(self):
        self.destroyed = True
        self.events.closed.fire()

    def evaluate_js(self, script):
        self.scripts.append(script)


@pytest.mark.skipif(sys.platform != "win32", reason="wallpaper só no Windows")
def test_wallpaper_turns_on_and_off_from_the_tray(tmp_path, monkeypatch):
    import webview

    from gestao import desktop_wallpaper

    made = []

    def create_window(title, url, **options):
        made.append((url, options))
        return _WallpaperWindow()

    monkeypatch.setattr(webview, "create_window", create_window)
    monkeypatch.setattr(desktop_wallpaper, "primary_monitor", lambda: (0, 0, 2560, 1440))
    layout = Layout(tmp_path / "d.json")
    shell = Shell("http://localhost:8400", _Window(), layout)

    shell.open_saved_widgets(1920)  # começa ligado
    url, options = made[-1]
    assert url == "http://localhost:8400/wallpaper"
    assert (options["width"], options["height"], options["focus"]) == (2560, 1440, False)
    assert shell.wallpaper is not None and layout.widgets["wallpaper"]["open"]

    window = shell.wallpaper
    shell.toggle_wallpaper()
    assert window.destroyed and shell.wallpaper is None
    assert not layout.widgets["wallpaper"]["open"]

    shell.toggle_wallpaper()  # ligado fica ligado na próxima vez que o app abrir
    again = Shell("http://localhost:8400", _Window(), layout)
    made.clear()
    again.open_saved_widgets(1920)
    assert "http://localhost:8400/wallpaper" in [url for url, _ in made]


@pytest.mark.skipif(sys.platform != "win32", reason="wallpaper só no Windows")
def test_wallpaper_starts_on_unless_it_was_turned_off(tmp_path, monkeypatch):
    from gestao import desktop_shell

    opened = []
    for saved, expected in (
        ({}, 1),
        ({"wallpaper": {"open": False}}, 0),
        ({"wallpaper": {"open": True}}, 1),
    ):
        path = tmp_path / f"desktop{len(opened)}.json"
        path.write_text(json.dumps({"widgets": saved}), encoding="utf-8")
        shell = desktop_shell.Shell("http://localhost:8400", _Window(), desktop_shell.Layout(path))
        calls = []
        monkeypatch.setattr(shell, "open_wallpaper", lambda calls=calls: calls.append(1))
        monkeypatch.setattr(shell, "open_widget", lambda *a, **k: None)
        shell.open_saved_widgets(1920)
        opened.append(len(calls))
        assert len(calls) == expected, saved


@pytest.mark.skipif(sys.platform != "win32", reason="wallpaper só no Windows")
def test_widgets_live_inside_the_wallpaper_while_it_is_on(tmp_path, monkeypatch):
    """Com o wallpaper ligado o Hoje é desenhado dentro dele: nenhuma janela solta abre, a
    bandeja liga e desliga o widget lá dentro, e "Nova tarefa" abre a caixinha de texto.
    Desligado o wallpaper, o Hoje volta a ser uma janela."""
    import webview

    from gestao import desktop_wallpaper

    made = []

    def create_window(title, url, **options):
        made.append(url)
        return _WallpaperWindow()

    monkeypatch.setattr(webview, "create_window", create_window)
    monkeypatch.setattr(desktop_wallpaper, "primary_monitor", lambda: (0, 0, 1920, 1080))
    monkeypatch.setattr(desktop_shell, "_screen_width", lambda: 1920)
    layout = Layout(tmp_path / "d.json")
    layout.update("hoje", open=True)
    shell = Shell("http://localhost:8400", _Window(), layout)

    shell.open_saved_widgets(1920)
    assert made == ["http://localhost:8400/wallpaper"]  # sem janela do Hoje
    assert shell.widget_shown("hoje")

    shell.toggle_widget("hoje")
    assert not layout.is_open("hoje") and not shell.widget_shown("hoje")
    assert shell.wallpaper.scripts[-2] == 'window.wallpaperWidgets?.({"hoje": false})'
    assert shell.wallpaper.scripts[-1] == 'window.wallpaperAgent?.("claude")'  # quem responde
    shell.toggle_widget("hoje")
    assert shell.wallpaper.scripts[-2] == 'window.wallpaperWidgets?.({"hoje": true})'

    shell.wallpaper_action({"add": "tarefa"})
    assert made[-1] == "http://localhost:8400/widgets/nova-tarefa" and shell.quick is not None
    shell.close_quick_task()
    assert shell.quick is None

    shell.close_wallpaper()
    assert made[-1] == "http://localhost:8400/widgets/hoje" and "hoje" in shell.widgets


def test_clicking_the_robot_turns_the_voice_on_and_listens(tmp_path):
    shell = Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json"))
    heard = []

    class _Assistant:
        on = False

        def listen(self):
            heard.append("listen")

    def start_voice():
        shell.assistant = _Assistant()
        shell.assistant.on = True

    shell.start_voice = start_voice
    shell.wallpaper_action({"listen": True})
    assert shell.assistant.on and heard == ["listen"]
    shell.wallpaper_action({"listen": True})  # já ligada: só ouve
    assert heard == ["listen", "listen"]


def test_a_site_from_the_wallpaper_opens_in_the_browser(tmp_path, monkeypatch):
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    shell = Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json"))
    shell.wallpaper_action({"url": "https://www.santuario.com.br/"})
    shell.wallpaper_action({"url": "file:///C:/Windows/system32/calc.exe"})
    assert opened == ["https://www.santuario.com.br/"]


def test_the_voice_bar_picks_who_answers_and_remembers(tmp_path):
    layout = Layout(tmp_path / "d.json")
    shell = Shell("http://localhost:8400", _Window(), layout)
    assert shell.voice_agent() == "claude"
    shell.wallpaper_action({"agent": "antigravity"})
    layout.save()  # o arquivo é gravado com atraso
    assert (
        Shell("http://localhost:8400", _Window(), Layout(tmp_path / "d.json")).voice_agent()
        == "antigravity"
    )
    shell.wallpaper_action({"agent": "qualquer"})  # só os dois que existem
    assert shell.voice_agent() == "antigravity"


_QUIT_WITH_A_STUCK_THREAD = """
import threading
from unittest.mock import MagicMock

from gestao import desktop, desktop_shell, logs

desktop_shell.wake_running_app = lambda title: False
desktop_shell.Shell = MagicMock()
logs.to_file = lambda path: None
desktop._Server = MagicMock()
desktop._wait_until_listening = lambda *args: None
desktop._claim_taskbar_identity = lambda: None
desktop.webview = MagicMock()
# A janela fechou, mas uma thread do pywebview ficou esperando por ela para sempre.
desktop.webview.start = lambda *a, **k: threading.Thread(target=threading.Event().wait).start()
desktop.main()
"""


def test_quitting_ends_the_process_even_with_a_stuck_thread():
    """Sem isto o processo ficava vivo e sem janela, e o gestão não abria mais."""
    done = subprocess.run([sys.executable, "-c", _QUIT_WITH_A_STUCK_THREAD], timeout=40)
    assert done.returncode == 0
