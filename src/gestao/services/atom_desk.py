"""A mesa do Atom além dos cartões: em que conversa ele está e o que ele desenhou nela.

Duas coisas moram aqui:

- **A conversa da voz.** O app de desktop diz em que conversa o Atom está (`current`); o
  widget do wallpaper mostra, e o que o usuário escolhe nele (outra conversa, ou uma nova)
  fica em `chosen` até o próximo pedido falado pegar (`take`).
- **Os quadros.** O que o agente desenha com liberdade (um HTML inteiro, com CSS e
  JavaScript) e os documentos que ele gera (PDF, texto, planilha) viram arquivos no cofre,
  em `Anexos/quadros/<conversa>/`, e uma linha em `quadros` na própria conversa: ficam
  salvos nela e abrem de novo depois.

O quadro roda numa moldura isolada (sem rede e sem acesso ao gestão). O wallpaper não
recebe mouse de verdade, então a página ganha uma ponte (`BRIDGE`) que transforma o que o
wallpaper repassa em eventos de mouse dentro dela.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from html import escape as html_escape
from html import unescape as html_unescape
from pathlib import Path
from typing import Any

from gestao.services import atom_kit

FOLDER = "Anexos/quadros"
MAX_HTML = 600_000  # um quadro com dados e script cabe com folga
MAX_TEXT = 2_000_000
TEXT_FORMATS = {"md": "md", "txt": "txt", "csv": "csv", "json": "json", "html": "html"}
FORMATS = {"pdf", *TEXT_FORMATS}

# O que a moldura do quadro pode: script e estilo dela mesma, imagem embutida. Nada de rede.
FRAME_CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:"
)

# O mouse que o wallpaper repassa vira eventos na página. Quem está sob o cursor ganha a
# classe `is-hover` (o `:hover` do CSS não acende com evento sintético).
BRIDGE = """<script>(() => {
  let over = null, pressed = null;
  const scroller = (el) => {
    for (let s = el; s && s !== document.documentElement; s = s.parentElement) {
      const o = getComputedStyle(s).overflowY;
      if ((o === "auto" || o === "scroll") && s.scrollHeight > s.clientHeight) return s;
    }
    return document.scrollingElement || document.documentElement;
  };
  addEventListener("message", (event) => {
    const m = event.data || {};
    if (m.gestao !== "pointer") return;
    const el = document.elementFromPoint(m.x, m.y) || document.body;
    const base = { bubbles: true, cancelable: true, composed: true, clientX: m.x, clientY: m.y,
      view: window, button: 0, buttons: m.down ? 1 : 0 };
    const pointer = { ...base, pointerId: 1, pointerType: "mouse", isPrimary: true };
    if (m.kind === "wheel") {
      const free = el.dispatchEvent(new WheelEvent("wheel", { ...base, deltaY: m.delta }));
      if (free) scroller(el).scrollBy(0, m.delta);
    } else if (m.kind === "move") {
      if (over !== el) {
        over?.classList.remove("is-hover");
        over?.dispatchEvent(new MouseEvent("mouseout", base));
        el.classList.add("is-hover");
        el.dispatchEvent(new MouseEvent("mouseover", base));
        over = el;
      }
      el.dispatchEvent(new PointerEvent("pointermove", pointer));
      el.dispatchEvent(new MouseEvent("mousemove", base));
    } else if (m.kind === "down") {
      pressed = el;
      el.dispatchEvent(new PointerEvent("pointerdown", pointer));
      el.dispatchEvent(new MouseEvent("mousedown", base));
    } else if (m.kind === "up") {
      el.dispatchEvent(new PointerEvent("pointerup", pointer));
      el.dispatchEvent(new MouseEvent("mouseup", base));
      const same = pressed && (pressed === el || pressed.contains(el) || el.contains(pressed));
      if (same) el.dispatchEvent(new MouseEvent("click", base));
      pressed = null;
    } else if (m.kind === "leave") {
      over?.classList.remove("is-hover");
      over?.dispatchEvent(new MouseEvent("mouseout", base));
      over = null;
    }
  });
})();</script>"""


# O que todo quadro recebe ao abrir: as partes ao vivo e o modelo 3D (quadro_runtime.js).
RUNTIME = (
    "<script>"
    + Path(__file__).with_name("quadro_runtime.js").read_text(encoding="utf-8")
    + "</script>"
)

# Uma parte acrescentada ao quadro (painel_acrescentar): fica no arquivo, no fim, guardada
# num <template> que a página aplica ao abrir. `n` é a ordem; `em`, onde ela entra.
PART = re.compile(
    r'<template data-q-parte="(\d+)" data-em="([^"]*)"(?: data-modo="([^"]*)")?>'
    r"(.*?)</template><!--/q-parte-->",
    re.S,
)
_counted: dict[str, tuple[float, int]] = {}


def parts(path: Path, since: int = 0) -> list[dict[str, Any]]:
    """As partes gravadas no quadro a partir da de número `since`."""
    text = path.read_text(encoding="utf-8", errors="replace")
    found = [
        {"n": int(n), "em": html_unescape(where), "modo": mode or "acrescentar", "html": body}
        for n, where, mode, body in PART.findall(text)
    ]
    return [p for p in found if p["n"] >= since]


def count_parts(path: Path) -> int:
    """Quantas partes o quadro tem (a janela aberta compara com as que já mostrou)."""
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return 0
    key = str(path)
    if _counted.get(key, (0.0, 0))[0] != stamp:
        _counted[key] = (stamp, len(parts(path)))
    return _counted[key][1]


def append_part(path: Path, fragment: str, where: str = "", mode: str = "") -> int:
    """Acrescenta uma parte ao quadro, no arquivo. Devolve o número dela."""
    fragment = (fragment or "").strip()
    if not fragment:
        raise ValueError("Faltou o html da parte.")
    if "<!--/q-parte-->" in fragment:
        raise ValueError("A parte não pode conter o marcador <!--/q-parte-->.")
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) + len(fragment) > MAX_HTML:
        raise ValueError(f"O quadro passaria do limite de {MAX_HTML} caracteres.")
    n = len(PART.findall(text))
    block = (
        f'<template data-q-parte="{n}" data-em="{html_escape(where, quote=True)}"'
        f"{' data-modo="trocar"' if mode == 'trocar' else ''}>"
        f"{fragment}</template><!--/q-parte-->\n"
    )
    cut = text.lower().rfind("</body>")
    path.write_text(
        text + "\n" + block if cut < 0 else text[:cut] + block + text[cut:], encoding="utf-8"
    )
    return n


# Fotos de referência (painel_imagem): o servidor baixa, reduz e guarda na pasta da
# conversa; a página cita como `q-img:nome` e recebe a imagem embutida (a moldura não tem
# rede). Só http(s) de endereço público, só imagem, com limite de tamanho.
IMAGES = "img"
IMAGE_REF = re.compile(r"q-img:([a-z0-9][a-z0-9-]{0,60})")
MAX_IMAGE = 12_000_000
IMAGE_SIDE = 960
# Quem baixa: um nome genérico e descritivo (a Wikimedia recusa cliente sem nome).
IMAGE_AGENT = "QuadroImagens/1.0 (app de desktop local; baixa uma foto por pedido)"


def _public(host: str) -> bool:
    import ipaddress
    import socket

    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    return bool(found) and all(ipaddress.ip_address(ip).is_global for ip in found)


def fetch_image(url: str) -> bytes:
    """Baixa uma imagem da internet e devolve um JPEG reduzido."""
    import io
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit

    from PIL import Image

    target = urlsplit(url.strip())
    if target.scheme not in ("http", "https") or not target.hostname:
        raise ValueError("A imagem precisa de um endereço http(s) completo.")
    if not _public(target.hostname):
        raise ValueError("Esse endereço não é público.")
    request = urllib.request.Request(url.strip(), headers={"User-Agent": IMAGE_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:  # noqa: S310 — só http(s)
            landed = urlsplit(response.geturl()).hostname or ""
            kind = response.headers.get("content-type", "")
            body = response.read(MAX_IMAGE + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(
            f"Esse endereço não devolveu uma foto (resposta {error.code}). "
            "Use o endereço direto do arquivo (.jpg, .png, .webp)."
        ) from error
    except OSError as error:
        raise ValueError(f"Não consegui baixar a imagem: {error}") from error
    if not _public(landed):
        raise ValueError("Esse endereço não é público.")
    if not kind.startswith("image/") or "svg" in kind:
        raise ValueError(
            f"Esse endereço não devolveu uma foto ({kind or 'tipo desconhecido'}). "
            "Use o endereço direto do arquivo (.jpg, .png, .webp)."
        )
    if len(body) > MAX_IMAGE:
        raise ValueError("Imagem grande demais (mais de 12 MB).")
    try:
        picture = Image.open(io.BytesIO(body))
        picture.load()
    except Exception as error:
        raise ValueError("O arquivo baixado não é uma imagem legível.") from error
    if picture.mode in ("RGBA", "LA", "P"):
        picture = picture.convert("RGBA")
        back = Image.new("RGB", picture.size, (24, 24, 24))
        back.paste(picture, mask=picture.split()[-1])
        picture = back
    picture = picture.convert("RGB")
    picture.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=80, optimize=True)
    return out.getvalue()


def save_image(vault_root: Path, chat_id: str, name: str, data: bytes) -> str:
    """Guarda a foto na pasta da conversa. Devolve a referência que a página usa."""
    key = slug(name)[:40]
    base = folder(vault_root, chat_id) / IMAGES
    base.mkdir(parents=True, exist_ok=True)
    (base / f"{key}.jpg").write_bytes(data)
    return f"q-img:{key}"


# Vídeos (painel_video): um arquivo do computador dele copiado para a pasta da conversa. A
# página cita como `q-video:nome` e recebe o endereço do arquivo no app. A moldura não tem
# rede: quem a abre busca o arquivo e o entrega como blob (quadro-video.js e o runtime).
VIDEOS = "video"
VIDEO_REF = re.compile(r"q-video:([a-z0-9][a-z0-9-]{0,60})")
VIDEO_TYPES = {"mp4": "video/mp4", "webm": "video/webm", "m4v": "video/mp4"}
MAX_VIDEO = 2_000_000_000


def save_video(vault_root: Path, chat_id: str, name: str, source: str) -> dict[str, Any]:
    """Copia o vídeo para a pasta da conversa. Devolve a referência que a página usa."""
    origin = Path(str(source or "").strip().strip('"'))
    ext = origin.suffix.lower().lstrip(".")
    if ext not in VIDEO_TYPES:
        raise ValueError("O vídeo precisa ser " + ", ".join(sorted(VIDEO_TYPES)) + ".")
    if not origin.is_file():
        raise ValueError(f"Não achei o arquivo {origin}.")
    size = origin.stat().st_size
    if size > MAX_VIDEO:
        raise ValueError("Vídeo grande demais (mais de 2 GB).")
    key = slug(name)[:40]
    base = folder(vault_root, chat_id) / VIDEOS
    base.mkdir(parents=True, exist_ok=True)
    for old in base.glob(f"{key}.*"):
        old.unlink()
    shutil.copyfile(origin, base / f"{key}.{ext}")
    return {"ref": f"q-video:{key}", "bytes": size}


def video_file(vault_root: Path, chat_folder: str, key: str) -> Path:
    """O arquivo de um vídeo guardado, pelo nome da pasta da conversa e a chave dele."""
    if not re.fullmatch(r"[0-9a-f]{8}", chat_folder) or not VIDEO_REF.fullmatch(f"q-video:{key}"):
        raise LookupError("Vídeo desconhecido.")
    base = Path(vault_root) / FOLDER / chat_folder / VIDEOS
    for ext in VIDEO_TYPES:
        if (base / f"{key}.{ext}").is_file():
            return base / f"{key}.{ext}"
    raise LookupError("Esse vídeo não está mais no cofre.")


def embed(html: str, board_folder: Path) -> str:
    """Troca cada `q-img:nome` pela foto embutida (data:) e cada `q-video:nome` pelo
    endereço do vídeo no app, se eles existem na pasta."""
    import base64

    if "q-video:" in html:

        def play(match: re.Match[str]) -> str:
            found = any(
                (board_folder / VIDEOS / f"{match.group(1)}.{e}").is_file() for e in VIDEO_TYPES
            )
            return (
                f"/api/atom/quadro/video/{board_folder.name}/{match.group(1)}"
                if found
                else match.group(0)
            )

        html = VIDEO_REF.sub(play, html)

    cache: dict[str, str] = {}

    def swap(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in cache:
            file = board_folder / IMAGES / f"{key}.jpg"
            cache[key] = (
                "data:image/jpeg;base64," + base64.b64encode(file.read_bytes()).decode()
                if file.is_file()
                else match.group(0)
            )
        return cache[key]

    return IMAGE_REF.sub(swap, html) if "q-img:" in html else html


def box_of(data: dict[str, Any]) -> dict[str, float] | None:
    """Onde uma janela fica na tela, em frações dela (0 a 1): x, y, largura e altura."""
    try:
        x, y, w, h = (float(data[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    w, h = min(max(w, 0.12), 1.0), min(max(h, 0.12), 1.0)
    return {
        "x": round(min(max(x, -w + 0.04), 0.96), 4),
        "y": round(min(max(y, 0.0), 0.95), 4),
        "w": round(w, 4),
        "h": round(h, 4),
    }


class Desk:
    """Em que conversa a voz está, o que o usuário escolheu, que quadro está aberto e
    quais ele fixou na tela como apps (esses ficam guardados em `apps_file`)."""

    def __init__(self, apps_file: Path | None = None) -> None:
        self._lock = threading.Lock()
        self.current = ""  # a conversa da voz agora
        self.chosen: str | None = None  # escolhida no widget ("" = uma nova); None = nada
        self.open: dict[str, Any] | None = None  # o quadro aberto no wallpaper
        self.apps_file = apps_file
        self.apps: list[dict[str, Any]] = self._load()
        self.version = 0
        # O modo câmera: o servidor só guarda o pedido; quem abre a janela é o app
        # (desktop_shell), que confere este contador.
        self.camera = {"aberta": False, "pedido": 0}

    def ask_camera(self, open_: bool) -> dict[str, Any]:
        with self._lock:
            self.camera = {"aberta": bool(open_), "pedido": self.camera["pedido"] + 1}
            return dict(self.camera)

    def _load(self) -> list[dict[str, Any]]:
        try:
            found = json.loads(self.apps_file.read_text(encoding="utf-8")) if self.apps_file else []
        except (OSError, ValueError):
            return []
        good = (a for a in found if isinstance(a, dict) and a.get("chat") and a.get("id"))
        return [a for a in good if box_of(a)][:24]

    def _keep(self) -> None:
        if self.apps_file is None:
            return
        try:
            self.apps_file.parent.mkdir(parents=True, exist_ok=True)
            self.apps_file.write_text(
                json.dumps(self.apps, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except OSError:
            pass  # sem disco: os apps valem até o app fechar

    def choose(self, chat_id: str | None) -> None:
        with self._lock:
            self.chosen = chat_id
            self.version += 1

    def take(self) -> str | None:
        """O que o widget escolheu, uma vez só: o próximo pedido falado entra lá."""
        with self._lock:
            chosen, self.chosen = self.chosen, None
            return chosen

    def set_current(self, chat_id: str) -> None:
        with self._lock:
            if chat_id != self.current:
                self.current = chat_id
                self.version += 1

    def showing(self, chat_id: str, board_id: str) -> bool:
        """O quadro está na tela agora (aberto ou fixado como app)?"""
        with self._lock:
            where = (chat_id, board_id)
            open_ = self.open and (self.open["chat"], self.open["id"]) == where
            return bool(open_ or self._app(chat_id, board_id))

    def _app(self, chat_id: str, board_id: str) -> dict[str, Any] | None:
        return next((a for a in self.apps if a["chat"] == chat_id and a["id"] == board_id), None)

    def show(self, chat_id: str, entry: dict[str, Any] | None) -> None:
        """Abre um quadro (ou fecha o aberto). Um que já está fixado na tela só sobe para
        a frente: não abre uma segunda janela dele."""
        with self._lock:
            if entry and (app := self._app(chat_id, entry["id"])):
                app["titulo"] = entry["titulo"]
                self.apps.remove(app)
                self.apps.append(app)  # o último da lista fica por cima
                self._keep()
            else:
                self.open = (
                    {"chat": chat_id, "id": entry["id"], "titulo": entry["titulo"]}
                    if entry
                    else None
                )
            self.version += 1

    def place(self, chat_id: str, board_id: str, box: dict[str, float]) -> bool:
        """Ele arrastou ou redimensionou uma janela: a aberta ou um app fixado."""
        with self._lock:
            if app := self._app(chat_id, board_id):
                app.update(box)
                self.apps.remove(app)
                self.apps.append(app)
                self._keep()
            elif self.open and (self.open["chat"], self.open["id"]) == (chat_id, board_id):
                self.open.update(box)
            else:
                return False
            self.version += 1
            return True

    def swap(self, chat_id: str, old: set[str], entry: dict[str, Any]) -> bool:
        """Troca a versão mostrada numa janela (a aberta ou um app), no mesmo lugar e
        tamanho. Falso quando nenhuma janela mostra uma dessas versões."""
        with self._lock:
            app = next((a for a in self.apps if a["chat"] == chat_id and a["id"] in old), None)
            if app:
                app.update(id=entry["id"], titulo=entry["titulo"])
                self.apps.remove(app)
                self.apps.append(app)
                self._keep()
            elif self.open and self.open["chat"] == chat_id and self.open["id"] in old:
                self.open.update(id=entry["id"], titulo=entry["titulo"])
            else:
                return False
            self.version += 1
            return True

    def pin(self, chat_id: str, entry: dict[str, Any], box: dict[str, float]) -> None:
        """Fixa o quadro na tela como um app: fica lá até ele soltar, mesmo reiniciando."""
        with self._lock:
            self.apps = [a for a in self.apps if (a["chat"], a["id"]) != (chat_id, entry["id"])]
            self.apps.append({"chat": chat_id, "id": entry["id"], "titulo": entry["titulo"], **box})
            self.apps = self.apps[-24:]
            if self.open and (self.open["chat"], self.open["id"]) == (chat_id, entry["id"]):
                self.open = None
            self._keep()
            self.version += 1

    def unpin(self, chat_id: str, board_id: str) -> None:
        with self._lock:
            self.apps = [a for a in self.apps if (a["chat"], a["id"]) != (chat_id, board_id)]
            self._keep()
            self.version += 1

    def target(self) -> str:
        """A conversa que o widget mostra: a escolhida, senão a da voz."""
        with self._lock:
            return self.chosen if self.chosen else self.current


def slug(title: str) -> str:
    bare = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", bare.lower()).strip("-")[:40] or "quadro"


def folder(vault_root: Path, chat_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{8,40}", chat_id):
        raise ValueError("Conversa desconhecida.")
    return Path(vault_root) / FOLDER / chat_id[:8]


def entries(chat: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in chat.get("quadros", []) if isinstance(e, dict) and e.get("id")]


_FILLER = {"o", "a", "os", "as", "de", "do", "da", "dos", "das", "um", "uma", "e", "por", "como"}


def _words(text: str) -> set[str]:
    bare = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in bare if not unicodedata.combining(c))
    return {w for w in re.findall(r"\w+", plain) if w not in _FILLER}


def match(name: str, title: str) -> float:
    """O quanto o que ele pediu ("foguete") é este quadro ("Foguete de Dois Estágios"):
    a parte das palavras do pedido que aparece no título, de 0 a 1. Aceita o começo da
    palavra, para "foguetes" achar "foguete"."""
    asked, have = _words(name), _words(title)
    if not asked or not have:
        return 0.0

    def found(word: str) -> bool:
        return any(
            h == word or (len(word) > 3 and (h.startswith(word[:-1]) or word.startswith(h)))
            for h in have
        )

    return sum(found(w) for w in asked) / len(asked)


def versions(chat: dict[str, Any], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """As versões de um quadro, da primeira à última: os quadros da conversa com o mesmo
    título. Redesenhar com o mesmo título não apaga nada: acrescenta uma versão."""
    title = str(entry.get("titulo", "")).casefold()
    same = [
        e
        for e in entries(chat)
        if e.get("tipo") == entry.get("tipo") and str(e.get("titulo", "")).casefold() == title
    ]
    return same or [entry]


def path_of(vault_root: Path, chat_id: str, entry: dict[str, Any]) -> Path:
    """O arquivo de um quadro, sempre dentro da pasta da conversa."""
    base = folder(vault_root, chat_id).resolve()
    path = (base / str(entry.get("arquivo", ""))).resolve()
    if base not in path.parents or not path.is_file():
        raise LookupError("O arquivo deste quadro não está mais no cofre.")
    return path


def save(
    store: Any,
    vault_root: Path,
    chat_id: str,
    title: str,
    kind: str,
    ext: str,
    content: bytes,
    by: str = "",
) -> dict[str, Any]:
    """Grava o arquivo e anota na conversa. Devolve a linha anotada."""
    title = " ".join(title.split())[:80] or ("Quadro" if kind == "quadro" else "Documento")
    base = folder(vault_root, chat_id)
    base.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    qid = now.strftime("%Y%m%d%H%M%S")
    name = f"{now:%Y-%m-%d %H%M%S} {slug(title)}.{ext}"
    (base / name).write_bytes(content)
    entry = {
        "id": qid,
        "titulo": title,
        "tipo": kind,
        "ext": ext,
        "arquivo": name,
        "quando": now.isoformat(timespec="seconds"),
        "quem": by,
    }

    def add(chat: dict) -> None:
        kept = [e for e in entries(chat) if e["id"] != qid]
        chat["quadros"] = [*kept, entry][-60:]

    store.update(chat_id, add)
    return entry


def check_html(html: str) -> str:
    html = (html or "").strip()
    if not html:
        raise ValueError("Faltou o html do quadro.")
    if len(html) > MAX_HTML:
        raise ValueError(f"Quadro grande demais ({len(html)} caracteres; o limite é {MAX_HTML}).")
    return html


def document(html: str) -> str:
    """O HTML do agente como página inteira (ele pode mandar só o miolo)."""
    if re.search(r"<html[\s>]", html, re.I):
        return html
    return f'<!doctype html><html lang="pt-BR"><meta charset="utf-8"><body>{html}</body></html>'


# A regra de rede vai também dentro da página: no wallpaper ela entra como srcdoc, sem o
# cabeçalho da resposta. (`sandbox` não vale em meta; lá quem isola é a moldura.)
PAGE_CSP = FRAME_CSP.removeprefix("sandbox allow-scripts; ")
DARK = (
    f'<meta http-equiv="Content-Security-Policy" content="{PAGE_CSP}">'
    '<meta name="color-scheme" content="dark">'
    f"<style>{atom_kit.KIT_CSS}</style>"  # o padrão visual do sistema (atom_kit.py)
    # Dentro da janela do wallpaper o fundo é o vidro dela; numa aba, o cinza do sistema.
    '<script>if(window.parent!==window)document.documentElement.classList.add("na-moldura")</script>'
)


def framed(html: str) -> str:
    """A página do quadro como vai para a moldura do wallpaper: com a ponte do mouse."""
    page = document(html)
    cut = page.lower().rfind("</body>")
    page = page + BRIDGE if cut < 0 else page[:cut] + BRIDGE + page[cut:]
    # Fundo escuro de saída: sem ele o navegador pinta um fundo claro opaco atrás da
    # página e o texto claro some. Vem antes do estilo dela, que pode trocar.
    head = re.search(r"<html[^>]*>", page, re.I)
    at = head.end() if head else 0
    # O q3d e as partes entram no começo: o script da página já pode chamar q3d(...).
    return page[:at] + DARK + RUNTIME + page[at:]


def edge() -> str | None:
    found = shutil.which("msedge")
    if found:
        return found
    for root in (r"C:\Program Files (x86)", r"C:\Program Files"):
        path = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if path.is_file():
            return str(path)
    return None


def to_pdf(html: str, work: Path) -> bytes:
    """Imprime o HTML em PDF com o Edge que já vem no Windows, sem janela."""
    browser = edge()
    if not browser:
        raise ValueError("Não achei o Edge para gerar o PDF; salve como html.")
    work.mkdir(parents=True, exist_ok=True)
    source, target = work / "_imprimir.html", work / "_imprimir.pdf"
    source.write_text(document(html), encoding="utf-8")
    target.unlink(missing_ok=True)
    try:
        subprocess.run(
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={target}",
                source.as_uri(),
            ],
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Com o Edge já aberto, o comando volta antes de o PDF ser gravado: espera ele.
        until = time.monotonic() + 10
        while time.monotonic() < until and not (target.is_file() and target.stat().st_size >= 200):
            time.sleep(0.25)
        if not target.is_file() or target.stat().st_size < 200:
            raise ValueError("O Edge não gerou o PDF.")
        return target.read_bytes()
    except subprocess.TimeoutExpired as error:
        raise ValueError("O PDF demorou demais para sair.") from error
    finally:
        source.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
