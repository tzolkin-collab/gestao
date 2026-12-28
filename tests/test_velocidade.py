"""O que não pode voltar a ficar lento, nem derrubar as telas quando um serviço falha."""

import json
import threading
import time
from datetime import date
from types import SimpleNamespace

from sqlalchemy import event

from gestao.services import logos, minutes, plugins, quota, record_pages


def test_a_catalog_error_never_reaches_the_disk_nor_the_screens(tmp_path, monkeypatch):
    monkeypatch.setattr(logos, "_index", {"at": 0.0, "by_key": {}})
    cache = tmp_path / "svgl.json"
    simple = [{"title": "Acme", "route": "https://x/acme.svg"}]
    refused = {"error": "Too many requests"}
    assert [i["title"] for i in logos.catalog(cache, lambda: refused, lambda: simple)] == ["Acme"]
    assert not cache.exists()

    # O que uma versão antiga já tinha guardado também não derruba nada.
    cache.write_text(json.dumps(refused), encoding="utf-8")
    logos.from_disk(cache)
    assert "acme" in logos._index["by_key"]


def test_quota_answers_at_once_and_reads_the_cli_behind(monkeypatch):
    quota.configure(None)
    release = threading.Event()

    def slow():
        release.wait(5)
        return {"rows": [{"group": "G", "left_percent": 40}]}

    monkeypatch.setattr(quota, "_run_agy", slow)
    first = quota.snapshot(wait=False)["antigravity"]
    assert first == {"rows": [], "checking": True}
    release.set()
    until = time.time() + 5
    while quota.peek_antigravity().get("checking") and time.time() < until:
        time.sleep(0.01)
    assert quota.peek_antigravity() == {"rows": [{"group": "G", "left_percent": 40}]}
    quota.configure(None)


def test_an_unexpected_plugin_answer_is_a_plugin_error():
    try:
        plugins.parse_claude("aviso [beta] sem json")
    except plugins.PluginError as error:
        assert "formato" in str(error)
    else:
        raise AssertionError("devia recusar")


def test_models_do_not_wait_for_the_cli(monkeypatch):
    agent = SimpleNamespace(key="lento", program="nada")
    release = threading.Event()

    def slow(*_):
        release.wait(5)
        return "m1\tModelo Um\n"

    monkeypatch.setattr(plugins, "_run", slow)
    assert plugins.peek_models(agent) == ({"": "Padrão"}, True)
    release.set()
    until = time.time() + 5
    while plugins.peek_models(agent)[1] and time.time() < until:
        time.sleep(0.01)
    assert plugins.peek_models(agent) == ({"": "Padrão", "m1": "Modelo Um"}, False)


def test_pending_minutes_read_the_vault_once(client, monkeypatch):
    for n in range(5):
        body = {"title": f"R{n}", "day": date.today().isoformat()}
        client.post("/api/c/reunioes", json=body)
    from gestao.models import Meeting

    with client.app.state.db.session() as session:
        for meeting in session.query(Meeting):
            meeting.call_id = meeting.id
        session.commit()
        calls = []
        real = record_pages.page_index
        monkeypatch.setattr(record_pages, "page_index", lambda v: calls.append(1) or real(v))
        from gestao.services.vault import Vault

        minutes.pending(session, Vault(client.app.state.settings.vault_dir))
    assert len(calls) == 1


def test_the_timeline_does_not_query_once_per_record(client):
    def count() -> int:
        seen = []
        engine = client.app.state.db.engine

        def note(*args):
            seen.append(args[2])

        event.listen(engine, "before_cursor_execute", note)
        assert client.get("/linha-do-tempo").status_code == 200
        event.remove(engine, "before_cursor_execute", note)
        return len(seen)

    client.post("/api/c/tarefas", json={"title": "T"})
    few = count()
    for n in range(30):
        client.post("/api/c/tarefas", json={"title": f"X{n}"})
    assert count() <= few + 2


def test_versioned_files_stay_and_missing_pages_are_readable(client):
    kept = client.get("/static/v123/img/tzolkin.svg")
    assert "immutable" in kept.headers["cache-control"]
    assert client.get("/static/img/tzolkin.svg").headers["cache-control"] == "no-cache"
    assert "immutable" not in client.get("/static/v123/nada.js").headers["cache-control"]
    page = client.get("/nao-existe", headers={"accept": "text/html"})
    assert page.status_code == 404 and "Voltar ao início" in page.text
    assert client.get("/api/nao-existe", headers={"accept": "text/html"}).json()
    assert "/static/v/" not in client.get("/").text
