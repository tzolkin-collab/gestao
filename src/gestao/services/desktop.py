"""Controle nativo do computador para os agentes: ver a tela, mouse, teclado e janelas.

Só Windows, só com o que já vem no sistema (user32 e gdi32 por ctypes). Roda dentro do
app, que é quem está na sessão do usuário. Quatro travas:

- chave geral, desligada de fábrica: sem ela o agente não vê nem toca em nada;
- aprovação por aplicativo: antes de clicar ou digitar num programa, o usuário responde
  a uma caixa do Windows (sempre, só desta vez, negar);
- o mouse é do usuário: mexeu, o agente pausa; Esc duas vezes, encerra (takeover.py);
- programas que nunca entram: gerenciadores de senha, telas de login e elevação do
  Windows e a janela da própria Gestão (onde ficam a chave e as aprovações).
"""

import ctypes
import json
import os
import struct
import subprocess
import sys
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gestao.services import brand, takeover

WINDOWS = sys.platform == "win32"
MAX_WIDTH = 1568  # a captura é reduzida a essa largura; os cliques usam os pixels dela
ASK_SECONDS = 60
WAIT_SECONDS = 40  # a captura espera isto por quem pausou; o pedido do agente cabe nisso

# O que toma o mouse ou o teclado. Ver a tela não toma, mas espera se ele pausou.
_TAKES = {"focus", "open", "click", "move", "scroll", "type", "key", "steps"}
_STEPS = {"focus", "open", "click", "move", "scroll", "type", "key", "wait"}
MAX_STEPS = 12
_MEDIA = {
    "mudo": 0xAD, "menos": 0xAE, "mais": 0xAF, "proxima": 0xB0, "anterior": 0xB1, "tocar": 0xB3,
}  # fmt: skip
_OVERLAY = Path(__file__).with_name("overlay_worker.py")

BLOCKED = {
    "1password.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "lastpass.exe",
    "dashlane.exe",
    "consent.exe",
    "credentialuibroker.exe",
    "lockapp.exe",
    "logonui.exe",
}

_KEYS = {
    "enter": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "espaco": 0x20, "space": 0x20,
    "apagar": 0x08, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "cima": 0x26, "baixo": 0x28, "esquerda": 0x25, "direita": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
}  # fmt: skip
_KEYS.update({f"f{n}": 0x6F + n for n in range(1, 13)})
_EXTENDED = {0x2E, 0x2D, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x5B}


# Parte do entorno do ponto que pode mudar sem travar o clique (um cursor piscando, um
# botão que acende sob o ponteiro).
_STALE = 0.4


class DesktopError(Exception):
    """A ação não foi feita; a mensagem vai para o agente."""


# -- PNG sem biblioteca -----------------------------------------------------------------


def png(bgra: bytes, width: int, height: int) -> bytes:
    """Pixels BGRA (de cima para baixo) viram um arquivo PNG RGB."""
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgra[2::4], bgra[1::4], bgra[0::4]
    row = width * 3
    raw = b"".join(b"\x00" + rgb[at : at + row] for at in range(0, len(rgb), row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


# -- Windows ----------------------------------------------------------------------------

if WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _H = ctypes.c_void_p  # alças têm o tamanho de um ponteiro; o padrão do ctypes cortaria

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]  # fmt: skip

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _H),
        ]  # fmt: skip

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD), ("dwExtraInfo", _H),
        ]  # fmt: skip

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, _H, wintypes.LPARAM)
    _MONITORENUM = ctypes.WINFUNCTYPE(
        wintypes.BOOL, _H, _H, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )
    for _fn, _res, _args in [
        (user32.GetDC, _H, [_H]),
        (user32.ReleaseDC, ctypes.c_int, [_H, _H]),
        (gdi32.CreateCompatibleDC, _H, [_H]),
        (gdi32.CreateCompatibleBitmap, _H, [_H, ctypes.c_int, ctypes.c_int]),
        (gdi32.SelectObject, _H, [_H, _H]),
        (gdi32.SetStretchBltMode, ctypes.c_int, [_H, ctypes.c_int]),
        (
            gdi32.StretchBlt,
            wintypes.BOOL,
            [_H] + [ctypes.c_int] * 4 + [_H] + [ctypes.c_int] * 4 + [wintypes.DWORD],
        ),  # noqa: E501
        (
            gdi32.GetDIBits,
            ctypes.c_int,
            [_H, _H, wintypes.UINT, wintypes.UINT, _H, _H, wintypes.UINT],
        ),  # noqa: E501
        (gdi32.DeleteObject, wintypes.BOOL, [_H]),
        (gdi32.DeleteDC, wintypes.BOOL, [_H]),
        (user32.WindowFromPoint, _H, [wintypes.POINT]),
        (user32.GetAncestor, _H, [_H, wintypes.UINT]),
        (user32.GetForegroundWindow, _H, []),
        (user32.SetForegroundWindow, wintypes.BOOL, [_H]),
        (user32.ShowWindow, wintypes.BOOL, [_H, ctypes.c_int]),
        (user32.IsIconic, wintypes.BOOL, [_H]),
        (user32.IsWindowVisible, wintypes.BOOL, [_H]),
        (user32.GetWindowTextW, ctypes.c_int, [_H, wintypes.LPWSTR, ctypes.c_int]),
        (user32.GetWindowThreadProcessId, wintypes.DWORD, [_H, ctypes.POINTER(wintypes.DWORD)]),
        (user32.EnumWindows, wintypes.BOOL, [_ENUM, wintypes.LPARAM]),
        (user32.EnumDisplayMonitors, wintypes.BOOL, [_H, _H, _MONITORENUM, wintypes.LPARAM]),
        (user32.GetWindowRect, wintypes.BOOL, [_H, ctypes.POINTER(wintypes.RECT)]),
        (user32.GetCursorPos, wintypes.BOOL, [ctypes.POINTER(wintypes.POINT)]),
        (user32.GetAsyncKeyState, ctypes.c_short, [ctypes.c_int]),
        (user32.SetCursorPos, wintypes.BOOL, [ctypes.c_int, ctypes.c_int]),
        (user32.SendInput, wintypes.UINT, [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]),
        (user32.SetThreadDpiAwarenessContext, _H, [_H]),
        (
            user32.MessageBoxTimeoutW,
            ctypes.c_int,
            [_H, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD],
        ),  # noqa: E501
        (kernel32.OpenProcess, _H, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
        (kernel32.CloseHandle, wintypes.BOOL, [_H]),
        (
            kernel32.QueryFullProcessImageNameW,
            wintypes.BOOL,
            [_H, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
        ),  # noqa: E501
    ]:
        _fn.restype, _fn.argtypes = _res, _args


def _physical() -> None:
    """Esta linha de execução passa a enxergar pixels de verdade, em qualquer escala."""
    user32.SetThreadDpiAwarenessContext(_H(-4))  # por monitor, v2


Frame = tuple[int, int, int, int, float]  # x, y, largura, altura da tela e fator da captura

MOSAIC = 9  # quadros no mosaico da gravação, numa grade 3x3


def record_command(frame: Frame, seconds: int, out: Path, fps: int = 8) -> list[str]:
    """O ffmpeg que grava um pedaço da tela (a área da tela pedida) em MP4."""
    import shutil

    x, y, width, height, _ = frame
    return [
        shutil.which("ffmpeg") or "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "gdigrab",
        "-framerate",
        str(fps),
        "-offset_x",
        str(x),
        "-offset_y",
        str(y),
        "-video_size",
        f"{width}x{height}",
        "-i",
        "desktop",
        "-t",
        str(seconds),
        "-vf",
        "scale='min(1600,iw)':-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-y",
        str(out),
    ]


def mosaic_command(video: Path, seconds: int, out: Path) -> list[str]:
    """O ffmpeg que tira 9 quadros espalhados pela gravação e põe numa imagem 3x3."""
    import shutil

    return [
        shutil.which("ffmpeg") or "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vf",
        f"fps={MOSAIC}/{seconds},scale=560:-2,tile=3x3:padding=6:margin=6:color=0x111111",
        "-frames:v",
        "1",
        "-y",
        str(out),
    ]


def _monitors() -> list[tuple[int, int, int, int]]:
    """Os monitores, da esquerda para a direita: (x, y, largura, altura) em pixels reais."""
    found: list[tuple[int, int, int, int]] = []

    def each(_monitor: int, _dc: int, rect: Any, _data: int) -> bool:
        r = rect.contents
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUM(each), 0)
    return sorted(found)


def _frame(number: int | None) -> tuple[Frame, int, int]:
    """A tela pedida (1, 2…) ou, sem número, a da janela em foco. Devolve também qual é
    e quantas existem."""
    screens = _monitors()
    if not screens:
        raise DesktopError("O Windows não informou nenhum monitor.")
    if number is None:
        rect = wintypes.RECT()
        user32.GetWindowRect(user32.GetForegroundWindow(), ctypes.byref(rect))
        mx, my = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        inside = [
            i for i, (x, y, w, h) in enumerate(screens) if x <= mx < x + w and y <= my < y + h
        ]
        index = inside[0] if inside else 0
    elif 1 <= int(number) <= len(screens):
        index = int(number) - 1
    else:
        raise DesktopError(f"Tela {number} não existe: este computador tem {len(screens)}.")
    x, y, w, h = screens[index]
    return (x, y, w, h, min(1.0, MAX_WIDTH / w)), index + 1, len(screens)


def _changed(before: bytes, now: bytes, width: int, height: int, x: float, y: float) -> float:
    """Quanto mudou (0 a 1) em volta de um ponto entre duas imagens BGRA iguais no tamanho."""
    left, right = max(0, int(x) - 60), min(width, int(x) + 60)
    top, bottom = max(0, int(y) - 30), min(height, int(y) + 30)
    seen = moved = 0
    for row in range(top, bottom, 2):
        for column in range(left, right, 2):
            at = (row * width + column) * 4
            seen += 1
            moved += any(abs(before[at + c] - now[at + c]) > 40 for c in range(3))
    return moved / seen if seen else 0.0


def _grab(frame: Frame) -> tuple[bytes, int, int]:
    pixels, width, height = _pixels(frame)
    return png(pixels, width, height), width, height


def _pixels(frame: Frame) -> tuple[bytes, int, int]:
    x, y, w, h, scale = frame
    tw, th = max(1, round(w * scale)), max(1, round(h * scale))
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, tw, th)
    old = gdi32.SelectObject(memory, bitmap)
    try:
        gdi32.SetStretchBltMode(memory, 4)  # HALFTONE: redução suave
        gdi32.StretchBlt(memory, 0, 0, tw, th, screen, x, y, w, h, 0x00CC0020 | 0x40000000)
        info = _BITMAPINFOHEADER(40, tw, -th, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(tw * th * 4)
        gdi32.SelectObject(memory, old)
        if not gdi32.GetDIBits(memory, bitmap, 0, th, pixels, ctypes.byref(info), 0):
            raise DesktopError("O Windows não entregou a imagem da tela.")
        return pixels.raw, tw, th
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)


def _process(hwnd: int | None) -> tuple[int, str]:
    """Dono de uma janela: (pid, nome do executável em minúsculas)."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return pid.value, ""  # processo protegido (do sistema ou elevado)
    try:
        size = wintypes.DWORD(520)
        name = ctypes.create_unicode_buffer(size.value)
        kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
        return pid.value, Path(name.value).name.lower()
    finally:
        kernel32.CloseHandle(handle)


def _title(hwnd: int | None) -> str:
    text = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(hwnd, text, 300)
    return text.value


def _windows() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def each(hwnd: int, _: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            title = _title(hwnd)
            if title:
                pid, app = _process(hwnd)
                found.append({"hwnd": hwnd, "titulo": title, "app": app, "pid": pid})
        return True

    user32.EnumWindows(_ENUM(each), 0)
    return found


def _send(*inputs: "_INPUT") -> None:
    array = (_INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT)) != len(inputs):
        raise DesktopError(
            "O Windows bloqueou a entrada (a janela em foco roda como administrador?)."
        )


def _mouse(flags: int, data: int = 0) -> "_INPUT":
    return _INPUT(0, _INPUTUNION(mi=_MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, None)))


def _key(vk: int, up: bool = False, scan: int = 0) -> "_INPUT":
    flags = (2 if up else 0) | (4 if scan else 0) | (1 if vk in _EXTENDED else 0)
    return _INPUT(1, _INPUTUNION(ki=_KEYBDINPUT(0 if scan else vk, scan, flags, 0, None)))


def _focus(hwnd: int) -> None:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # restaurar
    # O Windows só deixa trocar o foco quem acabou de receber entrada: um toque no Alt.
    _send(_key(0x12), _key(0x12, up=True))
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)


def _cursor() -> tuple[int, int]:
    if not WINDOWS:
        return 0, 0
    _physical()
    spot = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(spot))
    return spot.x, spot.y


def _esc() -> bool:
    return WINDOWS and bool(user32.GetAsyncKeyState(0x1B) & 0x8000)


def _overlay(data: dict[str, Any]) -> subprocess.Popen[str]:
    """Abre uma janelinha por cima da tela, num processo à parte (overlay_worker.py). Ela
    fecha quando a entrada dela fecha: nem um app que caiu a deixa presa na tela."""
    # O python.exe de um venv só abre outro processo: encerrar o primeiro não fecha a janela.
    python = getattr(sys, "_base_executable", "") or sys.executable
    return subprocess.Popen(
        [python, "-I", str(_OVERLAY), json.dumps(data)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _close(shown: "subprocess.Popen[str] | None") -> None:
    if shown is not None and shown.poll() is None:
        shown.terminate()


def _ask_box(app: str, what: str) -> str:
    """Caixa do Windows, por cima de tudo. Sem resposta em 60 s conta como negar."""
    text = (
        f"Um agente da Tzolkin quer {what} no programa:\n\n    {app}\n\n"
        "Sim: liberar sempre\nNão: liberar só até fechar a Gestão\nCancelar: negar\n\n"
        f"Sem resposta em {ASK_SECONDS} segundos, o pedido é negado."
    )
    flags = 0x3 | 0x20 | 0x200 | 0x1000 | 0x10000  # sim/não/cancelar, por cima, foco no negar
    answer = user32.MessageBoxTimeoutW(
        None, text, "Tzolkin Gestão: controle do computador", flags, 0, ASK_SECONDS * 1000
    )
    return {6: "always", 7: "once", 2: "deny"}.get(answer, "timeout")


# -- o que os agentes chamam ---------------------------------------------------------------


class Desktop:
    def __init__(self, state_dir: Path, ask: Callable[[str, str], str] | None = None) -> None:
        self._file = state_dir / "computador.json"
        self._once: set[str] = set()
        self._ask = ask or _ask_box
        self._lock = threading.Lock()  # uma ação por vez: mouse e teclado são um só
        self._seen: bytes | None = None  # os pixels dela, para notar que a tela mudou
        self._frame: Frame | None = None  # a tela da última captura: os cliques valem nela
        self._owner = False  # a ação em curso é do dono, pela tela PC (services/pc_mirror.py)
        self._chat = ""  # a conversa da ação em curso
        self._seeing = False  # a tela volta junto com a resposta: quem espera é _settle
        self._banner: subprocess.Popen[str] | None = None  # a faixa "pausado"
        self._pointing: subprocess.Popen[str] | None = None  # o destaque na tela
        self.guard = takeover.Takeover(_cursor, _esc, self._show_pause, self._hide_pause)

    # -- chave geral e aprovações --------------------------------------------------------

    def _state(self) -> dict[str, Any]:
        try:
            saved = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        apps = sorted({str(a) for a in saved.get("apps", [])})
        return {"enabled": bool(saved.get("enabled")), "apps": apps}

    def _save(self, state: dict[str, Any]) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    def status(self) -> dict[str, Any]:
        return {**self._state(), "session": sorted(self._once), "supported": WINDOWS}

    def enable(self, on: bool) -> None:
        self._save({**self._state(), "enabled": bool(on)})
        if not on:
            self._once.clear()

    def forget(self, app: str) -> None:
        state = self._state()
        self._save({**state, "apps": [a for a in state["apps"] if a != app]})
        self._once.discard(app)

    def _allowed(self, pid: int, app: str, what: str) -> None:
        if self._owner:
            # O dono mexe no que quiser, menos em cofre de senha e tela de segurança: quem
            # pega o celular desbloqueado não chega às senhas por aqui.
            if app in BLOCKED:
                raise DesktopError(f"{app} guarda senhas ou é tela de segurança: só no PC.")
            return
        if pid == os.getpid():
            raise DesktopError("O agente não mexe na janela da própria Gestão.")
        if not app:
            raise DesktopError(
                "Essa janela é do sistema ou roda como administrador; o agente não mexe nela."
            )
        if app in BLOCKED:
            raise DesktopError(f"{app} guarda senhas ou é tela de segurança: só o usuário usa.")
        state = self._state()
        if app in state["apps"] or app in self._once:
            return
        with self.guard.quiet(
            takeover.GRACE
        ):  # ele vai até a caixa responder: não é assumir o mouse
            choice = self._ask(app, what)
        if choice == "always":
            self._save({**state, "apps": sorted({*state["apps"], app})})
        elif choice == "once":
            self._once.add(app)
        elif choice == "timeout":
            raise DesktopError(
                f"O usuário não respondeu ao pedido para usar {app}. Avise-o e tente depois."
            )
        else:
            raise DesktopError(f"O usuário negou o uso de {app}. Não tente de novo sem ele pedir.")

    # -- ações ------------------------------------------------------------------------------

    def call(
        self, action: str, params: dict[str, Any], owner: bool = False, chat: str = ""
    ) -> dict[str, Any]:
        """`owner`: o pedido veio do dono pela tela PC, sem a caixa de aprovação por
        aplicativo (que apareceria no PC, longe dele). `chat`: a conversa do agente."""
        if not WINDOWS:
            raise DesktopError("O controle do computador só existe no Windows.")
        if not self._state()["enabled"]:
            raise DesktopError(
                "O controle do computador está desligado. O usuário liga na tela da IA, aba "
                "Ambiente, em Computador."
            )
        params = dict(params)
        see = bool(params.pop("see", False)) and action in _TAKES
        handler = getattr(self, f"_do_{action}", None)
        if handler is None:
            raise DesktopError(f"Ação desconhecida: {action}")
        try:
            if not owner:
                self._yield_to_user(action, chat)
            with self._lock:
                _physical()
                self._owner, self._chat, self._seeing = owner, chat, see
                try:
                    if action in _TAKES and not owner:
                        self.guard.begin(chat)
                    answer = handler(**params)
                    if see:
                        self._settle(2.5 if action == "open" else 0.5)
                        answer = {**answer, **self._do_screenshot()}
                finally:
                    self._owner, self._chat, self._seeing = False, "", False
        except takeover.Held as held:
            raise DesktopError(str(held)) from held
        # Esperar o clique dele fica fora da trava: a tela PC e as outras ações seguem.
        return self._follow_point(answer) if action == "point" else answer

    # -- o usuário manda --------------------------------------------------------------------

    def _yield_to_user(self, action: str, chat: str) -> None:
        """Pausado, a captura espera ele devolver o controle; o resto recusa na hora."""
        if action == "screenshot":
            self.guard.wait(chat, WAIT_SECONDS)
        elif action in _TAKES:
            self.guard.check(chat)

    def _step(self) -> None:
        """Antes de cada toque no mouse ou no teclado: ele ainda deixa?"""
        if not self._owner:
            self.guard.check(self._chat)

    def _rest(self, seconds: float) -> None:
        """O tempo de o programa reagir. Quando a tela volta na resposta, `_settle` espera
        o necessário, e não um tempo fixo."""
        time.sleep(0.05 if self._seeing else seconds)

    def _settle(self, limit: float) -> None:
        """Espera a tela parar de mudar, até `limit` segundos. O limite é curto
        porque um vídeo aberto nunca para, e cada ação pagaria a espera inteira."""
        x, y, w, h, scale = _frame(None)[0]
        small = (x, y, w, h, scale / 4)
        began = time.monotonic()
        time.sleep(0.15)
        before = _pixels(small)[0]
        while time.monotonic() - began < limit:
            time.sleep(0.08)
            now = _pixels(small)[0]
            pairs = list(zip(before[::97], now[::97], strict=False))
            before = now
            if sum(abs(a - b) > 12 for a, b in pairs) * 200 < len(pairs):  # menos de 0,5%
                return

    def _go(self, px: int, py: int) -> None:
        self._step()
        self.guard.place(lambda: user32.SetCursorPos(px, py))

    def _show_pause(self) -> None:
        self._seen = self._frame = None  # a tela vai mudar na mão dele: só com outra captura
        self._hide_pause()
        _physical()
        screen, scale = self._screen_at(*_cursor())
        try:
            banner = self._banner = _overlay(
                {
                    "modo": "pausa",
                    "texto": f"{brand.current().assistant} pausado",
                    "tela": screen,
                    "escala": scale,
                }
            )
        except OSError:
            return  # sem a faixa ele retoma escrevendo na conversa

        def answer() -> None:
            choice = (banner.stdout.readline() if banner.stdout else "").strip()
            if choice == "continuar":
                self.guard.resume()
            elif choice == "encerrar":
                self.guard.end()

        threading.Thread(target=answer, daemon=True).start()

    def _hide_pause(self) -> None:
        banner, self._banner = self._banner, None
        _close(banner)

    @staticmethod
    def _screen_at(px: int, py: int) -> tuple[tuple[int, int, int, int], float]:
        """O monitor de um ponto e a escala do texto nele (1 em 1080p)."""
        screens = _monitors() or [(0, 0, 1920, 1080)]
        inside = [s for s in screens if s[0] <= px < s[0] + s[2] and s[1] <= py < s[1] + s[3]]
        found = (inside or screens)[0]
        return found, max(1.0, min(found[2:]) / 1080)

    def _do_point(
        self,
        x: Any,
        y: Any,
        text: str = "",
        width: Any = 0,
        height: Any = 0,
        seconds: Any = 8,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Contorna um lugar da tela com uma frase, sem mexer no mouse nem clicar."""
        px, py = self._point(x, y)
        scale = self._frame[4] if self._frame else 1.0
        wide = max(24, round(float(width or 0) / scale))
        high = max(24, round(float(height or 0) / scale))
        seconds = max(2, min(WAIT_SECONDS, float(seconds or 8)))
        screen, zoom = self._screen_at(px, py)
        old, self._pointing = self._pointing, None
        _close(old)  # um destaque por vez
        target = [px - wide // 2, py - high // 2, wide, high]
        try:
            self._pointing = _overlay(
                {
                    "modo": "apontar",
                    "texto": " ".join(str(text).split())[:160],
                    "tela": screen,
                    "alvo": target,
                    "escala": zoom,
                    "segundos": seconds,
                }
            )
        except OSError as error:
            raise DesktopError(f"Não consegui desenhar na tela: {error}") from error
        return {"feito": f"Destaquei ({x}, {y}) na tela dele.", "esperar": bool(wait)}

    def _follow_point(self, answer: dict[str, Any]) -> dict[str, Any]:
        shown = self._pointing
        if not answer.pop("esperar", False) or shown is None:
            return answer
        try:
            shown.wait(timeout=WAIT_SECONDS + 5)
            said = shown.stdout.read() if shown.stdout else ""
        except subprocess.TimeoutExpired:
            said = ""
            _close(shown)
        done = "clicou" in (said or "")
        answer["feito"] += (
            " Ele clicou lá: tire outra captura para o próximo passo."
            if done
            else " Ele não clicou no tempo dado; pergunte se precisa de ajuda."
        )
        return answer

    def _front(self) -> dict[str, Any]:
        hwnd = user32.GetForegroundWindow()
        return {"janela": _title(hwnd), "app": _process(hwnd)[1]}

    def _do_screenshot(self, screen: int | None = None) -> dict[str, Any]:
        front = self._front()
        self._frame, number, total = _frame(screen)
        self._seen, width, height = _pixels(self._frame)
        image = png(self._seen, width, height)
        size = {"largura": width, "altura": height, "tela": number, "telas": total}
        return {"png": image, **size, **front}

    def _do_record(self, seconds: int = 8, screen: int | None = None) -> dict[str, Any]:
        """Grava a tela por alguns segundos e monta o mosaico dos quadros. Devolve os
        bytes; quem chama guarda no cofre."""
        import subprocess
        import tempfile

        seconds = max(2, min(30, int(seconds)))
        front = self._front()
        frame, number, total = _frame(screen)
        with tempfile.TemporaryDirectory() as folder:
            video, grid = Path(folder) / "tela.mp4", Path(folder) / "mosaico.png"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            for command, limit in (
                (record_command(frame, seconds, video), seconds + 20),
                (mosaic_command(video, seconds, grid), 30),
            ):
                try:
                    done = subprocess.run(
                        command, capture_output=True, text=True, timeout=limit, creationflags=flags
                    )
                except (OSError, subprocess.TimeoutExpired) as error:
                    raise DesktopError(f"Não consegui gravar a tela: {error}") from error
                if done.returncode != 0:
                    raise DesktopError(f"Não consegui gravar a tela: {done.stderr.strip()[:300]}")
            mp4, png = video.read_bytes(), grid.read_bytes()
        return {
            "mp4": mp4,
            "mosaico_png": png,
            "segundos": seconds,
            "quadros": MOSAIC,
            "tela": number,
            "telas": total,
            **front,
        }

    def _do_record_long(
        self, action: str, text: str = "", screen: int | None = None
    ) -> dict[str, Any]:
        """Gravação longa, em segundo plano: iniciar, marcar cada passo com a frase do
        narrador e parar. Enquanto grava, as outras ações seguem livres."""
        import tempfile

        from gestao.services import screen_video

        current = getattr(self, "_recording", None)
        if action == "iniciar":
            if current is not None:
                raise DesktopError("Já há uma gravação em andamento: pare antes de começar outra.")
            frame, number, total = _frame(screen)
            path = Path(tempfile.mkdtemp(prefix="tzolkin-gravacao-")) / "tela.mp4"
            command = record_command(frame, screen_video.MAX_SECONDS, path, screen_video.FPS)
            try:
                self._recording = screen_video.start(command, path)
            except RuntimeError as error:
                raise DesktopError(f"Não consegui gravar a tela: {error}") from error
            return {
                "feito": f"Gravando a tela {number} de {total}. Antes de cada passo, marque a "
                "frase que o narrador diz nele; no fim, pare.",
            }
        if current is None:
            raise DesktopError("Não há gravação em andamento: comece com acao iniciar.")
        if action == "marcar":
            if not text.strip():
                raise DesktopError("Diga em texto a frase do narrador para este passo.")
            at = current.mark(text)
            return {"feito": f"Passo {len(current.marks)} marcado aos {at:.1f} s."}
        if action == "parar":
            self._recording = None
            duration = current.stop()
            return {
                "longa": {
                    "path": str(current.path),
                    "segundos": round(duration, 1),
                    "marcas": current.marks,
                }
            }
        raise DesktopError("acao deve ser iniciar, marcar ou parar.")

    def _do_windows(self) -> dict[str, Any]:
        mine = os.getpid()
        rows = [{k: w[k] for k in ("titulo", "app")} for w in _windows() if w["pid"] != mine]
        return {"janelas": rows, **self._front()}

    def _do_focus(self, window: str) -> dict[str, Any]:
        wanted = str(window).lower().strip()
        match = [w for w in _windows() if wanted and wanted in w["titulo"].lower()]
        match = match or [w for w in _windows() if wanted and wanted == w["app"]]
        if not match:
            raise DesktopError(f"Nenhuma janela aberta com “{window}”. Veja computador_janelas.")
        target = match[0]
        self._allowed(target["pid"], target["app"], "trazer para a frente e usar a janela")
        _focus(target["hwnd"])
        return {"feito": f"Janela “{target['titulo']}” na frente.", **self._front()}

    def _do_open(self, app: str) -> dict[str, Any]:
        name = str(app).strip()
        if not name:
            raise DesktopError("Diga o programa ou o arquivo a abrir.")
        key = Path(name).name.lower()
        if key in BLOCKED:
            raise DesktopError(f"{key} guarda senhas ou é tela de segurança: só o usuário usa.")
        state = self._state()
        if key not in state["apps"] and key not in self._once:
            self._allowed(0, key, "abrir")
        try:
            os.startfile(name)  # noqa: S606 — o usuário aprovou este programa
        except OSError as error:
            raise DesktopError(f"O Windows não abriu “{name}”: {error.strerror}.") from error
        self._rest(1.2)
        return {"feito": f"Pedi ao Windows para abrir “{name}”.", **self._front()}

    def _point(self, x: Any, y: Any) -> tuple[int, int]:
        if self._frame is None:
            raise DesktopError("Tire uma captura antes: os pontos são os pixels dela.")
        left, top, width, height, scale = self._frame
        px, py = left + round(float(x) / scale), top + round(float(y) / scale)
        if not (left <= px < left + width and top <= py < top + height):
            raise DesktopError("Ponto fora da tela. Use os pixels da última captura.")
        return px, py

    def _under(self, px: int, py: int, what: str) -> None:
        hwnd = user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(px, py)), 2)
        self._allowed(*_process(hwnd), what)

    def _still_there(self, x: Any, y: Any) -> None:
        """O agente clica no que viu na captura. Se aquele pedaço da tela mudou desde então
        (um aviso abriu, a página carregou), o clique cairia noutra coisa."""
        seen, frame = self._seen, self._frame  # a pausa pode apagar os dois no meio
        if seen is None or frame is None:
            return
        now, width, height = _pixels(frame)
        if len(now) == len(seen) and (
            _changed(seen, now, width, height, float(x), float(y)) < _STALE
        ):
            return
        raise DesktopError(
            "A tela mudou nesse ponto desde a última captura; não cliquei. Tire outra captura."
        )

    def _do_click(self, x: Any, y: Any, button: str = "esquerdo", double: bool = False) -> dict:
        px, py = self._point(x, y)
        self._under(px, py, "clicar")
        self._still_there(x, y)  # depois da caixa de aprovação, que pode demorar
        down, up = (8, 16) if str(button).startswith("dir") else (2, 4)
        self._go(px, py)
        time.sleep(0.05)
        for _ in range(2 if double else 1):
            self._step()
            _send(_mouse(down), _mouse(up))
            time.sleep(0.06)
        self._rest(0.3)
        return {"feito": f"Clique em ({x}, {y}).", **self._front()}

    def _spot(self, screen: int | None, fx: Any, fy: Any) -> tuple[float, float]:
        """Um ponto dado em frações da tela (0 a 1), nos pixels de uma captura dela: a
        tela PC mostra a imagem em qualquer tamanho e manda só a proporção do toque."""
        self._frame, self._seen = _frame(screen)[0], None  # o dono toca na imagem ao vivo
        _, _, width, height, scale = self._frame
        return (
            min(max(float(fx), 0.0), 0.9999) * width * scale,
            min(max(float(fy), 0.0), 0.9999) * height * scale,
        )

    def _do_tap(
        self, screen: int | None, fx: Any, fy: Any, button: str = "esquerdo", double: bool = False
    ) -> dict:
        x, y = self._spot(screen, fx, fy)
        return self._do_click(x, y, button, double)

    def _do_wheel(self, screen: int | None, fx: Any, fy: Any, amount: int = -3) -> dict:
        x, y = self._spot(screen, fx, fy)
        return self._do_scroll(x, y, amount)

    def _do_move(self, x: Any, y: Any) -> dict[str, Any]:
        px, py = self._point(x, y)
        self._go(px, py)
        return {"feito": f"Ponteiro em ({x}, {y})."}

    def _do_scroll(self, x: Any, y: Any, amount: int = -3) -> dict[str, Any]:
        px, py = self._point(x, y)
        self._under(px, py, "rolar")
        self._go(px, py)
        _send(_mouse(0x0800, int(amount) * 120))
        self._rest(0.2)
        return {"feito": f"Rolagem de {amount} em ({x}, {y})."}

    def _keyboard(self, what: str) -> None:
        """Teclado vai para a janela em foco: ela precisa estar aprovada, e continua sendo
        ela depois da caixa de aprovação."""
        hwnd = user32.GetForegroundWindow()
        self._allowed(*_process(hwnd), what)
        if user32.GetForegroundWindow() != hwnd:
            _focus(hwnd)
        if user32.GetForegroundWindow() != hwnd:
            raise DesktopError("A janela em foco mudou; nada foi digitado. Tire outra captura.")

    def _do_type(self, text: str) -> dict[str, Any]:
        self._keyboard("digitar")
        for char in str(text):
            if char == "\r":
                continue
            self._step()  # ele mexeu no mouse: para na letra em que está
            if char == "\n":
                _send(_key(0x0D), _key(0x0D, up=True))
            else:
                units = struct.unpack(
                    f"<{len(char.encode('utf-16-le')) // 2}H", char.encode("utf-16-le")
                )
                _send(
                    *[step for u in units for step in (_key(0, scan=u), _key(0, up=True, scan=u))]
                )
            time.sleep(0.004)
        return {"feito": f"Digitei {len(str(text))} caracteres.", **self._front()}

    def _do_key(self, key: str) -> dict[str, Any]:
        codes = []
        for part in str(key).lower().replace(" ", "").split("+"):
            if part in _KEYS:
                codes.append(_KEYS[part])
            elif len(part) == 1 and part.isalnum():
                codes.append(ord(part.upper()))
            else:
                raise DesktopError(
                    f"Tecla desconhecida: “{part}”. Exemplos: enter, esc, ctrl+c, alt+f4, f5."
                )
        if 0x5B in codes and ord("L") in codes and not self._owner:
            raise DesktopError("Bloquear o computador fica com o usuário.")
        self._keyboard("usar o teclado")
        self._step()
        with self.guard.quiet():  # um Esc do agente não conta como o dele
            _send(*[_key(c) for c in codes], *[_key(c, up=True) for c in reversed(codes)])
            self._rest(0.3)
        return {"feito": f"Tecla {key} enviada.", **self._front()}

    # -- vários passos num pedido só ---------------------------------------------------------

    def _do_steps(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """Faz os passos em ordem e para no primeiro que não der. As travas de cada um
        (aprovação, tela que mudou, usuário no mouse) são as mesmas de quando vêm sós."""
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise DesktopError(f"Mande de 1 a {MAX_STEPS} passos.")
        if odd := [s.get("action") for s in steps if s.get("action") not in _STEPS]:
            raise DesktopError(f"Passo que não existe aqui: {odd[0]}.")
        done: list[str] = []
        for number, step in enumerate(steps, 1):
            try:
                self._step()
                said = getattr(self, f"_do_{step['action']}")(**step.get("params", {}))
            except (DesktopError, TypeError, ValueError) as error:
                why = str(error) if isinstance(error, DesktopError) else "argumentos inválidos."
                done.append(f"Parei no passo {number} de {len(steps)}: {why}")
                break
            done.append(f"{number}. {said['feito']}")
        return {"feito": "\n".join(done), **self._front()}

    def _do_wait(self, seconds: Any = 1) -> dict[str, Any]:
        until = time.monotonic() + max(0.1, min(5.0, float(seconds)))
        while (left := until - time.monotonic()) > 0:
            self._step()
            time.sleep(min(left, 0.05))
        return {"feito": "Esperei."}

    # -- o que a voz pede direto, sem agente (services/quick_screen.py) ------------------------

    def _do_glide(self, amount: int) -> dict[str, Any]:
        """Rola a janela em foco sem mexer no ponteiro: com a roda, se ele já está em cima
        dela, ou com Page Up e Page Down."""
        front = user32.GetForegroundWindow()
        under = user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*_cursor())), 2)
        if under == front:
            _send(_mouse(0x0800, int(amount) * 120))
        else:
            code = _KEYS["pageup" if amount > 0 else "pagedown"]
            _send(_key(code), _key(code, up=True))
        return {"feito": "Rolei."}

    def _do_shortcut(self, keys: list[str], browser: bool = False) -> dict[str, Any]:
        from gestao.services.quick_screen import BROWSERS

        app = _process(user32.GetForegroundWindow())[1]
        if browser and app not in BROWSERS:
            raise DesktopError("A janela em foco não é um navegador.")
        return self._do_key("+".join(keys))

    def _do_media(self, key: str, times: int = 1) -> dict[str, Any]:
        for _ in range(times):
            _send(_key(_MEDIA[key]), _key(_MEDIA[key], up=True))
        return {"feito": "Feito."}

    def _do_window(self, how: str) -> dict[str, Any]:
        hwnd = user32.GetForegroundWindow()
        if not _title(hwnd):
            raise DesktopError("Não há janela em foco.")
        user32.ShowWindow(hwnd, {"minimizar": 6, "maximizar": 3}[how])
        return {"feito": "Feito."}

    def _do_launch(self, app: str) -> dict[str, Any]:
        """Traz o programa para a frente, ou abre se não estiver aberto."""
        found = [w for w in _windows() if w["app"] == app and w["titulo"] != "Program Manager"]
        if found:
            _focus(found[0]["hwnd"])
            return {"feito": "Na frente."}
        try:
            os.startfile(app)  # noqa: S606 — só os programas da lista de quick_screen
        except OSError as error:
            raise DesktopError(f"O Windows não abriu “{app}”: {error.strerror}.") from error
        return {"feito": "Abrindo."}
