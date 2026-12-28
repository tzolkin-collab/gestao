"""Trava de produção das prévias, disputa de porta e receitas salvas."""

import socket
import sys

import pytest

from gestao.services import preview_guard
from gestao.services.previews import PreviewError, Previews

PROD = (
    "NODE_ENV=production\n"
    'DATABASE_URL="postgres://app:segredo@db.cliente.com:5432/app"\n'
    "STRIPE_SECRET_KEY=sk_live_abc\n"
    "REDIS_URL=redis://redis:6379\n"
    "NEXT_PUBLIC_SITE=https://aurora.com\n"
)


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _server(port: int) -> str:
    return (
        f"& '{sys.executable}' -u -c \"import http.server as h; "
        f"h.ThreadingHTTPServer(('127.0.0.1', {port}), h.SimpleHTTPRequestHandler)"
        '.serve_forever()"'
    )


def test_findings_name_the_variables_and_never_the_values(tmp_path):
    (tmp_path / ".env").write_text(PROD, encoding="utf-8")
    found = preview_guard.findings(tmp_path)
    assert [line.split(":")[0] for line in found] == [
        "DATABASE_URL",
        "NODE_ENV",
        "STRIPE_SECRET_KEY",
    ]
    assert "segredo" not in " ".join(found) and "sk_live" not in " ".join(found)
    # Serviço da rede local (docker) e endereço público do site não são banco de produção.
    local = {"NODE_ENV": "development", "DATABASE_URL": "postgres://localhost/app"}
    assert preview_guard.findings(tmp_path, {**local, "STRIPE_SECRET_KEY": "sk_test_x"}) == []
    # .env.local vale mais que .env, como nos carregadores.
    (tmp_path / ".env.local").write_text("NODE_ENV=development\n", encoding="utf-8")
    assert "NODE_ENV" not in " ".join(preview_guard.findings(tmp_path))


def test_production_env_is_refused_until_overridden_or_allowed(tmp_path):
    (tmp_path / ".env").write_text(PROD, encoding="utf-8")
    previews = Previews(tmp_path / "fotos", tmp_path / "previas.json")
    with pytest.raises(PreviewError, match="aponta para produção") as refused:
        previews.start("c1", "api", "npm run dev", tmp_path)
    assert "DATABASE_URL" in str(refused.value) and "segredo" not in str(refused.value)
    assert "/liberar-previa" in str(refused.value)
    assert previews.of_chat("c1") == []
    # Liberada pelo usuário, ou com valores locais, a trava sai da frente.
    previews.book.allow(tmp_path)
    assert previews.book.allowed(tmp_path)
    previews.book.allow(tmp_path, on=False)
    port = _port()
    local = {
        "NODE_ENV": "development",
        "DATABASE_URL": "postgres://localhost/app",
        "STRIPE_SECRET_KEY": "sk_test_x",
    }
    view = previews.start("c1", "api", _server(port), tmp_path, port, local)
    try:
        assert view["ready"], view
        # A porta ocupada por uma sessão não é derrubada por outra.
        with pytest.raises(PreviewError, match="já está com a prévia “api”"):
            previews.start("c2", "site", _server(port), tmp_path, port, local)
        assert previews.of_chat("c1")[0]["state"] == "rodando"
    finally:
        previews.stop("c1", "api")
    # O que deu certo virou receita: só o nome sobe de novo, com as mesmas variáveis.
    recipe = previews.book.recipe("api", tmp_path)
    assert recipe["port"] == port and recipe["env"] == local
    assert previews.book.recipes()[0]["env"] == sorted(local)  # só os nomes na lista
    again = previews.start("c3", "api", "", tmp_path / "outra")
    try:
        assert again["ready"] and again["url"] == f"http://localhost:{port}"
    finally:
        previews.stop("c3", "api")
    with pytest.raises(PreviewError, match="não há receita"):
        previews.start("c3", "nada", "", tmp_path)


def test_the_user_allows_a_folder_from_the_chat(client, tmp_path):
    folder = tmp_path / "api"
    folder.mkdir()
    (folder / ".env").write_text(PROD, encoding="utf-8")
    chat = client.post("/api/ai/chats").json()
    run = lambda text: client.post(  # noqa: E731
        f"/api/ai/chats/{chat['id']}/command", json={"text": text}
    ).json()
    done = run(f"/liberar-previa {folder}")
    assert not done["failed"] and "DATABASE_URL" in done["reply"]
    book = preview_guard.Book(client.app.state.settings.vault_dir / ".gestao" / "previas.json")
    assert book.allowed(folder)
    assert not run(f"/travar-previa {folder}")["failed"] and not book.allowed(folder)
    assert run("/liberar-previa Z:/nao-existe")["failed"]
    assert "Nenhuma ainda" in run("/previas")["reply"]
