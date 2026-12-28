"""Uma tecla global de segurar: avisa quando desce e quando sobe.

É a tecla de falar do Atom (desktop_voice.py): o microfone só vale enquanto ela está
presa, então não há o que adivinhar sobre quem ele está ouvindo. O Windows entrega a
descida pelo RegisterHotKey (que também tira a tecla do programa em foco); a subida não
tem aviso, e é vista conferindo a tecla a cada 20 ms.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT}
_KEYS = {"space": 0x20, "espaco": 0x20, "pause": 0x13, "insert": 0x2D, "scrolllock": 0x91}
DEFAULT_COMBOS = ("ctrl+space", "ctrl+shift+space")


def parse(combo: str) -> tuple[int, int]:
    """ "ctrl+space" → (modificadores, código da tecla). Vale espaço, F1 a F24, uma letra
    ou um número. Sem tecla reconhecida: (0, 0)."""
    mods, key = 0, 0
    for part in combo.lower().replace(" ", "").split("+"):
        if part in _MODS:
            mods |= _MODS[part]
        elif part in _KEYS:
            key = _KEYS[part]
        elif part[:1] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            key = 0x70 + int(part[1:]) - 1
        elif len(part) == 1 and part.isalnum():
            key = ord(part.upper())
        else:
            return 0, 0
    return mods, key


class HoldKey:
    """Registra a primeira combinação livre de `combos` e chama `on_down` / `on_up`."""

    def __init__(
        self,
        on_down: Callable[[], None],
        on_up: Callable[[], None],
        combos: tuple[str, ...] = DEFAULT_COMBOS,
    ) -> None:
        self.on_down, self.on_up = on_down, on_up
        self.combos = tuple(c for c in combos if parse(c)[1])
        self.combo = ""  # a que ficou registrada
        self._thread_id = 0
        self._ready = threading.Event()

    def start(self) -> str:
        """Sobe a escuta da tecla e devolve a combinação registrada (vazio: nenhuma livre)."""
        if sys.platform != "win32" or not self.combos:
            return ""
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(2)
        return self.combo

    def stop(self) -> None:
        if self._thread_id:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread_id = 0

    def _run(self) -> None:  # pragma: no cover - só no Windows, com teclado de verdade
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        key = 0
        for combo in self.combos:
            mods, key = parse(combo)
            if user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, key):
                self.combo = combo
                break
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId() if self.combo else 0
        self._ready.set()
        if not self.combo:
            log.warning("tecla de falar: nenhuma combinação livre entre %s", self.combos)
            return
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message != WM_HOTKEY:
                    continue
                self._call(self.on_down)
                while user32.GetAsyncKeyState(key) & 0x8000:
                    time.sleep(0.02)
                self._call(self.on_up)
        finally:
            user32.UnregisterHotKey(None, 1)

    @staticmethod
    def _call(function: Callable[[], None]) -> None:
        try:
            function()
        except Exception:  # noqa: BLE001 — um erro de quem ouve não derruba a tecla
            log.warning("tecla de falar: falhou ao avisar", exc_info=True)
