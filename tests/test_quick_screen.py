"""A velocidade do Atom na tela: pedidos falados que viram ação na hora, vários passos num
pedido só e a tela voltando junto com a resposta. Mouse e teclado são de mentira."""

import subprocess
import sys

import pytest

from gestao import mcp_server
from gestao.services import desktop, desktop_tools, owner_gate, quick_screen
from gestao.services.browser_tools import BrowserError
from gestao.services.desktop import Desktop, DesktopError
from gestao.services.takeover import Takeover


@pytest.mark.parametrize(
    ("said", "action", "part"),
    [
        ("Desce a página.", "glide", -6),
        ("Atom, desce mais", "glide", -6),
        ("rola para baixo", "glide", -6),
        ("rola pra cima", "glide", 6),
        ("Sobe um pouco", "glide", 2),
        ("desce até o fim", "shortcut", ["ctrl", "end"]),
        ("volta ao topo da página", "shortcut", ["ctrl", "home"]),
        ("vai para o fim", "shortcut", ["ctrl", "end"]),
        ("Próxima aba", "shortcut", ["ctrl", "tab"]),
        ("abre uma nova aba", "shortcut", ["ctrl", "t"]),
        ("reabre a última aba", "shortcut", ["ctrl", "shift", "t"]),
        ("atualiza a página, por favor", "shortcut", ["f5"]),
        ("aumenta o volume", "media", "mais"),
        ("abaixa o som um pouco", "media", "menos"),
        ("Pausa a música", "media", "tocar"),
        ("Próximo vídeo!", "media", "proxima"),
        ("minimiza essa janela", "window", "minimizar"),
        ("mostra a área de trabalho", "shortcut", ["win", "d"]),
        ("abre a calculadora", "launch", "calc.exe"),
        ("Abre o Google Chrome pra mim", "launch", "chrome.exe"),
    ],
)
def test_direct_requests_become_actions(said, action, part):
    found = quick_screen.find(said)
    assert found is not None and found[0] == action
    assert part in found[1].values()


@pytest.mark.parametrize(
    "said",
    [
        "desce a página do contrato e me diz o valor",
        "abre o site do Highlight",
        "abre o projeto Aurora",
        "volta naquela conversa",
        "fecha a janela",  # pode perder trabalho: o agente confirma
        "apaga a última aba da planilha",
        "salva",
        "pausa",  # é com o turno dele
        "continua",
        "sobe o deploy",
        "",
    ],
)
def test_everything_else_goes_to_the_agent(said):
    assert quick_screen.find(said) is None


def test_every_rule_points_to_something_that_exists():
    for _, (action, params) in quick_screen._RULES:
        assert hasattr(Desktop, f"_do_{action}")
        for key in params.get("keys", []):
            assert key in desktop._KEYS or len(key) == 1
        if action == "media":
            assert params["key"] in desktop._MEDIA


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(desktop, "_physical", lambda: None)
    found = Desktop(tmp_path)
    found.enable(True)
    found.guard = Takeover(lambda: (0, 0), lambda: False, thread=False)
    monkeypatch.setattr(found, "_front", lambda: {"janela": "Bloco", "app": "notepad.exe"})
    return found


def test_steps_run_in_order_and_stop_at_the_first_failure(desk, monkeypatch):
    done = []

    def click(x, y):
        if x > 100:
            raise DesktopError("A tela mudou nesse ponto.")
        done.append(("click", x))
        return {"feito": "Clique."}

    monkeypatch.setattr(desk, "_do_click", click)
    monkeypatch.setattr(desk, "_do_type", lambda text: done.append(text) or {"feito": "Digitei."})
    steps = [
        {"action": "click", "params": {"x": 5, "y": 5}},
        {"action": "type", "params": {"text": "oi"}},
        {"action": "click", "params": {"x": 500, "y": 5}},
        {"action": "type", "params": {"text": "não pode chegar aqui"}},
    ]
    said = desk.call("steps", {"steps": steps}, chat="a")["feito"]
    assert done == [("click", 5), "oi"]
    assert "Parei no passo 3 de 4: A tela mudou" in said
    with pytest.raises(DesktopError, match="não existe"):
        desk.call("steps", {"steps": [{"action": "screenshot"}]}, chat="a")
    with pytest.raises(DesktopError, match="1 a 12"):
        desk.call("steps", {"steps": []}, chat="a")


def test_the_user_stops_the_steps_too(desk, monkeypatch):
    monkeypatch.setattr(desk, "_do_type", lambda text: desk.guard.pause() or {"feito": "Digitei."})
    steps = [{"action": "type", "params": {"text": "a"}}] * 2
    with pytest.raises(DesktopError, match="pausado"):
        desk.call("steps", {"steps": steps}, chat="a")


def test_the_screen_comes_back_with_the_action(desk, monkeypatch):
    waited = []
    monkeypatch.setattr(desk, "_do_type", lambda text: {"feito": "Digitei.", "app": "antes.exe"})
    monkeypatch.setattr(desk, "_settle", waited.append)
    monkeypatch.setattr(desk, "_do_screenshot", lambda: {"png": b"x", "app": "depois.exe"})
    answer = desk.call("type", {"text": "oi", "see": True}, chat="a")
    assert answer == {"feito": "Digitei.", "png": b"x", "app": "depois.exe"} and waited == [0.5]
    assert "png" not in desk.call("type", {"text": "oi"}, chat="a")


def test_steps_are_translated(monkeypatch, tmp_path):
    sent = {}

    def ask_app(area, action, mapping, args, port, state_dir):
        sent.update(action=action, params={mapping[k]: v for k, v in args.items()})
        return {"feito": "1. Clique."}

    monkeypatch.setattr(desktop_tools, "ask_app", ask_app)
    steps = [
        {"acao": "clicar", "x": 1, "y": 2},
        {"acao": "digitar", "texto": "oi"},
        {"acao": "esperar", "segundos": 1},
    ]
    desktop_tools.call("computador_passos", {"passos": steps}, 8400, tmp_path)
    assert sent["params"]["see"] is True
    assert sent["params"]["steps"] == [
        {"action": "click", "params": {"x": 1, "y": 2}},
        {"action": "type", "params": {"text": "oi"}},
        {"action": "wait", "params": {"seconds": 1}},
    ]
    for wrong in ({"acao": "apagar"}, {"acao": "tecla", "texto": "x"}):
        with pytest.raises(BrowserError):
            desktop_tools.call("computador_passos", {"passos": [wrong]}, 8400, tmp_path)


def test_the_agent_gets_the_picture_inside_the_answer(monkeypatch, tmp_path):
    shot = tmp_path / "2026-12-27 200000-123.png"
    shot.write_bytes(desktop.png(bytes(4 * 4 * 4), 4, 4))
    monkeypatch.setattr(
        desktop_tools,
        "ask_app",
        lambda *a, **k: {"path": str(shot), "largura": 4, "altura": 4},
    )
    gestao = type("G", (), {})()
    gestao.call = lambda name, args: desktop_tools.call(name, args, 8400, tmp_path)
    ask = {"id": 1, "method": "tools/call", "params": {"name": "computador_captura"}}
    content = mcp_server.handle(gestao, ask)["result"]["content"]
    assert [c["type"] for c in content] == ["text", "image"]
    assert content[1]["mimeType"].startswith("image/") and content[1]["data"]
    shot.unlink()  # sem o arquivo, a resposta em texto segue valendo
    assert len(mcp_server.handle(gestao, ask)["result"]["content"]) == 1


def test_voice_acts_without_an_agent(tmp_path, monkeypatch):
    from test_voice_fast import _assistant

    assistant, said, asked, _ = _assistant(tmp_path, monkeypatch)
    calls, answer = [], {"feito": True}

    def api(method, path, data=None, timeout=20):
        calls.append((path, data))
        return answer

    monkeypatch.setattr(assistant, "_api", api)
    assistant.handle({"command": "Desce a página"})
    assistant.handle({"command": "Pausa a música"})
    assert [d["texto"] for _, d in calls] == ["Desce a página", "Pausa a música"]
    assert asked == [] and said == []  # o efeito é a resposta
    answer["feito"] = False  # a janela não é um navegador, ou o controle está desligado
    assistant.handle({"command": "próxima aba"})
    assert asked == ["próxima aba"]


def test_quick_route(client, monkeypatch):
    done = []
    monkeypatch.setattr(Desktop, "call", lambda self, a, p, owner=False: done.append((a, owner)))
    owner = dict(owner_gate.mark_headers())

    def post(text):
        return client.post("/api/computer/rapido", json={"texto": text}, headers=owner).json()

    assert post("desce a página") == {"feito": True} and done == [("glide", True)]
    assert post("manda o relatório") == {"feito": False}
    # Um agente no PC (curl, script) não prova que é o usuário.
    refused = client.post("/api/computer/rapido", json={"texto": "desce a página"})
    assert refused.status_code == 403 and len(done) == 1


def test_the_server_takes_the_secret_out_of_its_environment():
    code = (
        "import os; from gestao.services import owner_gate as g;"
        "print(g.from_device({g.MARK: 'abc'}), g._ENV in os.environ)"
    )
    env = {**owner_gate.server_env(), owner_gate._ENV: "abc"}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert done.stdout.split() == ["True", "False"]
