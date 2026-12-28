"""A ficha de cada IA: o que ela faz e o que não faz.

O app pergunta aqui antes de mostrar um botão ou passar uma tarefa, em vez de decidir pelo
nome da IA. Cada item vale True (faz), False (não faz) ou None (não dá para saber): na
dúvida o app deixa tentar e trata a recusa.

Nas IAs que já vêm no app a ficha é fixa, porque sai de como cada programa é chamado. Nas
de chave, quem conta é o serviço (OpenRouter e Ollama publicam por modelo) ou, nos outros,
três perguntas curtas feitas no cadastro e no botão Testar.
"""

import base64
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import httpx

from gestao.i18n import ui
from gestao.services import agent_engines as engines

# O que aparece na tela, na ordem.
ABILITIES = ui(
    {
        "files": "Arquivos",
        "terminal": "Terminal",
        "image": "Fotos",
        "tools": "Dados da gestão",
        "effort": "Capacidade ajustável",
        "resume": "Continua de onde parou",
        "connectors": "Conectores do claude.ai",
    }
)
ROLES = ui(
    {
        "dupla": "trabalhar em dupla",
        "agendar": "agendados",
        "tarefa": "tarefas e sessões filhas",
        "atom": "responder por voz",
    }
)
_LEVELS = ("low", "medium", "high", "xhigh", "max")
_COMMON = ("low", "medium", "high")  # o que os serviços com raciocínio costumam aceitar


def sheet_of(agent: engines.Agent) -> dict[str, Any]:
    facts = agent.facts
    if agent.motor == "claude":
        # Com o modelo de outra empresa por trás do Claude Code, arquivos e comandos são do
        # programa; ver imagem depende do modelo, e o esforço não vai (agent_engines.flags).
        own = not agent.model or agent.model.startswith("claude")
        return {
            "files": True,
            "terminal": True,
            "image": True if own else None,
            "tools": True,
            "effort": own,
            "resume": True,
            "connectors": True if not agent.env else None if not agent.model else False,
            "efforts": list(_LEVELS) if own else [],
        }
    if agent.motor == "antigravity":
        return {
            "files": True,
            "terminal": True,
            "image": True,  # conferido no agy 1.6.4: leu o texto de uma foto
            "tools": True,
            "effort": True,
            "resume": True,
            "connectors": False,  # pede ao Claude Code pela ferramenta claude_pedir
            "efforts": list(_LEVELS),
        }
    if agent.motor == "porta":
        return {
            "files": False,
            "terminal": False,
            "image": facts.get("image"),
            "tools": facts.get("tools"),
            "effort": facts.get("effort"),
            "resume": False,
            "connectors": False,
            "efforts": [e for e in facts.get("efforts") or [] if e in _LEVELS],
        }
    unknown = dict.fromkeys(ABILITIES)  # programa de outra empresa: o app só conhece o comando
    return {**unknown, "effort": False, "resume": False, "connectors": False, "efforts": []}


def roles(agent: engines.Agent) -> dict[str, bool]:
    """Os papéis que a IA pode ter no app."""
    sheet = sheet_of(agent)
    return {
        # Os dois mexem nos mesmos arquivos, um confere o outro e se falam pela mesa.
        "dupla": agent.motor in ("claude", "antigravity"),
        "agendar": sheet["tools"] is not False,
        "tarefa": sheet["files"] is not False,
        # O Atom desenha no painel e abre programas: precisa de todas as ferramentas.
        "atom": agent.motor in ("claude", "antigravity"),
    }


def allowed(role: str, pool: dict[str, engines.Agent] | None = None) -> dict[str, engines.Agent]:
    """As IAs que podem ter esse papel, pela chave."""
    everyone = {**(pool or {}), **engines.EXTRAS}
    return {key: agent for key, agent in everyone.items() if roles(agent)[role]}


def public(agent: engines.Agent) -> dict[str, Any]:
    """A ficha como a tela usa."""
    sheet = sheet_of(agent)
    context = agent.facts.get("context")
    return {
        "key": agent.key,
        "label": agent.label,
        "can": {key: sheet[key] for key in ABILITIES},
        "efforts": sheet["efforts"],
        "context": context if isinstance(context, int) else 0,
        "roles": [key for key, yes in roles(agent).items() if yes],
    }


def fit(effort: str, known: list[str]) -> str:
    """O nível pedido, ou o mais próximo que o modelo tem."""
    if effort not in _LEVELS or not known:
        return ""
    want = _LEVELS.index(effort)
    return min(known, key=lambda lv: (abs(_LEVELS.index(lv) - want), _LEVELS.index(lv)))


# -- descobrir a de um modelo por chave -------------------------------------------------


def look_up(item: dict[str, Any], transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """O que o modelo deste cadastro faz. Vazio quando não há como saber."""
    if item.get("kind") != "api" or item.get("form") != "openai":
        return {}
    headers = {"Authorization": f"Bearer {item['key']}"} if item.get("key") else {}
    with httpx.Client(headers=headers, timeout=30, transport=transport) as client:
        try:
            if item.get("service") == "openrouter":
                found = _openrouter(client, item)
            elif item.get("service") == "ollama":
                found = _ollama(client, item)
            else:
                found = {}
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            found = {}
        return found or _probe(client, item)


def _openrouter(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any]:
    listed = client.get(f"{item['url']}/models").raise_for_status().json()["data"]
    model = next((m for m in listed if m.get("id") == item["model"]), None)
    if model is None:
        return {}
    accepts = model.get("supported_parameters") or []
    efforts = (model.get("reasoning") or {}).get("supported_efforts") or []
    efforts = [e for e in _LEVELS if e in efforts]
    adjustable = "reasoning_effort" in accepts
    return {
        "image": "image" in model["architecture"]["input_modalities"],
        "tools": "tools" in accepts,
        "effort": adjustable,
        "efforts": (efforts or list(_COMMON)) if adjustable else [],
        "context": int(model.get("context_length") or 0),
    }


def _ollama(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any]:
    parts = urlparse(item["url"])
    asked = client.post(f"{parts.scheme}://{parts.netloc}/api/show", json={"model": item["model"]})
    told = asked.raise_for_status().json()
    can = told["capabilities"]
    size = next(
        (v for k, v in (told.get("model_info") or {}).items() if k.endswith(".context_length")), 0
    )
    thinks = "thinking" in can
    return {
        "image": "vision" in can,
        "tools": "tools" in can,
        "effort": thinks,
        "efforts": list(_COMMON) if thinks else [],
        "context": int(size),
    }


def _red_square() -> str:
    """Um PNG vermelho de 64 px, para perguntar a cor."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = (b"\x00" + b"\xe0\x10\x10" * 64) * 64
    head = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head)
    png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _probe(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any]:
    """Três pedidos mínimos, ao mesmo tempo: uma foto, uma ferramenta e um nível de esforço.
    Recusa do pedido (4xx) quer dizer que não faz; queda ou limite não quer dizer nada."""

    def ask(content: Any, **extra: Any) -> tuple[bool | None, str]:
        body = {"model": item["model"], "messages": [{"role": "user", "content": content}]}
        try:
            answer = client.post(f"{item['url']}/chat/completions", json={**body, **extra})
            if answer.status_code in (400, 404, 415, 422):
                return False, ""
            if answer.status_code != 200:
                return None, ""
            return True, str(answer.json()["choices"][0]["message"].get("content") or "")
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            return None, ""

    question = "Qual é a cor desta imagem? Responda com uma palavra."
    photo = [
        {"type": "text", "text": question},
        {"type": "image_url", "image_url": {"url": _red_square()}},
    ]
    tool = {
        "type": "function",
        "function": {
            "name": "hora",
            "description": "Diz a hora.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    with ThreadPoolExecutor(3) as pool:
        sees = pool.submit(ask, photo)
        uses = pool.submit(ask, "Responda só ok.", tools=[tool])
        thinks = pool.submit(ask, "Responda só ok.", reasoning_effort="low")
    seen, said = sees.result()
    if seen:  # há serviço que aceita a foto e a ignora: vale o que o modelo viu
        said = said.lower()
        seen = any(word in said for word in ("vermelh", "red", "rojo")) or (None if said else False)
    effort = thinks.result()[0]
    return {
        "image": seen,
        "tools": uses.result()[0],
        "effort": effort,
        "efforts": list(_COMMON) if effort else [],
        "context": 0,
    }
