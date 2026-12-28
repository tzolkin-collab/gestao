"""As portas de webhook: avisar outro sistema e receber dele."""

import hashlib
import hmac
import json

import httpx
import pytest

from gestao.services import webhooks
from gestao.services.vault import Vault
from gestao.sync import RemoteError


@pytest.fixture(autouse=True)
def reset():
    webhooks.cloud_ready = False
    yield
    webhooks.cloud_ready = False


@pytest.fixture
def session(client):
    with client.app.state.db.session() as session:
        yield session


class _Other:
    """O outro sistema: guarda o que recebeu e responde `status`."""

    def __init__(self, status=200):
        self.status, self.got = status, []

    def client(self):
        def answer(request):
            self.got.append(request)
            return httpx.Response(self.status)

        return httpx.Client(transport=httpx.MockTransport(answer))


def _hook(client, **data):
    answer = client.post("/api/integrations/webhooks", json=data)
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def _task(client, title="Nova"):
    answer = client.post("/api/c/tarefas", json={"title": title})
    assert answer.status_code < 300, answer.text
    return answer.json()


def test_out_sends_only_what_matches_and_signs_it(client, session):
    _task(client, "Antes do webhook")
    _hook(client, way="saida", url="https://x.test/a", collections=["tarefas"], ops=["create"])
    _task(client, "Depois")
    client.post("/api/c/contatos", json={"name": "Ana"})
    other = _Other()
    assert webhooks.deliver(session, other.client()) == 1
    request = other.got[0]
    body = json.loads(request.content)
    assert body["evento"] == "tarefas.criado" and body["registro"]["title"] == "Depois"
    secret = webhooks.items(session, "saida")[0]["secret"]
    sign = hmac.new(secret.encode(), request.content, hashlib.sha256).hexdigest()
    assert request.headers["x-gestao-assinatura"] == f"sha256={sign}"
    assert webhooks.deliver(session, other.client()) == 0  # não repete


def test_out_waits_after_a_failure_pauses_and_resumes_where_it_stopped(client, session):
    key = _hook(client, way="saida", url="https://x.test/a")
    _task(client, "Uma")
    down = _Other(500)
    webhooks.deliver(session, down.client())
    webhooks.deliver(session, down.client())  # ainda no intervalo de espera
    assert len(down.got) == 1
    for _ in range(webhooks._GIVE_UP):
        state = webhooks._state(session, key)
        state.pop("next", None)
        webhooks._remember(session, key, state)
        session.commit()
        webhooks.deliver(session, down.client())
    assert webhooks._state(session, key)["paused"] and len(down.got) == webhooks._GIVE_UP
    assert "Religar" in client.get("/integracoes").text
    assert client.post(f"/api/integrations/webhooks/{key}/resume").status_code == 200
    session.expire_all()
    up = _Other()
    assert webhooks.deliver(session, up.client()) == 1


def test_out_refuses_open_addresses_and_itself(client):
    for url in ("http://exemplo.com/x", "ftp://x", "", "http://127.0.0.1:8400/api/webhooks/a"):
        answer = client.post("/api/integrations/webhooks", json={"way": "saida", "url": url})
        assert answer.status_code == 422, url


def _entry(client, session, **data):
    key = _hook(client, way="entrada", **data)
    session.expire_all()
    return key, webhooks._get(session, key)["token"]


def test_in_creates_a_record_and_loses_nothing(client, session):
    _, token = _entry(client, session, collection="contatos", label="Site")
    sent = {"nome": "Ana Lima", "telefone": "11 9999", "origem": {"campanha": "natal"}}
    assert client.post(f"/api/webhooks/{token}", json=sent).status_code == 202
    from gestao.models import Contact

    ana = session.query(Contact).one()
    assert (ana.name, ana.phone) == ("Ana Lima", "11 9999")
    assert "origem.campanha: natal" in ana.notes
    page = client.get("/integracoes").text
    assert "Ana Lima" in page


def test_in_follows_the_field_map_and_drops_bad_values_into_notes(client, session):
    from gestao.models import Task

    _, token = _entry(
        client, session, collection="tarefas", map="Tarefa = pedido.titulo\nPrazo = pedido.entrega"
    )
    good = {"pedido": {"titulo": "Entregar", "entrega": "2027-01-10"}}
    client.post(f"/api/webhooks/{token}", json=good)
    bad = {"pedido": {"titulo": "Outro", "entrega": "quando der"}}
    client.post(f"/api/webhooks/{token}", json=bad)
    first, second = session.query(Task).order_by(Task.created_at).all()
    assert (first.title, str(first.due_on)) == ("Entregar", "2027-01-10")
    assert second.title == "Outro" and second.due_on is None
    assert "quando der" in second.notes


def test_in_takes_forms_text_and_empty_bodies(client, session):
    from gestao.models import Task

    _, token = _entry(client, session, collection="tarefas", label="Avisos")
    client.post(f"/api/webhooks/{token}", data={"titulo": "Do formulário"})
    client.post(f"/api/webhooks/{token}", content="servidor caiu")
    client.post(f"/api/webhooks/{token}", content=b"")
    titles = {t.title for t in session.query(Task)}
    assert "Do formulário" in titles and len(titles) == 3
    assert any("servidor caiu" in (t.notes or "") for t in session.query(Task))


def test_in_refuses_wrong_address_and_big_bodies(client, session):
    _, token = _entry(client, session, collection="tarefas")
    assert client.post("/api/webhooks/errado", json={}).status_code == 404
    big = "x" * (webhooks.MAX_BODY + 1)
    assert client.post(f"/api/webhooks/{token}", content=big).status_code == 413


def test_bad_map_is_explained(client):
    for line, why in (("Prazo", "Campo = caminho"), ("Cor = a", "Não há o campo")):
        data = {"way": "entrada", "collection": "tarefas", "map": line}
        answer = client.post("/api/integrations/webhooks", json=data)
        assert answer.status_code == 422 and why in answer.json()["detail"]


class _Cloud:
    def __init__(self, events):
        self.queue, self.calls = events, []

    def hooks_pull(self, keys, done):
        self.calls.append((keys, list(done)))
        self.queue = [e for e in self.queue if e["id"] not in done]
        return {"events": self.queue}


def test_cloud_events_enter_once_and_are_confirmed(client, session, tmp_path):
    from gestao.models import Task

    key, token = _entry(client, session, collection="tarefas")
    mine = webhooks._digest(token)
    cloud = _Cloud([{"id": "e1", "key": mine, "body": '{"titulo": "De fora"}', "content_type": ""}])
    vault = Vault(tmp_path / "cofre")
    assert webhooks.collect(session, vault, cloud) == 1
    assert webhooks.collect(session, vault, cloud) == 0
    assert [t.title for t in session.query(Task)] == ["De fora"]
    assert cloud.queue == [] and token not in str(cloud.calls)
    # Apagada aqui, a nuvem precisa saber na próxima volta.
    client.post(f"/api/integrations/webhooks/{key}/forget")
    session.expire_all()
    assert webhooks.cloud_matters(session)
    webhooks.collect(session, vault, cloud)
    assert cloud.calls[-1][0] == [] and not webhooks.cloud_matters(session)


def test_screen_says_when_the_cloud_is_not_receiving(client, session, monkeypatch):
    from gestao.api import integrations

    class Old:
        def hooks_pull(self, keys, done):
            raise RemoteError("404")

    monkeypatch.setattr(integrations, "build_remote", lambda settings: Old())
    _entry(client, session, collection="tarefas")
    assert "Só neste PC" in client.get("/integracoes").text
