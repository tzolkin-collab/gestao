"""Revisão guiada, como no chat do Claude: a lista de etapas que o agente mantém e a caixa
de próximo passo (bloco ```proximo) no fim do turno."""

import json

import pytest

from gestao.mcp_server import Gestao, all_tools, handle
from gestao.services import agent_prompts, agents, mesa
from gestao.services.agent_stream import Reader


def _tool(name: str, data: dict) -> str:
    return (
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [{"type": "tool_use", "id": "t1", "name": name, "input": data}]
                },
            }
        )
        + "\n"
    )


def test_claude_todowrite_becomes_the_task_list():
    reader = Reader()
    todos = [
        {"content": "Ler o código", "status": "completed", "activeForm": "Lendo o código"},
        {"content": "Corrigir a busca", "status": "in_progress", "activeForm": "Corrigindo"},
        {"content": "Testar", "status": "pending", "activeForm": "Testando"},
    ]
    reader.feed(_tool("TodoWrite", {"todos": todos}))
    assert reader.steps[0]["plan"] == [
        {"texto": "Ler o código", "estado": "feito"},
        {"texto": "Corrigir a busca", "estado": "andamento", "agora": "Corrigindo"},
        {"texto": "Testar", "estado": "pendente"},
    ]


def test_gestao_plano_tool_becomes_the_task_list():
    items = [{"texto": "Medir", "estado": "feito"}, {"texto": "Trocar", "estado": "andamento"}]
    direct = Reader()
    direct.feed(_tool("mcp__gestao__plano", {"itens": items}))
    assert [i["estado"] for i in direct.steps[0]["plan"]] == ["feito", "andamento"]

    # O Antigravity chama as ferramentas do MCP por call_mcp_tool, com os argumentos em texto.
    antigravity = Reader()
    args = {"ServerName": "gestao", "ToolName": "plano", "Arguments": json.dumps({"itens": items})}
    antigravity.feed(_tool("call_mcp_tool", args))
    assert antigravity.steps[0]["plan"][1] == {"texto": "Trocar", "estado": "andamento"}

    other = Reader()
    other.feed(_tool("Bash", {"command": "ls", "todos": items}))
    assert "plan" not in other.steps[0]


@pytest.fixture
def gestao(tmp_path):
    from gestao.config import Settings

    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    return Gestao(settings, index_path=tmp_path / "indice.db")


def test_plano_tool_is_offered_and_answers(gestao):
    assert "plano" in {tool["name"] for tool in all_tools()}

    def call(arguments):
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
        message["params"] = {"name": "plano", "arguments": arguments}
        return handle(gestao, message)["result"]

    ok = call({"itens": [{"texto": "A", "estado": "feito"}, {"texto": "B", "estado": "pendente"}]})
    assert not ok["isError"] and "1 de 2" in ok["content"][0]["text"]
    assert call({"itens": []})["isError"]


def test_agents_are_told_to_close_with_the_next_step(tmp_path):
    chat = {"messages": [{"role": "user", "text": "Corrige a busca"}], "options": {}}
    agent = agents.Agent("claude", "Claude Code", "x")
    prompt = agent_prompts._prompt(chat, agent, [], tmp_path, tmp_path)
    assert "```proximo" in prompt and "TodoWrite" in prompt and "plano do MCP" in prompt


def test_duo_parts_and_board_notes_drop_the_next_step_box():
    part = 'Fiz a API.\n\n```proximo\n{"resumo": "x", "pergunta": "Publico?"}\n```\n'
    assert agents.internal_part(part) == "Fiz a API."
    with pytest.raises(ValueError):
        mesa.check_note('```proximo\n{"resumo": "x"}\n```')
