"""O app do PC entregue ao celular pelo túnel."""

import base64
import gzip
import json

import httpx
import pytest

from gestao.services import remote_control


class Sent:
    def __init__(self, alive=True):
        self.parts, self.alive = [], alive

    def __call__(self, data, head, done):
        self.parts.append((data, head, done))
        return self.alive


def run(handler, job, alive=True):
    sent = Sent(alive)
    with httpx.Client(transport=httpx.MockTransport(handler)) as local:
        remote_control.answer(job, local, 8400, sent)
    return sent.parts


def test_pedido_chega_ao_app_local_e_a_resposta_volta_inteira():
    seen = {}

    def app(request):
        seen.update(
            url=str(request.url),
            method=request.method,
            body=request.content,
            headers=request.headers,
        )
        return httpx.Response(
            201, json={"id": 7}, headers=[("set-cookie", "a=1"), ("set-cookie", "b=2")]
        )

    job = {
        "id": "r1",
        "method": "POST",
        "path": "/api/c/tarefas?x=1",
        "headers": [["content-type", "application/json"], ["host", "gestao.tzolkin.cloud"]],
        "body": base64.b64encode(b'{"title":"oi"}').decode(),
    }
    [(data, head, done)] = run(app, job)
    assert seen["url"] == "http://127.0.0.1:8400/api/c/tarefas?x=1"
    assert (seen["method"], seen["body"]) == ("POST", b'{"title":"oi"}')
    assert seen["headers"]["host"] == "127.0.0.1:8400"
    assert seen["headers"]["x-tzolkin-remote"] == "1"
    assert (json.loads(data), head["status"], done) == ({"id": 7}, 201, True)
    assert [v for k, v in head["headers"] if k == "set-cookie"] == ["a=1", "b=2"]


def test_endereco_que_nao_e_caminho_e_recusado():
    def app(request):
        raise AssertionError("não devia chamar")

    for path in ("http://outro.example/", "//outro.example/x", "c/tarefas"):
        [(data, head, done)] = run(app, {"method": "GET", "path": path})
        assert (head["status"], done) == (400, True)


def test_conversa_ao_vivo_segue_inteira_e_em_ordem():
    def app(request):
        return httpx.Response(
            200,
            headers={"content-type": "application/x-ndjson"},
            content=iter([b'{"a":1}\n', b'{"b":2}\n']),
        )

    parts = run(app, {"method": "POST", "path": "/api/ai/chats/1/messages"})
    # O que chega junto segue num envio só; nada se perde e a ordem é a mesma.
    assert b"".join(d for d, _, _ in parts) == b'{"a":1}\n{"b":2}\n'
    assert [h is not None for _, h, _ in parts] == [True] + [False] * (len(parts) - 1)
    assert [done for _, _, done in parts] == [False] * (len(parts) - 1) + [True]


def test_aparelho_que_fecha_para_o_envio():
    def app(request):
        return httpx.Response(
            200,
            headers={"content-type": "application/x-ndjson"},
            content=iter([b"1\n", b"2\n", b"3\n"]),
        )

    assert len(run(app, {"method": "GET", "path": "/x"}, alive=False)) == 1


def test_resposta_grande_vai_em_partes(monkeypatch):
    monkeypatch.setattr(remote_control, "_PART", 4)

    def app(request):
        return httpx.Response(200, content=b"abcdefghij")

    parts = run(app, {"method": "GET", "path": "/static/v1/js/app.js"})
    assert [(d, done) for d, _, done in parts] == [
        (b"abcd", False),
        (b"efgh", False),
        (b"ij", True),
    ]
    assert parts[0][1]["status"] == 200 and parts[1][1] is None


def test_app_local_fora_do_ar_vira_502():
    def app(request):
        raise httpx.ConnectError("recusou")

    [(data, head, done)] = run(app, {"method": "GET", "path": "/"})
    assert head["status"] == 502 and "não respondeu" in json.loads(data)["detail"]


def test_rotas_locais_perigosas_sao_barradas_no_tunel():
    def app(request):
        raise AssertionError(f"não devia encaminhar {request.url}")

    blocked = (
        "/api/ai/work/terminal",
        "/api/ai/work/file?path=x",
        "/api/computer/call",
        "/api/computer/enable",
        "/api/browser/call",
        "/api/ai/env",
        "/api/ai/permissoes",
        "/api/ai/file?path=x",
        "/api/ai/chats/../work/terminal",
        "/api/computer%2fcall",
    )
    for path in blocked:
        [(data, head, done)] = run(app, {"method": "POST", "path": path})
        assert (head["status"], done) == (403, True), path


def test_tunel_remove_origin_externo_mas_mantem_rotas_do_celular():
    seen = {}

    def app(request):
        seen["headers"] = dict(request.headers)
        return httpx.Response(200, json={"ok": True})

    job = {
        "method": "POST",
        "path": "/api/ai/chats/1/messages",
        "headers": [["origin", "https://gestao.tzolkin.cloud"], ["host", "gestao.tzolkin.cloud"]],
    }
    [(_, head, done)] = run(app, job)
    assert (head["status"], done) == (200, True)
    assert "origin" not in seen["headers"]


def test_ao_vivo_so_a_ultima_linha_completa_segue():
    ready = remote_control.ready
    assert ready(b"a\nb\nc", True, False) == (b"b\n", b"c")  # "c" espera o resto
    assert ready(b"meio", True, False) == (b"", b"meio")
    assert ready(b"a\nb\n", True, True) == (b"b\n", b"")
    assert ready(b"a\nb", False, False) == (b"a\nb", b"")  # conversa: tudo segue, em ordem


def _ask(marks=(("x-tunel-gzip", "1"),)):
    return {"method": "GET", "path": "/api/x", "headers": [list(m) for m in marks]}


def _encoding(head):
    return [value for name, value in head["headers"] if name.lower() == "content-encoding"]


def test_texto_sobe_comprimido_quando_a_nuvem_pede():
    text = json.dumps([{"title": "tarefa repetida"}] * 200).encode()
    seen = {}

    def app(request):
        seen.update(request.headers)
        return httpx.Response(200, content=text, headers={"content-type": "application/json"})

    [(data, head, done)] = run(app, _ask())
    assert gzip.decompress(data) == text and len(data) < len(text) / 3
    assert _encoding(head) == ["gzip"] and done
    assert "x-tunel-gzip" not in seen  # a marca é da nuvem para o túnel, não para o app


@pytest.mark.parametrize(
    ("job", "status", "kind", "size"),
    [
        (_ask(marks=()), 200, "application/json", 5000),  # nuvem antiga, ou aparelho sem gzip
        (_ask(), 200, "image/png", 5000),
        (_ask(), 200, "application/json", 100),
        (_ask(), 206, "text/plain", 5000),  # pedaço de arquivo: os bytes têm posição
        (_ask(), 200, "application/x-ndjson", 5000),  # conversa ao vivo segue na hora
    ],
)
def test_o_resto_sobe_como_esta(job, status, kind, size):
    body = b"a" * size
    parts = run(lambda _: httpx.Response(status, content=body, headers={"content-type": kind}), job)
    assert b"".join(data for data, _, _ in parts) == body
    assert _encoding(parts[0][1]) == []
