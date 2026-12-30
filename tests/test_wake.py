"""Ligar o PC pela Alexa: a tela manda o token para a nuvem e não guarda nada aqui."""

import pytest

from gestao.api import system
from gestao.integrations import wake
from gestao.sync import RemoteError


class Nuvem:
    def __init__(self, fails: str = "") -> None:
        self.fails = fails
        self.seen: list[tuple] = []

    def _go(self, *what):
        if self.fails:
            raise RemoteError(self.fails)
        self.seen.append(what)
        return {"ok": True}

    def wake_status(self):
        self._go("status")
        return {"ready": True, "ending": "9876", "trigger": "ligar-1a2b3", "asked_at": None}

    def wake_key(self, token, trigger):
        return self._go("key", token, trigger)

    def alexa_save(self, skill):
        self._go("skill", skill)
        return {"ok": True, "code": "const CHAVE = 'abc';"}

    def alexa_forget(self):
        return self._go("skill-forget")

    def wake(self):
        return self._go("wake")

    def wake_forget(self):
        return self._go("forget")


@pytest.fixture
def cloud(monkeypatch):
    nuvem = Nuvem()
    monkeypatch.setattr(system, "build_remote", lambda settings: nuvem)
    monkeypatch.setattr(wake, "mac_address", lambda: "AA:BB:CC:00:11:22")
    return nuvem


def test_token_goes_only_to_the_cloud(client, cloud):
    body = {"token": "  token-secreto-9876 ", "trigger": " ligar-1a2b3 "}

    response = client.post("/api/integrations/wake/key", json=body)

    assert response.status_code == 200
    assert cloud.seen == [("key", "token-secreto-9876", "ligar-1a2b3")]
    assert "token-secreto" not in response.text

    info = client.get("/api/integrations/wake/status").json()
    assert info["ready"] is True and info["mac"] == "AA:BB:CC:00:11:22"


def test_test_and_forget(client, cloud):
    assert client.post("/api/integrations/wake/test").json()["ok"] is True
    assert client.post("/api/integrations/wake/forget").status_code == 200
    assert cloud.seen == [("wake",), ("forget",)]


def test_own_skill_returns_the_lambda_code_and_hides_the_secret(client, cloud):
    skill = {
        "client_id": " amzn1.application-oa2-client.teste ",
        "client_secret": "segredo-da-skill",
        "mac": "AA:BB:CC:00:11:22",
        "name": "Computador",
    }
    said = client.post("/api/integrations/wake/skill", json=skill)
    assert said.status_code == 200 and "CHAVE" in said.json()["code"]
    assert "segredo-da-skill" not in said.text
    assert cloud.seen == [("skill", {**skill, "client_id": "amzn1.application-oa2-client.teste"})]
    assert client.post("/api/integrations/wake/skill/forget").status_code == 200
    cloud.fails = "Confira o Client ID."
    assert client.post("/api/integrations/wake/skill", json=skill).status_code == 422


def test_skill_id_in_place_of_the_client_id_is_refused(client, cloud):
    skill = {
        "client_id": "d40487fa-0000-4000-8000-000000000000",
        "client_secret": "segredo-da-skill",
        "mac": "AA:BB:CC:00:11:22",
        "name": "Computador",
    }
    said = client.post("/api/integrations/wake/skill", json=skill)
    assert said.status_code == 422 and "Skill ID" in said.json()["detail"]
    assert cloud.seen == []


def test_cloud_refusal_is_shown(client, cloud):
    cloud.fails = "O Voice Monkey recusou o token."
    answer = client.post("/api/integrations/wake/test").json()
    assert answer == {"ok": False, "message": cloud.fails}
    body = {"token": "token-errado", "trigger": "ligar"}
    assert client.post("/api/integrations/wake/key", json=body).status_code == 422
    info = client.get("/api/integrations/wake/status").json()
    assert info["ready"] is False and info["reason"] == cloud.fails


def test_without_a_cloud_the_row_is_not_offered(client):
    assert "data-wake" not in client.get("/integracoes?aba=ambientes").text
    assert client.post("/api/integrations/wake/test").status_code == 409


def test_mac_survives_a_machine_without_powershell(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(wake.subprocess, "run", missing)
    assert wake.mac_address() == ""
