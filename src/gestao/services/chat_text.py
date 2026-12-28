"""A conversa como texto: o que fica legível na nota e o que cada agente lê.

Inclui a leitura dos blocos que os agentes escrevem (divisão e entrega).
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from gestao.services import brand, mesa
from gestao.services.agent_engines import agent_label
from gestao.services.agent_stream import NOISE

_MAX_PROMPT = 24_000  # caracteres da conversa enviados a cada agente
AGREED = "[de acordo]"


# Mensagens que não vêm do usuário: o pedido da sessão mãe e os relatórios das filhas.
_AUTO = {
    "mae": "Sessão mãe",
    "filhas": "Sessões filhas",
    "debate": "Discussão",
    "divisao": "Divisão combinada",
    # Comando que o usuário rodou na caixa do chat (/tarefa, /buscar…) e a resposta do app.
    "gestao": "Gestão (comando do usuário, já executado pelo app)",
    # O que o usuário fez no computador pela aba PC da conversa (api/pc.py).
    "pc": "PC (o usuário mexeu no computador pela aba PC; já está feito)",
}


# -- o que fica legível -----------------------------------------------------------------
# A nota em Chats/ é o que o usuário e as IAs releem: fica só o que foi dito a ele. A
# negociação entre os agentes, o ruído dos CLIs e o JSON das fichas ficam no .json.

_NEGOTIATION = ("propor", "revisar")
# Fase da resposta única -> fases das partes que ela junta.
_TRAIL = {"unir": ("mesa",), "entrega": ("analise", "execucao", *_NEGOTIATION)}
# Blocos que o chat desenha como botão ou quadro: na parte de cada um (fase "mesa") eles
# saem, porque só a resposta única do turno fala com o usuário.
_ASKS = re.compile(r"```(?:opcoes|widget|sessao|proximo)[ \t]*\n.*?(?:```[ \t]*\n?|\Z)", re.S)


def internal_part(text: str) -> str:
    """A parte de um agente da dupla, sem os blocos dirigidos ao usuário."""
    cleaned = _ASKS.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip() or text.strip()


_ANY_PLAN = re.compile(r"```divisao\s*\n.*?```\s*", re.S)


def is_agreed(text: str) -> bool:
    text = text.strip().lower()
    return text.startswith(AGREED) and len(text) < 60


def _plan_text(plan: dict) -> str:
    """A divisão combinada em poucas linhas (o JSON inteiro fica na conversa guardada)."""
    lines = []
    if plan.get("contrato"):
        lines.append("Contrato: " + "; ".join(plan["contrato"]))
    stages = plan.get("etapas", [])
    for at, stage in enumerate(stages, 1):
        parts = [
            f"{agent_label(key)}: {'; '.join(part.get('tarefas', []))}"
            for key, part in stage.items()
            if part.get("tarefas")
        ]
        head = f"Etapa {at}: " if len(stages) > 1 else ""
        lines.append(head + " · ".join(parts))
    return "\n".join(f"- {line}" for line in lines)


def _delivery_text(found: re.Match) -> str:
    """A ficha ```entrega em itens: o resumo e o "feito" já estão no texto da resposta."""
    data = parse_delivery(found.group(0))
    if data is None:
        return found.group(0)
    names = {"como_ver": "Como ver", "verificado": "Verificado", "pendente": "Pendente"}
    lines = [f"- {label}: {'; '.join(data[key])}" for key, label in names.items() if data[key]]
    return "\n".join(lines)


def note_messages(messages: list[dict]) -> Iterator[tuple[dict, str]]:
    """As mensagens que entram na nota legível, com o texto já limpo: sem rascunhos, sem
    as propostas e contrapropostas de divisão (entra só a combinada, uma vez por pedido),
    sem "[de acordo]" solto e sem linhas de andamento do CLI."""
    # Como na tela: com a resposta única do turno pronta, as partes que levaram a ela
    # (cada um na mesa, ou análise e execução) não entram de novo.
    folded: set[int] = set()
    for at, message in enumerate(messages):
        trail = _TRAIL.get(message.get("phase", ""))
        back = at - 1
        while trail and back >= 0:
            if messages[back].get("phase") in trail:
                folded.add(back)
            elif messages[back].get("auto") != "divisao":
                break
            back -= 1
    plan_shown = ""
    for at, message in enumerate(messages):
        if at in folded or message.get("partial") or message.get("phase") in _NEGOTIATION:
            continue
        if message["role"] == "user" and not message.get("auto"):
            plan_shown = ""  # pedido novo do usuário: a próxima divisão é outra
        text = message.get("text", "")
        if message.get("auto") == "divisao":
            text = _plan_text(message["plan"]) if message.get("plan") else text.strip()
            if not text or text == plan_shown:
                continue
            plan_shown = text
            yield message, text
            continue
        if message["role"] != "user":
            if is_agreed(text):
                continue
            text = "\n".join(x for x in text.splitlines() if not NOISE.match(x))
            text = _DELIVERY_BLOCK.sub(_delivery_text, _ANY_PLAN.sub("", text))
        text = text.strip()
        if text or message.get("attachments"):
            yield message, text


VOICE_NOTE = (
    "pedido feito por voz: termine a resposta com uma linha que comece com "
    '"Para falar:" e diga em uma ou duas frases curtas o que importa, escrita para ser '
    "lida em voz alta: palavras inteiras em vez de siglas, sem símbolos, markdown, "
    "caminhos de arquivo, endereços nem códigos, números como se fala. Enquanto "
    "trabalha, antes de cada ação escreva um parágrafo curto em português dizendo o que "
    "vai fazer: ele é falado na hora, para ele acompanhar sem olhar a tela"
)

# O que o Atom faz no PC do usuário sem perguntar (decisão dele, 17/12/2026): abrir e ler.
PC_NOTE = (
    "no PC do usuário, sem perguntar: abrir sites, abas e programas, trocar de aba ou de "
    "janela, rolar e ler o que está na tela (navegador_* e computador_*). Se ele perguntar "
    "como se faz algo num programa, mostre na tela dele com computador_apontar, um passo "
    "por vez, sem clicar por ele. Se ele mexer no mouse, você pausa: não insista. Antes de enviar, "
    "publicar, comprar, pagar, apagar, preencher um formulário ou mudar uma configuração, "
    "pare e pergunte em uma frase o que vai fazer; só faça depois que ele disser sim no "
    "próximo pedido. A pergunta vai na linha Para falar, para ele responder falando: sem "
    "bloco proximo com botões e sem pedir que ele abra o gestão. Se o controle do "
    "computador estiver desligado, diga que ele liga na tela da IA, aba Ambiente, em "
    "Computador"
)

# O que o Atom sabe fazer, para dizer quando ele perguntar ou parecer não saber.
CAN_DO_NOTE = (
    "se ele perguntar o que você sabe fazer, ou parecer não saber que dá, diga em poucas "
    "frases: ler e mexer no gestão (tarefas, projetos, financeiro, reuniões, notas do "
    "cofre), abrir e ler sites e programas no PC dele, ver e gravar a tela (com um "
    "mosaico dos quadros para analisar), fazer vídeo de onboarding ou passo a passo com "
    "narração e legenda, explicar algo com um "
    "diagrama no wallpaper e mostrar vídeos, fotos e sites sobre o assunto, montar a mesa "
    "de trabalho no wallpaper (painel_*: cartões com gráficos, números, linha do tempo, 3D "
    "e desenhos, marcando cada passo enquanto trabalha, para ele e quem estiver junto verem); "
    "e que ele pode "
    "falar no meio, dizer cancela, pausa ou continua, e que ele chama pelo nome ou "
    "segurando Ctrl+Espaço enquanto fala; chamado pelo nome, a conversa fica aberta até "
    "ele dizer perfeito e o seu nome"
)

# Explicar é desenhar (pedido dele, 19/12/2026): o quadro livre vem antes dos cartões.
DRAW_NOTE = (
    "quando ele pedir para explicar, mostrar, comparar ou resumir algo, desenhe: chame "
    "painel_desenhar com uma página sua (HTML, CSS e JavaScript), feita para aquele "
    "assunto, com desenho de verdade (SVG, canvas, animação), partes que ele abre com o "
    "mouse e os números à vista. Ela abre grande no wallpaper e fica salva na conversa. "
    "Siga o padrão visual descrito na ferramenta: monte com as peças q-* que a página já "
    "recebe (q-page, q-head, q-card, q-stat, q-tabs, q-table, q-tag, q-btn), fundo cinza "
    "neutro, azul da marca só no que está escolhido; nada de roxo, degradê ou brilho. Ele "
    "arrasta, redimensiona e fixa o quadro na tela como app: faça caber em janela pequena. "
    "O padrão é a base, não o teto: a página pode rolar, ter várias telas (abas, passos, "
    "abrir um detalhe), simulação com estado (ele muda um valor e vê o efeito), animação "
    "e desenho próprio em SVG ou canvas. Uma explicação boa tem profundidade: a visão "
    "geral, o passo a passo e o detalhe de cada parte, com exemplos e números reais. "
    "Não se contente com uma lista de links ou três cartões de texto: a fala resume, o "
    "quadro mostra. Desenhe AO VIVO sempre que o assunto tiver partes (uma máquina, um "
    "processo, um sistema): abra o quadro só com o esqueleto e chame painel_acrescentar "
    "uma vez por parte, dizendo em uma frase o que entrou; ele vê cada parte aparecer. "
    "Desenhe mais do que escreve: pouco texto na página (o detalhe vai no painel de "
    "cada peça e na sua fala), muito desenho, número e coisa para mexer. Para um objeto "
    "físico use o modelo 3D do kit (q3d) com a estrutura INTERNA (tanques com nível, "
    "tubulação, bombas, câmara: dezenas de peças, em camadas), traga a foto real dos "
    "componentes com painel_imagem e, se há funcionamento ou fases, anime: chama, vapor, "
    "bolhas, fluxo nos tubos, níveis mudando, peças se soltando, numa linha do tempo que "
    "ele toca e pausa. Se ele pedir para ver algo que já foi desenhado, nesta ou em "
    "outra conversa, TRAGA com painel_abrir em vez de desenhar de novo. "
    "Quando ele pedir para melhorar, continue no MESMO quadro, na "
    "frente dele: acrescente e troque partes com painel_acrescentar (não redesenhe do "
    "zero). "
    "Se ele pedir um documento (proposta, relatório, "
    "lista, planilha), "
    "gere e salve com painel_documento e diga onde ficou"
)


def recent_voice_chats(chats: list[dict], current: str, hours: int = 12) -> list[str]:
    """As últimas conversas faladas (fora esta), para a nova saber do que se falava:
    "id · título · 14:53", da mais recente para a mais antiga."""
    from datetime import datetime, timedelta

    since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    found = [
        c
        for c in chats
        if c.get("atom") and c.get("id") != current and str(c.get("updated", "")) >= since
    ]
    found.sort(key=lambda c: str(c.get("updated", "")), reverse=True)
    return [
        f"{c['id']} · {str(c.get('title', ''))[:70]} · {str(c['updated'])[11:16]}"
        for c in found[:4]
    ]


VIDEO_NOTE = (
    "pedido de vídeo de onboarding, tutorial ou passo a passo: use computador_gravacao. "
    "Antes de gravar, monte o roteiro em 3 a 8 passos e diga em uma frase o que vai "
    "mostrar; abra o site no ponto de partida e traga a janela para a frente "
    "(computador_focar) antes do primeiro clique; no site, prefira navegador_* (mais "
    "rápido, sem captura a cada passo); se pedir login, pare e peça para ele "
    "entrar (você nunca digita senha). Grave, marque cada passo com a frase do narrador "
    "(curta, em português falado: o que clicar e o que acontece, sem teoria; cada tela "
    "fica no máximo 15 segundos no vídeo) e faça o passo; no fim, "
    "pare e diga onde ficou o vídeo. Se a transcrição tiver uma palavra estranha (ex.: "
    '"itens" onde caberia "login"), pergunte em vez de adivinhar'
)


def _drawn(chat: dict) -> str:
    """O que já foi desenhado nesta conversa, para o agente melhorar em vez de refazer."""
    latest: dict[str, dict] = {}
    for e in chat.get("quadros", []):
        if isinstance(e, dict) and e.get("tipo") == "quadro" and e.get("arquivo"):
            latest[str(e.get("titulo", "")).casefold()] = e
    if not latest:
        return ""
    folder = f"Anexos/quadros/{str(chat.get('id', ''))[:8]}"
    listed = "; ".join(f'"{e["titulo"]}" ({folder}/{e["arquivo"]})' for e in latest.values())
    return (
        f"quadros já desenhados nesta conversa, no cofre: {listed}. Se ele pedir para "
        "melhorar, aprofundar, corrigir ou acrescentar algo num deles, NÃO comece do zero: "
        "leia o arquivo, mantenha tudo o que já existe e funciona, acrescente o que falta e "
        "chame painel_desenhar com o MESMO título. Isso guarda uma versão nova na mesma "
        "janela; a anterior continua salva e ele volta a ela pelas setas da barra. Título "
        "novo só para um assunto novo"
    )


def transcript(chat: dict, since: int = 0, skip: str = "") -> str:
    """A conversa em texto. Rascunhos de quem ainda está escrevendo não entram; com
    `skip`, também não as mensagens desse agente (ele já sabe o que disse)."""
    lines = []
    for message in chat["messages"][since:]:
        if message.get("partial") or (skip and message["role"] == skip):
            continue
        who = (
            "Aviso do app"
            if message.get("error")
            else _AUTO.get(message.get("auto", ""))
            or (
                "Usuário"
                if message["role"] == "user"
                else f"{brand.current().assistant} (modelo rápido, sem ferramentas)"
                if message["role"] == "flash"
                else agent_label(message["role"])
            )
        )
        names = ", ".join(a["name"] for a in message.get("attachments", []))
        extra = f"\n(anexou: {names})" if names else ""
        if message.get("refs"):  # o que cada [[ ]] da mensagem é na Gestão
            extra += "\n(referências: " + "; ".join(message["refs"]) + ")"
        if message.get("answers"):  # clique numa opção: a pergunta que ele respondeu
            extra += f'\n(resposta à pergunta: "{message["answers"]}")'
        if message.get("first"):  # o modelo rápido já respondeu; o executor continua
            extra += (
                f'\n(o modelo rápido já respondeu a ele: "{message["first"]}". '
                "Não repita nem cumprimente: faça o trabalho e diga o resultado)"
            )
        if message.get("voice"):  # pedido falado: o fim da resposta é dito em voz alta
            extra += (
                f"\n({VOICE_NOTE})\n({PC_NOTE})\n({CAN_DO_NOTE})\n({DRAW_NOTE})\n({VIDEO_NOTE})"
            )
            if message is chat["messages"][-1] and (drawn := _drawn(chat)):
                extra += f"\n({drawn})"
            if message.get("recent"):  # a conversa falada de antes, para retomar o assunto
                extra += (
                    "\n(conversas faladas recentes com ele; se o pedido continua uma delas "
                    '("aquele vídeo", "volta naquilo"), leia antes de perguntar: cada uma '
                    "está salva no cofre em Chats/, no arquivo que termina com os 8 "
                    "primeiros caracteres do id (ver_nota ou leitura direta; sessao_ver só "
                    "lê sessões abertas por você): "
                    + " | ".join(message["recent"])
                    + "; vídeos e gravações "
                    "ficam no cofre em Anexos/computador)"
                )
        said = [n["text"] for n in message.get("mesa", []) if n.get("by") == mesa.USER]
        if said:  # recados que o usuário deixou na mesa enquanto este turno rodava
            extra += "\n(recados do usuário durante o trabalho: " + " | ".join(said) + ")"
        lines.append(f"[{who}]\n{message['text'].strip()}{extra}")
    return "\n\n".join(lines)[-_MAX_PROMPT:]


_PLAN_BLOCK = re.compile(r"```divisao\s*\n(.*?)```", re.S)


def _agent_key(name: Any) -> str | None:
    name = str(name).lower()
    if "claude" in name:
        return "claude"
    if "anti" in name or "gemini" in name:
        return "antigravity"
    return None


def _strings(items: Any, cap: int = 20) -> list[str]:
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list):
        return []
    return [str(x).strip() for x in items if str(x).strip()][:cap]


def _stage(data: dict) -> dict[str, dict[str, list[str]]]:
    stage: dict[str, dict[str, list[str]]] = {}
    for name, part in data.items():
        if key := _agent_key(name):
            part = part if isinstance(part, dict) else {}
            stage[key] = {f: _strings(part.get(f)) for f in ("tarefas", "arquivos")}
    return stage


def parse_plan(text: str) -> dict[str, Any] | None:
    """A divisão de um bloco ```divisao: o contrato entre as partes e as etapas, cada
    uma com as tarefas e os arquivos de cada agente. Aceita também a forma antiga, sem
    etapas (os agentes direto no topo)."""
    found = _PLAN_BLOCK.findall(text or "")
    if not found:
        return None
    try:
        data = json.loads(found[-1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("etapas")
    stages = [_stage(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    if not stages and (top := _stage(data)):
        stages = [top]
    stages = [x for x in stages if any(p["tarefas"] for p in x.values())][:_MAX_STAGES]
    if not stages:
        return None
    return {"contrato": _strings(data.get("contrato")), "etapas": stages}


_MAX_STAGES = 3


def parse_delivery(text: str) -> dict[str, Any] | None:
    """A entrega final de um bloco ```entrega."""
    found = _DELIVERY_BLOCK.findall(text or "")
    if not found:
        return None
    try:
        data = json.loads(found[-1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    done = []
    for item in data.get("feito") or []:
        if isinstance(item, dict) and str(item.get("o_que", "")).strip():
            done.append(
                {"quem": _agent_key(item.get("quem")) or "", "o_que": str(item["o_que"]).strip()}
            )
    return {
        "resumo": str(data.get("resumo") or "").strip()[:600],
        "feito": done[:20],
        **{f: _strings(data.get(f)) for f in ("como_ver", "arquivos", "verificado", "pendente")},
    }


_DELIVERY_BLOCK = re.compile(r"```entrega\s*\n(.*?)```", re.S)


_QUOTED_NOTE = re.compile(r"[\"']([^\"'\n]+?\.md)[\"']", re.I)
_NOTE_IN_STEP = re.compile(r"[^\s\"'|<>]+?\.md\b", re.I)
# Instruções dos agentes não são notas do usuário.
_AGENT_FILES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md", "MEMORY.md"}


def touched_notes(chat: dict, root: Path, known: set[str]) -> list[str]:
    """As notas do cofre em que os agentes mexeram nesta conversa, na ordem em que
    apareceram nos passos. `known` são os caminhos das notas que existem (relativos ao
    cofre); a própria conversa e os arquivos de instrução ficam de fora."""

    def inside(raw: str) -> str:
        path = Path(raw.strip().strip("`").replace("file:///", ""))
        try:
            rel = path.resolve().relative_to(root) if path.is_absolute() else Path(raw)
        except (ValueError, OSError):
            return ""
        return rel.as_posix() if (root / rel).is_file() else ""

    touched: list[str] = []
    for message in chat["messages"]:
        for step in message.get("steps") or []:
            detail = str(step.get("detail") or "").strip()
            # O passo inteiro é um caminho (Read, Write) ou o traz entre aspas ou solto.
            found_all = [detail, *_QUOTED_NOTE.findall(detail), *_NOTE_IN_STEP.findall(detail)]
            for found in found_all:
                rel = inside(found)
                if rel in known and rel not in touched and not rel.startswith("Chats/"):
                    if Path(rel).name in _AGENT_FILES:
                        continue
                    touched.append(rel)
    return touched


# -- a conversa leve --------------------------------------------------------------------
_LIGHT_ARG, _LIGHT_DETAIL = 60, 120
_WHOLE = ("file_path", "TargetFile")  # o resumo recolhido mostra o nome do arquivo


def light(message: dict[str, Any]) -> dict[str, Any]:
    """A mensagem com os passos resumidos: sem a saída e com argumentos e detalhe cortados.

    O passo que perdeu algo sai com `leve`, e a tela busca o completo quando ele é aberto."""
    if not message.get("steps"):
        return message
    return {**message, "steps": [_light_step(step) for step in message["steps"]]}


def _light_step(step: dict[str, Any]) -> dict[str, Any]:
    small = {k: v for k, v in step.items() if k != "output"}
    if isinstance(step.get("args"), dict):
        small["args"] = {k: v if k in _WHOLE else _short(v) for k, v in step["args"].items()}
    detail = step.get("detail")
    if isinstance(detail, str) and len(detail) > _LIGHT_DETAIL:
        small["detail"] = detail[:_LIGHT_DETAIL] + "…"
    return step if small == step else {**small, "leve": True}


def _short(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= _LIGHT_ARG else value[:_LIGHT_ARG] + "…"
    if isinstance(value, list | dict) and len(json.dumps(value, default=str)) > _LIGHT_ARG:
        return "…"
    return value
