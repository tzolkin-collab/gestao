"""Ferramentas `preview_*` do servidor MCP: o agente sobe e mostra programas na aba
Navegador da sessão, e tira foto para conferir. Quem roda os servidores é o app aberto."""

import os
from pathlib import Path
from typing import Any

from gestao.services.browser_tools import ask_app

_NAME = {"type": "string", "description": "Nome curto da prévia (ex.: site, api). Padrão: app."}


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": f"preview_{name}", "description": description, "inputSchema": schema}


TOOLS: list[dict[str, Any]] = [
    _tool(
        "iniciar",
        "Sobe um programa (servidor de desenvolvimento, site, API) pelo app e mostra na aba "
        "Navegador da sessão, para o usuário ver como numa bancada. O servidor continua de "
        "pé depois da sua resposta, até preview_parar. Espera até 90 s o endereço responder "
        "e devolve o endereço e o começo do log. Use isto em vez de rodar `npm run dev` no "
        "seu terminal (lá ele morre com o turno ou trava a resposta). O comando roda no "
        "PowerShell, na pasta dada. A porta 8400 é do próprio app de gestão: não use. O que "
        "sobe e responde vira receita: da próxima vez passe só o `nome` (veja preview_listar). "
        "Se o .env da pasta apontar para produção (banco remoto, chave live, modo "
        "production), a prévia é recusada: passe em `variaveis` valores locais para as "
        "variáveis citadas, ou peça ao usuário para liberar a pasta. Não contorne subindo "
        "o programa pelo seu terminal.",
        {
            "comando": {
                "type": "string",
                "description": "Ex.: npm run dev, python -m http.server 5500",
            },
            "pasta": {"type": "string", "description": "Pasta do programa. Padrão: a da sessão."},
            "porta": {
                "type": "integer",
                "description": "Porta, se você já sabe (vai em PORT). Sem ela, o app lê do log.",
            },
            "variaveis": {
                "type": "object",
                "description": "Variáveis de ambiente só desta prévia; valem mais que as do "
                ".env (ex.: DATABASE_URL apontando para o banco local).",
                "additionalProperties": {"type": "string"},
            },
            "nome": _NAME,
        },
        [],
    ),
    _tool(
        "abrir",
        "Mostra na aba Navegador um endereço que já está no ar (ex.: um servidor que outro "
        "processo subiu, http://localhost:3000).",
        {"url": {"type": "string"}, "nome": _NAME},
        ["url"],
    ),
    _tool(
        "captura",
        "Tira uma foto da página de uma prévia (ou de um endereço) num navegador sem janela "
        "e devolve o caminho do PNG: abra o arquivo para ver como ficou. Use para conferir "
        "o que você fez antes de dizer que está pronto.",
        {
            "nome": _NAME,
            "url": {"type": "string", "description": "Em vez do nome, um endereço qualquer."},
            "largura": {"type": "integer", "description": "Padrão 1280 (390 para celular)."},
            "altura": {"type": "integer", "description": "Padrão 800."},
        },
        [],
    ),
    _tool(
        "logs",
        "As últimas linhas do que o programa de uma prévia escreveu (erros de build etc.).",
        {"nome": _NAME, "linhas": {"type": "integer", "description": "Padrão 60."}},
        [],
    ),
    _tool(
        "listar",
        "Lista as prévias desta sessão, com endereço e estado, e as receitas salvas de "
        "todas as pastas (comando, pasta, porta).",
        {},
        [],
    ),
    _tool("parar", "Para o programa de uma prévia e tira da aba Navegador.", {"nome": _NAME}, []),
]
NAMES = {tool["name"] for tool in TOOLS}

_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "preview_iniciar": (
        "start",
        {
            "comando": "command",
            "pasta": "cwd",
            "porta": "port",
            "nome": "name",
            "variaveis": "env",
        },
    ),
    "preview_abrir": ("open", {"url": "url", "nome": "name"}),
    "preview_captura": (
        "shot",
        {"nome": "name", "url": "url", "largura": "width", "altura": "height"},
    ),
    "preview_logs": ("logs", {"nome": "name", "linhas": "lines"}),
    "preview_listar": ("list", {}),
    "preview_parar": ("stop", {"nome": "name"}),
}


def _text(action: str, data: Any) -> str:
    if action == "list":
        running = [
            f"{p['name']} | {p['url'] or '(sem endereço)'} | {p['state']}" for p in data["running"]
        ]
        rows = running or ["Nenhuma prévia rodando nesta sessão."]
        if data["recipes"]:
            rows += ["", "Receitas salvas (preview_iniciar só com o nome sobe de novo):"]
            rows += [
                f"{r['name']} | {r['command']} | {r['cwd']}"
                + (f" | porta {r['port']}" if r.get("port") else "")
                + (f" | variáveis: {', '.join(r['env'])}" if r.get("env") else "")
                for r in data["recipes"]
            ]
        return "\n".join(rows)
    if action == "stop":
        return "Prévia parada."
    if action == "logs":
        return data.get("log") or "(o programa ainda não escreveu nada)"
    if action == "shot":
        return f"Foto salva em: {data['path']}\nAbra o arquivo para ver ({data['url']})."
    lines = [f"{data['name']} | {data['url'] or '(sem endereço ainda)'} | {data['state']}"]
    if action == "start":
        if data.get("ready"):
            lines.append("No ar e aberta na aba Navegador do usuário.")
        elif data["state"] == "rodando":
            lines.append(
                "Ainda não respondeu. Veja preview_logs; se o endereço não apareceu no log, "
                "rode de novo com a porta."
            )
        else:
            lines.append("O programa parou. Log:")
        if data.get("log"):
            lines += ["", data["log"]]
    elif action == "open":
        lines.append(
            "Aberta na aba Navegador." if data.get("ready") else "Aberta, mas não respondeu."
        )
    return "\n".join(lines)


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    action, mapping = _ACTIONS[name]
    origin = {"chat": os.environ.get("GESTAO_CHAT_ID", "")}
    known = {**mapping, "chat": "chat"}
    return _text(action, ask_app("ai/previews", action, known, {**args, **origin}, port, state_dir))
