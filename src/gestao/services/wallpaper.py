"""O wallpaper de cada monitor, para o vidro dos widgets.

O WebView2 não deixa o desfoque do Windows passar pela página (a janela fica preta), então
o widget desenha ele mesmo, desfocado, o pedaço do wallpaper que está atrás dele: é o
que aparece atrás de um widget na área de trabalho. A imagem e o retângulo de cada
monitor vêm da interface IDesktopWallpaper do Windows (o slideshow troca a imagem; a
página pergunta de novo de tempos em tempos). Fora do Windows não há monitores e o
widget fica com o fundo sólido do cartão.
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

_CLSID = "C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD"  # DesktopWallpaper
_IID = "B92B56A9-8B55-4E14-9A89-0199BBB6F93B"  # IDesktopWallpaper
# Posição da tabela de métodos (depois dos 3 de IUnknown).
_RELEASE, _GET_WALLPAPER, _MONITOR_AT, _MONITOR_COUNT, _MONITOR_RECT = 2, 4, 5, 6, 7

# Como a imagem cobre o monitor (HKCU\Control Panel\Desktop\WallpaperStyle) → CSS.
_FITS = {"10": "cover", "6": "contain", "2": "100% 100%", "0": "auto", "22": "cover"}


@dataclass(frozen=True, slots=True)
class Monitor:
    left: int  # pixels físicos, na área de trabalho inteira (o primário começa em 0,0)
    top: int
    right: int
    bottom: int
    image: Path

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 16)]

    def __init__(self, text: str) -> None:
        super().__init__()
        ctypes.memmove(self.data, uuid.UUID(text).bytes_le, 16)


class _RECT(ctypes.Structure):
    _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]


def monitors() -> list[Monitor]:
    """Os monitores ligados (retângulo de verdade) e a imagem de cada um agora."""
    if sys.platform != "win32":
        return []
    try:
        return _ask_windows()
    except OSError:
        return []


def _ask_windows() -> list[Monitor]:
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.restype = ctypes.c_long
    # S_OK ou S_FALSE: esta linha de execução abriu o COM e fecha no fim. Outro modo já
    # aberto (RPC_E_CHANGED_MODE) também serve, mas não é ela quem fecha.
    opened = ole32.CoInitializeEx(None, 0x2) in (0, 1)
    obj = ctypes.c_void_p()
    table = None
    try:
        failed = ole32.CoCreateInstance(
            ctypes.byref(_GUID(_CLSID)),
            None,
            0x1 | 0x4,
            ctypes.byref(_GUID(_IID)),
            ctypes.byref(obj),
        )
        if failed or not obj:
            return []
        table = ctypes.cast(
            ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p)
        )

        def method(index: int, *argtypes):
            prototype = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
            return prototype(table[index])

        count = ctypes.c_uint()
        method(_MONITOR_COUNT, ctypes.POINTER(ctypes.c_uint))(obj, ctypes.byref(count))
        found: list[Monitor] = []
        for index in range(count.value):
            monitor_id = ctypes.c_wchar_p()
            path = ctypes.c_wchar_p()
            rect = _RECT()
            text = ctypes.POINTER(ctypes.c_wchar_p)
            if method(_MONITOR_AT, ctypes.c_uint, text)(obj, index, ctypes.byref(monitor_id)):
                continue
            method(_GET_WALLPAPER, ctypes.c_wchar_p, text)(obj, monitor_id, ctypes.byref(path))
            method(_MONITOR_RECT, ctypes.c_wchar_p, ctypes.POINTER(_RECT))(
                obj, monitor_id, ctypes.byref(rect)
            )
            # Monitores lembrados mas desligados vêm com retângulo vazio.
            if rect.right > rect.left and path.value and Path(path.value).is_file():
                found.append(
                    Monitor(rect.left, rect.top, rect.right, rect.bottom, Path(path.value))
                )
        return found
    finally:
        if table is not None:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[_RELEASE])(obj)
        if opened:
            ole32.CoUninitialize()


def fit() -> str:
    """O `background-size` do CSS que imita o encaixe escolhido no Windows."""
    if sys.platform != "win32":
        return "cover"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as key:
            style, _kind = winreg.QueryValueEx(key, "WallpaperStyle")
    except OSError:
        return "cover"
    return _FITS.get(str(style), "cover")
