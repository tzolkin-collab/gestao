"""Barra de título do app desktop desenhada pela página, como no app do Claude.

A janela continua uma janela comum do Windows: bordas de redimensionar, Snap,
Win+setas, animações e o nome na barra de tarefas. Só a faixa de título nativa
sai: ao responder WM_NCCALCSIZE, a janela passa a contar a faixa de cima como
área da página. Os botões e o arrasto ficam na página
(`web/static/js/window-frame.js`), que pede à janela por `window.pywebview.api`.

O modo `frameless` do pywebview não serve aqui: ele tira a moldura toda, e com
ela o redimensionar pelas bordas e o Snap.
"""

import ctypes
import logging
from ctypes import wintypes

log = logging.getLogger(__name__)

_WM_SIZE = 0x0005
_WM_WINDOWPOSCHANGED = 0x0047
_WM_NCCALCSIZE = 0x0083
_WM_NCLBUTTONDOWN = 0x00A1
_WM_SYSCOMMAND = 0x0112
_WM_APP_DRAG = 0x8000 + 0x51  # pedidos da página, atendidos na linha de execução da janela
_WM_APP_MENU = 0x8000 + 0x52

_SC_SIZE, _SC_MOVE, _SC_MINIMIZE, _SC_MAXIMIZE = 0xF000, 0xF010, 0xF020, 0xF030
_SC_CLOSE, _SC_RESTORE = 0xF060, 0xF120
_MF_ENABLED, _MF_GRAYED = 0x0, 0x1
_TPM_RIGHTBUTTON, _TPM_RETURNCMD = 0x0002, 0x0100
_SWP_FRAME_ONLY = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # sem mexer em tamanho/lugar/foco
_SM_CYFRAME, _SM_CXPADDEDBORDER = 33, 92

# O que a página pode arrastar: a faixa (move a janela) ou a borda de cima (redimensiona),
# que deixou de ser moldura. As outras bordas continuam nativas.
_HIT_TEST = {"titulo": 2, "cima": 12, "cima-esquerda": 13, "cima-direita": 14}

_LRESULT = wintypes.LPARAM
_SUBCLASSPROC = ctypes.WINFUNCTYPE(
    _LRESULT,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    ctypes.c_size_t,
    ctypes.c_size_t,
)


def _bind(dll: ctypes.WinDLL, name: str, restype, *argtypes):
    func = getattr(dll, name)
    func.restype, func.argtypes = restype, argtypes
    return func


# Instâncias próprias das DLLs: tipar as funções do `ctypes.windll` compartilhado mudaria
# as chamadas que o pywebview faz nelas.
_user32 = ctypes.WinDLL("user32")
_comctl32 = ctypes.WinDLL("comctl32")
_HWND, _UINT, _INT, _BOOL = wintypes.HWND, wintypes.UINT, ctypes.c_int, wintypes.BOOL
_WP, _LP, _ID, _MENU = wintypes.WPARAM, wintypes.LPARAM, ctypes.c_size_t, wintypes.HMENU
_SetWindowSubclass = _bind(_comctl32, "SetWindowSubclass", _BOOL, _HWND, _SUBCLASSPROC, _ID, _ID)
_DefSubclassProc = _bind(_comctl32, "DefSubclassProc", _LRESULT, _HWND, _UINT, _WP, _LP)
_SetWindowPos = _bind(_user32, "SetWindowPos", _BOOL, _HWND, _HWND, _INT, _INT, _INT, _INT, _UINT)
_PostMessageW = _bind(_user32, "PostMessageW", _BOOL, _HWND, _UINT, _WP, _LP)
_SendMessageW = _bind(_user32, "SendMessageW", _LRESULT, _HWND, _UINT, _WP, _LP)
_IsZoomed = _bind(_user32, "IsZoomed", _BOOL, _HWND)
_IsIconic = _bind(_user32, "IsIconic", _BOOL, _HWND)
_ReleaseCapture = _bind(_user32, "ReleaseCapture", _BOOL)
_GetCursorPos = _bind(_user32, "GetCursorPos", _BOOL, ctypes.POINTER(wintypes.POINT))
_GetDpiForWindow = _bind(_user32, "GetDpiForWindow", _UINT, _HWND)
_GetSystemMetricsForDpi = _bind(_user32, "GetSystemMetricsForDpi", _INT, _INT, _UINT)
_GetSystemMenu = _bind(_user32, "GetSystemMenu", _MENU, _HWND, _BOOL)
_EnableMenuItem = _bind(_user32, "EnableMenuItem", _BOOL, _MENU, _UINT, _UINT)
_SetForegroundWindow = _bind(_user32, "SetForegroundWindow", _BOOL, _HWND)
_TrackPopupMenu = _bind(
    _user32, "TrackPopupMenu", _BOOL, _MENU, _UINT, _INT, _INT, _INT, _HWND, ctypes.c_void_p
)


def _cursor() -> wintypes.POINT:
    point = wintypes.POINT()
    _GetCursorPos(ctypes.byref(point))
    return point


class _WinFormsRestore:
    """Ao maximizar, o WinForms guarda o tamanho da área da página e, ao restaurar, o
    converte de volta em tamanho de janela somando a faixa de título, que aqui não existe
    mais: a janela voltava 31 px mais alta a cada maximizar e restaurar. O Windows já
    restaura no tamanho certo; isto faz o WinForms esquecer o tamanho que ele guardou."""

    def __init__(self, form) -> None:
        self._form = form
        self._field = None
        try:
            import clr
            from System.Reflection import BindingFlags
            from System.Windows.Forms import BoundsSpecified, Form

            flags = BindingFlags.NonPublic | BindingFlags.Instance
            self._field = clr.GetClrType(Form).GetField("restoredWindowBoundsSpecified", flags)
            self._nothing = getattr(BoundsSpecified, "None")
        except Exception:  # noqa: BLE001 — outro WinForms: fica sem a correção, avisando
            log.warning("WinForms sem restoredWindowBoundsSpecified: restaurar pode crescer")

    def forget(self) -> None:
        if self._field is not None and int(self._field.GetValue(self._form)) != 0:
            self._field.SetValue(self._form, self._nothing)


class TitleBar:
    """A faixa de título de uma janela: tira a nativa e atende os pedidos da página.
    `form` é o formulário WinForms da janela (o pywebview no Windows), se houver."""

    def __init__(self, hwnd: int, form=None) -> None:
        self.hwnd = hwnd
        self._winforms = _WinFormsRestore(form) if form is not None else None
        self._proc = _SUBCLASSPROC(self._window_proc)  # guardado: o Windows chama de volta

    def install(self) -> None:
        """Precisa rodar na linha de execução da janela (o evento `before_show`)."""
        if not _SetWindowSubclass(self.hwnd, self._proc, 1, 0):
            raise OSError("Não deu para assumir a barra de título da janela.")
        _SetWindowPos(self.hwnd, None, 0, 0, 0, 0, _SWP_FRAME_ONLY)  # recalcula sem a faixa

    # Pedidos da página. Chegam em outra linha de execução: tudo vai como mensagem.

    def minimize(self) -> None:
        _PostMessageW(self.hwnd, _WM_SYSCOMMAND, _SC_MINIMIZE, 0)

    def toggle_maximize(self) -> None:
        command = _SC_RESTORE if self.maximized() else _SC_MAXIMIZE
        _PostMessageW(self.hwnd, _WM_SYSCOMMAND, command, 0)

    def close(self) -> None:
        _PostMessageW(self.hwnd, _WM_SYSCOMMAND, _SC_CLOSE, 0)

    def maximized(self) -> bool:
        return bool(_IsZoomed(self.hwnd))

    def drag(self, where: str) -> bool:
        hit = _HIT_TEST.get(where)
        if hit is not None:
            _PostMessageW(self.hwnd, _WM_APP_DRAG, hit, 0)
        return hit is not None

    def show_menu(self) -> None:
        _PostMessageW(self.hwnd, _WM_APP_MENU, 0, 0)

    # Na linha de execução da janela.

    def _window_proc(self, hwnd, message, wparam, lparam, _id, _data):
        try:
            if message == _WM_NCCALCSIZE:
                return self._client_area(hwnd, message, wparam, lparam)
            if message == _WM_APP_DRAG:
                return self._start_drag(hwnd, wparam)
            if message == _WM_APP_MENU:
                self._system_menu(hwnd)
                return 0
            # Antes de o WinForms ver que a janela voltou ao tamanho normal.
            restoring = self._winforms is not None and message in (_WM_SIZE, _WM_WINDOWPOSCHANGED)
            if restoring and not _IsZoomed(hwnd) and not _IsIconic(hwnd):
                self._winforms.forget()
        except Exception:  # noqa: BLE001 — um erro aqui não pode derrubar a janela
            log.exception("barra de título")
        return _DefSubclassProc(hwnd, message, wparam, lparam)

    def _client_area(self, hwnd, message, wparam, lparam):
        """O Windows tira as bordas e a faixa do retângulo da janela; aqui a faixa volta
        para a página. Esquerda, direita e baixo ficam como estão (redimensionar)."""
        rect = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT)).contents
        top = rect.top
        result = _DefSubclassProc(hwnd, message, wparam, lparam)
        # Maximizada, a janela passa da tela pela grossura da borda: o topo desconta isso.
        rect.top = top + (self._frame_thickness(hwnd) if _IsZoomed(hwnd) else 0)
        return result

    @staticmethod
    def _frame_thickness(hwnd) -> int:
        dpi = _GetDpiForWindow(hwnd) or 96
        frame = _GetSystemMetricsForDpi(_SM_CYFRAME, dpi)
        return frame + _GetSystemMetricsForDpi(_SM_CXPADDEDBORDER, dpi)

    @staticmethod
    def _start_drag(hwnd, hit):
        """Entrega o arrasto ao Windows, como se a faixa fosse a nativa: assim valem o
        Snap, arrastar para o topo para maximizar e soltar da tela maximizada."""
        _ReleaseCapture()
        point = _cursor()
        position = (point.x & 0xFFFF) | ((point.y & 0xFFFF) << 16)
        return _SendMessageW(hwnd, _WM_NCLBUTTONDOWN, hit, position)

    @staticmethod
    def _system_menu(hwnd) -> None:
        """O menu da janela (Restaurar, Mover, Tamanho, Minimizar, Maximizar, Fechar) no
        ponteiro, como o clique com o botão direito na faixa nativa."""
        menu = _GetSystemMenu(hwnd, False)
        if not menu:
            return
        zoomed = bool(_IsZoomed(hwnd))
        for command, enabled in (
            (_SC_RESTORE, zoomed),
            (_SC_MOVE, not zoomed),
            (_SC_SIZE, not zoomed),
            (_SC_MINIMIZE, True),
            (_SC_MAXIMIZE, not zoomed),
            (_SC_CLOSE, True),
        ):
            _EnableMenuItem(menu, command, _MF_ENABLED if enabled else _MF_GRAYED)
        point = _cursor()
        _SetForegroundWindow(hwnd)
        flags = _TPM_RETURNCMD | _TPM_RIGHTBUTTON
        command = _TrackPopupMenu(menu, flags, point.x, point.y, 0, hwnd, None)
        if command:
            _PostMessageW(hwnd, _WM_SYSCOMMAND, command, 0)
