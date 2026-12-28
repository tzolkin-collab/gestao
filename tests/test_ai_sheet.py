"""A ficha das IAs: o que cada uma faz, o que o app libera e como a foto chega nela."""

import json

import httpx
import pytest

from gestao import chat_port
from gestao.services import agent_engines, agents, ai_sheet, attachments, my_ais, schedules
from gestao.services.agent_engines import Agent

PORT = "python -m gestao.chat_port"


@pytest.fixture(autouse=True)
def clean():
    yield
    agent_engines.set_extras({}, {})


def port(key="ia-00000001", **facts):
    return Agent(key, "Modelo", PORT, motor="porta", model="m", facts=facts)


def account(key="ia-00000002"):
    env = (("CLAUDE_CODE_OAUTH_TOKEN", "t"),)
    return Agent(key, "Claude da empresa", "claude -p", motor="claude", env=env)


def register(*items):
    agent_engines.set_extras({a.key: a for a in items}, {})


def item(service, url="https://x.test/v1"):
    return {
        "kind": "api",
        "form": "openai",
        "service": service,
        "url": url,
        "model": "m",
        "key": "k",
    }


# -- descobrir --------------------------------------------------------------------------


def test_openrouter_tells_what_the_model_does():
    model = {
        "id": "m",
        "context_length": 1000,
        "architecture": {"input_modalities": ["text", "image"]},
        "supported_parameters": ["tools", "reasoning_effort"],
        "reasoning": {"supported_efforts": ["high", "low"]},
    }
    server = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [model]}))
    assert ai_sheet.look_up(item("openrouter"), server) == {
        "image": True, "tools": True, "effort": True, "efforts": ["low", "high"], "context": 1000,
    }  # fmt: skip


def test_ollama_tells_what_the_model_does():
    def answer(request):
        assert request.url.path == "/api/show"
        told = {"capabilities": ["completion", "vision"], "model_info": {"x.context_length": 8192}}
        return httpx.Response(200, json=told)

    found = ai_sheet.look_up(item("ollama"), httpx.MockTransport(answer))
    assert (found["image"], found["tools"], found["effort"], found["context"]) == (
        True, False, False, 8192,
    )  # fmt: skip


def test_other_services_are_asked_directly():
    def answer(request):
        body = json.loads(request.content)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "unsupported"})
        if "tools" in body:
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {"content": "Vermelho."}}]})

    found = ai_sheet.look_up(item("outro"), httpx.MockTransport(answer))
    assert (found["image"], found["effort"], found["tools"]) == (True, False, None)


def test_a_service_that_ignores_the_photo_does_not_see():
    said = {"choices": [{"message": {"content": "Não recebi imagem."}}]}
    server = httpx.MockTransport(lambda r: httpx.Response(200, json=said))
    assert ai_sheet.look_up(item("outro"), server)["image"] is not True


# -- o que o app libera -----------------------------------------------------------------


def test_roles_follow_the_sheet_and_not_the_name():
    assert set(ai_sheet.public(account())["roles"]) == {"dupla", "agendar", "tarefa", "atom"}
    assert ai_sheet.public(port(tools=True))["roles"] == ["agendar"]
    assert ai_sheet.public(port(tools=False))["roles"] == []


def test_pair_is_for_who_works_on_files(client):
    built = agents.build_agents(client.app.state.settings)
    mine, talker = account(), port(tools=True)
    register(mine, talker)
    assert [a.key for a in agents.pick_agents(built, ["claude", mine.key])] == ["claude", mine.key]
    assert [a.key for a in agents.pick_agents(built, ["claude", talker.key])] == [talker.key]


def test_schedule_takes_a_registered_ai_that_reads_the_data():
    register(port(tools=True), port("ia-00000003", tools=False))
    asked = {"title": "t", "prompt": "p", "days": [0], "time": "08:00"}
    done = schedules.validate({**asked, "agents": ["ia-00000001", "ia-00000003"]})
    assert done["agents"] == ["ia-00000001"]
    with pytest.raises(schedules.ScheduleError):
        schedules.validate({**asked, "agents": ["ia-00000003"]})


def test_screens_show_the_sheet(client):
    register(port(image=False, tools=True))
    chat = client.get("/ia").text
    assert 'data-config-section="ia-00000001"' in chat and "data-sheets=" in chat
    listed = {ai["key"]: ai for ai in client.get("/api/ai/ias").json()}
    assert listed["ia-00000001"]["can"]["image"] is False


# -- a foto -----------------------------------------------------------------------------


def _chat(vault):
    (vault / "a.png").write_bytes(b"foto")
    (vault / "n.txt").write_text("linha do texto", encoding="utf-8")
    photo = {"path": "a.png", "name": "a.png", "kind": "image"}
    return {"messages": [{"role": "user", "text": "olha", "attachments": [photo]}]}, photo


def test_pictures_go_with_the_request_of_who_cannot_open_files(tmp_path):
    chat, photo = _chat(tmp_path)
    paths = attachments.pictures(tmp_path, chat)
    flags = port(image=True).flags({"pictures": paths, "effort": "max"}, [])
    assert flags == ["--imagem", paths[0]]  # sem níveis conhecidos, o esforço não vai
    assert "vai junto" in attachments.carried_lines(tmp_path, [photo], True)
    assert "não enxerga" in attachments.carried_lines(tmp_path, [photo], False)
    note = {"path": "n.txt", "name": "n.txt", "kind": "doc"}
    assert "linha do texto" in attachments.carried_lines(tmp_path, [note], None)


def test_effort_goes_at_the_nearest_level_the_model_has():
    assert port(effort=True, efforts=["low", "high"]).flags({"effort": "max"}, []) == [
        "--effort", "high",
    ]  # fmt: skip


def _talk(answers, tmp_path):
    (tmp_path / "a.png").write_bytes(b"foto")
    seen = []

    def answer(request):
        seen.append(json.loads(request.content))
        status, body = answers.pop(0)
        return httpx.Response(status, json=body)

    chat_port.converse(
        "olha", url="https://x.test/v1", model="m", key="", kit=[], run=lambda *a: "",
        emit=lambda e: None, pictures=[tmp_path / "a.png"], effort="low",
        transport=httpx.MockTransport(answer),
    )  # fmt: skip
    return seen


OK = (200, {"choices": [{"message": {"content": "oi"}}]})


def test_port_sends_the_photo(tmp_path):
    (sent,) = _talk([OK], tmp_path)
    parts = sent["messages"][1]["content"]
    assert parts[-1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert sent["reasoning_effort"] == "low"


def test_port_goes_on_without_what_the_service_refused(tmp_path):
    no_photo = (400, {"error": {"message": "this model does not support image input"}})
    no_effort = (400, {"error": {"message": "Unsupported parameter: reasoning_effort"}})
    last = _talk([no_photo, no_effort, OK], tmp_path)[-1]
    assert "não as aceita" in last["messages"][1]["content"]
    assert "reasoning_effort" not in last


def test_port_keeps_a_real_refusal(tmp_path):
    with pytest.raises(chat_port.PortError):
        _talk([(400, {"error": {"message": "blocked by policy"}})], tmp_path)


def test_check_updates_only_what_the_service_told(client, monkeypatch):
    kept = {**item("outro"), "id": "ia-0000000a", "label": "X", "facts": {"image": True}}
    monkeypatch.setattr(ai_sheet, "look_up", lambda one: {"image": None, "tools": True})
    with client.app.state.db.session() as session:
        my_ais.add(session, kept)
        my_ais.learn(session, "ia-0000000a")
        session.commit()
        my_ais.load(session, client.app.state.settings)
    assert agent_engines.EXTRAS["ia-0000000a"].facts == {"image": True, "tools": True}
