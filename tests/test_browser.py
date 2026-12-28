"""Ponte do navegador: quem pode falar com ela e o caminho de um pedido do agente até a
extensão e de volta."""

import base64
import threading
from pathlib import Path

from gestao.services import browser_tools
from gestao.services.browser_bridge import Bridge, BridgeError

EXT = {"origin": "chrome-extension://abcdefghijklmnop"}
PNG = "data:image/png;base64," + base64.b64encode(b"png-de-teste").decode()


def _extension(bridge: Bridge, reply) -> threading.Thread:
    """Faz o papel da extensão: pega um pedido e responde."""

    def work() -> None:
        command = None
        while command is None:
            command = bridge.poll("0.1.0", timeout=5)
        ok, data = reply(command)
        bridge.resolve(command["id"], ok, data)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def test_bridge_round_trip_and_pairing(tmp_path):
    bridge = Bridge(tmp_path)
    try:
        bridge.call("tabs", {})
    except BridgeError as error:
        assert "não está conectada" in str(error)
    else:
        raise AssertionError("sem extensão, o pedido tem de falhar")

    assert bridge.pair("chrome-extension://a") and bridge.pair("chrome-extension://a")
    assert not bridge.pair("chrome-extension://b")
    bridge.unpair()
    assert bridge.pair("chrome-extension://b")

    bridge.poll("0.1.0", timeout=0.01)  # a extensão apareceu
    assert bridge.status() == {"connected": True, "paired": True, "version": "0.1.0"}
    _extension(bridge, lambda c: (True, {"abas": [], "eco": c["action"]}))
    assert bridge.call("tabs", {}, timeout=5)["eco"] == "tabs"
    _extension(bridge, lambda c: (False, "O usuário negou o acesso a x.com."))
    try:
        bridge.call("open", {"url": "x.com"}, timeout=5)
    except BridgeError as error:
        assert "negou" in str(error)
    else:
        raise AssertionError("a recusa tem de chegar ao agente")
    assert len(bridge.token()) > 30 and bridge.token() == bridge.token()


def test_routes_only_accept_who_should_speak(client, tmp_path):
    # Página comum (sem origem de extensão) não busca pedidos.
    assert client.post("/api/browser/poll", json={}).status_code == 403
    evil = {"origin": "https://site-qualquer.com"}
    assert client.post("/api/browser/poll", json={}, headers=evil).status_code == 403

    status = client.get("/api/browser/status").json()
    assert status["connected"] is False and status["folder"].endswith("extensao-navegador")
    bridge: Bridge = client.app.state.browser_bridge
    token = bridge.token()
    assert (tmp_path / "cofre" / ".gestao" / "ponte.token").read_text(encoding="utf-8") == token

    # Agente: precisa do segredo, e um navegador (que manda Origin) nunca passa.
    call = {"action": "tabs", "params": {}}
    assert client.post("/api/browser/call", json=call).status_code == 403
    wrong = client.post("/api/browser/call", json=call, headers={"x-gestao-token": "x"})
    assert wrong.status_code == 403
    from_page = client.post(
        "/api/browser/call", json=call, headers={"x-gestao-token": token, **evil}
    )
    assert from_page.status_code == 403
    offline = client.post("/api/browser/call", json=call, headers={"x-gestao-token": token})
    assert offline.json()["ok"] is False and "não está conectada" in offline.json()["error"]

    # A primeira extensão fica pareada; outra é recusada até o usuário esquecer a primeira.
    bridge.poll("0.1.0", timeout=0.01)
    assert bridge.pair(EXT["origin"])
    other = {"origin": "chrome-extension://outra"}
    assert client.post("/api/browser/poll", json={}, headers=other).status_code == 403
    assert client.post("/api/browser/unpair", headers=other).status_code == 403
    assert client.get("/api/browser/status").json()["paired"] is True

    # Captura: a imagem vai para o cofre e o agente recebe só o caminho.
    _extension(bridge, lambda c: (True, {"aba": 7, "url": "https://a.com/", "image": PNG}))
    shot = client.post(
        "/api/browser/call",
        json={"action": "screenshot", "params": {"tab": 7}},
        headers={"x-gestao-token": token},
    ).json()
    assert shot["ok"] and shot["data"]["image"] is None
    assert Path(shot["data"]["path"]).read_bytes() == b"png-de-teste"
    assert "Anexos" in shot["data"]["path"]

    done = client.post("/api/browser/result", json={"id": "nao-existe", "ok": True}, headers=EXT)
    assert done.status_code == 200


def test_tools_translate_arguments_and_results(monkeypatch, tmp_path):
    sent = {}

    class Reply:
        status_code = 200

        def json(self):
            return {
                "ok": True,
                "data": {
                    "aba": 3,
                    "url": "https://a.com/",
                    "titulo": "A",
                    "elementos": [
                        {"ref": 1, "tipo": "link", "nome": "Entrar"},
                        {
                            "ref": 2,
                            "tipo": "campo text",
                            "nome": "Busca",
                            "valor": "oi",
                            "fora": True,
                        },
                    ],
                },
            }

    def post(url, **kwargs):
        sent.update(url=url, **kwargs)
        return Reply()

    monkeypatch.setattr(browser_tools.httpx, "post", post)
    monkeypatch.setenv("GESTAO_CHAT_ID", "abc")
    monkeypatch.setenv("GESTAO_AGENT", "antigravity")  # o cursor e as abas são de quem pede
    text = browser_tools.call(
        "navegador_ler", {"aba": 3, "modo": "elementos", "intencao": "ver o menu"}, 8400, tmp_path
    )
    assert sent["url"] == "http://127.0.0.1:8400/api/browser/call"
    assert sent["json"] == {
        "action": "read",
        "params": {"tab": 3, "mode": "elementos", "thought": "ver o menu", "agent": "antigravity"},
        "chat": "abc",  # de que conversa: é ela que pausa ou para
    }
    assert sent["headers"]["x-gestao-token"] == Bridge(tmp_path).token()
    assert "aba 3 | A | https://a.com/" in text
    assert "[1] link: Entrar" in text and "[2] campo text: Busca = oi (fora da tela)" in text
    try:
        browser_tools.call("navegador_ler", {"aba": 3, "senha": "x"}, 8400, tmp_path)
    except browser_tools.BrowserError as error:
        assert "senha" in str(error)
    else:
        raise AssertionError("argumento desconhecido tem de ser recusado")


def test_click_needs_a_ref_or_a_text(tmp_path):
    try:
        browser_tools.call("navegador_clicar", {"aba": 3}, 8400, tmp_path)
    except browser_tools.BrowserError as error:
        assert "alvo" in str(error)
    else:
        raise AssertionError("clicar sem ref nem texto tem de ser recusado")
