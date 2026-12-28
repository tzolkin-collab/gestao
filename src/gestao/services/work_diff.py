"""O que um turno mudou no disco, sem depender de como o agente mexeu.

Pelo nome da ferramenta (Edit, Write) escapa o arquivo escrito por comando: `cat > x`,
um script, um gerador, um build. Aqui a pasta de trabalho é fotografada antes do turno
(caminho, data e tamanho de cada arquivo) e comparada depois.
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote

_SKIP = {
    "node_modules", "dist", "build", "out", "venv", "_Arquivo", "__pycache__", "Chats",
    "coverage", "target",
}  # fmt: skip
_MAX_FILES = 30_000  # pasta maior que isso não é fotografada: vale só o nome das ferramentas
_MAX_DEPTH = 8

Photo = dict[str, tuple[int, int]]


def snapshot(folder: Path) -> Photo | None:
    """Data e tamanho de cada arquivo da pasta; `None` se ela é grande demais ou sumiu."""
    seen: Photo = {}
    root = str(folder)
    try:
        for base, dirs, files in os.walk(root):
            depth = base[len(root) :].count(os.sep)
            dirs[:] = [
                d for d in dirs if d not in _SKIP and not d.startswith(".") and depth < _MAX_DEPTH
            ]
            for name in files:
                path = os.path.join(base, name)
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                seen[path[len(root) :].lstrip("\\/").replace("\\", "/")] = (
                    stat.st_mtime_ns,
                    stat.st_size,
                )
                if len(seen) > _MAX_FILES:
                    return None
    except OSError:
        return None
    return seen


def changed(before: Photo | None, folder: Path) -> list[str]:
    """Arquivos criados, alterados ou apagados desde a foto, em ordem."""
    if before is None:
        return []
    after = snapshot(folder)
    if after is None:
        return []
    moved = [path for path, stamp in after.items() if before.get(path) != stamp]
    moved += [f"{path} (apagado)" for path in before if path not in after]
    return sorted(moved)


SMALL_BYTES = 300  # até aqui, num arquivo só, é retoque: não vale o turno de um conferente
_SCREEN = (
    ".html", ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".astro",
)  # fmt: skip


def deltas(before: Photo | None, folder: Path) -> dict[str, int | None]:
    """Cada arquivo que mudou e em quantos bytes; `None` para criado ou apagado."""
    if before is None:
        return {}
    after = snapshot(folder)
    if after is None:
        return {}
    moved: dict[str, int | None] = {}
    for path, stamp in after.items():
        if before.get(path) != stamp:
            moved[path] = stamp[1] - before[path][1] if path in before else None
    for path in before:
        if path not in after:
            moved[f"{path} (apagado)"] = None
    return dict(sorted(moved.items()))


def is_touch_up(moved: dict[str, int | None]) -> bool:
    """Um arquivo só, que já existia, mudou poucos bytes: uma palavra, um número, uma cor."""
    if len(moved) != 1:
        return False
    delta = next(iter(moved.values()))
    return delta is not None and abs(delta) <= SMALL_BYTES


def has_screen(paths: list[str]) -> bool:
    return any(path.lower().split(" (")[0].endswith(_SCREEN) for path in paths)


_FILE_LINK = re.compile(r"file:///([^)\s>\]\"']+)")


def ghosts(answer: str) -> list[str]:
    """Arquivos que a resposta entrega como link e que não existem no disco: o agente
    disse que criou ou mudou algo sem ter feito (22/12/2026: "Criei calc.py", zero
    ferramentas usadas, arquivo nenhum)."""
    found: list[str] = []
    for raw in _FILE_LINK.findall(answer or ""):
        path = unquote(raw).split("#")[0].split("?")[0].rstrip(".,;:")
        if path and path not in found and not Path(path).exists():
            found.append(path)
    return found[:5]
