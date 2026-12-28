"""Trazer uma página pronta, como um artefato do Claude, para virar um app do Marketplace.

A tela de um app não usa a internet. Então o que a página busca fora entra dentro dela aqui,
uma vez, e só dos endereços em `HOSTS`: bibliotecas e estilos de CDNs públicos e as fontes do
Google. O resto sai, e `notes` diz à pessoa o que mudou.
"""

from __future__ import annotations

import base64
import re
from html import escape, unescape
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

HOSTS = frozenset(
    {
        "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "unpkg.com", "cdn.tailwindcss.com",
        "code.jquery.com", "cdn.plot.ly", "fonts.googleapis.com", "fonts.gstatic.com",
    }
)  # fmt: skip
MAX_FILE, MAX_ALL = 4_000_000, 6_000_000
# Sem um navegador conhecido, o Google Fonts manda a fonte no formato antigo e grande.
_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"

_SCRIPT = re.compile(
    r"<script\b([^>]*?)\ssrc\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)([^>]*)>\s*</script\s*>", re.I
)
_LINK = re.compile(r"<link\b[^>]*>", re.I)
_FRAME = re.compile(r"<iframe\b[^>]*\ssrc\s*=.*?</iframe\s*>", re.I | re.S)
_IMAGE = re.compile(r"(<img\b[^>]*?\s)src\s*=\s*(\"(?!data:)[^\"]*\"|'(?!data:)[^']*')", re.I)
_ESM = re.compile(
    r"(?:\bfrom\s*|\bimport\s*\(?\s*)[\"'](https?://[^\"']+|[@a-z][\w@/.-]*)[\"']", re.I
)
_IMPORT_MAP = re.compile(r"<script\b[^>]*type\s*=\s*[\"']?importmap", re.I)
_REACT = re.compile(r"^\s*(?:import\s.+from\s*[\"']react|export\s+default\s+function)", re.M)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title\s*>", re.I | re.S)
_CSS_URL = re.compile(r"url\(\s*[\"']?(?!data:)([^\"')]+)[\"']?\s*\)")
_FACE = re.compile(r"(?:/\*\s*([\w-]+)\s*\*/\s*)?(@font-face\s*\{[^}]*\})")


class ImportProblem(ValueError):
    """A página não dá para trazer; a mensagem diz por quê e o que pedir."""


class _Net:
    def __init__(self, client: httpx.Client) -> None:
        self.client, self.total = client, 0

    def get(self, url: str) -> httpx.Response:
        for _ in range(4):  # cada desvio também precisa ser de um endereço conhecido
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.hostname not in HOSTS or parts.port:
                raise ImportProblem(
                    f"A página usa {parts.hostname or url}, que o gestão não busca."
                )
            try:
                with self.client.stream("GET", url) as answer:
                    if answer.is_redirect:
                        url = urljoin(url, answer.headers.get("location", ""))
                        continue
                    answer.raise_for_status()
                    data = b""
                    for piece in answer.iter_bytes():
                        data += piece
                        self.total += len(piece)
                        if len(data) > MAX_FILE or self.total > MAX_ALL:
                            raise ImportProblem("As bibliotecas desta página são grandes demais.")
                    return httpx.Response(
                        200,
                        headers={"content-type": answer.headers.get("content-type", "")},
                        content=data,
                    )
            except httpx.HTTPError:
                raise ImportProblem(
                    f"Não consegui baixar uma biblioteca de {parts.hostname}. Confira a internet "
                    "e tente de novo."
                ) from None
        raise ImportProblem("Uma biblioteca da página muda de endereço sem parar.")


def _attr(tag: str, name: str) -> str:
    found = re.search(rf"\s{name}\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", tag, re.I)
    return unescape(found[1].strip("\"'")) if found else ""


def _address(url: str) -> str:
    return f"https:{url}" if url.startswith("//") else url


def _css(net: _Net, url: str) -> str:
    text = net.get(url).text
    if urlsplit(url).hostname == "fonts.googleapis.com":  # um bloco por alfabeto: só o nosso
        faces = _FACE.findall(text)
        text = "\n".join(face for name, face in faces if name in ("", "latin")) or text

    def inside(found: re.Match[str]) -> str:
        address = urljoin(url, found[1])
        if urlsplit(address).hostname not in HOSTS:
            return "url()"
        part = net.get(address)
        kind = part.headers["content-type"].split(";")[0] or "font/woff2"
        return f"url(data:{kind};base64,{base64.b64encode(part.content).decode()})"

    return re.sub(r"</style", r"<\\/style", _CSS_URL.sub(inside, text), flags=re.I)


def bring(
    html: str, name: str = "", transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """`{"nome", "html", "notas"}`: a página inteira num documento que abre sem internet."""
    if re.fullmatch(r"\s*https?://\S+\s*", html):
        raise ImportProblem(
            "Isto é o endereço do artefato, e só a sua conta no Claude abre ele. Baixe ou copie "
            "o código do artefato e traga aqui."
        )
    if _REACT.search(re.sub(r"<script.*?</script\s*>", "", html, flags=re.I | re.S)):
        raise ImportProblem(
            "Este artefato é um componente React, que não abre sozinho. No Claude, peça: "
            "“Refaça como uma página HTML única, sem React” e traga o arquivo novo."
        )
    if not re.search(r"<(?:html|body|head|style|script|div|main|section|svg|h1|p)\b", html, re.I):
        raise ImportProblem("Não encontrei uma página neste texto.")
    if _IMPORT_MAP.search(html):
        raise ImportProblem(
            "Esta página carrega módulos da internet. Peça ao Claude um arquivo só."
        )
    libraries: list[str] = []
    notes: list[str] = []
    with httpx.Client(timeout=20, transport=transport, headers={"user-agent": _AGENT}) as client:
        net = _Net(client)

        def script(found: re.Match[str]) -> str:
            url = _address(unescape(found[2].strip("\"'")))
            if url.startswith("data:"):
                return found[0]
            if "://" not in url:
                raise ImportProblem(
                    f"A página depende de outro arquivo, “{url}”. Traga tudo num só."
                )
            code = net.get(url).text
            kind = _attr(found[0], "type")
            if kind == "module" and _ESM.search(code):
                raise ImportProblem("Esta página carrega módulos da internet. Peça um arquivo só.")
            libraries.append(
                urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] or urlsplit(url).hostname or ""
            )
            code = re.sub(r"</script", r"<\\/script", code, flags=re.I)
            return f'<script type="{escape(kind or "text/javascript")}">{code}</script>'

        def link(found: re.Match[str]) -> str:
            url = _address(_attr(found[0], "href"))
            if "stylesheet" not in _attr(found[0], "rel").lower().split() or not url:
                return ""
            if "://" not in url:
                raise ImportProblem(
                    f"A página depende de outro arquivo, “{url}”. Traga tudo num só."
                )
            css = _css(net, url)
            fonts = urlsplit(url).hostname == "fonts.googleapis.com"
            libraries.append("fontes" if fonts else urlsplit(url).path.rsplit("/", 1)[-1])
            return f"<style>{css}</style>"

        html = _LINK.sub(link, _SCRIPT.sub(script, html))
    for code in re.findall(
        r"<script\b[^>]*type\s*=\s*[\"']?module[^>]*>(.*?)</script\s*>", html, re.I | re.S
    ):
        if _ESM.search(code):
            raise ImportProblem(
                "Esta página carrega módulos da internet. Peça ao Claude um arquivo só."
            )
    html, images = _IMAGE.subn(lambda found: f'{found[1]}src="data:,"', html)
    html, frames = _FRAME.subn("", html)
    if libraries:
        notes.append(f"Guardei dentro do app: {', '.join(dict.fromkeys(libraries))}.")
    if images:
        notes.append(
            f"{images} imagem(ns) da internet não aparecem: o app não acessa outros sites."
        )
    if frames:
        notes.append("Tirei um quadro que abria outro site.")
    if re.search(r"\bwindow\.claude\b|\bclaude\.complete\b", html):
        notes.append("Ela chama a IA do Claude por dentro. Essa parte só funciona lá.")
    if re.search(r"\bfetch\s*\(\s*[\"'`]https?:", html):
        notes.append("Ela busca dados em outro site. Essa parte não vai funcionar aqui.")
    title = _TITLE.search(html)
    label = " ".join((name or (unescape(title[1]) if title else "")).split())[:40].strip()
    return {"nome": label or "App trazido", "html": html, "notas": notes}
