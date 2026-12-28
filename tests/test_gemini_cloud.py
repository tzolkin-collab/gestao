"""A chave paga do Gemini vai do PC para a nuvem, para o chat do celular com o PC
desligado; chave grátis ou apagada sai de lá."""

import httpx
import pytest

from gestao.integrations import gemini
from gestao.models import Credential
from gestao.sync.http import HttpRemote, RemoteError

KEY = "AIzaTeste-chave-de-mentira-1234"


class FakeCloud:
    def __init__(self, fail: str | None = None) -> None:
        self.calls: list[tuple] = []
        self.fail = fail

    def ai_key(self, key, model):
        if self.fail:
            raise RemoteError(self.fail)
        self.calls.append(("key", key, model))
        return {"ok": True}

    def ai_forget(self):
        self.calls.append(("forget",))
        return {"ok": True}

    def ai_status(self):
        if self.fail:
            raise RemoteError(self.fail)
        return {"ready": True, "ending": "1234", "model": "gemini-9-flash", "reason": None}


@pytest.fixture
def session(client):
    with client.app.state.db.session() as session:
        yield session


def _key(session, paid, models=("gemini-9-flash", "gemini-9-flash-lite")):
    gemini.save(session, KEY, paid, models)
    session.flush()


def test_paid_key_goes_with_the_newest_flash(session):
    cloud = FakeCloud()
    _key(session, paid=True)
    message = gemini.share(session, cloud)
    assert cloud.calls == [("key", KEY, "gemini-9-flash")]
    assert "nuvem" in message and KEY not in message


def test_free_or_missing_key_is_taken_out_of_the_cloud(session):
    cloud = FakeCloud()
    _key(session, paid=False)
    gemini.share(session, cloud)
    session.delete(session.get(Credential, gemini.PROVIDER))
    session.flush()
    gemini.share(session, cloud)
    assert cloud.calls == [("forget",), ("forget",)]


def test_cloud_refusal_is_said_and_nothing_breaks(session):
    _key(session, paid=True, models=())
    message = gemini.share(session, FakeCloud("O chat na nuvem ainda não está ligado"))
    assert message.startswith("Não foi para a nuvem: O chat na nuvem ainda não está ligado")
    assert gemini.share(session, None) == ""


class EmptyCloud(FakeCloud):
    """A nuvem sem chave: no ar, mas o PC nunca conseguiu mandar."""

    def __init__(self, ending=None, refuse: str | None = None) -> None:
        super().__init__()
        self.ending = ending
        self.refuse = refuse

    def ai_status(self):
        return {"ready": self.ending is not None, "ending": self.ending, "model": None}

    def ai_key(self, key, model):
        if self.refuse:
            raise RemoteError(self.refuse)
        return super().ai_key(key, model)


def test_reconcile_sends_the_key_the_cloud_never_got(session):
    _key(session, paid=True)
    cloud = EmptyCloud()
    assert gemini.reconcile(session, cloud) is True
    assert cloud.calls == [("key", KEY, "gemini-9-flash")]


def test_reconcile_replaces_another_key_and_leaves_the_same_one(session):
    _key(session, paid=True)
    other = EmptyCloud(ending="zzzz")
    assert gemini.reconcile(session, other) is True
    assert other.calls == [("key", KEY, "gemini-9-flash")]
    same = FakeCloud()  # termina em 1234, como a KEY
    assert gemini.reconcile(session, same) is True
    assert same.calls == []


def test_reconcile_resends_a_key_the_cloud_can_no_longer_open(session):
    """SECRET_KEY trocado: a chave está lá, com o mesmo final, mas não abre."""
    _key(session, paid=True)

    class ShutCloud(FakeCloud):
        def ai_status(self):
            return {**super().ai_status(), "ready": False, "key_opens": False}

    cloud = ShutCloud()
    assert gemini.reconcile(session, cloud) is True
    assert cloud.calls == [("key", KEY, "gemini-9-flash")]


def test_reconcile_takes_out_a_key_the_pc_no_longer_has(session):
    _key(session, paid=False)
    cloud = FakeCloud()
    assert gemini.reconcile(session, cloud) is True
    assert cloud.calls == [("forget",)]
    empty = EmptyCloud()
    assert gemini.reconcile(session, empty) is True
    assert empty.calls == []


def test_reconcile_asks_to_try_again_when_the_cloud_is_out_or_refuses(session):
    _key(session, paid=True)
    assert gemini.reconcile(session, FakeCloud("sem rede")) is False
    assert gemini.reconcile(session, EmptyCloud(refuse="Falta SECRET_KEY.")) is False
    assert gemini.reconcile(session, None) is True


def test_cloud_status_for_the_page():
    assert gemini.cloud_status(FakeCloud())["ready"] is True
    down = gemini.cloud_status(FakeCloud("sem rede"))
    assert down == {"ready": False, "reason": "sem rede"}
    assert gemini.cloud_status(None)["ready"] is False


def test_remote_sends_the_key_as_host_and_reads_the_reason():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/forget"):
            return httpx.Response(503, json={"detail": "Falta SECRET_KEY."})
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    remote = HttpRemote("https://nuvem.test/", "tok", client)
    remote.ai_key(KEY, "gemini-9-flash")
    assert seen[0].url.path == "/api/v1/ai/key"
    assert seen[0].headers["authorization"] == "Bearer tok"
    assert KEY not in str(seen[0].url)
    with pytest.raises(RemoteError, match="^Falta SECRET_KEY.$"):
        remote.ai_forget()
