"""O app só atende por um endereço conhecido (services/known_host.py)."""

import pytest

from gestao.services import known_host

OUTSIDE = "site-de-fora.example:8400"


@pytest.mark.parametrize(
    "path",
    ["/", "/c/tarefas", "/api/version", "/static/js/app.js", "/media/x.png", "/previa/5173/"],
)
def test_reading_by_an_unknown_name_is_refused(client, path):
    reply = client.get(path, headers={"host": OUTSIDE})
    assert reply.status_code == 403
    assert "GESTAO_ALLOWED_HOSTS" in reply.text


def test_writing_by_an_unknown_name_is_refused_even_with_a_matching_origin(client):
    headers = {"host": OUTSIDE, "origin": f"http://{OUTSIDE}"}
    reply = client.post("/api/c/tarefas", json={"title": "de fora"}, headers=headers)
    assert reply.status_code == 403
    assert "de fora" not in client.get("/c/tarefas").text


@pytest.mark.parametrize(
    "host", ["localhost:8400", "LOCALHOST", "127.0.0.1:8400", "[::1]:8400", "192.168.0.10:8400"]
)
def test_the_usual_addresses_still_work(client, host):
    assert client.get("/api/version", headers={"host": host}).status_code == 200
    headers = {"host": host, "origin": f"http://{host}"}
    reply = client.post("/api/c/tarefas", json={"title": "daqui"}, headers=headers)
    assert reply.status_code == 201


@pytest.mark.parametrize(
    "host",
    [
        "",
        "localhost.site.example",
        "127.0.0.1.site.example",
        "localhost@site.example",
        "site.example#localhost",
        "localhost:porta",
        "0x7f000001",
        "2130706433",
    ],
)
def test_lookalikes_are_refused(host):
    assert not known_host.KnownHost(None, []).knows([host])


def test_two_hosts_or_none_are_refused():
    gate = known_host.KnownHost(None, [])
    assert not gate.knows([])
    assert not gate.knows(["localhost", "site.example"])


def test_own_names_come_from_the_settings():
    gate = known_host.KnownHost(None, ["127.0.0.1", " gestao.casa ", ""])
    assert gate.knows(["gestao.casa:8400"])
    assert not gate.knows(["outro.casa:8400"])
