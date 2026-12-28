"""O wallpaper 3D atrás dos ícones da área de trabalho (só Windows).

A página /wallpaper roda numa janela do pywebview que vira filha da camada da área de
trabalho, entre o papel de parede do Windows e os ícones:
- Windows 11 24H2 em diante: a camada é filha do Progman (o SHELLDLL_DefView dos ícones e
  um WorkerW com o papel de parede); a janela entra entre os dois.
- Antes: a mensagem 0x052C cria um WorkerW atrás da janela dos ícones e a janela vira
  filha dele.
Uma janela ali não recebe mouse: `Pointer` olha o mouse do sistema inteiro (sem engolir
nada) e repassa à página o que cai na área de trabalho vazia (clique, arrastar, roda), e
`Driver` manda o cursor, pausa a cena quando uma janela maximizada ou em tela cheia cobre
o monitor (não há o que ver, e a placa de vídeo fica livre para o que está na frente) e
põe a janela de volta no lugar se o Explorer a derrubar (reiniciou, mudou o tema).
"""

from __future__ import annotations

import ctypes
import json
import logging
import queue
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

log = logging.getLogger(__name__)

_SPAWN_WORKERW = 0x052C
_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_WS_CHILD = 0x40000000
_WS_POPUP = 0x80000000
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_SWP_NOACTIVATE = 0x0010
_SWP_NOZORDER = 0x0004
_SWP_SHOWWINDOW = 0x0040
_MONITOR_DEFAULTTOPRIMARY = 1
_DWMWA_CLOAKED = 14
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
_DESKTOP_CLASSES = {"Progman", "WorkerW", "SHELLDLL_DefView", "SysListView32"}
_WH_MOUSE_LL = 14
_GW_HWNDNEXT = 2
_SW_HIDE = 0
_GW_CHILD = 5
_WM_QUIT = 0x0012
_MOUSE = {
    0x0200: "move",
    0x0201: "down",
    0x0202: "up",
    0x0204: "rdown",
    0x0205: "rup",
    0x020A: "wheel",
}

Rect = tuple[int, int, int, int]  # esquerda, topo, direita, base em pixels físicos


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _api() -> Any:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    hwnd = wintypes.HWND
    user32.FindWindowW.restype = hwnd
    user32.FindWindowExW.restype = hwnd
    user32.FindWindowExW.argtypes = (hwnd, hwnd, wintypes.LPCWSTR, wintypes.LPCWSTR)
    user32.SendMessageTimeoutW.argtypes = (
        hwnd,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    user32.SetParent.restype = hwnd
    user32.SetParent.argtypes = (hwnd, hwnd)
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = (hwnd, ctypes.c_int)
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = (hwnd, ctypes.c_int, ctypes.c_ssize_t)
    user32.SetWindowPos.argtypes = (hwnd, hwnd, *([ctypes.c_int] * 4), wintypes.UINT)
    user32.MapWindowPoints.argtypes = (hwnd, hwnd, ctypes.POINTER(wintypes.POINT), wintypes.UINT)
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = (hwnd, wintypes.DWORD)
    user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO))
    user32.GetWindowRect.argtypes = (hwnd, ctypes.POINTER(wintypes.RECT))
    user32.IsWindowVisible.argtypes = (hwnd,)
    user32.IsIconic.argtypes = (hwnd,)
    user32.IsZoomed.argtypes = (hwnd,)
    user32.GetClassNameW.argtypes = (hwnd, wintypes.LPWSTR, ctypes.c_int)
    user32.WindowFromPoint.restype = hwnd
    user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    user32.GetParent.restype = hwnd
    user32.GetParent.argtypes = (hwnd,)
    user32.IsWindow.argtypes = (hwnd,)
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.CallNextHookEx.argtypes = (
        wintypes.HHOOK,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.SetWindowsHookExW.argtypes = (
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    )
    user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
    user32.PostThreadMessageW.argtypes = (
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    user32.GetWindow.restype = hwnd
    user32.GetWindow.argtypes = (hwnd, wintypes.UINT)
    user32.ShowWindow.argtypes = (hwnd, ctypes.c_int)
    return user32


def primary_monitor() -> Rect:
    user32 = _api()
    monitor = user32.MonitorFromPoint(wintypes.POINT(0, 0), _MONITOR_DEFAULTTOPRIMARY)
    info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    r = info.rcMonitor
    return (r.left, r.top, r.right, r.bottom)


def _desktop_layer(user32: Any) -> tuple[int, int | None]:
    """A janela que vai ser a mãe do wallpaper e, no Windows novo, a dos ícones (a nossa
    fica logo abaixo dela). Zero quando não achou."""
    progman = user32.FindWindowW("Progman", None)
    if not progman:
        return 0, None
    result = ctypes.c_size_t()
    for wparam, lparam in ((0xD, 0x1), (0, 0)):
        user32.SendMessageTimeoutW(
            progman, _SPAWN_WORKERW, wparam, lparam, 0, 1000, ctypes.byref(result)
        )
    if user32.FindWindowExW(progman, None, "WorkerW", None):  # 24H2 em diante
        return progman, user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd: int, _lparam: int) -> bool:
        if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            worker = user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if worker:
                found.append(worker)
                return False
        return True

    user32.EnumWindows(each, 0)
    return (found[0] if found else 0), None


def hide(hwnd: int) -> None:
    """Esconde a janela. Um wallpaper fora da camada da área de trabalho fica por cima de
    tudo, sem borda nem botão de fechar: escondido é o único lugar seguro para ele."""
    if sys.platform == "win32" and hwnd:
        _api().ShowWindow(hwnd, _SW_HIDE)


def pin_behind_icons(hwnd: int, monitor: Rect) -> bool:
    """Põe a janela na camada da área de trabalho, cobrindo o monitor. False se o Windows
    não tem a camada (outro shell no lugar do Explorer): a janela fica onde está."""
    if sys.platform != "win32":
        return False
    user32 = _api()
    parent, icons = _desktop_layer(user32)
    if not parent:
        log.warning("wallpaper: não achei a camada da área de trabalho; escondido até ela voltar")
        hide(hwnd)
        return False
    style = user32.GetWindowLongPtrW(hwnd, _GWL_STYLE)
    style = (style & ~(_WS_POPUP | _WS_CAPTION | _WS_THICKFRAME)) | _WS_CHILD
    user32.SetWindowLongPtrW(hwnd, _GWL_STYLE, style)
    user32.SetParent(hwnd, parent)
    # O canto do monitor nas coordenadas da mãe (ela cobre todos os monitores).
    corner = wintypes.POINT(monitor[0], monitor[1])
    user32.MapWindowPoints(None, parent, ctypes.byref(corner), 1)
    flags = _SWP_NOACTIVATE | _SWP_SHOWWINDOW | (0 if icons else _SWP_NOZORDER)
    user32.SetWindowPos(
        hwnd,
        icons or None,
        corner.x,
        corner.y,
        monitor[2] - monitor[0],
        monitor[3] - monitor[1],
        flags,
    )
    return True


def covered(monitor: Rect, mine: set[int]) -> bool:
    """Alguma janela maximizada ou em tela cheia esconde o monitor inteiro?"""
    if sys.platform != "win32":
        return False
    user32 = _api()
    dwmapi = ctypes.WinDLL("dwmapi")
    primary = user32.MonitorFromPoint(
        wintypes.POINT(monitor[0], monitor[1]), _MONITOR_DEFAULTTOPRIMARY
    )
    hit: list[int] = []
    name = ctypes.create_unicode_buffer(64)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd: int, _lparam: int) -> bool:
        if hwnd in mine or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        ex = user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE)
        if ex & (_WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE):
            return True  # sobreposições que deixam ver o que está atrás
        cloaked = wintypes.DWORD()
        dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True  # em outra área de trabalho virtual, ou um app suspenso
        user32.GetClassNameW(hwnd, name, 64)
        if name.value in _SHELL_CLASSES:
            return True
        if user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTOPRIMARY) != primary:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        full = (
            rect.left <= monitor[0]
            and rect.top <= monitor[1]
            and rect.right >= monitor[2]
            and rect.bottom >= monitor[3]
        )
        if user32.IsZoomed(hwnd) or full:
            hit.append(hwnd)
            return False
        return True

    user32.EnumWindows(each, 0)
    return bool(hit)


def cursor(monitor: Rect) -> tuple[float, float] | None:
    """O cursor em -1..1 no monitor (y para cima, como na cena), ou None fora dele."""
    point = wintypes.POINT()
    if not _api().GetCursorPos(ctypes.byref(point)):
        return None
    left, top, right, bottom = monitor
    if not (left <= point.x < right and top <= point.y < bottom):
        return None
    x = (point.x - left) / max(1, right - left) * 2 - 1
    y = -((point.y - top) / max(1, bottom - top) * 2 - 1)
    return round(x, 3), round(y, 3)


def still_pinned(hwnd: int) -> bool:
    """A janela continua visível, filha da camada da área de trabalho e na frente do papel
    de parede do Windows? (Trocar o papel de parede ou o tema, ou o Explorer reiniciar,
    põe o WorkerW do papel de parede na frente dela: o wallpaper "some".)"""
    user32 = _api()
    parent = user32.GetParent(hwnd)
    if not parent or not user32.IsWindow(parent) or not user32.IsWindowVisible(hwnd):
        return False
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(parent, name, 64)
    if name.value not in ("Progman", "WorkerW"):
        return False
    # Os filhos vêm do topo para baixo: nenhum WorkerW pode vir antes da nossa janela.
    child = user32.GetWindow(parent, _GW_CHILD)
    while child and child != hwnd:
        user32.GetClassNameW(child, name, 64)
        if name.value == "WorkerW":
            return False
        child = user32.GetWindow(child, _GW_HWNDNEXT)
    return bool(child)


def relative_rects(rects: list[Rect], monitor: Rect) -> list[list[float]]:
    """As janelas (widgets) que caem no monitor, em 0..1 dele, para a cena deixar espaço."""
    left, top, right, bottom = monitor
    width, height = max(1, right - left), max(1, bottom - top)
    out = []
    for r in rects:
        if r[2] <= left or r[0] >= right or r[3] <= top or r[1] >= bottom:
            continue
        out.append(
            [
                round((max(r[0], left) - left) / width, 4),
                round((max(r[1], top) - top) / height, 4),
                round((min(r[2], right) - left) / width, 4),
                round((min(r[3], bottom) - top) / height, 4),
            ]
        )
    return out


def window_rect(hwnd: int) -> Rect | None:
    user32 = _api()
    if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (rect.left, rect.top, rect.right, rect.bottom)


def on_desktop(x: int, y: int, mine: set[int]) -> bool:
    """O ponto cai na área de trabalho vazia (ou no próprio wallpaper), sem janela na frente?"""
    user32 = _api()
    hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
    if not hwnd:
        return False
    if hwnd in mine:
        return True
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, name, 64)
    return name.value in _DESKTOP_CLASSES


def pointer_event(kind: str, x: int, y: int, monitor: Rect, data: int = 0) -> dict | None:
    """Um evento do mouse para a página: posição de 0 a 1 no monitor; a roda como no
    navegador (positivo = rolar para baixo). None fora do monitor."""
    left, top, right, bottom = monitor
    if not (left <= x < right and top <= y < bottom):
        return None
    event: dict[str, Any] = {
        "type": kind,
        "x": round((x - left) / max(1, right - left), 4),
        "y": round((y - top) / max(1, bottom - top), 4),
    }
    if kind == "wheel":
        event["delta"] = -ctypes.c_short((data >> 16) & 0xFFFF).value
    return event


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class Pointer:
    """Olha o mouse do sistema (hook WH_MOUSE_LL, na própria thread) e põe em `out` o que
    começa na área de trabalho vazia: clique, arrastar e roda; o movimento solto só umas
    30 vezes por segundo, para o destaque de passar o mouse. Não engole nada: o Windows
    recebe tudo como antes."""

    def __init__(self, monitor: Rect, mine: set[int], out: queue.Queue) -> None:
        self.monitor = monitor
        self.mine = mine
        self.out = out
        self.thread_id = 0
        self._held = False  # botão apertado que começou na área de trabalho
        self._last_move = 0.0
        self._proc: Any = None

    def handle(self, kind: str, x: int, y: int, data: int = 0) -> None:
        now = time.monotonic()
        if kind == "move":
            if not self._held:
                if now - self._last_move < 0.033 or not on_desktop(x, y, self.mine):
                    return
            elif now - self._last_move < 0.016:
                return
            self._last_move = now
        elif kind in ("down", "rdown"):
            self._held = on_desktop(x, y, self.mine)
            if not self._held:
                return
        elif kind in ("up", "rup"):
            if not self._held:
                return
            self._held = False
        elif kind == "wheel" and not on_desktop(x, y, self.mine):
            return
        event = pointer_event(kind, x, y, self.monitor, data)
        if event:
            self.out.put(event)

    def run(self) -> None:
        user32 = _api()
        kernel32 = ctypes.WinDLL("kernel32")
        self.thread_id = kernel32.GetCurrentThreadId()
        hook_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
        )

        def proc(code: int, wparam: int, lparam: int) -> int:
            kind = _MOUSE.get(wparam) if code >= 0 else None
            if kind:
                try:
                    info = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                    self.handle(kind, info.pt.x, info.pt.y, info.mouseData)
                except Exception:  # noqa: BLE001 — o mouse do sistema nunca pode travar
                    log.debug("wallpaper: evento do mouse", exc_info=True)
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = hook_type(proc)  # guardado: o Windows chama enquanto a thread vive
        hook = user32.SetWindowsHookExW(
            _WH_MOUSE_LL, ctypes.cast(self._proc, ctypes.c_void_p), None, 0
        )
        if not hook:
            log.warning("wallpaper: sem o mouse do sistema (hook recusado)")
            return
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        if self.thread_id:
            _api().PostThreadMessageW(self.thread_id, _WM_QUIT, 0, 0)


class Driver:
    """Roda numa thread enquanto o wallpaper existir: repassa o mouse que `Pointer` pegou
    (a página responde o que fazer, como abrir uma nota), o cursor dez vezes por segundo
    (só quando muda), a cada segundo se a cena pode pausar e onde estão os widgets (a cena
    abre espaço para eles) e, a cada dois, se a janela continua no lugar."""

    def __init__(
        self,
        window: Any,
        monitor: Rect,
        mine: set[int],
        events: queue.Queue | None = None,
        on_action: Callable[[dict], None] | None = None,
        hwnd: int = 0,
        widgets: Callable[[], list[Rect]] | None = None,
    ) -> None:
        self.window = window
        self.monitor = monitor
        self.mine = mine
        self.events = events if events is not None else queue.Queue()
        self.on_action = on_action or (lambda _action: None)
        self.hwnd = hwnd
        self.widgets = widgets or (lambda: [])
        self._avoid: list = []  # a página começa sem widget para evitar
        self.paused: bool | None = None
        self.placed = True  # atrás dos ícones; False: escondida, esperando a camada voltar
        self._stop = threading.Event()
        self._last: tuple[float, float] | None = None

    def stop(self) -> None:
        self._stop.set()

    def keep_in_place(self) -> None:
        """Se a janela saiu de trás dos ícones (o Explorer reiniciou, trocou o tema), põe de
        volta; se não der, esconde e tenta de novo na próxima volta. Nunca fica por cima."""
        if still_pinned(self.hwnd):
            if not self.placed:
                log.info("wallpaper: de volta atrás dos ícones")
            self.placed = True
            return
        if pin_behind_icons(self.hwnd, self.monitor) and still_pinned(self.hwnd):
            if not self.placed:
                log.info("wallpaper: de volta atrás dos ícones")
            self.placed = True
            return
        hide(self.hwnd)
        if self.placed:
            log.warning("wallpaper: não ficou atrás dos ícones; escondido até conseguir")
        self.placed = False

    def pointer(self, first: dict | None = None) -> None:
        """Manda à página o que chegou do mouse; vários movimentos seguidos viram o último."""
        batch: list[dict] = [first] if first else []
        while True:
            try:
                batch.append(self.events.get_nowait())
            except queue.Empty:
                break
        for i, event in enumerate(batch):
            if event["type"] == "move" and i + 1 < len(batch) and batch[i + 1]["type"] == "move":
                continue
            action = self.window.evaluate_js(f"window.wallpaperPointer?.({json.dumps(event)})")
            if isinstance(action, dict) and action:
                self.on_action(action)

    def run(self) -> None:
        clock = {"cursor": 0.0, "cover": 0.0, "pin": time.monotonic()}
        while not self._stop.is_set():
            try:
                first = self.events.get(timeout=0.03)  # acorda no clique, sem esperar
            except queue.Empty:
                first = None
            if self._stop.is_set():
                break
            now = time.monotonic()
            try:
                if not self.paused:
                    self.pointer(first)
                if now - clock["cover"] >= 1:
                    clock["cover"] = now
                    hidden = covered(self.monitor, self.mine)
                    if hidden != self.paused:
                        self.paused = hidden
                        self.window.evaluate_js(f"window.wallpaperPause?.({str(hidden).lower()})")
                    avoid = relative_rects(self.widgets(), self.monitor)
                    if avoid != self._avoid:
                        self._avoid = avoid
                        self.window.evaluate_js(f"window.wallpaperAvoid?.({json.dumps(avoid)})")
                if self.hwnd and now - clock["pin"] >= 2:
                    clock["pin"] = now
                    self.keep_in_place()
                if not self.paused and now - clock["cursor"] >= 0.1:
                    clock["cursor"] = now
                    spot = cursor(self.monitor)
                    if spot and spot != self._last:
                        self._last = spot
                        self.window.evaluate_js(f"window.wallpaperCursor?.({spot[0]}, {spot[1]})")
            except Exception:  # noqa: BLE001 — janela fechando: a thread acaba no stop()
                log.debug("wallpaper: volta do driver falhou", exc_info=True)
