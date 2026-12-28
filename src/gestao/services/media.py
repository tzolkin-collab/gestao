"""Mídia de verdade para o Atom: vídeos, fotos e sites sobre o que foi perguntado.

Duas etapas. `find` pede ao Claude Code (Haiku, só com a busca na web liberada) os
endereços: vídeos do YouTube, sites e páginas com fotos, todos tirados da busca. Depois
`preview` lê cada página como um app de mensagens faz com um link: título, resumo, a
imagem de destaque (og:image) e o ícone do site. O wallpaper desenha cada item como um
cartão: o vídeo toca ali mesmo, a foto abre grande, o site abre no navegador.

`parse` e `read_page` não dependem da rede e têm teste.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import re
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import httpx

from gestao.services.agent_engines import clean_env

MAX_ITEMS = 6
SECONDS = 75
MODEL = "haiku"
KINDS = ("video", "imagem", "site")
PAGE_BYTES = 600_000
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.6",
}

PROMPT = """Você acha mídia real na web para o assistente de voz de um app. Use a busca \
na web. Responda SÓ com JSON, sem texto antes ou depois:
{{"itens": [{{"tipo": "video|imagem|site", "url": "endereço exato que veio da busca", \
"titulo": "até 8 palavras"}}]}}
Regras: de 3 a {max} itens; só endereços que apareceram na busca, nunca inventados; \
vídeos são do YouTube (youtube.com/watch?v=...); sites oficiais ou bons artigos em \
português quando houver; "imagem" é uma página cuja foto principal mostra bem o \
assunto (Wikipedia, galerias, matérias com foto). Quero: {kinds}.
Busca: {query}"""

_cache: dict[str, dict[str, Any]] = {}


def _text(value: Any, size: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def youtube_id(url: str) -> str:
    """O id do vídeo num endereço do YouTube (watch, youtu.be, shorts, embed); "" se não é."""
    parts = urlparse(url)
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        found = parts.path.strip("/").split("/")[0]
    elif host in ("youtube.com", "youtube-nocookie.com", "music.youtube.com"):
        if parts.path == "/watch":
            found = (parse_qs(parts.query).get("v") or [""])[0]
        else:
            match = re.match(r"/(?:shorts|embed|live)/([\w-]+)", parts.path)
            found = match.group(1) if match else ""
    else:
        return ""
    return found if re.fullmatch(r"[\w-]{6,20}", found or "") else ""


def parse(answer: str) -> list[dict[str, str]]:
    """Os itens do texto do modelo: só http(s), sem repetir endereço, no máximo MAX_ITEMS."""
    found = re.search(r"\{.*\}", answer, flags=re.S)
    try:
        data = json.loads(found.group(0)) if found else {}
    except ValueError:
        data = {}
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in (data.get("itens") if isinstance(data, dict) else None) or []:
        if not isinstance(raw, dict) or len(items) >= MAX_ITEMS:
            continue
        url = str(raw.get("url") or "").strip()
        if urlparse(url).scheme not in ("http", "https") or url in seen:
            continue
        kind = str(raw.get("tipo") or "").strip().lower()
        if youtube_id(url):
            kind = "video"
        elif kind not in KINDS or kind == "video":
            kind = "site"
        seen.add(url)
        items.append({"tipo": kind, "url": url, "titulo": _text(raw.get("titulo"), 90)})
    return items


class _Head(HTMLParser):
    """Lê só o que interessa do <head>: metas og/twitter, <title> e o ícone."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.icons: list[tuple[str, str]] = []  # (rel, href)
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"]
        elif tag == "link" and "icon" in a.get("rel", "").lower() and a.get("href"):
            self.icons.append((a["rel"].lower(), a["href"]))
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 300:
            self.title += data


def read_page(url: str, html: str) -> dict[str, str]:
    """Título, resumo, imagem de destaque, ícone e nome do site de uma página."""
    head = _Head()
    with contextlib.suppress(Exception):  # HTML quebrado: fica com o que já leu
        head.feed(html)
    meta = head.meta
    image = meta.get("og:image") or meta.get("og:image:url") or meta.get("twitter:image") or ""
    # O ícone maior que houver (apple-touch-icon costuma ser nítido); senão /favicon.ico.
    icons = sorted(head.icons, key=lambda pair: "apple" not in pair[0])
    icon = urljoin(url, icons[0][1]) if icons else urljoin(url, "/favicon.ico")
    host = (urlparse(url).hostname or "").removeprefix("www.")
    return {
        "titulo": _text(meta.get("og:title") or meta.get("twitter:title") or head.title, 110),
        "descricao": _text(
            meta.get("og:description")
            or meta.get("description")
            or meta.get("twitter:description"),
            200,
        ),
        "imagem": urljoin(url, image) if image else "",
        "favicon": icon,
        "site": _text(meta.get("og:site_name"), 40) or host,
    }


def _public(url: str) -> bool:
    """O endereço aponta para a internet (não para esta máquina nem para a rede de casa)?"""
    host = urlparse(url).hostname or ""
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    return bool(addresses)


def _only_public(request: httpx.Request) -> None:
    """Gancho do cliente: nenhuma página da busca (nem um redirecionamento dela) chega a
    esta máquina ou à rede de casa."""
    if not _public(str(request.url)):
        raise httpx.RequestError("endereço fora da internet", request=request)


def preview(item: dict[str, str], client: httpx.Client) -> dict[str, Any] | None:
    """O item com a prévia da página; None quando a página não abre."""
    url = item["url"]
    if url in _cache:
        return {**_cache[url], "titulo": _cache[url]["titulo"] or item["titulo"]}
    video = youtube_id(url)
    result: dict[str, Any] = {**item, "descricao": "", "imagem": "", "favicon": "", "site": ""}
    if video:
        result.update(
            video=video,
            imagem=f"https://i.ytimg.com/vi/{video}/hqdefault.jpg",
            favicon="https://www.youtube.com/s/desktop/favicon.ico",
            site="YouTube",
        )
        # O YouTube confirma que o vídeo existe e pode tocar fora dele; senão, fica de fora
        # (a capa de um vídeo que sumiu é um quadro cinza).
        try:
            answer = client.get(
                "https://www.youtube.com/oembed", params={"url": url, "format": "json"}
            )
            if answer.status_code != 200:
                return None
            info = answer.json()
            result["titulo"] = _text(info.get("title"), 110) or item["titulo"]
            result["descricao"] = _text(info.get("author_name"), 60)
        except (httpx.HTTPError, ValueError):
            return None
    else:
        try:
            with client.stream("GET", url) as response:
                if response.status_code >= 400:
                    return None
                kind = response.headers.get("content-type", "")
                if kind.startswith("image/"):  # o endereço já é a foto
                    result.update(tipo="imagem", imagem=url)
                    host = (urlparse(url).hostname or "").removeprefix("www.")
                    result.update(site=host, favicon=urljoin(url, "/favicon.ico"))
                else:
                    body = b""
                    for chunk in response.iter_bytes():
                        body += chunk
                        if len(body) > PAGE_BYTES or b"</head>" in body:
                            break
                    page = read_page(str(response.url), body.decode("utf-8", "replace"))
                    result.update({k: v for k, v in page.items() if v or k not in result})
                    result["titulo"] = page["titulo"] or item["titulo"]
        except httpx.HTTPError:
            return None
        if result["tipo"] == "imagem" and not result["imagem"]:
            result["tipo"] = "site"  # sem foto de destaque, vira um link comum
    _cache[url] = result
    return result


def find(program: str, query: str, kinds: list[str] | None = None) -> dict[str, Any]:
    """Busca e prévia: {"itens": [...], "ms": ...}. Erro do CLI vira RuntimeError."""
    query = _text(query, 200)
    if not query:
        return {"itens": [], "ms": 0}
    wanted = [k for k in (kinds or []) if k in KINDS] or list(KINDS)
    names = {"video": "vídeos", "imagem": "fotos", "site": "sites"}
    prompt = PROMPT.format(max=MAX_ITEMS, kinds=", ".join(names[k] for k in wanted), query=query)
    started = time.monotonic()
    try:
        done = subprocess.run(
            [
                program,
                "-p",
                "--model",
                MODEL,
                "--strict-mcp-config",
                "--allowedTools",
                "WebSearch",
                "--output-format",
                "text",
            ],
            cwd=Path(tempfile.gettempdir()),
            input=prompt.encode("utf-8"),
            capture_output=True,
            timeout=SECONDS,
            env={**clean_env(), "MAX_THINKING_TOKENS": "0"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("A busca demorou demais.") from None
    except OSError as error:
        raise RuntimeError(f"Não consegui rodar o Claude Code: {error}") from None
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else "O Claude não respondeu.")
    items = parse(done.stdout.decode("utf-8", "replace"))
    with (
        httpx.Client(
            headers=_HEADERS,
            timeout=6,
            follow_redirects=True,
            event_hooks={"request": [_only_public]},
        ) as client,
        ThreadPoolExecutor(max_workers=6) as pool,
    ):
        found = [r for r in pool.map(lambda item: preview(item, client), items) if r]
    return {"itens": found, "ms": int((time.monotonic() - started) * 1000)}
