"""Agentes no WhatsApp: só leem o que foi liberado, preparam a resposta e avisam. Enviar é
do usuário. A Evolution, o modelo e o celular são de mentira."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from gestao.api import whatsapp as api
from gestao.services import owner_gate, whatsapp, whatsapp_agents, whatsapp_tools
from gestao.services.browser_bridge import Bridge
from test_whatsapp import ANA, BIA, TEAM, _evolution, _record

OWNER = dict(owner_gate.mark_headers())


@pytest.fixture
def world(client, monkeypatch):
    """O app com duas conversas (Ana e Bia), a Evolution e o celular de mentira."""
    sent, told = [], []

    def handler(request):
        if request.url.path == "/message/sendText/Sales":
            sent.append(json.loads(request.content))
            return httpx.Response(201, json=_record(f"s{len(sent)}", sent[-1]["text"], mine=True))
        return httpx.Response(200, json=[])

    monkeypatch.setattr(api, "build_evolution", lambda settings, account: _evolution(handler))
    monkeypatch.setattr(api, "_pace", whatsapp_agents.Pace())
    remote = type("R", (), {"notify": lambda self, n: told.append(n) or {"delivered": 1}})()
    monkeypatch.setattr("gestao.sync.build_remote", lambda settings: remote)
    whatsapp_agents._failures.clear()
    session = client.app.state.db.session()
    old = datetime.now(UTC) - timedelta(hours=2)
    whatsapp.ingest(session, "pessoal", [_record("a0", "assunto da Ana", at=old)])
    whatsapp.ingest(session, "pessoal", [_record("b0", "segredo", jid=BIA, name="Bia", at=old)])
    session.commit()
    token = Bridge(Path(client.app.state.settings.vault_dir) / ".gestao").token()

    def agent(action, headers=None, **params):
        return client.post(
            "/api/whatsapp/agentes/call",
            json={"action": action, "params": params, "chat": "c1"},
            headers=headers or {"x-gestao-token": token},
        )

    def owner(path, jid=ANA, **body):
        return client.post(f"/api/whatsapp/pessoal/chats/{jid}/{path}", json=body, headers=OWNER)

    return SimpleNamespace(
        client=client, session=session, sent=sent, told=told, agent=agent, owner=owner
    )


def test_agents_see_only_what_was_opened_to_them(world):
    assert "Nenhuma conversa liberada" in world.agent("list").json()["data"]["texto"]
    assert world.agent("read", name="Ana").json()["ok"] is False
    assert world.owner("agentes", on=True).json()["on"] is True
    text = world.agent("list").json()["data"]["texto"]
    assert "assunto da Ana" in text and "Bia" not in text and "segredo" not in text
    assert "assunto da Ana" in world.agent("read", name="ana").json()["data"]["texto"]
    refused = world.agent("read", name=BIA).json()
    assert refused["ok"] is False and "segredo" not in refused["error"]
    world.owner("agentes", on=False)
    assert world.agent("read", name="Ana").json()["ok"] is False


def test_a_reply_waits_for_the_user(world):
    assert world.agent("propose", name="Ana", text="oi").json()["ok"] is False
    world.owner("agentes", on=True)
    said = world.agent("propose", name="Ana", text="Vejo hoje.", why="Quer o prazo").json()
    assert "esperando a aprovação" in said["data"]["texto"] and world.sent == []
    assert world.told[0]["title"] == "WhatsApp: Ana"
    assert world.told[0]["url"].startswith("/comunicacoes?conta=pessoal&conversa=5511988887777%40")
    chat = world.client.get("/api/whatsapp/pessoal/chats").json()["chats"]
    assert {c["name"]: c["draft"] for c in chat} == {"Ana": True, "Bia": False}
    opened = world.client.get(f"/api/whatsapp/pessoal/chats/{ANA}/messages").json()
    assert opened["agents"] and opened["draft"]["text"] == "Vejo hoje."
    # Ele aprova na tela: aí sim sai, uma vez, e o rascunho some.
    assert world.owner("send", text=opened["draft"]["text"]).json()["ok"]
    assert [s["text"] for s in world.sent] == ["Vejo hoje."]
    assert world.client.get(f"/api/whatsapp/pessoal/chats/{ANA}/messages").json()["draft"] is None


def test_an_agent_cannot_send_or_open_a_conversation(world):
    url = f"/api/whatsapp/pessoal/chats/{ANA}"
    for path, body in (("send", {"text": "oi"}), ("agentes", {"on": True})):
        assert world.client.post(f"{url}/{path}", json=body).status_code == 403
    assert world.agent("send", name="Ana", text="oi").json()["ok"] is False
    assert world.agent("list", headers={"x-gestao-token": "chute"}).status_code == 403
    assert world.sent == []


def _triage(world, answer, pace=None, later=5):
    asked = []

    def judge(text):
        asked.append(text)
        return answer

    now = datetime.now(UTC) + timedelta(minutes=later)
    told = whatsapp_agents.triage(
        world.session, judge, world.told.append, pace or whatsapp_agents.Pace(), now
    )
    return told, asked


NEEDS = {"precisa": True, "resumo": "Quer saber o prazo", "resposta": "Vou conferir e já te digo."}


def test_triage_tells_only_what_needs_the_user(world):
    world.owner("agentes", on=True)
    assert _triage(world, NEEDS) == (0, [])  # o que já estava lá não vira aviso
    whatsapp.ingest(world.session, "pessoal", [_record("a1", "e o prazo?")])
    whatsapp.ingest(world.session, "pessoal", [_record("b1", "e aí", jid=BIA, name="Bia")])
    assert _triage(world, NEEDS, later=0.5) == (0, [])  # ainda pode estar escrevendo
    told, asked = _triage(world, NEEDS)
    assert told == 1 and len(asked) == 1 and "e o prazo?" in asked[0] and "Bia" not in asked[0]
    assert "Quer saber o prazo" in world.told[-1]["body"] and world.sent == []
    draft = whatsapp_agents.draft_of(world.session, "pessoal", ANA)
    assert draft.text == NEEDS["resposta"] and draft.author == "triagem"
    assert _triage(world, NEEDS) == (0, [])  # a mesma mensagem não avisa duas vezes

    # Ele respondeu pelo celular: o rascunho perde o sentido.
    mine = _record("a2", "amanhã", mine=True, at=datetime.now(UTC) + timedelta(seconds=30))
    whatsapp.ingest(world.session, "pessoal", [mine])
    assert _triage(world, NEEDS) == (0, [])
    assert whatsapp_agents.draft_of(world.session, "pessoal", ANA) is None

    late = datetime.now(UTC) + timedelta(seconds=60)
    whatsapp.ingest(world.session, "pessoal", [_record("a3", "valeu!", at=late)])
    assert _triage(world, {"precisa": False, "resumo": "", "resposta": ""})[0] == 0
    assert whatsapp_agents.draft_of(world.session, "pessoal", ANA) is None


def test_triage_retries_then_moves_on_and_respects_the_hourly_limit(world):
    world.owner("agentes", on=True)
    whatsapp.ingest(world.session, "pessoal", [_record("a1", "oi?")])
    asked = [len(_triage(world, None)[1]) for _ in range(5)]
    assert asked == [1, 1, 1, 0, 0]
    later = datetime.now(UTC) + timedelta(seconds=30)
    whatsapp.ingest(world.session, "pessoal", [_record("a2", "e aí?", at=later)])
    assert _triage(world, NEEDS, pace=whatsapp_agents.Pace(limit=0))[0] == 0
    assert whatsapp_agents.draft_of(world.session, "pessoal", ANA)  # continua na tela
    clock = [0.0]
    pace = whatsapp_agents.Pace(limit=2, clock=lambda: clock[0])
    assert [pace.take() for _ in range(3)] == [True, True, False]
    clock[0] = 3601
    assert pace.take()


def test_the_judge_needs_a_paid_key_and_has_no_tools(world):
    assert whatsapp_agents.gemini_judge({"key": "k"}) is None
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        raw = json.dumps(NEEDS)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": raw}]}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    judge = whatsapp_agents.gemini_judge({"key": "k", "paid": True}, client)
    assert judge("oi") == NEEDS and "tools" not in seen[0]


def test_group_messages_keep_who_wrote(world):
    whatsapp.ingest(world.session, "pessoal", [_record("g1", "bom dia", jid=TEAM, name="Bia")])
    whatsapp_agents.set_access(world.session, "pessoal", TEAM, True)
    assert "Bia: bom dia" in whatsapp_agents.read_text(world.session, TEAM)


def test_notify_tool_and_translation(world, monkeypatch, tmp_path):
    assert world.agent("notify", title="Preciso de você", text="Qual opção?").json()["ok"]
    assert world.told[-1] == {
        "kind": "agente",
        "title": "Preciso de você",
        "body": "Qual opção?",
        "url": "/ia#c1",
    }
    asked = {}

    def ask_app(area, action, mapping, args, port, state_dir):
        asked.update(area=area, action=action, params={mapping[k]: v for k, v in args.items()})
        return {"texto": "ok"}

    monkeypatch.setattr(whatsapp_tools, "ask_app", ask_app)
    monkeypatch.setenv("GESTAO_AGENT", "claude")
    args = {"conversa": "Ana", "texto": "oi", "motivo": "x"}
    assert whatsapp_tools.call("whatsapp_responder", args, 8400, tmp_path) == "ok"
    assert asked == {
        "area": "whatsapp/agentes",
        "action": "propose",
        "params": {"name": "Ana", "text": "oi", "why": "x", "author": "claude"},
    }
