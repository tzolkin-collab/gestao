"""A prévia de um projeto vista de fora do PC.

No PC o navegador da sessão abre `http://localhost:5174` direto. No celular esse endereço é
o próprio celular: não há nada lá. Aqui o app serve a mesma prévia em `/previa/<porta>/`,
que chega ao celular pelo túnel que ele já usa.

Só as portas das prévias que estão no ar são atendidas: isto não é uma porta aberta para
qualquer programa do PC.

A página da prévia pede os arquivos dela por caminhos que começam na raiz (`/src/main.tsx`,
`/api/...`), que aqui são do próprio gestão. Quem resolve é um service worker com escopo
em `/previa/<porta>/`: todo pedido que a página faz para este endereço passa por ele e ganha
o prefixo. Na primeira visita ele ainda não existe, e a página de entrada o instala e
recarrega.
"""

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from gestao.api.previews import previews_of

router = APIRouter(include_in_schema=False)

MARK = "__previa"  # o service worker põe isto no endereço; some antes de ir ao programa
_DROP_REQUEST = {"host", "connection", "content-length", "accept-encoding", "origin", "referer"}
_DROP_RESPONSE = {
    "connection",
    "keep-alive",
    "transfer-encoding",
    "content-encoding",
    "content-length",
    "x-frame-options",
}
_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
_client: httpx.AsyncClient | None = None

_WORKER = """
const BASE = new URL("./", self.location).pathname;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (!url.pathname.startsWith(BASE)) url.pathname = BASE + url.pathname.slice(1);
  url.searchParams.set("__previa", "1");
  event.respondWith((async () => {
    const asked = event.request;
    const init = { method: asked.method, headers: asked.headers, credentials: "include" };
    if (asked.method !== "GET" && asked.method !== "HEAD") init.body = await asked.arrayBuffer();
    return fetch(url.href, init);
  })());
});
"""

_ENTRY = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Abrindo a prévia</title>
<style>body{font:15px system-ui,sans-serif;margin:0;display:grid;place-items:center;
min-height:100vh;color:#555;background:#fff}p{max-width:32ch;text-align:center}</style>
</head><body><p id="estado">Abrindo a prévia…</p><script>
const say = (text) => { document.getElementById("estado").textContent = text; };
const tries = Number(sessionStorage.getItem("previa-tentativas") || 0);
if (!("serviceWorker" in navigator)) say("Este navegador não abre a prévia por aqui.");
else if (tries >= 3) say("A prévia não abriu. Feche esta aba e abra de novo.");
else {
  sessionStorage.setItem("previa-tentativas", String(tries + 1));
  navigator.serviceWorker.register("__sw.js").then(() => navigator.serviceWorker.ready).then(() => {
    if (navigator.serviceWorker.controller) location.reload();
    else navigator.serviceWorker.addEventListener("controllerchange", () => location.reload());
  }).catch(() => say("A prévia não abriu neste navegador."));
}
</script></body></html>"""


def _shared() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=30, follow_redirects=False)
    return _client


def live_ports(request: Request) -> set[int]:
    """As portas das prévias no ar, de qualquer sessão."""
    ports = set()
    for items in previews_of(request).all().values():
        for item in items:
            port = urlparse(str(item.get("url") or "")).port
            if port and port != request.app.state.settings.port:
                ports.add(port)
    return ports


def _location(value: str, port: int) -> str:
    """Um redirecionamento do programa continua dentro da prévia."""
    target = urlparse(value)
    if target.netloc and target.hostname not in ("localhost", "127.0.0.1", "[::1]"):
        return value  # foi para outro site: segue como veio
    path = target.path if target.path.startswith("/") else f"/{target.path}"
    query = f"?{target.query}" if target.query else ""
    return f"/previa/{port}{path}{query}"


@router.api_route("/previa/{port}", methods=["GET"])
def entry(port: int) -> Response:
    return Response(status_code=307, headers={"Location": f"/previa/{port}/"})


@router.api_route("/previa/{port}/{path:path}", methods=_METHODS)
async def proxy(request: Request, port: int, path: str) -> Response:
    if port not in live_ports(request):
        return PlainTextResponse(
            f"Não há prévia no ar na porta {port}. Peça ao agente para subir a prévia.", 404
        )
    if path == "__sw.js":
        return Response(
            _WORKER, media_type="text/javascript", headers={"Cache-Control": "no-store"}
        )
    query: list[tuple[str, Any]] = parse_qsl(request.url.query, keep_blank_values=True)
    marked = any(name == MARK for name, _ in query)
    wants_page = "text/html" in request.headers.get("accept", "") and request.method == "GET"
    if wants_page and not marked:
        # Primeira visita: ainda sem o service worker, os arquivos da página iriam ao gestão.
        return HTMLResponse(_ENTRY, headers={"Cache-Control": "no-store"})
    rest = urlencode([(name, value) for name, value in query if name != MARK])
    target = f"http://localhost:{port}/{path}" + (f"?{rest}" if rest else "")
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in _DROP_REQUEST]
    try:
        answer = await _shared().request(
            request.method, target, headers=headers, content=await request.body()
        )
    except httpx.HTTPError as error:
        return PlainTextResponse(
            f"A prévia na porta {port} não respondeu ({type(error).__name__}).", 502
        )
    out = {k: v for k, v in answer.headers.items() if k.lower() not in _DROP_RESPONSE}
    if "location" in answer.headers:
        out["location"] = _location(answer.headers["location"], port)
    return Response(answer.content, status_code=answer.status_code, headers=out)
