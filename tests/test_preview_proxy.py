"""A prévia de um projeto servida em /previa/<porta>/, para o celular."""

import http.server
import threading

import pytest

from gestao.api import preview_proxy


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/sai":
            self.send_response(302)
            self.send_header("Location", "/entrou?x=1")
            self.end_headers()
            return
        body = f"caminho {self.path}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site(client, monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    monkeypatch.setattr(preview_proxy, "live_ports", lambda request: {port})
    monkeypatch.setattr(preview_proxy, "_client", None)
    yield port
    server.shutdown()


def test_only_ports_of_live_previews_are_served(client, monkeypatch):
    monkeypatch.setattr(preview_proxy, "live_ports", lambda request: set())
    refused = client.get("/previa/3999/")
    assert refused.status_code == 404 and "Não há prévia" in refused.text


def test_first_visit_installs_the_worker_and_then_the_page_comes(client, site):
    first = client.get(f"/previa/{site}/", headers={"accept": "text/html"})
    assert "serviceWorker" in first.text and "__sw.js" in first.text
    worker = client.get(f"/previa/{site}/__sw.js")
    assert worker.headers["content-type"].startswith("text/javascript")
    page = client.get(f"/previa/{site}/src/main.js?v=2&__previa=1", headers={"accept": "text/html"})
    assert page.text == "caminho /src/main.js?v=2"  # a marca não chega ao programa
    assert "x-frame-options" not in page.headers


def test_a_redirect_stays_inside_the_preview(client, site):
    moved = client.get(f"/previa/{site}/sai?__previa=1", follow_redirects=False)
    assert moved.status_code == 302
    assert moved.headers["location"] == f"/previa/{site}/entrou?x=1"
