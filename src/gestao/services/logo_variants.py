"""Versões de um logo para cada tema: a clara aparece no tema escuro e a escura no claro.

Um logo guardado em /media/nome.svg pode ter dois irmãos:
- nome.dark.svg, usado no tema escuro;
- nome.light.svg, usado no tema claro.
Sem irmão, o próprio arquivo vale para os dois temas.

Os irmãos vêm de três lugares: a versão escura que o svgl ou a Simple Icons já trazem,
um arquivo que a pessoa envia para aquele tema, ou, num SVG de uma cor só, uma cópia
com as cores trocadas (um logo preto ganha a versão branca para o tema escuro).
"""

from __future__ import annotations

import re
from pathlib import Path

THEMES = ("dark", "light")
_HEX = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_NAMED = {"black": "#000000", "white": "#ffffff"}
_NAMED_RE = re.compile(r'((?:fill|stroke|stop-color|color)\s*[:=]\s*"?)(black|white)\b', re.I)
_ON_DARK = "#f2f2f2"  # cor que substitui o preto no tema escuro
_ON_LIGHT = "#1f1f1f"  # cor que substitui o branco no tema claro
_SHAPES = re.compile(r"<(path|rect|circle|ellipse|polygon|polyline|line|text)\b", re.I)


def sibling(path: Path, theme: str) -> Path:
    """aurora.svg -> aurora.dark.svg"""
    return path.with_name(f"{path.stem}.{theme}{path.suffix}")


def is_variant(path: Path) -> bool:
    return any(path.stem.endswith(f".{theme}") for theme in THEMES)


def variants(media: Path, url: str) -> dict[str, str]:
    """As versões que existem de um logo de /media, por tema: {"dark": "/media/x.dark.svg"}."""
    if not url.startswith("/media/") or "/" in url[len("/media/") :]:
        return {}
    path = media / url[len("/media/") :]
    found = {}
    for theme in THEMES:
        twin = sibling(path, theme)
        if twin.is_file():
            found[theme] = f"/media/{twin.name}"
    return found


def _luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    channels = []
    for i in (0, 2, 4):
        c = int(value[i : i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _colors(svg: str) -> list[str]:
    found = [f"#{m}" for m in _HEX.findall(svg)]
    found += [_NAMED[m.group(2).lower()] for m in _NAMED_RE.finditer(svg)]
    if _default_black(svg):
        found.append("#000000")
    return found


def _default_black(svg: str) -> bool:
    """Formas sem cor nenhuma no arquivo são pretas por padrão."""
    return bool(_SHAPES.search(svg)) and not re.search(r"fill\s*[:=]", svg, re.I)


def recolor(svg: str, theme: str) -> str | None:
    """A cópia do SVG para o tema, ou None se ele já serve.

    Só troca cores num logo sem contraste próprio: um logo com preto e branco juntos
    (um quadrado escuro com letras brancas) já aparece bem nos dois temas.
    """
    colors = _colors(svg)
    if not colors:
        return None
    dark = [c for c in colors if _luminance(c) < 0.05]
    light = [c for c in colors if _luminance(c) > 0.8]
    if theme == "dark" and dark and not light:
        target, swap = _ON_DARK, lambda c: _luminance(c) < 0.05
    elif theme == "light" and light and not dark:
        target, swap = _ON_LIGHT, lambda c: _luminance(c) > 0.8
    else:
        return None

    def hex_sub(match: re.Match) -> str:
        return target if swap(match.group(0)) else match.group(0)

    out = _HEX.sub(hex_sub, svg)
    out = _NAMED_RE.sub(
        lambda m: m.group(1) + (target if swap(_NAMED[m.group(2).lower()]) else m.group(2)), out
    )
    if _default_black(svg) and theme == "dark":
        out = re.sub(r"<svg\b", f'<svg fill="{target}"', out, count=1, flags=re.I)
    return out if out != svg else None


def ensure(path: Path) -> list[str]:
    """Cria as versões que faltam de um SVG guardado, trocando as cores. Devolve os temas
    criados. Não mexe numa versão que já existe (enviada ou baixada)."""
    if path.suffix.lower() != ".svg" or is_variant(path) or not path.is_file():
        return []
    try:
        svg = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    made = []
    for theme in THEMES:
        twin = sibling(path, theme)
        if twin.exists():
            continue
        copy = recolor(svg, theme)
        if copy:
            twin.write_text(copy, encoding="utf-8")
            made.append(theme)
    return made


def backfill(media: Path) -> int:
    """Gera as versões que faltam para os SVGs que já estão no app."""
    if not media.is_dir():
        return 0
    return sum(len(ensure(path)) for path in media.glob("*.svg"))
