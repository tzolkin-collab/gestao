"""Prévias: o agente sobe um programa (site, app, servidor) pelo app, e o usuário vê na aba
Navegador da sessão, como numa bancada. O servidor continua de pé depois do turno, até o
agente ou o usuário parar (ou o app fechar). O agente também tira foto da página, num
navegador sem janela, para conferir o que fez."""

import atexit
import json
import logging
import re
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any

import httpx

from gestao.services import preview_guard
from gestao.services.agents import clean_env, kill_tree

START_SECONDS = 90  # quanto o app espera o servidor responder antes de devolver ao agente
SHOT_SECONDS = 45
log = logging.getLogger(__name__)

_URL = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):(\d{2,5})[^\s'\"<>)]*", re.I
)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Navegadores que tiram foto sem abrir janela; o Edge vem com o Windows.
_BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


class PreviewError(ValueError):
    """Vai para o agente como erro da ferramenta."""


class Preview:
    def __init__(self, chat: str, name: str, url: str, command: str = "", cwd: str = "") -> None:
        self.chat, self.name, self.url, self.command, self.cwd = chat, name, url, command, cwd
        self.process: subprocess.Popen | None = None
        self.lines: deque[str] = deque(maxlen=400)
        self.started = datetime.now().isoformat(timespec="seconds")
        self.shot = ""  # caminho da última foto

    @property
    def state(self) -> str:
        if self.process is None:
            return "aberta"  # endereço que já estava no ar
        return "rodando" if self.process.poll() is None else f"parou ({self.process.returncode})"

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "state": self.state,
            "command": self.command,
            "cwd": self.cwd,
            "started": self.started,
            "shot": self.shot,
        }

    def tail(self, count: int = 40) -> str:
        return "\n".join(list(self.lines)[-count:])


class Previews:
    def __init__(self, shots_dir: Path, book: Path | None = None) -> None:
        self._shots = shots_dir
        self.book = preview_guard.Book(book)  # receitas e pastas liberadas
        self._items: dict[tuple[str, str], Preview] = {}
        self._lock = threading.Lock()
        # O que estava no ar, para voltar depois de o app ser reiniciado à força.
        self._live = book.with_name("previas-ativas.json") if book else None
        atexit.register(self.stop_all)

    # -- o que volta depois de um reinício ---------------------------------------------

    def _note(self) -> None:
        """Grava o que está no ar. Fechar o app normalmente esvazia a lista (`stop_all`);
        um reinício à força não passa por lá, e é esse o caso em que as prévias voltam."""
        if self._live is None:
            return
        with self._lock:
            live = [
                {"chat": chat, "name": name, "cwd": item.cwd}
                for (chat, name), item in self._items.items()
                if item.process is not None and item.cwd
            ]
        try:
            self._live.parent.mkdir(parents=True, exist_ok=True)
            self._live.write_text(json.dumps(live, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def revive(self) -> None:
        """Sobe de novo, em segundo plano, as prévias que um reinício do app derrubou. Cada
        correção do gestão pede reinício, e antes disso quem estava com um projeto aberto
        tinha de pedir ao agente para subir tudo outra vez."""
        if self._live is None or not self._live.is_file():
            return
        try:
            wanted = json.loads(self._live.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return

        def work() -> None:
            for entry in wanted if isinstance(wanted, list) else []:
                try:
                    self.start(entry["chat"], entry["name"], "", Path(entry["cwd"]))
                except (PreviewError, KeyError, OSError) as error:
                    log.warning("a prévia %s não voltou: %s", entry.get("name"), error)
            self._note()

        threading.Thread(target=work, daemon=True).start()

    # -- consulta --------------------------------------------------------------------

    def of_chat(self, chat: str) -> list[dict[str, Any]]:
        with self._lock:
            return [p.view() for (c, _), p in self._items.items() if c == chat]

    def all(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        with self._lock:
            for (chat, _), item in self._items.items():
                out.setdefault(chat, []).append(item.view())
        return out

    def get(self, chat: str, name: str) -> Preview:
        with self._lock:
            item = self._items.get((chat, name or "app"))
            if item is None and not name:
                found = [p for (c, _), p in self._items.items() if c == chat]
                item = found[-1] if found else None
        if item is None:
            raise PreviewError(
                f"Não há prévia “{name or 'app'}” nesta sessão. Veja preview_listar."
            )
        return item

    # -- subir, abrir, parar -----------------------------------------------------------

    def start(
        self,
        chat: str,
        name: str,
        command: str,
        cwd: Path,
        port: int | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        name = _name(name)
        command = command.strip()
        extra = {str(k): str(v) for k, v in (env or {}).items()}
        if not command:
            # Só o nome: a receita que já deu certo (comando, pasta, porta, variáveis).
            recipe = self.book.recipe(name, cwd)
            if recipe is None:
                raise PreviewError(
                    "Diga o comando que sobe o programa (ex.: npm run dev); não há receita "
                    f"salva com o nome “{name}”. Veja preview_listar."
                )
            command, cwd = recipe["command"], Path(recipe["cwd"])
            port = port or recipe.get("port")
            extra = {**(recipe.get("env") or {}), **extra}
        if not cwd.is_dir():
            raise PreviewError(f"A pasta não existe: {cwd}")
        if port == 8400:
            raise PreviewError("A porta 8400 é a do próprio app de gestão; use outra.")
        if not self.book.allowed(cwd) and (found := preview_guard.findings(cwd, extra)):
            raise PreviewError(preview_guard.refusal(cwd, found))
        self.stop(chat, name, missing_ok=True)
        if port:
            self._free(port)
        env = {**clean_env(), "BROWSER": "none", "FORCE_COLOR": "0", "CI": "1", **extra}
        if port:
            env["PORT"] = str(port)
        process = subprocess.Popen(
            ["powershell", "-NoProfile", "-NoLogo", "-Command", command],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        item = Preview(chat, name, f"http://localhost:{port}" if port else "", command, str(cwd))
        item.process = process
        with self._lock:
            self._items[(chat, name)] = item
        threading.Thread(target=_read, args=(item,), daemon=True).start()
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            if not item.url:
                for line in list(item.lines):
                    if found := _URL.search(line):
                        item.url = f"http://localhost:{found.group(1)}"
                        break
            if item.url and _answers(item.url):
                self.book.remember(cwd, name, command, port, extra)  # deu certo: vira receita
                self._note()
                return {**item.view(), "ready": True, "log": item.tail(15)}
            time.sleep(0.7)
        view = {**item.view(), "ready": False, "log": item.tail(30)}
        if process.poll() is not None:
            with self._lock:
                self._items.pop((chat, name), None)
        return view

    def _free(self, port: int) -> None:
        """Dois agentes pedindo a mesma porta: o segundo fica sabendo quem está nela, em
        vez de derrubar o primeiro ou subir um programa que não responde."""
        with self._lock:
            holder = next(
                (
                    p
                    for p in self._items.values()
                    if p.process is not None
                    and p.process.poll() is None
                    and p.url.endswith(f":{port}")
                ),
                None,
            )
        if holder is not None:
            raise PreviewError(
                f"A porta {port} já está com a prévia “{holder.name}” ({holder.command}), "
                f"de outra sessão. Use preview_abrir com http://localhost:{port} para "
                "mostrar a mesma, ou suba em outra porta."
            )
        if _answers(f"http://localhost:{port}"):
            raise PreviewError(
                f"Já tem um programa respondendo na porta {port}, fora das prévias. Use "
                f"preview_abrir com http://localhost:{port} para mostrar esse, ou outra porta."
            )

    def open(self, chat: str, name: str, url: str) -> dict[str, Any]:
        url = _url(url)
        item = Preview(chat, _name(name), url)
        with self._lock:
            self._items[(chat, item.name)] = item
        return {**item.view(), "ready": _answers(url)}

    def stop(self, chat: str, name: str, missing_ok: bool = False) -> bool:
        with self._lock:
            item = self._items.pop((chat, _name(name)), None)
        if item is None:
            if missing_ok:
                return False
            raise PreviewError(f"Não há prévia “{name}” nesta sessão.")
        if item.process is not None:
            kill_tree(item.process)
        self._note()
        return True

    def stop_all(self) -> None:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
        for item in items:
            if item.process is not None:
                kill_tree(item.process)
        self._note()

    # -- foto --------------------------------------------------------------------------

    def shot(
        self, chat: str, name: str = "", url: str = "", width: int = 1280, height: int = 800
    ) -> dict[str, Any]:
        item = None if url else self.get(chat, name)
        target = _url(url) if url else item.url  # type: ignore[union-attr]
        if not target:
            raise PreviewError("Esta prévia ainda não tem endereço; veja preview_logs.")
        browser = next((b for b in _BROWSERS if Path(b).is_file()), None)
        if browser is None:
            raise PreviewError("Não achei o Edge nem o Chrome para tirar a foto.")
        width, height = max(320, min(int(width), 2560)), max(320, min(int(height), 4000))
        folder = self._shots / (chat or "solto")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{datetime.now():%Y%m%d-%H%M%S}-{_name(name or 'pagina')}.png"
        profile = folder / ".perfil"  # perfil próprio: não toca no navegador do usuário
        argv = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={profile}",
            f"--window-size={max(width, _MIN_WINDOW)},{height + _WINDOW_EXTRA}",
            "--virtual-time-budget=6000",
            f"--screenshot={path}",
            _framed(folder, target, width, height),
        ]
        try:
            subprocess.run(
                argv,
                capture_output=True,
                timeout=SHOT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise PreviewError("A página demorou demais para carregar a foto.") from None
        # O navegador devolve o controle antes de gravar o arquivo: espera ele aparecer.
        until = time.monotonic() + _SHOT_WAIT
        while not path.is_file() and time.monotonic() < until:
            time.sleep(0.2)
        if not path.is_file():
            raise PreviewError("O navegador não gerou a foto; a página respondeu?")
        _crop(path, width, height)
        if item is not None:
            item.shot = str(path)
        return {"path": str(path), "url": target, "width": width, "height": height}


def _read(item: Preview) -> None:
    assert item.process is not None and item.process.stdout is not None
    for raw in iter(item.process.stdout.readline, b""):
        line = _ANSI.sub("", raw.decode("utf-8", "replace")).rstrip()
        if line:
            item.lines.append(line[:2000])


def _answers(url: str) -> bool:
    try:
        httpx.get(url, timeout=2, follow_redirects=True)
    except httpx.HTTPError:
        return False
    return True


_MIN_WINDOW = 520  # abaixo disto o navegador não encolhe a janela (fica em ~500 px)
_WINDOW_EXTRA = 120  # a janela perde parte da altura pedida; a foto é cortada no tamanho certo
_SHOT_WAIT = 8.0
_LOCAL_HTTP = re.compile(r"^https?://(localhost|127\.\d+\.\d+\.\d+|\[::1\])(:\d+)?(/|$)", re.I)


def _framed(folder: Path, target: str, width: int, height: int) -> str:
    """O endereço que o navegador fotografa: uma página só com a prévia numa moldura do
    tamanho pedido. Pedir a janela com 390 px não funciona: o navegador a mantém em uns
    500, a página se desenha nessa largura e a foto sai cortada, sem mostrar o celular."""
    if not _LOCAL_HTTP.match(target):
        return target  # arquivo solto ou site de fora: muitos não abrem dentro de moldura
    frame = folder / ".moldura.html"
    frame.write_text(
        '<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:#fff}'
        "iframe{display:block;border:0}</style>"
        f'<iframe src="{escape(target, quote=True)}" width="{width}" height="{height}"></iframe>',
        encoding="utf-8",
    )
    return frame.as_uri()


def _crop(path: Path, width: int, height: int) -> None:
    """Deixa a foto no tamanho pedido (a janela é sempre um pouco maior que a moldura)."""
    try:
        from PIL import Image
    except ImportError:  # sem a biblioteca, a foto fica com a sobra em branco
        return
    with Image.open(path) as image:
        if image.width <= width and image.height <= height:
            return
        cut = image.crop((0, 0, min(width, image.width), min(height, image.height)))
    cut.save(path)


def _name(name: str) -> str:
    clean = re.sub(r"[^\w.-]+", "-", (name or "app").strip().lower()).strip("-")
    return clean[:40] or "app"


def _url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        raise PreviewError("Diga o endereço.")
    if not re.match(r"^https?://", url, re.I):
        local = re.match(r"^(localhost|127\.|\[::1\])", url)
        url = f"{'http' if local else 'https'}://{url}"
    return url


def shots_dir(vault_root: Path) -> Path:
    """As fotos ficam ao lado do cofre, fora dele (não viram nota)."""
    return vault_root.parent / "previas"
