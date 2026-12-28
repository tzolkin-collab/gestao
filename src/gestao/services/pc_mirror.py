"""A tela PC: o dono vê e mexe no computador pelo app, do celular ou da janela.

Usa o mesmo `Desktop` dos agentes (uma ação por vez, a mesma chave geral), sem a caixa
de aprovação por aplicativo: quem pede é o dono, e a caixa apareceria no PC, longe dele.
Cada ação fica numa linha de `.gestao/pc-remoto.log`, que a própria tela mostra.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from gestao.services import desktop as desk
from gestao.services.desktop import Desktop, DesktopError

LOG = "pc-remoto.log"
WIDTHS = (640, 960, 1280, 1568)  # larguras da imagem: menor = mais rápido pelo túnel
_LOCK_APPS = {"lockapp.exe", "logonui.exe"}

# O que cada botão de energia roda. Desligar e reiniciar dão 30 s para desistir.
POWER: dict[str, tuple[list[str], str]] = {
    "travar": (["rundll32.exe", "user32.dll,LockWorkStation"], "Tela travada."),
    "hibernar": (["shutdown", "/h"], "Hibernando."),
    "reiniciar": (["shutdown", "/r", "/t", "30"], "Reinicia em 30 segundos."),
    "desligar": (["shutdown", "/s", "/t", "30"], "Desliga em 30 segundos."),
    "cancelar": (["shutdown", "/a"], "Desligamento cancelado."),
}


def note(folder: Path, who: str, what: str) -> None:
    """Uma linha por ação: hora, de onde veio (celular ou PC) e o que foi feito."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().isoformat(timespec="seconds")
    with (folder / LOG).open("a", encoding="utf-8") as file:
        file.write(f"{stamp}\t{who}\t{' '.join(what.split())[:200]}\n")


def recent(folder: Path, count: int = 12) -> list[dict[str, str]]:
    try:
        lines = (folder / LOG).read_text(encoding="utf-8").splitlines()[-count:]
    except OSError:
        return []
    rows = [line.split("\t", 2) for line in reversed(lines)]
    return [{"quando": r[0], "quem": r[1], "o_que": r[2]} for r in rows if len(r) == 3]


def jpeg(png: bytes, quality: int = 62) -> tuple[bytes, str]:
    """A captura em JPEG, bem menor que o PNG para atravessar o túnel. Sem o Pillow
    instalado, segue o PNG como veio."""
    try:
        from PIL import Image
    except ImportError:
        return png, "image/png"
    out = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue(), "image/jpeg"


def shot(desktop: Desktop, screen: int | None, width: int, known: str = "") -> dict[str, Any]:
    """A imagem de uma tela, na largura pedida. Não muda a captura que vale para os
    cliques dos agentes. `known` é a marca do quadro que quem pede já tem: se a tela não
    mudou, a imagem não é montada nem enviada de novo (`imagem` vem vazia)."""
    width = min(WIDTHS, key=lambda w: abs(w - int(width or WIDTHS[1])))
    if not desk.WINDOWS:
        raise DesktopError("O espelho da tela só existe no Windows.")
    if not desktop.status()["enabled"]:
        raise DesktopError("O controle do computador está desligado no PC.")
    (x, y, w, h, _), number, total = desk._frame(screen)
    image, tw, th = desk._grab((x, y, w, h, min(1.0, width / w)))
    mark = f"{number}-{tw}-{hashlib.blake2s(image, digest_size=8).hexdigest()}"
    data, kind = (b"", "") if mark == known else jpeg(image)
    front = desktop._front()
    return {
        "imagem": data,
        "tipo": kind,
        "marca": mark,
        "tela": number,
        "telas": total,
        "largura": tw,
        "altura": th,
        "janela": front["janela"],
        "travado": front["app"] in _LOCK_APPS,
    }


def frames(
    desktop: Desktop,
    screen: int | None,
    width: int,
    rate: int = 8,
    limit: float = 90.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[bytes]:
    """A tela ao vivo num pedido só: uma linha JSON por quadro que mudou. Pedir quadro a
    quadro custava uma ida e volta pelo túnel do celular para cada imagem (1 por
    segundo); aqui o PC empurra até `rate` por segundo e cala enquanto nada muda.
    Termina sozinho em `limit` segundos e a tela reabre: um fluxo esquecido não fica
    capturando para sempre."""
    gap = 1 / min(12, max(1, int(rate or 8)))
    known, began = "", clock()
    quiet = began
    while clock() - began < limit:
        start = clock()
        try:
            found = shot(desktop, screen, width, known)
        except DesktopError as error:
            yield _line({"erro": str(error)})
            return
        base = {"tela": found["tela"], "telas": found["telas"], "travado": found["travado"]}
        if found["imagem"]:
            known, quiet = found["marca"], clock()
            picture = base64.b64encode(found["imagem"]).decode("ascii")
            yield _line({**base, "tipo": found["tipo"], "imagem": picture, "ms": _now_ms()})
        elif clock() - quiet > 5:
            quiet = clock()
            yield _line(base)  # sinal de vida: a tela do PC está parada
        sleep(max(0.0, gap - (clock() - start)))
    yield _line({"fim": True})


def _line(data: dict[str, Any]) -> bytes:
    return json.dumps(data, separators=(",", ":")).encode() + b"\n"


def _now_ms() -> int:
    return int(time.time() * 1000)


def power(action: str, run: Callable[..., Any] = subprocess.run) -> str:
    if action not in POWER:
        raise DesktopError(f"Ação de energia desconhecida: {action}")
    command, said = POWER[action]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = run(command, capture_output=True, text=True, timeout=20, creationflags=flags)
    if getattr(done, "returncode", 0) not in (0, None):
        if action == "cancelar":
            return "Não havia desligamento marcado."
        raise DesktopError((getattr(done, "stderr", "") or "O Windows recusou.").strip()[:200])
    return said
