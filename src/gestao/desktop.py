"""Aplicativo de desktop: o mesmo app numa janela nativa, sem navegador.

`gestao-desktop` (ou `python -m gestao.desktop`) sobe o servidor num processo
filho, abre a janela, os widgets e o ícone na bandeja (`desktop_shell.py`).
Fechar a janela a esconde; sair é pela bandeja. Com `--fundo` (como o Windows
abre ao ligar) a janela começa escondida. Com
`GESTAO_DEV_RELOAD` ligado (padrão), este processo vigia o código e troca o
servidor por um novo a cada mudança; a janela se recarrega em seguida (ver
`web/static/js/live.js`).
"""

import ctypes
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import webview
from watchfiles import PythonFilter, watch

from gestao import logs
from gestao.config import PROJECT_ROOT, Settings
from gestao.services import brand, owner_gate

_STARTUP_TIMEOUT = 20
_REVIVE_SECONDS = 3
_ICON = PROJECT_ROOT / "assets" / "tzolkin.ico"
_LOG = PROJECT_ROOT / "data" / "server.log"
_DESKTOP_LOG = PROJECT_ROOT / "data" / "desktop.log"  # janela, bandeja, wallpaper e voz
_APP_ID = "tzolkin.gestao"


class _WindowApi:
    """O que a página pode pedir à janela (window.pywebview.api)."""

    def __init__(self) -> None:
        self._sites: dict[str, object] = {}
        self._title_bar = None  # a faixa de título desenhada pela página (title_bar.py)

    def _take_title_bar(self, window) -> None:
        """No evento `before_show`, na linha de execução da janela: tira a faixa de título
        do Windows; a página põe a dela (window-frame.js)."""
        from gestao.title_bar import TitleBar

        title_bar = TitleBar(window.native.Handle.ToInt64(), window.native)
        title_bar.install()
        self._title_bar = title_bar

    def janela(self, acao: str) -> bool:
        """Os botões da faixa: minimizar, maximizar (ou restaurar), fechar."""
        actions = {"minimizar": "minimize", "maximizar": "toggle_maximize", "fechar": "close"}
        if self._title_bar is None or acao not in actions:
            return False
        getattr(self._title_bar, actions[acao])()
        return True

    def janela_arrastar(self, onde: str) -> bool:
        """Arrasto que a página começou: na faixa ("titulo") ou na borda de cima."""
        return self._title_bar is not None and self._title_bar.drag(str(onde))

    def janela_menu(self) -> bool:
        """Clique com o botão direito na faixa: o menu da janela do Windows."""
        if self._title_bar is not None:
            self._title_bar.show_menu()
        return self._title_bar is not None

    def janela_estado(self) -> dict[str, bool]:
        """Se a faixa é da página (senão a nativa ficou: a página não põe a dela) e se a
        janela está maximizada (o botão vira "restaurar" e a borda de cima não puxa)."""
        if self._title_bar is None:
            return {"propria": False, "maximizada": False}
        return {"propria": True, "maximizada": self._title_bar.maximized()}

    def abrir_site(self, url: str) -> bool:
        """Abre um site de fora numa janela própria do app. Dentro do quadro da aba
        Navegador o Google recusa o login (403) e o site não guarda a sessão (cookie de
        terceiro); numa janela de verdade os dois funcionam, com os mesmos cookies do app."""
        url = str(url or "")
        if not url.startswith(("http://", "https://")):
            return False
        host = url.split("/")[2]
        window = self._sites.get(host)
        if window is not None:
            try:
                window.load_url(url)
                window.restore()
                window.show()
                return True
            except Exception:  # noqa: BLE001 — a janela foi fechada: abre outra
                self._sites.pop(host, None)
        window = webview.create_window(host, url, width=1200, height=820, text_select=True)
        window.events.closed += lambda: self._sites.pop(host, None)
        self._sites[host] = window
        return True


def _claim_taskbar_identity() -> None:
    """Sem isto o Windows agrupa a janela sob o Python e usa o ícone dele."""
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_APP_ID)


def _apply_window_icon(title: str) -> None:
    if sys.platform != "win32" or not _ICON.exists():
        return
    image_icon, load_from_file, wm_seticon = 1, 0x0010, 0x0080
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = wintypes.HWND
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    window = user32.FindWindowW(None, title)
    for slot, size in ((0, 16), (1, 48)):  # ícone pequeno (título) e grande (barra de tarefas)
        icon = user32.LoadImageW(None, str(_ICON), image_icon, size, size, load_from_file)
        if window and icon:
            user32.SendMessageW(window, wm_seticon, slot, icon)


def _pick_port(host: str, preferred: int) -> int:
    """Usa a porta configurada; se estiver ocupada, pede uma livre ao sistema."""
    for port in (preferred, 0):
        with socket.socket() as probe:
            try:
                probe.bind((host, port))
            except OSError:
                continue
            return probe.getsockname()[1]
    raise RuntimeError("Nenhuma porta local disponível.")


def _start_server(host: str, port: int, *, fresh_log: bool = True) -> subprocess.Popen:
    # python.exe (e não pythonw.exe) para o servidor ter saída; sem abrir console.
    python = Path(sys.executable).with_name("python.exe" if sys.platform == "win32" else "python")
    command = [
        str(python),
        "-m",
        "uvicorn",
        "gestao.app:create_app",
        "--factory",
        "--host",
        host,
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    _LOG.parent.mkdir(parents=True, exist_ok=True)
    if fresh_log:
        logs.rotate(_LOG)
    return subprocess.Popen(
        command,
        cwd=PROJECT_ROOT,
        stdout=_LOG.open("w" if fresh_log else "a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        # A porta de verdade vai no ambiente: quando a configurada está ocupada o app abre
        # em outra, e sem isto as ferramentas dos agentes (mesa, sessões, navegador) e o
        # hook da mesa falavam com quem estivesse na porta configurada.
        env={**owner_gate.server_env(), "GESTAO_PORT": str(port)},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


class _Server:
    """O servidor local em uso. Com `reload`, é trocado quando o código muda."""

    def __init__(self, host: str, port: int) -> None:
        self.host, self.port = host, port
        self.process = _start_server(host, port)
        self._closing = threading.Event()
        self._swapping = threading.Lock()

    def watch_code(self) -> None:
        """Roda numa thread: a cada mudança em arquivo Python, derruba o servidor e
        sobe outro. Leva cerca de dois segundos; o recarregador do uvicorn levava dez."""
        self._restart_on_change(PROJECT_ROOT / "src", PythonFilter(), recursive=True)

    def watch_env(self) -> None:
        """Roda numa thread: chave nova no .env (Google, Stripe) vale sem reabrir o app."""
        only_env = lambda _change, path: Path(path).name == ".env"  # noqa: E731
        self._restart_on_change(PROJECT_ROOT, only_env, recursive=False)

    def keep_alive(self) -> None:
        """Roda numa thread: se o servidor morrer (arquivo salvo pela metade, erro
        ao subir), tenta de novo a cada poucos segundos em vez de deixar a janela
        sem resposta até a próxima mudança."""
        while not self._closing.wait(_REVIVE_SECONDS):
            with self._swapping:
                if self.process.poll() is not None and not self._closing.is_set():
                    self.process = _start_server(self.host, self.port, fresh_log=False)

    def _restart_on_change(self, path: Path, watch_filter, *, recursive: bool) -> None:
        changes = watch(
            path,
            watch_filter=watch_filter,
            recursive=recursive,
            stop_event=self._closing,
            debounce=300,
        )
        for _ in changes:
            with self._swapping:
                _stop_server(self.process)
                self.process = _start_server(self.host, self.port, fresh_log=False)

    def close(self) -> None:
        self._closing.set()
        _stop_server(self.process)


def _wait_until_listening(server: subprocess.Popen, host: str, port: int) -> None:
    deadline = time.monotonic() + _STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if server.poll() is not None:
            break
        with socket.socket() as probe:
            if probe.connect_ex((host, port)) == 0:
                return
        time.sleep(0.1)
    _stop_server(server)
    raise RuntimeError(f"O servidor local não iniciou. Veja {_LOG}.")


def _stop_server(server: subprocess.Popen) -> None:
    """Encerra o servidor e os filhos que o modo de recarga cria."""
    if server.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(server.pid)],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        server.terminate()


def _leave() -> None:
    """Termina o processo de vez. O pywebview e a bandeja usam threads que o Python
    espera antes de sair; uma presa a uma janela já destruída deixava o processo vivo,
    sem janela, e cada nova abertura achava que o gestão já estava aberto e desistia."""
    logging.shutdown()
    os._exit(0)


def main() -> None:
    from gestao import desktop_shell

    settings = Settings()
    brand.configure(Path(settings.vault_dir).parent, settings.workspace_name)
    title = f"{settings.workspace_name} Gestão"
    background = desktop_shell.BACKGROUND_FLAG in sys.argv[1:]
    # Já aberto (talvez só na bandeja): mostra a janela dele em vez de subir outro.
    if desktop_shell.wake_running_app(title):
        return
    logs.to_file(_DESKTOP_LOG)
    port = _pick_port(settings.host, settings.port)
    server = _Server(settings.host, port)
    try:
        _wait_until_listening(server.process, settings.host, port)
        if settings.dev_reload:
            threading.Thread(target=server.watch_code, daemon=True).start()
        threading.Thread(target=server.watch_env, daemon=True).start()
        threading.Thread(target=server.keep_alive, daemon=True).start()

        _claim_taskbar_identity()
        local = settings.host in ("127.0.0.1", "localhost")
        start = f"http://127.0.0.1:{port}/origem" if local else f"http://{settings.host}:{port}/"
        window_api = _WindowApi()
        window = webview.create_window(
            title,
            start,
            width=1320,
            height=860,
            min_size=(420, 560),
            text_select=True,  # sem isto o pywebview não deixa selecionar e copiar texto
            js_api=window_api,
            hidden=background,
        )
        if sys.platform == "win32":
            window.events.before_show += lambda: window_api._take_title_bar(window)
        window.events.shown += lambda: _apply_window_icon(title)
        window.events.shown += lambda: desktop_shell.make_opaque(window.native.Handle.ToInt64())

        # Widgets e bandeja. Os widgets abrem em localhost, o mesmo endereço em que a
        # janela principal fica depois de /origem: tema e preferências são os mesmos.
        base = f"http://localhost:{port}" if local else f"http://{settings.host}:{port}"
        shell = desktop_shell.Shell(base, window)
        shell.open_saved_widgets(desktop_shell._screen_width())
        shell.start_talk_key()
        shell.watch_camera()
        shell.watch_modules()
        # Os vídeos do Atom tocam no wallpaper, que nunca recebe um clique de verdade (o
        # mouse chega por JS): sem isto o navegador só deixaria um vídeo tocar sem som.
        os.environ.setdefault(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--autoplay-policy=no-user-gesture-required"
        )
        # Fora do modo privado para que preferências (tema) sobrevivam entre aberturas.
        webview.start(
            shell.start_tray,
            (title,),
            private_mode=False,
            storage_path=str(PROJECT_ROOT / "data" / "webview"),
        )
    finally:
        server.close()
    _leave()


if __name__ == "__main__":
    main()
