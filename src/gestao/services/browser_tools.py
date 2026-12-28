"""Ferramentas `navegador_*` do servidor MCP: o agente usa o navegador do usuário pela
extensão Tzolkin Agentes. O servidor MCP é outro processo; ele fala com o app por HTTP
local, com o segredo que só existe num arquivo desta máquina."""

import os
from pathlib import Path
from typing import Any

import httpx

from gestao.services.browser_bridge import CALL_SECONDS, Bridge


class BrowserError(ValueError):
    """Vai para o agente como erro da ferramenta."""


_TAB = {"type": "integer", "description": "Número da aba, como veio de navegador_abas."}
# O usuário vê o seu cursor (Claude laranja, Antigravity azul) e este texto ao lado dele.
_THOUGHT = {
    "type": "string",
    "description": "O que você vai fazer e por quê, em poucas palavras (ex.: “abrir o "
    "relatório de março”). Aparece ao lado do seu cursor para o usuário acompanhar.",
}
_TARGET = {
    "type": "string",
    "description": "Sem a ref: o texto do botão, link ou campo (o mais curto que contém "
    "esse texto é o escolhido).",
}


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict:
    props = {**props, "intencao": _THOUGHT} if name not in ("abas", "fechar") else props
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": f"navegador_{name}", "description": description, "inputSchema": schema}


TOOLS: list[dict[str, Any]] = [
    _tool(
        "abas",
        "Navegador do usuário (extensão Tzolkin Agentes): lista as abas que você pode usar: "
        "as suas, as do outro agente (dá para analisar juntos na mesma aba) e as que o "
        "usuário compartilhou. Você não vê as outras abas dele. Cada agente abre as abas no "
        "próprio grupo; prefira a sua aba e use a do outro só para trabalhar junto.",
        {},
        [],
    ),
    _tool(
        "abrir",
        "Abre um endereço numa aba nova do navegador do usuário (no seu grupo de abas) e "
        "devolve os elementos da página. Em site novo o usuário recebe um pedido de "
        "aprovação; se ele negar, não insista. Use para páginas que precisam do login dele "
        "ou de um navegador de verdade.",
        {"url": {"type": "string"}},
        ["url"],
    ),
    _tool(
        "ir",
        "Leva uma aba sua a outro endereço.",
        {"aba": _TAB, "url": {"type": "string"}},
        ["aba", "url"],
    ),
    _tool(
        "ler",
        "Lê uma aba. modo “texto” devolve o texto da página; modo “elementos” lista links, "
        "botões e campos, cada um com um número (ref) para usar em navegador_clicar e "
        "navegador_digitar. Leia os elementos de novo depois que a página mudar.",
        {
            "aba": _TAB,
            "modo": {"type": "string", "enum": ["texto", "elementos"], "default": "texto"},
        },
        ["aba"],
    ),
    _tool(
        "clicar",
        "Clica num elemento pela ref (da última resposta) ou pelo texto (alvo). A resposta "
        "já traz os elementos da página depois do clique: não precisa ler de novo. Antes de "
        "clicar em algo sem volta (enviar, comprar, apagar, publicar), confirme com o usuário.",
        {"aba": _TAB, "ref": {"type": "integer"}, "alvo": _TARGET},
        ["aba"],
    ),
    _tool(
        "digitar",
        "Preenche um campo pela ref ou pelo texto dele (alvo): texto, lista de opções ou "
        "caixa de marcar (“sim”/“não”). enviar=true aperta Enter depois. A resposta já traz "
        "os elementos da página. Campos de senha, cartão e código de verificação são "
        "recusados: peça ao usuário para preencher.",
        {
            "aba": _TAB,
            "ref": {"type": "integer"},
            "alvo": _TARGET,
            "texto": {"type": "string"},
            "enviar": {"type": "boolean", "default": False},
        },
        ["aba", "texto"],
    ),
    _tool(
        "tecla",
        "Aperta uma tecla no elemento em foco: enter, esc, tab, espaco, cima, baixo, "
        "esquerda, direita ou apagar.",
        {"aba": _TAB, "tecla": {"type": "string"}},
        ["aba", "tecla"],
    ),
    _tool(
        "rolar",
        "Rola a página: baixo, cima, topo ou fim.",
        {"aba": _TAB, "direcao": {"type": "string", "default": "baixo"}},
        ["aba"],
    ),
    _tool(
        "captura",
        "Tira uma foto do que a aba mostra e devolve o caminho do arquivo PNG; abra o "
        "arquivo para ver. Traz a aba para a frente.",
        {"aba": _TAB},
        ["aba"],
    ),
    _tool("fechar", "Fecha uma aba sua.", {"aba": _TAB}, ["aba"]),
]
NAMES = {tool["name"] for tool in TOOLS}

# nome da ferramenta -> (ação da extensão, de-para dos argumentos)
_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "navegador_abas": ("tabs", {}),
    "navegador_abrir": ("open", {"url": "url", "intencao": "thought"}),
    "navegador_ir": ("navigate", {"aba": "tab", "url": "url", "intencao": "thought"}),
    "navegador_ler": ("read", {"aba": "tab", "modo": "mode", "intencao": "thought"}),
    "navegador_clicar": (
        "click",
        {"aba": "tab", "ref": "ref", "alvo": "target", "intencao": "thought"},
    ),
    "navegador_digitar": (
        "type",
        {
            "aba": "tab",
            "ref": "ref",
            "alvo": "target",
            "texto": "text",
            "enviar": "submit",
            "intencao": "thought",
        },
    ),
    "navegador_tecla": ("key", {"aba": "tab", "tecla": "key", "intencao": "thought"}),
    "navegador_rolar": ("scroll", {"aba": "tab", "direcao": "direction", "intencao": "thought"}),
    "navegador_captura": ("screenshot", {"aba": "tab", "intencao": "thought"}),
    "navegador_fechar": ("close", {"aba": "tab"}),
}


def _text(data: Any) -> str:
    """O que a extensão devolveu, em texto corrido para o agente."""
    if not isinstance(data, dict):
        return str(data)
    lines: list[str] = []
    if data.get("feito"):
        lines.append(str(data["feito"]))
    head = [f"aba {data['aba']}"] if data.get("aba") else []
    head += [str(data[key]) for key in ("titulo", "url") if data.get(key)]
    if head:
        lines.append(" | ".join(head))
    if data.get("path"):
        lines.append(f"Captura salva em: {data['path']}")
    if "abas" in data:
        tabs = data["abas"]
        lines += [
            f"aba {t['aba']} ({t.get('dono', '')}): {t.get('titulo', '')} | {t.get('url', '')}"
            for t in tabs
        ]
        if not tabs:
            lines.append("Nenhuma aba sua aberta. Use navegador_abrir.")
    if "elementos" in data:
        for item in data["elementos"]:
            value = f" = {item['valor']}" if item.get("valor") else ""
            away = " (fora da tela)" if item.get("fora") else ""
            lines.append(f"[{item['ref']}] {item['tipo']}: {item.get('nome', '')}{value}{away}")
        if not data["elementos"]:
            lines.append("Nenhum elemento clicável visível.")
    if data.get("texto"):
        lines += ["", str(data["texto"])]
        if data.get("cortado"):
            lines.append("(texto cortado; role a página ou leia os elementos)")
    return "\n".join(lines) or "Feito."


def ask_app(
    area: str,
    action: str,
    mapping: dict[str, str],
    args: dict[str, Any],
    port: int,
    state_dir: Path,
    timeout: float = CALL_SECONDS + 15,
) -> Any:
    """Manda um pedido ao app aberto (área `browser` ou `computer`) e devolve o resultado."""
    unknown = set(args) - set(mapping)
    if unknown:
        raise BrowserError(f"Argumento desconhecido: {', '.join(sorted(unknown))}.")
    params = {mapping[key]: value for key, value in args.items()}
    try:
        response = httpx.post(
            f"http://127.0.0.1:{port}/api/{area}/call",
            json={
                "action": action,
                "params": params,
                "chat": os.environ.get("GESTAO_CHAT_ID", ""),
            },
            headers={"x-gestao-token": Bridge(state_dir).token()},
            timeout=timeout,
            trust_env=False,
        )
    except httpx.HTTPError as error:
        raise BrowserError(
            "Não consegui falar com o app da Gestão. Esta ferramenta só funciona com o app aberto."
        ) from error
    if response.status_code != 200:
        raise BrowserError(f"O app recusou o pedido ({response.status_code}).")
    body = response.json()
    if not body.get("ok"):
        raise BrowserError(str(body.get("error") or "A ação falhou."))
    return body.get("data")


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    action, mapping = _ACTIONS[name]
    if name in ("navegador_clicar", "navegador_digitar") and not (
        args.get("ref") or args.get("alvo")
    ):
        raise BrowserError("Diga a ref do elemento ou o texto dele (alvo).")
    # Quem pede: a extensão usa o cursor, a cor e o grupo de abas de cada agente.
    agent = os.environ.get("GESTAO_AGENT", "claude")
    return _text(
        ask_app(
            "browser",
            action,
            {**mapping, "agente": "agent"},
            {**args, "agente": agent},
            port,
            state_dir,
        )
    )
