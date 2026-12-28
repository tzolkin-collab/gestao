"""A casca do gestão na área de trabalho: widgets, ícone na bandeja e abrir com o Windows.

Fechar a janela principal não encerra mais o app: ela some e o gestão segue na bandeja,
para os widgets continuarem vivos. Sair de verdade é pelo menu da bandeja. Abrir o app
de novo (atalho, menu Iniciar) mostra a janela que já existe em vez de subir outro.

Cada widget é uma página do próprio servidor (`/widgets/<nome>`) numa janela sem moldura,
com cantos e sombra do Windows 11, fora da barra de tarefas. Onde ficou e o tamanho vão para
`data/desktop.json`.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import queue
import re
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from gestao.config import PROJECT_ROOT
from gestao.services import brand

LAYOUT_FILE = PROJECT_ROOT / "data" / "desktop.json"
BACKGROUND_FLAG = "--fundo"  # vindo do Windows ao ligar: só a bandeja e os widgets
_ICON = PROJECT_ROOT / "assets" / "tzolkin.ico"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "TzolkinGestao"
_SAVE_DELAY = 0.6  # arrastar dispara dezenas de "moveu"; grava só quando para
MIN_SIZE = (240, 180)  # menor widget aceito, em pixels lógicos
WALLPAPER = "wallpaper"  # chave do wallpaper 3D no desktop.json (ligado ou não)

log = logging.getLogger(__name__)
VOICE = "voz"  # chave do "Ouvir «Atom»" no desktop.json
VOICE_AGENTS = ("claude", "antigravity")  # quem pode responder ao Atom


def answers(name: object) -> bool:
    """Se a chave é de quem responde ao Atom: as do app ou uma cadastrada em Integrações
    (o servidor já conferiu a ficha dela)."""
    return name in VOICE_AGENTS or bool(re.fullmatch(r"ia-[0-9a-f]{8}", str(name)))


# Os widgets que existem: título da janela e tamanho inicial (em pixels lógicos).
WIDGETS: dict[str, dict[str, Any]] = {
    "hoje": {"label": "Hoje", "width": 340, "height": 600},
}


class Layout:
    """Onde cada widget está, o tamanho e se fica aberto. Grava em JSON com atraso."""

    def __init__(self, file: Path | None = None) -> None:
        self.file = file or LAYOUT_FILE
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        widgets = data.get("widgets") if isinstance(data, dict) else None
        self.widgets: dict[str, dict[str, Any]] = widgets if isinstance(widgets, dict) else {}

    def widget(self, name: str) -> dict[str, Any]:
        """O que ficou guardado. Tamanho abaixo do mínimo é de janela minimizada (a caixinha
        de 160x28 no canto da tela): lugar e tamanho são jogados fora e o widget volta ao
        canto padrão."""
        spot = self.widgets.get(name)
        if not isinstance(spot, dict):
            return {}
        spot = dict(spot)
        if (
            spot.get("width", MIN_SIZE[0]) < MIN_SIZE[0]
            or spot.get("height", MIN_SIZE[1]) < (MIN_SIZE[1])
        ):
            for key in ("x", "y", "width", "height"):
                spot.pop(key, None)
        return spot

    def is_open(self, name: str) -> bool:
        return bool(self.widget(name).get("open", True))  # novo widget começa aberto

    def update(self, name: str, **values: Any) -> None:
        with self._lock:
            self.widgets.setdefault(name, {}).update(values)
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(_SAVE_DELAY, self.save)
            self._timer.daemon = True
            self._timer.start()

    def save(self) -> None:
        with self._lock:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps({"widgets": self.widgets}, ensure_ascii=False, indent=2)
            self.file.write_text(text, encoding="utf-8")


def default_spot(name: str, screen_width: int) -> dict[str, int]:
    """Primeira vez: canto de cima à direita, com uma folga da borda."""
    size = WIDGETS[name]
    return {
        "x": max(0, screen_width - size["width"] - 24),
        "y": 24,
        "width": size["width"],
        "height": size["height"],
    }


# Abrir com o Windows: um valor em HKCU\...\Run, só para este usuário.


def autostart_command() -> str:
    launcher = Path(sys.prefix) / "Scripts" / "gestao-desktop.exe"
    if launcher.exists():
        return f'"{launcher}" {BACKGROUND_FLAG}'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw}" -m gestao.desktop {BACKGROUND_FLAG}'


def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, _RUN_NAME)
    except OSError:
        return False
    return bool(value)


def set_autostart(enabled: bool) -> None:
    if sys.platform != "win32":
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, _RUN_NAME)


# Janelas nativas.


def in_front() -> bool:
    """A janela que o usuário está usando agora é deste app?"""
    if sys.platform != "win32":
        return False
    import os

    owner = wintypes.DWORD()
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    front = wintypes.HWND(user32.GetForegroundWindow())
    user32.GetWindowThreadProcessId(front, ctypes.byref(owner))
    return owner.value == os.getpid()


_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000
_SW_SHOW, _SW_RESTORE = 5, 9


def _user32():
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
    return user32


def keep_off_taskbar(hwnd: int) -> None:
    """Janela de ferramenta: não aparece na barra de tarefas nem no Alt+Tab."""
    if sys.platform != "win32":
        return
    user32 = _user32()
    style = user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE)
    style = (style | _WS_EX_TOOLWINDOW) & ~_WS_EX_APPWINDOW
    user32.SetWindowLongPtrW(hwnd, _GWL_EXSTYLE, style)


_DWMWA_WINDOW_CORNER_PREFERENCE, _DWMWCP_ROUND = 33, 2


def round_corners(hwnd: int) -> None:
    """Cantos arredondados do Windows 11 numa janela sem moldura (a sombra já vem do
    pywebview com `shadow=True`). No Windows 10 não faz nada."""
    if sys.platform != "win32":
        return
    value = ctypes.c_int(_DWMWCP_ROUND)
    with contextlib.suppress(OSError):
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            _DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )


def _dress_widget(window: Any) -> None:
    hwnd = window.native.Handle.ToInt64()
    keep_off_taskbar(hwnd)
    round_corners(hwnd)


def _minimized(window: Any) -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(_user32().IsIconic(window.native.Handle.ToInt64()))
    except Exception:  # noqa: BLE001 — janela já fechada
        return False


_WS_EX_LAYERED, _LWA_ALPHA = 0x00080000, 0x2


def make_opaque(hwnd: int) -> None:
    """Tira a transparência total da janela que nasceu escondida (`hidden=True`: o
    pywebview zera a opacidade para ela não piscar, e ao ser mostrada ela volta em camadas
    com alfa 0, medido em 20/12/2026). Sem isto a janela abre no lugar certo, mas
    invisível: só se vê o fundo através dela, e os cliques passam direto. O alfa 0 só
    aparece depois de mostrar: chame depois do ShowWindow."""
    if sys.platform != "win32" or not hwnd:
        return
    user32 = _user32()
    if user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE) & _WS_EX_LAYERED:
        user32.SetLayeredWindowAttributes(wintypes.HWND(hwnd), 0, 255, _LWA_ALPHA)


def bring_to_front(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    user32 = _user32()
    user32.ShowWindow(hwnd, _SW_RESTORE if user32.IsIconic(hwnd) else _SW_SHOW)
    make_opaque(hwnd)
    user32.SetForegroundWindow(hwnd)


_instance_lock: Any = None  # o mutex fica aberto enquanto este gestão viver
_ERROR_ALREADY_EXISTS = 183
_WAKE_WAIT = 15.0  # o outro pode estar subindo: espera a janela dele aparecer


def wake_running_app(title: str) -> bool:
    """Já tem um gestão aberto (talvez só na bandeja, talvez ainda subindo): mostra a
    janela dele e avisa que este processo não precisa subir outro. Quem chega primeiro
    fica com um mutex do Windows com o nome do app; procurar só a janela deixava dois
    gestões abertos no mesmo segundo subirem juntos (e dividirem o mesmo navegador)."""
    global _instance_lock
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    name = "Local\\TzolkinGestao-" + "".join(c if c.isalnum() else "-" for c in title)
    handle = kernel32.CreateMutexW(None, False, name)
    if handle and ctypes.get_last_error() != _ERROR_ALREADY_EXISTS:
        _instance_lock = handle  # primeiro: este processo sobe o app
        return False
    deadline = time.monotonic() + _WAKE_WAIT
    while time.monotonic() < deadline:
        hwnd = _user32().FindWindowW(None, title)
        if hwnd:
            bring_to_front(hwnd)
            time.sleep(0.4)  # a janela é de outro processo: confere depois de ela reagir
            make_opaque(hwnd)
            break
        time.sleep(0.3)
    return True


CAMERA_TITLE = "Tzolkin · Câmera"


def _allow_camera(window: Any, base_url: str) -> None:
    """Deixa a página do modo câmera usar a webcam sem perguntar a cada abertura. Vale só
    para a câmera e só para o endereço do próprio app; se o gancho falhar, o WebView2
    pergunta a ele na janela, como faria sozinho."""
    try:
        from Microsoft.Web.WebView2.Core import (
            CoreWebView2PermissionKind,
            CoreWebView2PermissionState,
        )
        from System import Action

        form = window.native

        def decide(_sender: Any, args: Any) -> None:
            ours = str(args.Uri).startswith(base_url)
            if ours and args.PermissionKind == CoreWebView2PermissionKind.Camera:
                args.State = CoreWebView2PermissionState.Allow

        def hook() -> None:
            form.webview.CoreWebView2.PermissionRequested += decide

        form.Invoke(Action(hook))  # o WebView2 só aceita o gancho na linha da janela
    except Exception:
        log.exception("câmera: permissão fica com a pergunta do WebView2")


def _cursor_point() -> tuple[int, int]:
    """Onde está o cursor, em pixels da tela (fora do Windows, o canto)."""
    if sys.platform != "win32":
        return 0, 0
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


class _WidgetApi:
    """O que a página de um widget pode pedir (window.pywebview.api)."""

    def __init__(self, shell: Shell) -> None:
        self._shell = shell

    def abrir_no_app(self, caminho: str) -> bool:
        path = str(caminho or "")
        if not path.startswith("/") or path.startswith("//"):
            return False
        self._shell.show_main(path)
        return True

    def fechar_nova_tarefa(self) -> bool:
        self._shell.close_quick_task()
        return True


class Shell:
    """A janela principal, os widgets e a bandeja de um gestão aberto."""

    def __init__(self, base_url: str, main_window: Any, layout: Layout | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        # Para o próprio app falar com o servidor: por "localhost" o Windows tenta o IPv6
        # antes, e cada pedido perde dois segundos.
        self.server_url = self.base_url.replace("//localhost:", "//127.0.0.1:")
        self.main = main_window
        self.layout = layout or Layout()
        self.widgets: dict[str, Any] = {}
        self.wallpaper: Any = None
        self._driver: Any = None
        self._pointer: Any = None  # desktop_wallpaper.Pointer: o mouse na área de trabalho
        self.quick: Any = None  # a caixinha de nova tarefa, aberta pelo wallpaper
        self.camera: Any = None  # a janela do modo câmera
        self.assistant: Any = None  # desktop_voice.Assistant, quando a voz está ligada
        self.quitting = False
        self._tray: Any = None
        main_window.events.closing += self._on_main_closing

    # Janela principal.

    def _on_main_closing(self) -> bool:
        if self.quitting:
            return True
        self.main.hide()  # segue na bandeja
        return False

    def show_main(self, path: str | None = None) -> None:
        if path:
            self.main.load_url(self.base_url + path)
        self.main.show()
        # Sem janela nativa (outro sistema, ou nos testes): o show() já bastou.
        with contextlib.suppress(Exception):
            bring_to_front(self.main.native.Handle.ToInt64())

    # Widgets.

    def open_saved_widgets(self, screen_width: int) -> None:
        # O wallpaper fica ligado o tempo todo: só não abre se foi desligado na bandeja.
        # Com ele ligado, os widgets são desenhados dentro dele (wallpaper.js), sem janela.
        wallpaper_on = self.layout.widgets.get(WALLPAPER, {}).get("open", True)
        if not wallpaper_on or sys.platform != "win32":
            for name in WIDGETS:
                if self.layout.is_open(name):
                    self.open_widget(name, screen_width)
        if wallpaper_on:
            self.open_wallpaper()
        if self.layout.widgets.get(VOICE, {}).get("open"):  # o microfone só com o usuário ligando
            self.start_voice()

    def start_talk_key(self) -> None:
        """Com o "Ouvir Atom" desligado, sobe só a tecla de falar: o microfone fica
        fechado e abre enquanto ela está presa."""
        if self.assistant is None:
            self.start_voice(listening=False)

    def open_widget(self, name: str, screen_width: int = 1920) -> None:
        import webview

        if name in self.widgets:
            return
        spot = {**default_spot(name, screen_width), **self.layout.widget(name)}
        window = webview.create_window(
            f"Tzolkin · {WIDGETS[name]['label']}",
            f"{self.base_url}/widgets/{name}",
            width=int(spot["width"]),
            height=int(spot["height"]),
            x=int(spot["x"]),
            y=int(spot["y"]),
            min_size=MIN_SIZE,
            frameless=True,
            easy_drag=False,  # arrasta pelo cabeçalho (pywebview-drag-region), não pela lista
            shadow=True,  # sombra e cantos do próprio Windows (_dress_widget)
            background_color="#2a2a2a",  # só até a página pintar; é o cartão do escuro
            js_api=_WidgetApi(self),
        )
        if sys.platform == "win32":
            window.events.before_show += lambda: _dress_widget(window)
        # Minimizar todas (Win+M) também pega o widget, que sem botão na barra viraria uma
        # caixinha no canto: ele volta sozinho. Lugar e tamanho de minimizada não valem.
        window.events.minimized += lambda: window.restore()
        window.events.moved += lambda x, y: (
            None if _minimized(window) else self.layout.update(name, x=x, y=y)
        )
        window.events.resized += lambda width, height: (
            None
            if _minimized(window) or width < MIN_SIZE[0] or height < MIN_SIZE[1]
            else self.layout.update(name, width=width, height=height)
        )
        window.events.closed += lambda: self.widgets.pop(name, None)
        self.widgets[name] = window
        self.layout.update(name, open=True)

    def close_widget(self, name: str) -> None:
        window = self.widgets.pop(name, None)
        self.layout.update(name, open=False)
        if window is not None:
            window.destroy()

    def widget_shown(self, name: str) -> bool:
        """O widget está à vista: na janela dele ou, com o wallpaper ligado, dentro dele."""
        if self.wallpaper is not None:
            return self.layout.is_open(name)
        return name in self.widgets

    def push_widgets(self) -> None:
        """Diz ao wallpaper quais widgets mostrar ({"hoje": true})."""
        if self.wallpaper is None:
            return
        shown = {name: self.layout.is_open(name) for name in WIDGETS}
        with contextlib.suppress(Exception):
            self.wallpaper.evaluate_js(f"window.wallpaperWidgets?.({json.dumps(shown)})")
            agent = json.dumps(self.voice_agent())
            self.wallpaper.evaluate_js(f"window.wallpaperAgent?.({agent})")

    def toggle_widget(self, name: str) -> None:
        if self.wallpaper is not None:
            self.layout.update(name, open=not self.layout.is_open(name))
            self.push_widgets()
            return
        if name in self.widgets:
            self.close_widget(name)
        else:
            self.open_widget(name, _screen_width())

    # Wallpaper 3D (desktop_wallpaper.py): a cena atrás dos ícones, no monitor principal.

    def open_wallpaper(self) -> None:
        import webview

        if self.wallpaper is not None or sys.platform != "win32":
            return
        from gestao import desktop_wallpaper

        monitor = desktop_wallpaper.primary_monitor()
        window = webview.create_window(
            "Tzolkin · Wallpaper",
            f"{self.base_url}/wallpaper",
            x=monitor[0],
            y=monitor[1],
            width=monitor[2] - monitor[0],
            height=monitor[3] - monitor[1],
            frameless=True,
            focus=False,
            background_color="#000000",
        )

        def pin() -> None:
            hwnd = window.native.Handle.ToInt64()
            keep_off_taskbar(hwnd)
            # Sem a camada da área de trabalho (o Windows ainda abrindo, o Explorer
            # reiniciando) a janela fica escondida, e o Driver tenta pôr no lugar a cada 2 s.
            placed = desktop_wallpaper.pin_behind_icons(hwnd, monitor)
            events: queue.Queue = queue.Queue()
            self._pointer = desktop_wallpaper.Pointer(monitor, {hwnd}, events)
            threading.Thread(target=self._pointer.run, daemon=True).start()
            self._driver = desktop_wallpaper.Driver(
                window,
                monitor,
                {hwnd},
                events=events,
                on_action=self.wallpaper_action,
                hwnd=hwnd,
                widgets=self.widget_rects,
            )
            self._driver.placed = placed
            threading.Thread(target=self._driver.run, daemon=True).start()

        def closed() -> None:
            if self._driver is not None:
                self._driver.stop()
            if self._pointer is not None:
                self._pointer.stop()
            self._driver = None
            self._pointer = None
            self.wallpaper = None

        window.events.shown += pin
        window.events.closed += closed
        if hasattr(window.events, "loaded"):
            window.events.loaded += self.push_widgets
        self.wallpaper = window
        self.layout.update(WALLPAPER, open=True)
        # Os widgets passam para dentro do wallpaper: as janelas soltas fecham (sem mudar
        # se estão ligados, que vale para os dois lugares).
        for name in list(self.widgets):
            loose = self.widgets.pop(name)
            with contextlib.suppress(Exception):
                loose.destroy()

    def close_wallpaper(self) -> None:
        window = self.wallpaper
        self.layout.update(WALLPAPER, open=False)
        if window is not None:
            window.destroy()
        self.wallpaper = None
        # Sem wallpaper, os widgets ligados voltam a ser janelas soltas.
        for name in WIDGETS:
            if self.layout.is_open(name):
                self.open_widget(name, _screen_width())

    def toggle_wallpaper(self) -> None:
        if self.wallpaper is not None:
            self.close_wallpaper()
        else:
            try:
                self.open_wallpaper()
            except Exception:
                log.exception("wallpaper: não abriu")
                raise

    def wallpaper_event(self, event: dict[str, Any]) -> None:
        """Avisa a cena do que a voz ouviu (desktop_voice.py); sem wallpaper, nada. O modo
        câmera recebe o mesmo aviso, para a legenda (menos o nível do microfone)."""
        if self.wallpaper is not None:
            with contextlib.suppress(Exception):
                self.wallpaper.evaluate_js(f"window.wallpaperVoice?.({json.dumps(event)})")
        if self.camera is not None and "level" not in event:
            with contextlib.suppress(Exception):
                self.camera.evaluate_js(f"window.cameraVoice?.({json.dumps(event)})")

    # Modo câmera: a webcam ao fundo e os quadros do Atom por cima (camera.js). É uma
    # janela comum, com título, para o Meet ou o OBS capturarem.
    def open_camera(self) -> None:
        import webview

        if self.camera is not None:
            with contextlib.suppress(Exception):
                self.camera.show()
                bring_to_front(self.camera.native.Handle.ToInt64())
            return
        window = webview.create_window(
            CAMERA_TITLE,
            f"{self.base_url}/camera",
            width=1280,
            height=760,
            min_size=(640, 400),
            background_color="#0b0b0d",
        )
        self.camera = window
        window.events.shown += lambda: _allow_camera(window, self.base_url)
        window.events.closed += lambda: setattr(self, "camera", None)

    def close_camera(self) -> None:
        window, self.camera = self.camera, None
        if window is not None:
            with contextlib.suppress(Exception):
                window.destroy()

    def toggle_camera(self) -> None:
        if self.camera is not None:
            self.close_camera()
        else:
            self.open_camera()

    def watch_camera(self) -> None:
        """O Atom pede o modo câmera pelo servidor (painel_camera); o servidor é outro
        processo, então o app confere o pedido de dois em dois segundos e obedece."""

        def loop() -> None:
            import urllib.request

            seen: int | None = None
            while not self.quitting:
                time.sleep(2)
                try:
                    with urllib.request.urlopen(  # noqa: S310 — o próprio app, em localhost
                        f"{self.server_url}/api/atom/camera", timeout=3
                    ) as response:
                        state = json.loads(response.read())
                except Exception:  # noqa: BLE001 — servidor reiniciando: tenta na próxima
                    continue
                asked = int(state.get("pedido") or 0)
                if seen is None or asked < seen:
                    seen = asked  # o que já estava pedido antes de o app abrir não vale
                    continue
                if asked == seen:
                    continue
                seen = asked
                try:
                    if state.get("aberta"):
                        self.open_camera()
                    else:
                        self.close_camera()
                except Exception:
                    log.exception("câmera: não abriu")

        threading.Thread(target=loop, daemon=True, name="camera-pedidos").start()

    # Marketplace: a página liga e desliga as mesmas partes que a bandeja.

    def modules_state(self) -> dict[str, bool]:
        return {
            **{name: self.widget_shown(name) for name in WIDGETS},
            WALLPAPER: self.wallpaper is not None,
            VOICE: self.assistant is not None and bool(self.assistant.on),
            "camera": self.camera is not None,
        }

    def set_module(self, name: str, on: bool) -> None:
        """Deixa a parte ligada ou desligada. Já estando assim, não faz nada."""
        if self.modules_state().get(name) in (None, on):
            return
        if name in WIDGETS:
            self.toggle_widget(name)
        elif name == WALLPAPER:
            self.toggle_wallpaper()
        elif name == VOICE:
            self.toggle_voice()
        else:
            self.toggle_camera()
        if self._tray is not None:
            with contextlib.suppress(Exception):
                self._tray.update_menu()

    def notify(self, title: str, text: str) -> None:
        """Aviso do Windows, só com o gestão fora da frente: quem está nele já está vendo."""
        if self._tray is None or in_front():
            return
        with contextlib.suppress(Exception):  # o Windows corta: 63 letras e 255 letras
            self._tray.notify(text[:250], title[:60])

    def obey(self, name: str, value: Any) -> None:
        """O que o servidor trouxe: um módulo, a voz, quem responde ou avisos a mostrar."""
        if name == "avisos":
            for notice in value:
                self.notify(str(notice.get("titulo", "")), str(notice.get("texto", "")))
        elif name == "falante":
            self.set_voice_name(str(value))
        elif name == "respondente":
            if answers(value):
                self.set_voice_agent(str(value))
        else:
            self.set_module(name, bool(value))

    def app_state(self) -> dict[str, Any]:
        voice = {"falante": self.voice_name(), "respondente": self.voice_agent()}
        return {**self.modules_state(), **voice}

    def sync_modules(self) -> None:
        """Uma passada: conta ao servidor o que está ligado e faz o que a página pediu."""
        import urllib.request

        def tell() -> dict[str, Any]:
            request = urllib.request.Request(  # noqa: S310 — o próprio app, em localhost
                f"{self.server_url}/api/modules/app",
                data=json.dumps(self.app_state()).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310
                return json.loads(response.read())

        asked = tell()
        while asked:
            for name, value in asked.items():
                try:
                    self.obey(name, value)
                except Exception:
                    log.exception("módulo %s: não mudou", name)
            asked = tell()  # conta na hora como ficou: a página está esperando

    def watch_modules(self) -> None:
        def loop() -> None:
            while not self.quitting:
                with contextlib.suppress(Exception):  # servidor reiniciando: tenta na próxima
                    self.sync_modules()
                time.sleep(1)

        threading.Thread(target=loop, daemon=True, name="modulos").start()

    def widget_rects(self) -> list[tuple[int, int, int, int]]:
        """Onde estão os widgets abertos, em pixels da tela (o wallpaper deixa espaço)."""
        from gestao import desktop_wallpaper

        rects = []
        for window in list(self.widgets.values()):
            try:
                rect = desktop_wallpaper.window_rect(window.native.Handle.ToInt64())
            except Exception:  # noqa: BLE001 — widget fechando
                rect = None
            if rect:
                rects.append(rect)
        return rects

    def wallpaper_action(self, action: dict[str, Any]) -> None:
        """O que um clique no wallpaper pediu: abrir algo no gestão (uma nota, a sessão do
        agente) ou, no robô, ouvir um pedido. Clicar no robô com a voz desligada liga a voz:
        o clique já é o pedido para ele ouvir."""
        path = action.get("open")
        url = action.get("url")
        if isinstance(path, str) and path.startswith("/"):
            self.show_main(path)
        elif isinstance(url, str) and url.startswith(("https://", "http://")):
            import webbrowser

            webbrowser.open(url)  # um site da mídia do Atom, no navegador padrão
        elif action.get("add") == "tarefa":
            self.open_quick_task()
        elif action.get("listen"):
            if self.assistant is None or not self.assistant.on:
                self.start_voice()
            self.assistant.listen()
        elif answers(action.get("agent")):
            self.set_voice_agent(action["agent"])

    def open_quick_task(self) -> None:
        """A caixinha de nova tarefa, junto do cursor: o wallpaper fica atrás dos ícones e não
        recebe teclado, então o texto é digitado numa janela pequena por cima."""
        import webview

        if self.quick is not None:
            with contextlib.suppress(Exception):
                self.quick.show()
            return
        x, y = _cursor_point()
        self.quick = webview.create_window(
            "Tzolkin · Nova tarefa",
            f"{self.base_url}/widgets/nova-tarefa",
            width=380,
            height=64,
            x=max(0, x - 340),
            y=y + 12,
            frameless=True,
            on_top=True,
            focus=True,
            shadow=True,
            background_color="#16171f",
            js_api=_WidgetApi(self),
        )
        self.quick.events.closed += lambda: setattr(self, "quick", None)

    def close_quick_task(self) -> None:
        window, self.quick = self.quick, None
        if window is not None:
            with contextlib.suppress(Exception):
                window.destroy()

    # Voz ("Atom", desktop_voice.py).

    def start_voice(self, listening: bool = True) -> None:
        if self.assistant is None:
            from gestao.config import Settings
            from gestao.desktop_voice import Assistant

            settings = Settings()
            self.assistant = Assistant(
                self,
                settings.whisper_python,
                settings.vault_dir,
                agent=self.voice_agent(),
                models=settings.voice_models,
                voice=self.voice_name(),
                timings=Path(settings.vault_dir).parent / "voz-tempos.jsonl",
                talk_key=str(self.layout.widgets.get(VOICE, {}).get("tecla", "")),
            )
        self.assistant.start(listening)
        if listening:
            self.layout.update(VOICE, open=True)

    def stop_voice(self) -> None:
        """Para de ouvir o nome. A tecla de falar continua valendo."""
        if self.assistant is not None:
            self.assistant.start(listening=False)
        self.layout.update(VOICE, open=False)

    def voice_agent(self) -> str:
        """Quem responde ao Atom: "claude" (padrão) ou "antigravity"."""
        name = str(self.layout.widgets.get(VOICE, {}).get("agente", ""))
        return name if answers(name) else VOICE_AGENTS[0]

    def set_voice_agent(self, name: str) -> None:
        self.layout.update(VOICE, agente=name)
        if self.assistant is not None:
            self.assistant.agent = name
        if self.wallpaper is not None:
            with contextlib.suppress(Exception):
                self.wallpaper.evaluate_js(f"window.wallpaperAgent?.({json.dumps(name)})")

    def voice_name(self) -> str:
        from gestao.desktop_voice import VOICES

        name = str(self.layout.widgets.get(VOICE, {}).get("falante", ""))
        return name if name in VOICES else next(iter(VOICES))

    def set_voice_name(self, name: str) -> None:
        self.layout.update(VOICE, falante=name)
        if self.assistant is not None:
            self.assistant.set_voice(name)

    def toggle_voice(self) -> None:
        if self.assistant is not None and self.assistant.on:
            self.stop_voice()
        else:
            self.start_voice()

    # Bandeja.

    def start_tray(self, title: str) -> None:
        import pystray
        from PIL import Image

        def widget_item(name: str) -> Any:
            return pystray.MenuItem(
                f"Widget {WIDGETS[name]['label']}",
                lambda: self.toggle_widget(name),
                checked=lambda _item: self.widget_shown(name),
            )

        def voice_items() -> list[Any]:
            from gestao.desktop_voice import VOICES

            def pick(name: str) -> Any:
                return lambda: self.set_voice_name(name)

            def chosen(name: str) -> Any:
                return lambda _item: self.voice_name() == name

            return [
                pystray.MenuItem(label, pick(name), checked=chosen(name), radio=True)
                for name, label in VOICES.items()
            ]

        menu = pystray.Menu(
            pystray.MenuItem("Abrir o gestão", lambda: self.show_main(), default=True),
            pystray.Menu.SEPARATOR,
            *(widget_item(name) for name in WIDGETS),
            pystray.MenuItem(
                "Wallpaper 3D",
                self.toggle_wallpaper,
                checked=lambda _item: self.wallpaper is not None,
                visible=sys.platform == "win32",
            ),
            pystray.MenuItem(
                "Modo câmera",
                self.toggle_camera,
                checked=lambda _item: self.camera is not None,
            ),
            pystray.MenuItem(
                f"Ouvir «{brand.current().assistant}»",
                self.toggle_voice,
                checked=lambda _item: self.assistant is not None and self.assistant.on,
            ),
            pystray.MenuItem(f"Voz do {brand.current().assistant}", pystray.Menu(*voice_items())),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Iniciar com o Windows",
                lambda: set_autostart(not autostart_enabled()),
                checked=lambda _item: autostart_enabled(),
            ),
            pystray.MenuItem("Sair", self.quit),
        )
        self._tray = pystray.Icon("tzolkin-gestao", Image.open(_ICON), title, menu)
        self._tray.run_detached()

    def quit(self) -> None:
        self.quitting = True
        if self.assistant is not None:
            self.assistant.stop()
        self.layout.save()
        if self._tray is not None:
            self._tray.stop()
        for window in [*self.widgets.values(), self.wallpaper, self.camera]:
            if window is not None:
                window.destroy()
        self.main.destroy()


def _screen_width() -> int:
    import webview

    try:
        return int(webview.screens[0].width)
    except Exception:  # noqa: BLE001
        return 1920
