"""Envio da fila de mudanças para a nuvem."""

import httpx
from pydantic import SecretStr

from gestao.config import Settings
from gestao.models import Change
from gestao.sync import HttpRemote, RemoteError, SyncEngine, build_remote


def _task(client, title: str) -> str:
    return client.post("/api/c/tarefas", json={"title": title}).json()["id"]


def _remote(handler) -> HttpRemote:
    return HttpRemote(
        "https://nuvem.test/", "tzg_teste", httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_sem_endereco_ou_token_nao_ha_nuvem():
    assert build_remote(Settings(_env_file=None)) is None
    assert build_remote(Settings(remote_url="https://nuvem.test", _env_file=None)) is None
    both = Settings(remote_url="https://nuvem.test", remote_token="tzg_x", _env_file=None)
    assert isinstance(build_remote(both), HttpRemote)


def test_envia_a_fila_e_marca_o_que_a_nuvem_aceitou(client):
    good, bad = _task(client, "Vai"), _task(client, "Fica")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        errors = [{"entity": "tarefas", "entity_id": bad, "message": "recusada"}]
        return httpx.Response(200, json={"applied": 1, "stale": [], "errors": errors})

    with client.app.state.db.session() as session:
        engine = SyncEngine(session, _remote(handler))
        assert engine.push_all() == 1
        status = engine.status()
        assert status.pending == 1 and status.last_synced_at is not None
        left = session.query(Change).filter(Change.synced_at.is_(None)).one()
        assert left.entity_id == bad

    first = seen[0]
    assert first.url == "https://nuvem.test/api/v1/sync/push"
    assert first.headers["authorization"] == "Bearer tzg_teste"
    import json

    sent = json.loads(first.content)["changes"]
    assert [c["entity_id"] for c in sent] == [good, bad]
    assert sent[0]["op"] == "create" and sent[0]["payload"]["title"] == "Vai"


def test_falha_da_nuvem_deixa_tudo_na_fila(client):
    _task(client, "Espera")
    with client.app.state.db.session() as session:
        engine = SyncEngine(session, _remote(lambda r: httpx.Response(401, json={"detail": "x"})))
        try:
            engine.push_all()
        except RemoteError as error:
            assert "401" in str(error)
        else:
            raise AssertionError("devia ter falhado")
        assert engine.status().pending == 1


def test_mudanca_feita_por_fora_do_servico_entra_na_fila(client):
    from gestao.models import Task
    from gestao.models.base import utcnow

    kept, gone = _task(client, "Fica"), _task(client, "Some")
    with client.app.state.db.session() as session:
        engine = SyncEngine(session, None)
        assert engine.enqueue_unlogged() == 0  # o que o serviço gravou já está no log
        session.get(Task, kept).title = "Fica, com outro nome"
        session.get(Task, gone).deleted_at = utcnow()
        session.commit()
        assert engine.enqueue_unlogged() == 2
        assert engine.enqueue_unlogged() == 0
        last = {
            c.entity_id: c for c in session.query(Change).order_by(Change.seq) if c.author == "sync"
        }
        assert last[kept].op == "update" and last[kept].payload["title"] == "Fica, com outro nome"
        assert last[gone].op == "delete" and last[gone].payload["deleted_at"]


def _pages(*pages):
    """Uma nuvem de mentira que entrega as páginas do pull em ordem."""
    left = list(pages)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/sync/pull"
        return httpx.Response(200, json=left.pop(0) if left else {"changes": [], "cursor": 9})

    return handler


def test_recebe_o_que_outro_aparelho_mudou(client):
    from gestao.models import SyncState, Task

    mine = _task(client, "Daqui")
    new_id = "11111111-1111-4111-8111-111111111111"
    stamp = "2099-01-01T10:00:00.000000+00:00"
    created = {
        "seq": 4,
        "entity": "tarefas",
        "entity_id": new_id,
        "op": "create",
        "payload": {
            "id": new_id,
            "title": "Do celular",
            "status": "a_fazer",
            "due_on": "2099-01-02",
            "priority": None,
            "notes": None,
            "tags": [],
            "created_at": stamp,
            "updated_at": stamp,
            "deleted_at": None,
            "coluna_que_o_app_nao_tem": 1,
        },
    }
    edited = {
        "seq": 5,
        "entity": "tarefas",
        "entity_id": mine,
        "op": "update",
        "payload": {
            "id": mine,
            "title": "Mudou no celular",
            "status": "concluida",
            "updated_at": stamp,
        },
    }
    old = {
        "seq": 6,
        "entity": "tarefas",
        "entity_id": mine,
        "op": "update",
        "payload": {"id": mine, "title": "Versão velha", "updated_at": "2000-01-01T00:00:00+00:00"},
    }
    unknown = {"seq": 7, "entity": "nao_existe", "entity_id": "x", "op": "update", "payload": {}}
    pages = _pages(
        {"changes": [created, edited], "cursor": 5, "more": True},
        {"changes": [old, unknown], "cursor": 7, "more": False},
    )
    with client.app.state.db.session() as session:
        engine = SyncEngine(session, _remote(pages))
        assert engine.pull_all() == 2
        task = session.get(Task, new_id)
        assert task.title == "Do celular" and task.due_on.isoformat() == "2099-01-02"
        assert task.priority is None and task.notes == ""  # coluna obrigatória fica no padrão
        assert session.get(Task, mine).title == "Mudou no celular"
        assert session.get(Task, mine).status == "concluida"
        assert session.get(SyncState, "pull_cursor").value == "7"
        # O que veio da nuvem não volta para a fila de envio.
        assert engine.status().pending == 1  # só a criação local de "Daqui"
        assert engine.enqueue_unlogged() == 0

    listed = {t["title"] for t in client.get("/api/c/tarefas").json()}
    assert {"Do celular", "Mudou no celular"} <= listed


def test_codigo_de_pareamento_aparece_em_integracoes(client, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from gestao.api import system

    assert client.post("/api/sync/pair").status_code == 409  # sem nuvem configurada

    class Nuvem:
        def pair(self):
            expires = datetime.now(UTC) + timedelta(minutes=10)
            return {"code": "ABCD-2345", "expires_at": expires.isoformat()}

    monkeypatch.setattr(system, "build_remote", lambda settings: Nuvem())
    assert "ABCD-2345" in client.post("/api/sync/pair").json()["message"]
    client.app.state.settings.remote_url = "https://nuvem.test"
    client.app.state.settings.remote_token = SecretStr("tzg_x")
    assert "ABCD-2345" in client.get("/integracoes?aba=ambientes").text
