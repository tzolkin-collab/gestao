"""Ferramentas `computador_*` do servidor MCP: o agente vê a tela e usa mouse, teclado e
janelas deste computador. Quem executa é o app aberto, que aplica a chave geral e a
aprovação por aplicativo."""

import base64
import re
from pathlib import Path
from typing import Any

from gestao.services.browser_tools import BrowserError, ask_app
from gestao.services.desktop import MAX_STEPS

_XY = {
    "x": {"type": "number", "description": "Pixels a partir da esquerda da última captura."},
    "y": {"type": "number", "description": "Pixels a partir do topo da última captura."},
}


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": f"computador_{name}", "description": description, "inputSchema": schema}


_STEP_NAMES = ("clicar", "digitar", "tecla", "rolar", "mover", "focar", "abrir", "esperar")

TOOLS: list[dict[str, Any]] = [
    _tool(
        "captura",
        "Computador do usuário: tira uma foto da tela inteira. A imagem vem na resposta, com "
        "o tamanho e a janela em foco (se não aparecer, abra o arquivo). Os cliques usam os "
        "pixels desta imagem. Depois de clicar, digitar ou abrir, a tela nova já volta na "
        "resposta: não peça outra captura à toa. Só funciona com o controle do computador "
        "ligado pelo usuário. Para "
        "sites, prefira navegador_*; para arquivos e comandos, o terminal. Com mais de um "
        "monitor, vem o da janela em foco; `tela` escolhe outro (1 é o da esquerda).",
        {"tela": {"type": "integer", "minimum": 1}},
        [],
    ),
    _tool(
        "gravar",
        "Computador do usuário: grava a tela por alguns segundos (2 a 30, padrão 8) e devolve "
        "o vídeo MP4 e um mosaico PNG com 9 quadros espalhados pela gravação, lado a lado, "
        "em ordem (da esquerda para a direita, de cima para baixo). Abra o mosaico para ver "
        "o que mudou ao longo do tempo: é assim que se analisa uma animação, um bug que pisca "
        "ou um passo a passo. O vídeo e o mosaico aparecem no wallpaper para o usuário. Use "
        "para o que acontece no tempo; para a tela parada, a captura basta.",
        {
            "segundos": {"type": "integer", "minimum": 2, "maximum": 30},
            "tela": {"type": "integer", "minimum": 1},
        },
        [],
    ),
    _tool(
        "gravacao",
        "Computador do usuário: grava a tela por mais tempo (até 15 minutos), em segundo "
        "plano, para um vídeo de onboarding ou passo a passo narrado. `acao`: iniciar (na "
        "tela onde o trabalho vai acontecer), marcar (logo ANTES de cada passo, com `texto` "
        "= a frase que o narrador diz nesse passo, em português falado, curta) e parar. "
        "Enquanto grava, use navegador_* e computador_* normalmente: o vídeo mostra tudo. "
        "Ao parar, devolve a gravação crua, um mosaico dos quadros e, se houve marcas, o "
        "vídeo pronto: cada passo com a narração na voz local e a legenda, com a espera "
        "acelerada. Página que pede login: pare e peça ao usuário para entrar; nunca digite "
        "senha. Antes de gravar, deixe a tela no ponto de partida.",
        {
            "acao": {"type": "string", "enum": ["iniciar", "marcar", "parar"]},
            "texto": {"type": "string"},
            "tela": {"type": "integer", "minimum": 1},
        },
        ["acao"],
    ),
    _tool("janelas", "Lista as janelas abertas (título e programa) e a que está em foco.", {}, []),
    _tool(
        "focar",
        "Traz uma janela para a frente, por parte do título ou pelo nome do programa "
        "(ex.: “notepad.exe”). Em programa novo o usuário recebe um pedido de aprovação.",
        {"janela": {"type": "string"}},
        ["janela"],
    ),
    _tool(
        "abrir",
        "Abre um programa, arquivo ou pasta, como o Executar do Windows (ex.: “notepad”, "
        "“calc”, um caminho). Pede aprovação do usuário em programa novo.",
        {"app": {"type": "string"}},
        ["app"],
    ),
    _tool(
        "clicar",
        "Clica num ponto da última tela que você viu; a tela de depois volta na resposta. "
        "Antes de algo sem volta (enviar, comprar, apagar), confirme com o usuário.",
        {
            **_XY,
            "botao": {"type": "string", "enum": ["esquerdo", "direito"], "default": "esquerdo"},
            "duplo": {"type": "boolean", "default": False},
        },
        ["x", "y"],
    ),
    _tool(
        "apontar",
        "Mostra ao usuário onde clicar, sem clicar por ele: contorna um lugar da tela e põe "
        "uma frase curta ao lado. É assim que se ensina um programa. Tire uma captura antes: "
        "`x` e `y` são o meio do botão nos pixels dela; `largura` e `altura`, o tamanho dele. "
        "Com `esperar`, só volta quando ele clicar lá (ou no fim de `segundos`): use num "
        "passo a passo, um destaque por passo.",
        {
            **_XY,
            "texto": {"type": "string", "description": "O que fazer ali, em até 160 letras."},
            "largura": {"type": "number", "minimum": 0},
            "altura": {"type": "number", "minimum": 0},
            "segundos": {"type": "number", "minimum": 2, "maximum": 40, "default": 8},
            "esperar": {"type": "boolean", "default": False},
        },
        ["x", "y", "texto"],
    ),
    _tool(
        "passos",
        f"Faz até {MAX_STEPS} ações seguidas num pedido só e devolve a tela do fim: muito mais "
        "rápido que uma por vez. Use sempre que já souber a sequência (clicar no campo, "
        "digitar, apertar enter). Cada passo tem `acao` e os mesmos argumentos da ferramenta "
        "dela; `esperar` usa `segundos`. Para no primeiro passo que não der, inclusive se o "
        "lugar do clique mudou desde a última tela: aí você vê onde parou. Não ponha aqui um "
        "enviar, comprar ou apagar sem o usuário ter confirmado.",
        {
            "passos": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_STEPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "acao": {"type": "string", "enum": list(_STEP_NAMES)},
                        **_XY,
                        "botao": {"type": "string", "enum": ["esquerdo", "direito"]},
                        "duplo": {"type": "boolean"},
                        "texto": {"type": "string"},
                        "tecla": {"type": "string"},
                        "quantidade": {"type": "integer"},
                        "janela": {"type": "string"},
                        "app": {"type": "string"},
                        "segundos": {"type": "number", "minimum": 0.1, "maximum": 5},
                    },
                    "required": ["acao"],
                },
            }
        },
        ["passos"],
    ),
    _tool("mover", "Leva o ponteiro a um ponto, sem clicar.", _XY, ["x", "y"]),
    _tool(
        "rolar",
        "Gira a roda do mouse num ponto: quantidade negativa desce, positiva sobe.",
        {**_XY, "quantidade": {"type": "integer", "default": -3}},
        ["x", "y"],
    ),
    _tool(
        "digitar",
        "Digita um texto na janela em foco (clique no campo antes). Nunca digite senhas, "
        "cartões ou códigos de verificação: peça ao usuário.",
        {"texto": {"type": "string"}},
        ["texto"],
    ),
    _tool(
        "tecla",
        "Aperta uma tecla ou combinação na janela em foco: enter, esc, tab, f5, ctrl+c, "
        "ctrl+shift+s, alt+f4, win+r…",
        {"tecla": {"type": "string"}},
        ["tecla"],
    ),
]
NAMES = {tool["name"] for tool in TOOLS}
_SEES = {
    f"computador_{n}" for n in ("clicar", "digitar", "tecla", "rolar", "focar", "abrir", "passos")
}
_SAVED = re.compile(r"^Captura salva em: (.+\.png)$", re.MULTILINE)

_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "computador_captura": ("screenshot", {"tela": "screen"}),
    "computador_gravar": ("record", {"segundos": "seconds", "tela": "screen"}),
    "computador_gravacao": ("record_long", {"acao": "action", "texto": "text", "tela": "screen"}),
    "computador_janelas": ("windows", {}),
    "computador_focar": ("focus", {"janela": "window"}),
    "computador_abrir": ("open", {"app": "app"}),
    "computador_clicar": ("click", {"x": "x", "y": "y", "botao": "button", "duplo": "double"}),
    "computador_apontar": (
        "point",
        {
            "x": "x",
            "y": "y",
            "texto": "text",
            "largura": "width",
            "altura": "height",
            "segundos": "seconds",
            "esperar": "wait",
        },
    ),
    "computador_passos": ("steps", {"passos": "steps"}),
    "computador_mover": ("move", {"x": "x", "y": "y"}),
    "computador_rolar": ("scroll", {"x": "x", "y": "y", "quantidade": "amount"}),
    "computador_digitar": ("type", {"texto": "text"}),
    "computador_tecla": ("key", {"tecla": "key"}),
}


def _text(data: dict[str, Any]) -> str:
    lines: list[str] = []
    if data.get("feito"):
        lines.append(str(data["feito"]))
    if data.get("path"):
        lines.append(f"Captura salva em: {data['path']}")
        lines.append(
            f"Tamanho: {data['largura']} x {data['altura']} pixels (use estes pixels nos cliques)."
        )
        lines.append(f"Tela {data.get('tela', 1)} de {data.get('telas', 1)}.")
    if data.get("video"):
        lines.append(f"Gravação de {data.get('segundos')} s salva em: {data['video']}")
        lines.append(
            f"Mosaico com {data.get('quadros')} quadros, em ordem, em: {data['mosaico']} "
            "(abra para ver)."
        )
    if data.get("narrado"):
        lines.append(
            f"Vídeo narrado ({data.get('passos')} passos, {data.get('narrado_segundos')} s) "
            f"em: {data['narrado']}"
        )
    if data.get("aviso"):
        lines.append(str(data["aviso"]))
    for window in data.get("janelas", []):
        lines.append(f"- {window['titulo']} ({window['app'] or 'sistema'})")
    if data.get("janela") or data.get("app"):
        lines.append(f"Em foco: {data.get('janela') or '(sem título)'} ({data.get('app') or '?'})")
    return "\n".join(lines) or "Feito."


def _step(step: dict[str, Any]) -> dict[str, Any]:
    """Um passo com os nomes das ferramentas vira a ação do Desktop."""
    kind = str(step.get("acao", ""))
    rest = {key: value for key, value in step.items() if key != "acao"}
    if kind == "esperar":
        action, mapping = "wait", {"segundos": "seconds"}
    elif kind in _STEP_NAMES:
        action, mapping = _ACTIONS[f"computador_{kind}"]
    else:
        raise BrowserError(f"Passo desconhecido: “{kind}”.")
    if odd := set(rest) - set(mapping):
        raise BrowserError(f"O passo {kind} não usa {', '.join(sorted(odd))}.")
    return {"action": action, "params": {mapping[key]: value for key, value in rest.items()}}


def pictures(text: str) -> list[dict[str, str]]:
    """A captura citada numa resposta destas ferramentas, como imagem do MCP: o agente vê a
    tela sem precisar abrir o arquivo (uma ida a menos ao modelo em cada passo)."""
    from gestao.services.pc_mirror import jpeg

    found = _SAVED.search(text)
    if not found:
        return []
    try:
        data, kind = jpeg(Path(found.group(1)).read_bytes(), 80)
    except OSError:
        return []
    return [{"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": kind}]


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    if name == "computador_passos":
        args = {"passos": [_step(step) for step in args.get("passos") or []]}
    action, mapping = _ACTIONS[name]
    if name in _SEES:  # a tela de depois volta na resposta, sem outro pedido
        args, mapping = {**args, "ver": True}, {**mapping, "ver": "see"}
    # Gravar e montar o vídeo levam mais que um clique: até a gravação e a montagem.
    wait = 900 if name in ("computador_gravar", "computador_gravacao") else None
    extra = {"timeout": wait} if wait else {}
    return _text(ask_app("computer", action, mapping, args, port, state_dir, **extra) or {})
