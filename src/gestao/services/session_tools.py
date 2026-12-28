"""Ferramentas `sessao_*` do servidor MCP: o agente abre sessões filhas para dividir o
trabalho, acompanha e recebe os relatórios. Quem roda as sessões é o app aberto."""

import os
from pathlib import Path
from typing import Any

from gestao.services.browser_tools import ask_app

_ID = {"type": "string", "description": "Id da sessão filha, como veio de sessao_listar."}


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": f"sessao_{name}", "description": description, "inputSchema": schema}


TOOLS: list[dict[str, Any]] = [
    _tool(
        "abrir",
        "Abre uma sessão filha que roda em paralelo, na mesma pasta e projeto desta, e "
        "devolve o relatório a você quando terminar (você é chamado de novo sozinho, depois "
        "que todas as filhas acabarem). Use para partes independentes e demoradas: outra "
        "frente de código, uma revisão por outro agente, uma pesquisa. A filha começa sem o "
        "seu contexto: escreva no pedido tudo o que ela precisa (arquivos, objetivo, o que é "
        "estar pronto). Duas filhas não devem mexer nos mesmos arquivos.",
        {
            "titulo": {"type": "string", "description": "Nome curto, aparece na lista."},
            "pedido": {"type": "string", "description": "O trabalho, completo e autocontido."},
            "agente": {
                "type": "string",
                "description": "Quem faz: claude, antigravity ou o nome de outra IA que o "
                "usuário cadastrou. Sem isto, o mesmo agente que abriu.",
            },
            "modelo": {
                "type": "string",
                "description": "Modelo para a filha (ex.: um rápido para tarefa mecânica).",
            },
        },
        ["titulo", "pedido"],
    ),
    _tool("listar", "Lista as sessões filhas desta sessão e o estado de cada uma.", {}, []),
    _tool(
        "ver",
        "Mostra uma sessão filha: estado, o que ela está fazendo agora e a última resposta.",
        {"id": _ID},
        ["id"],
    ),
    _tool(
        "mensagem",
        "Manda uma mensagem de acompanhamento a uma filha que já terminou (correção, "
        "próxima parte). Ela mantém o contexto e roda de novo.",
        {"id": _ID, "texto": {"type": "string"}},
        ["id", "texto"],
    ),
    _tool("parar", "Interrompe uma sessão filha que está rodando.", {"id": _ID}, ["id"]),
    {
        "name": "discussao_pedir",
        "description": "Pede rodadas de discussão com o outro agente depois da sua resposta: "
        "ele revisa o que você fez, aponta brechas e vocês respondem um ao outro até "
        "concordarem, sem esperar o usuário. Se ele não estiver neste turno, entra como "
        "revisor. Use quando uma segunda opinião vale o custo: mudança arriscada, desenho "
        "com escolhas, código que o outro vai continuar. Não use para conversa simples.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rodadas": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3,
                    "description": "Quantas rodadas (1 basta na maioria das vezes).",
                },
                "motivo": {
                    "type": "string",
                    "description": "O que o outro deve revisar ou decidir com você.",
                },
            },
            "required": ["rodadas", "motivo"],
        },
    },
    {
        "name": "claude_pedir",
        "description": "Para o Antigravity: pede ao Claude Code um dado que só os conectores "
        "dele alcançam (Notion, Gmail, Google Drive, Stripe e outros do claude.ai). Ele "
        "busca, só lendo, e devolve o resultado em até 1 minuto e meio. Diga exatamente o "
        "que precisa (qual página, qual período, quais campos).",
        "inputSchema": {
            "type": "object",
            "properties": {"pedido": {"type": "string"}},
            "required": ["pedido"],
        },
    },
    {
        "name": "mesa_escrever",
        "description": "Deixa uma nota na mesa do turno, que o outro agente e o usuário leem "
        "enquanto vocês trabalham ao mesmo tempo. É o único canal entre os agentes nas "
        "conversas da Gestão; fora de um turno, a nota fica guardada e abre o próximo. "
        "Use para se coordenar: o que você pegou "
        "('fico com o backend, não mexa em api/'), o que achou ('a causa é o cache'), uma "
        "pergunta ao outro, ou um aviso que muda o plano. Até 5 linhas e só para o outro "
        "agente: nada dirigido ao usuário (proposta, pergunta, opções), que só lê a "
        "resposta única do turno. Não repita o que vai na resposta final.",
        "inputSchema": {
            "type": "object",
            "properties": {"texto": {"type": "string", "description": "A nota."}},
            "required": ["texto"],
        },
    },
    {
        "name": "mesa_ler",
        "description": "Lê as notas novas da mesa do turno: o que o outro agente escreveu e "
        "recados do usuário enquanto você trabalhava. Leia antes de decidir algo que o outro "
        "possa estar fazendo e antes de escrever a resposta.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]
NAMES = {tool["name"] for tool in TOOLS}

_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "sessao_abrir": (
        "spawn",
        {"titulo": "title", "pedido": "request", "agente": "agent", "modelo": "model"},
    ),
    "sessao_listar": ("list", {}),
    "sessao_ver": ("read", {"id": "id"}),
    "sessao_mensagem": ("message", {"id": "id", "texto": "text"}),
    "sessao_parar": ("stop", {"id": "id"}),
    "discussao_pedir": ("debate", {"rodadas": "rounds", "motivo": "why"}),
    "claude_pedir": ("ask_claude", {"pedido": "request"}),
    "mesa_escrever": ("board_write", {"texto": "text"}),
    "mesa_ler": ("board_read", {}),
}
_STATES = {
    "running": "rodando",
    "done": "terminou",
    "stopped": "interrompida",
    "failed": "falhou",
    "idle": "parada",
}


def _line(item: dict[str, Any]) -> str:
    state = _STATES.get(item.get("state", ""), item.get("state", ""))
    return f"{item['id']} | {item['title']} | {item.get('agent') or '?'} | {state}"


def _text(action: str, data: dict[str, Any]) -> str:
    if action == "list":
        rows = [_line(item) for item in data.get("sessions", [])]
        return "\n".join(rows) or "Esta sessão não tem filhas."
    if action == "debate":
        return (
            f"Combinado: depois da sua resposta, {data['rounds']} rodada(s) de discussão com "
            f"{data['with']}. Termine a sua resposta normalmente."
        )
    if action == "board_write":
        if data.get("later"):
            return (
                "Não há turno rodando agora: o recado ficou guardado na conversa e o outro "
                "agente recebe no começo do próximo turno. Não precisa pedir ao usuário "
                "para repassar."
            )
        return "Nota na mesa. Continue o seu trabalho."
    if action == "board_read":
        return data.get("text") or "Nada novo na mesa."
    if action == "ask_claude":
        return f"Resposta do Claude Code:\n\n{data['answer']}"
    if action == "stop":
        return "Sessão interrompida." if data.get("stopped") else "Ela já não estava rodando."
    lines = [_line(data)]
    if action in ("spawn", "message"):
        lines.append(
            "Rodando em paralelo. O relatório volta para você quando todas as filhas "
            "terminarem; não fique esperando nem consultando em laço."
        )
    if data.get("steps"):
        lines.append("Passos recentes: " + ", ".join(str(s) for s in data["steps"]))
    if data.get("partial"):
        lines += ["", "Escrevendo agora:", str(data["partial"])]
    elif data.get("answer"):
        lines += ["", "Última resposta:", str(data["answer"])]
    return "\n".join(lines)


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    action, mapping = _ACTIONS[name]
    # De qual sessão o pedido veio: o app põe isto no ambiente do CLI que abriu este servidor.
    origin = {
        "chat": os.environ.get("GESTAO_CHAT_ID", ""),
        "by": os.environ.get("GESTAO_AGENT", ""),
    }
    if not origin["chat"]:
        # Fora de uma conversa do gestão não há sessão mãe: sem isto, a lista devolvia todas as
        # conversas soltas como se fossem filhas, e abrir qualquer uma era recusado.
        return (
            "Esta ferramenta só vale dentro de uma conversa do gestão: é ela a sessão de "
            "origem. Aqui não há conversa de origem, então não há filhas, mesa nem outro agente."
        )
    known = {**mapping, "chat": "chat", "by": "by"}
    return _text(action, ask_app("ai/sessions", action, known, {**args, **origin}, port, state_dir))


def board_news(port: int, state_dir: Path) -> str:
    """Notas novas da mesa para quem chamou uma ferramenta: vão junto do resultado. Fora de
    um turno, ou com o app sem responder, não acrescenta nada."""
    chat, by = os.environ.get("GESTAO_CHAT_ID", ""), os.environ.get("GESTAO_AGENT", "")
    if not chat or not by:
        return ""
    try:
        data = ask_app(
            "ai/sessions",
            "board_read",
            {"chat": "chat", "by": "by"},
            {"chat": chat, "by": by},
            port,
            state_dir,
        )
    except Exception:  # noqa: BLE001 — a carona nunca derruba a ferramenta
        return ""
    return str((data or {}).get("delivery") or "")
