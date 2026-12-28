"""Lê a saída dos CLIs dos agentes e devolve eventos comuns aos dois.

O Claude Code (`--output-format stream-json`) e o Antigravity (idem) escrevem uma
linha JSON por evento, cada um no seu formato. Aqui os dois viram a mesma coisa:

- `{"delta": "texto"}`: pedaço da resposta;
- `{"think": 250}`: quanto o agente já pensou neste turno (tokens, estimativa);
- `{"thought": "texto"}`: o raciocínio em si, quando o CLI o entrega;
- `{"step": {...}}`: uma ferramenta que começou ou terminou (comando, arquivo, busca).

Linhas que não são JSON conhecido (um CLI qualquer, ou erro do próprio programa)
passam como texto, então um comando simples continua funcionando.
"""

import json
import re
from typing import Any

from gestao.services import quota

_DETAIL_KEYS = (
    "command",
    "CommandLine",
    "file_path",
    "path",
    "pattern",
    "query",
    "url",
    "description",
    "prompt",
    "skill",
)
_MAX_OUTPUT = 4000
# Linhas de andamento do próprio CLI, que não são resposta ("root agent idle; waiting
# for 1 background task(s)" do Antigravity).
NOISE = re.compile(r"^\s*root agent idle; waiting for \d+ background task\(s\)\.?\s*$", re.I)
_MAX_DETAIL = 400
# Endereço de áudio, vídeo ou imagem no resultado de um conector (a voz que o ElevenLabs
# gerou, a imagem de um gerador): o chat mostra um player, em vez de só o link no texto.
_MEDIA = re.compile(
    r"https://[^\s\"'<>\\)\]]+?\.(mp3|wav|m4a|ogg|mp4|webm|mov|png|jpe?g|webp|gif)"
    r"(?:\?[^\s\"'<>\\)\]]*)?(?=[\s\"'<>\\)\]]|$)",
    re.I,
)
_MEDIA_KIND = {"mp3": "audio", "wav": "audio", "m4a": "audio", "ogg": "audio"}
_MEDIA_KIND |= {"mp4": "video", "webm": "video", "mov": "video"}
_MAX_MEDIA = 6


def media_in(text: str) -> list[dict[str, str]]:
    """Os endereços de mídia de um resultado, sem repetir, na ordem em que aparecem."""
    found: dict[str, str] = {}
    for match in _MEDIA.finditer(text):
        found.setdefault(match.group(0), _MEDIA_KIND.get(match.group(1).lower(), "image"))
        if len(found) == _MAX_MEDIA:
            break
    return [{"kind": kind, "url": url} for url, kind in found.items()]


def _detail(data: Any) -> str:
    """Uma linha que diz o que a ferramenta foi fazer (o comando, o arquivo, a busca)."""
    if not isinstance(data, dict):
        return str(data or "")[:_MAX_DETAIL]
    for key in _DETAIL_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:_MAX_DETAIL]
    for value in data.values():
        if isinstance(value, str) and value.strip():
            return value.strip()[:_MAX_DETAIL]
    return json.dumps(data, ensure_ascii=False)[:_MAX_DETAIL] if data else ""


def _args(data: Any) -> dict[str, Any]:
    """Os argumentos da chamada, enxutos, para o cartão da ferramenta no chat: até oito,
    textos longos cortados, nada aninhado além de um nível."""
    if not isinstance(data, dict):
        return {}

    def short(value: Any, deep: bool = True) -> Any:
        if isinstance(value, str):
            return value[:300]
        if isinstance(value, bool | int | float) or value is None:
            return value
        if isinstance(value, dict) and deep:
            return {str(k)[:40]: short(v, False) for k, v in list(value.items())[:12]}
        return json.dumps(value, ensure_ascii=False)[:300]

    return {str(k)[:40]: short(v) for k, v in list(data.items())[:8]}


_PLAN_STATES = {
    "pending": "pendente",
    "in_progress": "andamento",
    "completed": "feito",
    "pendente": "pendente",
    "andamento": "andamento",
    "feito": "feito",
}


def _plan(name: str, data: Any) -> list[dict[str, str]] | None:
    """A lista de tarefas do agente, quando a chamada é uma: o `TodoWrite` do Claude Code
    ou a ferramenta `plano` do MCP da Gestão (direta ou, no Antigravity, por call_mcp_tool).
    O chat a mostra embaixo da resposta, como a lista fixa do chat do Claude."""
    if not isinstance(data, dict):
        return None
    lowered = name.lower()
    if lowered == "todowrite":
        items = data.get("todos")
    elif lowered.endswith("plano") and "__" in lowered:
        items = data.get("itens")
    elif lowered == "call_mcp_tool" and str(data.get("ToolName", "")).lower() == "plano":
        inner = data.get("Arguments") or data.get("arguments") or {}
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                return None
        items = inner.get("itens") if isinstance(inner, dict) else None
    else:
        return None
    if not isinstance(items, list):
        return None
    plan = []
    for item in items[:20]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("content") or item.get("texto") or "").strip()[:200]
        if not text:
            continue
        state = _PLAN_STATES.get(str(item.get("status") or item.get("estado") or ""), "pendente")
        entry = {"texto": text, "estado": state}
        if state == "andamento" and (now := str(item.get("activeForm") or "").strip()):
            entry["agora"] = now[:200]
        plan.append(entry)
    return plan or None


def _plain(content: Any) -> str:
    """Resultado de ferramenta como texto (o Claude manda texto ou uma lista de blocos)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict)]
        return "\n".join(p for p in parts if p)
    return "" if content is None else json.dumps(content, ensure_ascii=False)


_EXIT_CODE = re.compile(r"Command exited with code [1-9]")


class Reader:
    """Acumula a saída de um agente num turno e traduz cada linha em eventos."""

    def __init__(self, own: bool = True) -> None:
        self._own = own  # a conta principal do Claude: é dela a cota que o painel mostra
        self._buffer = ""
        self._text: list[str] = []
        self._size = 0  # o tamanho do texto até aqui: onde cada passo começou
        self._thought: list[str] = []
        self._steps: dict[str, dict[str, Any]] = {}
        self._text_step: Any = None
        self.session = ""
        self.model = ""  # o modelo que o programa do agente disse estar usando
        self.ran: dict[str, str] = {}  # modelo e esforço do turno, preenchido no fim
        self.think = 0
        self.failed = False
        self._after_hook = False  # já veio o aviso automático de fim de turno

    # -- o que ficou do turno ----------------------------------------------------

    @property
    def answer(self) -> str:
        return "".join(self._text).strip()

    @property
    def thought(self) -> str:
        return "".join(self._thought).strip()

    @property
    def steps(self) -> list[dict[str, Any]]:
        """Os passos, com `at` medido no texto de `answer` (que perde os brancos do
        começo): o chat corta a resposta nesses pontos e intercala o trabalho."""
        raw = "".join(self._text)
        lead, size = len(raw) - len(raw.lstrip()), len(self.answer)
        return [
            {**step, "at": min(max(step["at"] - lead, 0), size)} if "at" in step else dict(step)
            for step in self._steps.values()
        ]

    # -- entrada -----------------------------------------------------------------

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        self._buffer += chunk
        *lines, self._buffer = self._buffer.split("\n")
        events: list[dict[str, Any]] = []
        for line in lines:
            events += self._line(line, "\n")
        return events

    def close(self) -> list[dict[str, Any]]:
        rest, self._buffer = self._buffer, ""
        events = self._line(rest, "") if rest else []
        for step in self._steps.values():  # o CLI caiu no meio de uma ferramenta
            if step["state"] == "run":
                step["state"] = "error"
                events.append({"step": dict(step)})
        return events

    def note(self, text: str) -> list[dict[str, Any]]:
        """Texto do próprio app dentro da resposta (um erro ao rodar o CLI)."""
        return self._say(text)

    # -- tradução ----------------------------------------------------------------

    def _line(self, line: str, end: str) -> list[dict[str, Any]]:
        stripped = line.strip()
        if stripped.startswith("{"):
            try:
                data = json.loads(stripped)
            except ValueError:
                data = None
            if isinstance(data, dict):
                if "type" in data:
                    return self._claude(data)
                if "event" in data:
                    return self._antigravity(data)
        if stripped.lower().startswith("warning: --"):  # aviso do CLI sobre uma opção
            return []
        if NOISE.match(stripped):
            return []
        return self._say(line.rstrip("\r") + end)

    def _say(self, text: str) -> list[dict[str, Any]]:
        if not text or self._after_hook:
            return []
        self._text.append(text)
        self._size += len(text)
        return [{"delta": text}]

    def _start(self, key: str, name: str, data: Any, sub: bool = False) -> dict[str, Any]:
        step = {"id": key, "name": name, "detail": _detail(data), "state": "run", "output": ""}
        step["at"] = self._size
        # O Claude Code descreve cada comando em português ("Confere os arquivos
        # alterados"): é o que o chat mostra; o comando cru fica para quem abrir.
        described = data.get("description") if isinstance(data, dict) else None
        if isinstance(described, str) and (label := described.strip()[:_MAX_DETAIL]):
            step["label"] = label
        if args := _args(data):
            step["args"] = args
        if plan := _plan(name, data):
            step["plan"] = plan
        if sub:
            step["sub"] = True
        self._steps[key] = step
        return {"step": dict(step)}

    def _finish(self, key: str, output: Any, error: bool = False) -> list[dict[str, Any]]:
        step = self._steps.get(key)
        if step is None:
            return []
        step["state"] = "error" if error else "done"
        whole = _plain(output).strip()
        step["output"] = whole[:_MAX_OUTPUT]
        # Só de conector: a saída de um comando do terminal cita endereços que não são
        # resultado de nada (um log, um curl), e viraria player à toa.
        if (
            not error
            and str(step.get("name", "")).startswith("mcp__")
            and (media := media_in(whole))
        ):
            step["media"] = media
        return [{"step": dict(step)}]

    def _claude(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        kind = data.get("type")
        sub = bool(data.get("parent_tool_use_id"))  # veio de um subagente
        if kind == "rate_limit_event":  # o estado do limite da conta, a cada turno
            if self._own:
                quota.note_claude(data.get("rate_limit_info"))
            return []
        if kind == "system":
            if data.get("subtype") == "init":
                self.session = str(data.get("session_id") or "")
                self.model = str(data.get("model") or "")
            elif data.get("subtype") == "thinking_tokens" and not sub:
                self.think += int(data.get("estimated_tokens_delta") or 0)
                return [{"think": self.think}]
            return []
        if kind == "stream_event":
            if sub:
                return []
            event = data.get("event") or {}
            if event.get("type") == "content_block_start":
                block = event.get("content_block") or {}
                if block.get("type") == "text" and self.answer:
                    return self._say("\n\n")  # texto depois de uma ferramenta: parágrafo novo
            elif event.get("type") == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta":
                    return self._say(str(delta.get("text") or ""))
                if delta.get("type") == "thinking_delta" and delta.get("thinking"):
                    self._thought.append(delta["thinking"])
                    return [{"thought": delta["thinking"]}]
            return []
        content = (data.get("message") or {}).get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "assistant":
            tools = [b for b in blocks if b.get("type") == "tool_use"]
            return [
                self._start(str(b.get("id")), str(b.get("name") or "?"), b.get("input"), sub)
                for b in tools
            ]
        if kind == "user":
            if isinstance(content, str) and content.lstrip().startswith("Stop hook feedback"):
                # O aviso automático de entrega chega depois de a resposta estar pronta, e o
                # agente responde a ele em voz alta (commits parados, arquivos do cofre). O
                # usuário lia isso três vezes por resposta: fica fora do que vai para a tela.
                self._after_hook = True
                return []
            events: list[dict[str, Any]] = []
            for block in blocks:
                if block.get("type") == "tool_result":
                    events += self._finish(
                        str(block.get("tool_use_id")),
                        block.get("content"),
                        bool(block.get("is_error")),
                    )
            return events
        if kind == "result":
            self.failed = bool(data.get("is_error"))
            if not self.answer and data.get("result"):
                return self._say(str(data["result"]))
        return []

    def _antigravity(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        # O comando que saiu com erro chega como passo concluído; o código de saída diz.
        kind = data.get("event")
        if kind == "init":
            self.session = str(data.get("conversation_id") or "")
            return []
        if kind == "step_update":
            step = data.get("step_update") or {}
            index, state = step.get("step_index"), step.get("state")
            if step.get("step_type") == "tool":
                info = step.get("tool_info") or {}
                key = f"passo-{index}"
                events: list[dict[str, Any]] = []
                if key not in self._steps:
                    name = str(step.get("tool_name") or info.get("name") or "ferramenta")
                    events.append(self._start(key, name, info.get("parameters")))
                if state != "ACTIVE":
                    # O erro vem em `error.message`, não em `output`: sem ele o passo
                    # falho aparecia vazio na tela e na conversa (51 vezes em dezembro/2026).
                    fault = info.get("error") or {}
                    told = fault.get("message") if isinstance(fault, dict) else fault
                    output = info.get("output") or (f"erro: {told}" if told else "")
                    failed = state != "DONE" or bool(_EXIT_CODE.match(str(output)))
                    events += self._finish(key, output, failed)
                return events
            if step.get("step_type") == "agent_response":
                events = []
                if step.get("thinking_delta"):
                    self._thought.append(str(step["thinking_delta"]))
                    events.append({"thought": str(step["thinking_delta"])})
                if step.get("text_delta"):
                    if self._text_step not in (None, index) and self.answer:
                        events += self._say("\n\n")
                    self._text_step = index
                    events += self._say(str(step["text_delta"]))
                thinking = (step.get("usage") or {}).get("thinking_tokens")
                if state == "DONE" and thinking:
                    self.think += int(thinking)
                    events.append({"think": self.think})
                return events
            return []
        if kind == "result":
            result = data.get("result") or {}
            self.failed = result.get("status") not in (None, "SUCCESS")
            if not self.answer and result.get("response"):
                return self._say(str(result["response"]))
        return []
