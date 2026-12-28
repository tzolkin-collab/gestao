"""As IAs cadastradas: outra conta, modelo por chave e programa de outra empresa."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from gestao import chat_port
from gestao.services import agent_engines, agents, my_ais

TOKEN = "sk-ant-oat01-segredo-da-outra-conta-9XyZ"  # fiscal: ok


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    # A ficha tem testes próprios (test_ai_sheet.py): aqui ninguém pergunta nada ao serviço.
    monkeypatch.setattr(my_ais.ai_sheet, "look_up", lambda item: {})
    yield
    agent_engines.set_extras({}, {})


@pytest.fixture
def approve(monkeypatch):
    monkeypatch.setattr(my_ais, "try_out", lambda agent: (True, "respondeu"))


class _Model(BaseHTTPRequestHandler):
    """Um serviço no formato da OpenAI. Responde o que `script` mandar, em ordem."""

    script: list = []
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.seen.append({"path": self.path, "auth": self.headers.get("authorization"), **body})
        status, answer = self.script.pop(0)
        stream = isinstance(answer, list)
        self.send_response(status)
        self.send_header("content-type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        if stream:
            for delta in answer:
                chunk = json.dumps({"choices": [{"delta": delta}]})
                self.wfile.write(f"data: {chunk}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.wfile.write(json.dumps(answer).encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def model():
    _Model.script, _Model.seen = [], []
    server = HTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


def _add(client, **data):
    return client.post("/api/integrations/ias", json=data)


def test_account_key_stays_out_of_screens_and_command_line(client, approve):
    done = _add(client, kind="conta", label="Claude da empresa", key=TOKEN)
    assert done.status_code == 200 and TOKEN not in done.text
    page = client.get("/integracoes?aba=ia").text
    assert "Claude da empresa" in page and "9XyZ" in page and TOKEN not in page
    assert "Claude da empresa" in client.get("/ia").text

    agent = agent_engines.EXTRAS[done.json()["id"]]
    argv, _ = agent.argv("oi", agent.flags({"mode": "auto"}, []))
    assert TOKEN not in " ".join(argv) and TOKEN not in repr(agent)


def test_other_credentials_never_reach_an_extra_account(client, approve, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chave-da-conta-principal")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://outro.test")
    key = _add(client, kind="conta", label="Dois", key=TOKEN).json()["id"]
    env = agent_engines.EXTRAS[key].environment()
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN
    assert not [k for k in env if k.startswith("ANTHROPIC_")]
    # E a conta principal não recebe nada da outra.
    main = agents.build_agents(client.app.state.settings)["claude"]
    assert TOKEN not in str(main.environment())


def test_second_account_can_pair_and_the_built_ins_stay(client, approve):
    settings = client.app.state.settings
    key = _add(client, kind="conta", label="Dois", key=TOKEN).json()["id"]
    assert [a.key for a in agents.pick_agents(agents.build_agents(settings), ["claude", key])] == [
        "claude",
        key,
    ]
    assert set(agents.build_agents(settings)) == {"claude", "antigravity"}


def test_forgetting_erases_the_key_and_keeps_the_name(client, approve):
    from gestao.models import Credential

    key = _add(client, kind="conta", label="Antiga", key=TOKEN).json()["id"]
    assert client.post(f"/api/integrations/ias/{key}/forget").status_code == 200
    with client.app.state.db.session() as session:
        assert TOKEN not in str(session.get(Credential, "ias").data)
    assert agent_engines.EXTRAS == {}
    assert agent_engines.agent_label(key) == "Antiga"
    assert client.post(f"/api/integrations/ias/{key}/forget").status_code == 404


def test_registered_ais_come_back_when_the_app_opens(client, approve):
    key = _add(client, kind="conta", label="Dois", key=TOKEN).json()["id"]
    agent_engines.set_extras({}, {})
    with client.app.state.db.session() as session:
        my_ais.load(session, client.app.state.settings)
    assert key in agent_engines.EXTRAS


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({"kind": "conta", "key": "sk-ant-api03-x"}, "setup-token"),
        ({"kind": "api", "service": "openai", "model": "m"}, "Cole a chave"),
        ({"kind": "api", "service": "outro", "form": "openai", "model": "m", "key": "k",
          "url": "http://exemplo.com/v1"}, "https://"),
        ({"kind": "api", "service": "outro", "form": "openai", "model": "m", "key": "k",
          "url": "https://u:s@exemplo.com"}, "campo próprio"),
        ({"kind": "programa", "command": ""}, "comando"),
        ({"kind": "nada"}, "tipo"),
    ],
)  # fmt: skip
def test_bad_registrations_are_explained(client, data, why):
    answer = _add(client, **data)
    assert answer.status_code == 422 and why in answer.json()["detail"]


def test_program_that_opens_by_cmd_cannot_take_the_text_as_argument(client, monkeypatch):
    monkeypatch.setattr(my_ais.shutil, "which", lambda name: r"C:\npm\codex.CMD")
    answer = _add(client, kind="programa", command="codex exec {prompt}")
    assert answer.status_code == 422 and ".cmd" in answer.json()["detail"]


def test_failed_check_is_not_saved(client, model):
    _Model.script = [(401, {"error": {"message": "invalid key"}})]
    answer = _add(
        client, kind="api", service="outro", form="openai", url=model, model="m1", key="k-1"
    )
    assert answer.status_code == 422 and "recusou a chave" in answer.json()["detail"]
    assert "k-1" not in answer.text and agent_engines.EXTRAS == {}


def test_any_address_answers_in_the_chat(client, model):
    """Do cadastro à conversa, com o programa de verdade entre os dois."""
    _Model.script = [
        (200, [{"content": "ok"}]),
        (200, [{"content": "Olá, "}, {"content": "Usuário"}]),
    ]
    done = _add(
        client, kind="api", service="outro", form="openai", url=model, model="m1", key="k-1"
    )
    assert done.status_code == 200, done.text
    key = done.json()["id"]
    chat = client.post("/api/ai/chats", json={}).json()["id"]
    turn = client.post(f"/api/ai/chats/{chat}/messages", json={"text": "oi", "agents": [key]})
    assert turn.status_code == 200
    messages = client.get(f"/api/ai/chats/{chat}").json()["messages"]
    assert messages[-1]["role"] == key and "Olá, Usuário" in messages[-1]["text"]
    sent = _Model.seen[-1]
    assert sent["path"] == "/v1/chat/completions" and sent["auth"] == "Bearer k-1"
    assert {"criar", "buscar"} <= {t["function"]["name"] for t in sent["tools"]}
    assert _Model.seen[0].get("tools") is None  # o teste não manda ferramentas


# -- a porta ----------------------------------------------------------------------------


def _converse(url, kit, run=lambda name, args: "feito"):
    events = []
    chat_port.converse("oi", url=url, model="m", key="", kit=kit, run=run, emit=events.append)
    return events


def _kit(*names):
    return [{"type": "function", "function": {"name": n, "parameters": {}}} for n in names]


def _call(name, arguments):
    half = len(arguments) // 2
    return [
        {
            "tool_calls": [
                {"index": 0, "id": "c1", "function": {"name": name, "arguments": arguments[:half]}}
            ]
        },
        {"tool_calls": [{"index": 0, "function": {"arguments": arguments[half:]}}]},
    ]


def test_port_runs_a_tool_and_gives_the_result_back(model):
    _Model.script = [(200, _call("buscar", '{"texto": "nota"}')), (200, [{"content": "Achei."}])]
    ran = []
    _converse(model, _kit("buscar"), lambda name, args: ran.append((name, args)) or "uma nota")
    assert ran == [("buscar", {"texto": "nota"})]
    assert _Model.seen[-1]["messages"][-1] == {
        "role": "tool", "tool_call_id": "c1", "content": "uma nota",
    }  # fmt: skip


def test_port_refuses_tools_outside_the_kit(model):
    _Model.script = [(200, _call("desfazer", "{}")), (200, [{"content": "Ok."}])]
    ran = []
    _converse(model, _kit("buscar"), lambda name, args: ran.append(name) or "")
    assert ran == [] and "não existe" in _Model.seen[-1]["messages"][-1]["content"]


def test_port_talks_without_tools_when_the_model_has_none(model):
    refused = {"error": {"message": "m does not support tools"}}
    _Model.script = [(400, refused), (200, [{"content": "Oi."}])]
    events = _converse(model, _kit("buscar"))
    assert "tools" not in _Model.seen[-1]
    assert "Oi." in json.dumps(events)


def test_plan_mode_only_reads():
    names = {t["function"]["name"] for t in chat_port.tools(read_only=True)}
    assert "buscar" in names and not names & {"criar", "editar", "concluir"}
    port = agent_engines.Agent(
        "ia-1", "X", f'"{sys.executable}" -m gestao.chat_port', motor="porta"
    )
    assert port.flags({"mode": "plan"}, []) == ["--so-leitura"]
    assert port.flags({"mode": "auto"}, []) == []
