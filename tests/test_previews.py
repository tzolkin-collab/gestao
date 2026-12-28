import json
import socket
import sys

import pytest

from gestao.services import agents
from gestao.services.previews import PreviewError, Previews


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_preview_starts_a_server_finds_it_and_stops(tmp_path):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "index.html").write_text("<h1>oi</h1>", encoding="utf-8")
    previews = Previews(tmp_path / "fotos")
    port = _free_port()
    # Sem dizer a porta: o app acha o endereço no log do programa.
    command = (
        f"& '{sys.executable}' -u -c \"import http.server as h, functools as f; "
        f"print('servindo em http://localhost:{port}/', flush=True); "
        f"h.ThreadingHTTPServer(('127.0.0.1', {port}), "
        f"f.partial(h.SimpleHTTPRequestHandler, directory='.')).serve_forever()\""
    )
    view = previews.start("c1", "Site Novo", command, tmp_path / "site")
    try:
        assert view["ready"], view
        assert view["name"] == "site-novo"
        assert view["url"] == f"http://localhost:{port}"
        assert [p["name"] for p in previews.of_chat("c1")] == ["site-novo"]
        assert previews.of_chat("outra") == []
        assert "servindo em" in previews.get("c1", "site-novo").tail()
    finally:
        assert previews.stop("c1", "site-novo")
    assert previews.of_chat("c1") == []


def test_preview_refuses_the_app_port_and_missing_folders(tmp_path):
    previews = Previews(tmp_path)
    with pytest.raises(PreviewError):
        previews.start("c1", "x", "npm run dev", tmp_path, 8400)
    with pytest.raises(PreviewError):
        previews.start("c1", "x", "npm run dev", tmp_path / "nao-existe")
    with pytest.raises(PreviewError):
        previews.start("c1", "x", "  ", tmp_path)
    opened = previews.open("c1", "", "localhost:1")
    assert opened["url"] == "http://localhost:1" and opened["name"] == "app"
    assert not opened["ready"]


def test_local_apps_lists_what_can_run(tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    scripts = {"dev": "next dev", "build": "next build", "start": "next start"}
    (web / "package.json").write_text(json.dumps({"scripts": scripts}), encoding="utf-8")
    (web / "node_modules" / "x").mkdir(parents=True)
    (web / "node_modules" / "x" / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / "_velho").mkdir()
    (tmp_path / "_velho" / "package.json").write_text("{}", encoding="utf-8")
    assert agents.local_apps(tmp_path) == [
        "api: Python (pyproject.toml)",
        "web: npm run dev (next dev), npm run start (next start)",
    ]


def test_preview_tools_go_to_the_app(client):
    # A ferramenta fala com o app pela ponte; sem o segredo, o app recusa.
    response = client.post("/api/ai/previews/call", json={"action": "list", "params": {}})
    assert response.status_code in (401, 403)
    assert client.get("/api/ai/chats/abc/previews").json() == []


def test_shot_frames_local_pages_at_the_asked_width(tmp_path):
    """A foto em 390 px: o navegador não encolhe a janela abaixo de ~500, então a página
    local vai dentro de uma moldura do tamanho pedido e a foto é cortada nele."""
    from gestao.services import previews as module

    framed = module._framed(tmp_path, "http://localhost:5577/deck?a=1&b=2", 390, 800)
    html = (tmp_path / ".moldura.html").read_text(encoding="utf-8")
    assert framed.startswith("file:///") and 'width="390" height="800"' in html
    assert 'src="http://localhost:5577/deck?a=1&amp;b=2"' in html
    # Site de fora e arquivo solto não vão em moldura (muitos recusam ser embutidos).
    assert module._framed(tmp_path, "https://exemplo.com/", 390, 800) == "https://exemplo.com/"

    image = pytest.importorskip("PIL.Image")
    shot = tmp_path / "foto.png"
    image.new("RGB", (520, 920), "white").save(shot)
    module._crop(shot, 390, 800)
    with image.open(shot) as cut:
        assert cut.size == (390, 800)


def test_previews_come_back_after_the_app_is_killed(tmp_path):
    """Reinício à força não passa pelo `stop_all`: a lista do que estava no ar fica, e o
    app seguinte sobe tudo de novo pela receita. Fechar normalmente esvazia a lista."""
    import time

    from gestao.services.agents import kill_tree

    (tmp_path / "site").mkdir()
    port = _free_port()
    command = (
        f"& '{sys.executable}' -u -c \"import http.server as h, functools as f; "
        f"h.ThreadingHTTPServer(('127.0.0.1', {port}), "
        f"f.partial(h.SimpleHTTPRequestHandler, directory='.')).serve_forever()\""
    )
    book = tmp_path / "previas.json"
    before = Previews(tmp_path / "fotos", book)
    assert before.start("c1", "site", command, tmp_path / "site", port)["ready"]
    kill_tree(before.get("c1", "site").process)  # o app caiu e levou o programa junto
    after = Previews(tmp_path / "fotos", book)
    after.revive()
    try:
        end = time.time() + 30
        while time.time() < end and not after.of_chat("c1"):
            time.sleep(0.2)
        assert [p["name"] for p in after.of_chat("c1")] == ["site"]
    finally:
        after.stop_all()
        before.stop_all()
    quiet = Previews(tmp_path / "fotos", book)
    quiet.revive()
    time.sleep(0.5)
    assert quiet.of_chat("c1") == []
