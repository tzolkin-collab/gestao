"""O app do PC no celular, pelo túnel da nuvem.

O PC não aceita conexões de fora: ele busca na nuvem os pedidos dos aparelhos
pareados, faz cada um no próprio app (o endereço local de sempre) e devolve a
resposta em partes. O celular recebe as mesmas telas e a mesma API que a janela
do PC usa; só quem tem aparelho pareado na nuvem chega até aqui.
"""

import base64
import gzip
import json
import posixpath
import queue
import re
import threading
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote

import httpx

from gestao.services import connector, owner_gate

# Respostas que chegam aos poucos (o turno de uma conversa): cada pedaço segue na hora.
_LIVE = ("application/x-ndjson", "text/event-stream")
_PART = 4 * 1024 * 1024  # maior parte mandada de uma vez
# Resposta ao vivo em que só a última linha vale (a tela do PC): o que envelheceu
# esperando o envio é descartado em vez de chegar atrasado.
LATEST = "x-tunel-ultima"
# A nuvem põe esta marca quando o aparelho aceita gzip. Só com ela a resposta sobe
# comprimida: uma nuvem antiga tiraria o `content-encoding` e o celular leria lixo.
_GZIP_ASK = "x-tunel-gzip"
_GZIP_MIN = 1024  # abaixo disto o ganho não paga o trabalho
_GZIP_TYPES = (
    "application/json",
    "application/javascript",
    "application/manifest+json",
    "image/svg+xml",
)
# Cabeçalhos que a nuvem não deve repassar e que este lado refaz.
# `origin` sai porque este túnel troca o `host` para 127.0.0.1 e é a fronteira de confiança.
_SKIP = {
    "host",
    "origin",
    "content-length",
    "connection",
    "accept-encoding",
    "transfer-encoding",
    _GZIP_ASK,
}
# Rotas que mexem direto no PC (terminal, mouse/teclado, navegador, segredos, desktop):
# nunca passam pelo túnel da nuvem, mesmo para aparelho pareado.
_LOCAL_ONLY = (
    "/api/ai/work",
    "/api/computer",
    "/api/browser",
    "/api/atom",
    "/api/modules",
    "/api/packages",
    "/api/chaves",
    "/api/redes/youtube/conectar",
    "/api/redes/instagram/contas",
    "/api/ai/file",
    "/api/ai/plugins",
    "/api/ai/connectors",
    "/api/ai/customize",
    "/api/ai/env",
    "/api/ai/permissoes",
    "/api/ai/config/settings-json",
    "/api/ai/folders/pick",
    "/api/docs",
    "/openapi.json",
    "/redoc",
)

# Do Marketplace, o celular pareado instala, liga, descarta e remove. Mandar arquivo e mudar o
# perfil de quem cria continuam só no PC.
_STORE = re.compile(r"/api/packages/[a-z0-9-]+/(install|switch|discard|remove)")


def _allowed_remote_path(path: str) -> bool:
    """Confere se o caminho pode passar pelo túnel da nuvem (já descontando query e `..`)."""
    raw = path.split("?", 1)[0].split("#", 1)[0]
    decoded = unquote(raw).replace("\\", "/")
    normalized = posixpath.normpath(decoded)
    if not normalized.startswith("/"):
        return False
    if _STORE.fullmatch(normalized):
        return True
    lower = normalized.lower()
    return not any(lower == prefix or lower.startswith(prefix + "/") for prefix in _LOCAL_ONLY)


# Manda uma parte da resposta: (dados, cabeçalho ou None, última?) -> o aparelho ainda espera?
Send = Callable[[bytes, dict[str, Any] | None, bool], bool]


def local_client() -> httpx.Client:
    """Cliente das rotas do próprio app. Sem tempo limite de leitura: uma conversa
    com as IAs fica aberta enquanto o turno durar."""
    return httpx.Client(
        timeout=httpx.Timeout(30, read=None),
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=16),
    )


def answer(job: dict[str, Any], local: httpx.Client, port: int, send: Send) -> None:
    """Faz no app local o pedido que veio do aparelho e manda a resposta de volta."""
    path = str(job.get("path") or "/")
    if not path.startswith("/") or path.startswith("//"):
        _fail(send, 400, "Endereço inválido.")
        return
    method = str(job.get("method") or "GET")
    headers = [
        (str(name), str(value))
        for name, value in job.get("headers") or []
        # A marca do conector só sai daqui: a que vier de fora é descartada.
        if str(name).lower() not in _SKIP
        and not connector.is_mark_header(str(name))
        and not owner_gate.is_mark_header(str(name))
    ]
    if "conector" in job:
        # A nuvem disse que o pedido é de um conector (Duet, claude.ai): ele só chega à
        # rota do MCP, que só atende pedidos com a marca.
        if path != connector.PATH or method != "POST":
            _fail(send, 403, "O conector só usa a rota do MCP.")
            return
        headers += connector.mark_headers(job["conector"])
    elif not _allowed_remote_path(path):
        _fail(send, 403, "Esta rota só funciona no PC.")
        return
    else:
        # Aparelho pareado: a tela PC (api/pc.py) só obedece a quem traz esta marca.
        headers += owner_gate.mark_headers()
    # As páginas usam isto para saber que estão num aparelho de fora (base.html).
    headers += [("x-tzolkin-remote", "1"), ("accept-encoding", "identity")]
    try:
        body = base64.b64decode(job.get("body") or "")
        request = local.build_request(
            method,
            f"http://127.0.0.1:{port}{path}",
            headers=headers,
            content=body,
        )
        response = local.send(request, stream=True)
    except (httpx.HTTPError, ValueError) as error:
        _fail(send, 502, f"O app do PC não respondeu: {error}")
        return
    head: dict[str, Any] | None = {
        "status": response.status_code,
        "headers": [[name, value] for name, value in response.headers.multi_items()],
    }
    try:
        live = response.headers.get("content-type", "").split(";")[0].strip() in _LIVE
        if live:
            _pump(response, head, send, response.headers.get(LATEST) == "1")
            return
        data = response.read()
        if any(str(name).lower() == _GZIP_ASK for name, _ in job.get("headers") or []):
            data = _squeeze(data, response, head)
        for start in range(0, max(len(data), 1), _PART):
            last = start + _PART >= len(data)
            if not send(data[start : start + _PART], head, last):
                return
            head = None
    except httpx.HTTPError as error:
        if head is not None:
            _fail(send, 502, f"O app do PC parou no meio da resposta: {error}")
        else:
            send(b"", None, True)
    finally:
        response.close()


def _squeeze(data: bytes, response: httpx.Response, head: dict[str, Any]) -> bytes:
    """Comprime a resposta de texto para subir. A internet de casa sobe devagar, e uma
    conversa em JSON cai para menos de um terço. Imagem e áudio já vêm comprimidos."""
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if (
        response.status_code != 200
        or len(data) < _GZIP_MIN
        or "content-encoding" in response.headers
        or not (kind.startswith("text/") or kind in _GZIP_TYPES)
    ):
        return data
    small = gzip.compress(data, compresslevel=6, mtime=0)
    if len(small) >= len(data):
        return data
    head["headers"].append(["content-encoding", "gzip"])
    return small


def _pump(response: httpx.Response, head: dict[str, Any] | None, send: Send, latest: bool) -> None:
    """Manda uma resposta ao vivo. Cada envio à nuvem custa uma ida e volta inteira, então
    quem lê a resposta local não espera por ele: uma thread lê e o envio leva, de uma vez,
    tudo o que chegou enquanto o anterior viajava. Antes ia um envio por pedaço, e um
    quadro da tela do PC (dois ou três pedaços) levava meio segundo."""
    box: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()

    def read() -> None:
        try:
            for chunk in response.iter_bytes():
                if chunk:
                    box.put(chunk)
        except Exception:  # noqa: BLE001 - a resposta foi fechada ou o app parou no meio
            pass
        finally:
            box.put(None)

    threading.Thread(target=read, daemon=True, name="tunel-leitura").start()
    pending, ended = b"", False
    while not ended:
        parts = [box.get()]
        while True:
            try:
                parts.append(box.get_nowait())
            except queue.Empty:
                break
        ended = None in parts
        pending += b"".join(part for part in parts if part)
        out, pending = ready(pending, latest, ended)
        if not out and not ended:
            continue
        if not send(out, head, ended):
            return  # o aparelho fechou; o turno continua no PC
        head = None


def ready(pending: bytes, latest: bool, ended: bool) -> tuple[bytes, bytes]:
    """O que segue agora e o que espera. Em `latest`, só a última linha completa segue;
    a linha ainda pela metade espera o resto."""
    if not latest:
        return pending, b""
    cut = pending.rfind(b"\n")
    if cut < 0:
        return (pending, b"") if ended else (b"", pending)
    whole, tail = pending[:cut], pending[cut + 1 :]
    last = whole[whole.rfind(b"\n") + 1 :] + b"\n"
    return (last + tail, b"") if ended else (last, tail)


def _fail(send: Send, status: int, detail: str) -> None:
    head = {"status": status, "headers": [["content-type", "application/json"]]}
    send(json.dumps({"detail": detail}).encode(), head, True)
