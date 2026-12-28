"""Ferramenta `projeto_escolher` do servidor MCP: o agente liga a sessão ao projeto do
pedido. Quem grava é o app aberto (a sessão é dele)."""

import os
from pathlib import Path
from typing import Any

from gestao.services.browser_tools import ask_app

TOOLS: list[dict[str, Any]] = [
    {
        "name": "projeto_escolher",
        "description": "Liga esta sessão a um projeto (o mesmo de Gestão › Projetos). Sem "
        "`projeto`, lista os projetos com as pastas de cada um, para você ver se o pedido é "
        "de algum. Use no começo de uma sessão sem projeto quando o pedido for claramente "
        "de um projeto: a sessão passa a usar as notas e as pastas dele, e a pasta em que a "
        "sessão já está vira uma pasta do projeto. Numa sessão que já tem outro projeto e "
        "já conversou, não troca: sugira ao usuário.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "projeto": {"type": "string", "description": "Nome ou id do projeto."},
            },
        },
    }
]
NAMES = {tool["name"] for tool in TOOLS}


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    chat = os.environ.get("GESTAO_CHAT_ID", "")
    data = ask_app(
        "ai/projects",
        "pick",
        {"projeto": "project", "chat": "chat"},
        {**args, "chat": chat},
        port,
        state_dir,
    )
    return data["texto"]
