"""Quem responde primeiro a um pedido falado: um modelo rápido (Gemini Flash), em menos
de um segundo. Ele fala na hora e decide: a conversa ele mesmo responde; o que precisa de
consultar ou mudar alguma coisa ele repassa ao executor (Claude Code ou Antigravity), já
tendo dito ao usuário o que vai ser feito.

Medido em 19/12/2026 com a chave do app: os modelos "flash-lite" respondem em 0,6 a 0,9 s;
os "flash" cheios estavam com 503 ou sem resposta em 8 s. Por isso a ordem começa pelos
lite, e cada tentativa tem prazo curto: se nenhum responde, o pedido segue direto ao
executor, como era antes.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any

import httpx

from gestao.services import brand

log = logging.getLogger("gestao.first_voice")

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Por tentativa. Os lite respondem em 0,6 a 0,9 s; quem não respondeu em 2 s quase nunca
# responde em 3, e com duas tentativas a espera perdida caía de 6 s para 4 s (em 20 e 21/12
# foram 12 estouros do prazo antigo, cada um segurando a voz antes de o executor assumir).
TIMEOUT = 2.0
TRIES = 2
_LITE = re.compile(r"gemini-(\d+(?:\.\d+)?)-flash-lite")
_FULL = re.compile(r"gemini-(\d+(?:\.\d+)?)-flash")
_DAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

RULES = (
    "Você é o {nome}, o assistente de voz do usuário. Você é a primeira "
    "voz: responde na hora, em português do Brasil; o que disser pode ser falado em voz "
    "alta, então escreva frases simples, sem listas nem marcação. Atrás de você "
    "há um executor, mais lento, que alcança as tarefas, projetos, "
    "finanças, notas, arquivos, o navegador e o computador dele.\n"
    "Responda em JSON com dois campos.\n"
    "repassa: true quando o pedido precisa de consultar, criar, mudar, abrir, desenhar ou "
    "conferir qualquer coisa da empresa, de um projeto, de um arquivo ou do computador, ou "
    'quando ele fala do trabalho em andamento na conversa ("o que você acha?", '
    '"continua", "pode fazer"), ou quando você não tem certeza da resposta. false só '
    "para cumprimento, agradecimento, conversa solta, conhecimento geral ou o que está "
    "escrito no contexto abaixo.\n"
    "fala: com repassa true, uma frase curta e natural dizendo o que vai ser feito, sem "
    'inventar resultado nenhum e sem prometer prazo (ex.: "Vou olhar as tarefas da '
    'Aurora."). Com repassa false, a resposta completa, em até três frases.\n'
    "Nunca invente dados da empresa: número, tarefa, valor, nome ou data que não esteja no "
    "contexto. Na dúvida, repasse."
)
_SCHEMA = {
    "type": "OBJECT",
    "properties": {"fala": {"type": "STRING"}, "repassa": {"type": "BOOLEAN"}},
    "required": ["fala", "repassa"],
}

REST = 120  # depois de falhar, quanto tempo os pedidos seguem direto ao executor
_down_until = 0.0
_client: httpx.Client | None = None
_lock = threading.Lock()


def _shared() -> httpx.Client:
    """Uma conexão mantida aberta: cada pedido não paga de novo o aperto de mão seguro."""
    global _client
    with _lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(timeout=TIMEOUT)
        return _client


def pick_models(known: list[str]) -> list[str]:
    """A ordem das tentativas: o flash-lite mais novo, o apelido dele e o flash cheio."""

    def newest(pattern: re.Pattern[str]) -> list[str]:
        found = [(m, pattern.fullmatch(m)) for m in known]
        versions = sorted(
            ((tuple(int(p) for p in hit[1].split(".")), m) for m, hit in found if hit),
            reverse=True,
        )
        return [m for _, m in versions[:1]]

    alias = [m for m in ("gemini-flash-lite-latest",) if m in known]
    order = [*newest(_LITE), *alias, *newest(_FULL)]
    return order or ["gemini-flash-lite-latest"]


def context_of(chat: dict | None, project: str = "", now: datetime | None = None) -> str:
    """O pouco que o modelo rápido sabe: a hora e o fim da conversa em que o pedido entra."""
    now = now or datetime.now()
    lines = [f"Agora: {_DAYS[now.weekday()]}, {now:%d/%m/%Y %H:%M}."]
    if project:
        lines.append(f"Projeto da conversa: {project}.")
    recent = [
        m
        for m in (chat or {}).get("messages", [])
        if not m.get("partial") and not m.get("error") and str(m.get("text", "")).strip()
    ][-6:]
    if recent:
        lines.append("Fim da conversa até aqui:")
        for message in recent:
            who = "Usuário" if message["role"] == "user" else brand.current().assistant
            lines.append(f"- {who}: {' '.join(str(message['text']).split())[:400]}")
    return "\n".join(lines)


def answer(
    key: str,
    models: list[str],
    text: str,
    context: str = "",
    client: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """{"fala", "repassa", "modelo", "ms"} ou None se nenhum modelo respondeu a tempo."""
    body = {
        "systemInstruction": {
            "parts": [{"text": RULES.replace("{nome}", brand.current().assistant)}]
        },
        "contents": [{"role": "user", "parts": [{"text": f"{context}\n\nPedido: {text}".strip()}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": _SCHEMA,
            "maxOutputTokens": 400,
            "temperature": 0.3,
        },
    }
    global _down_until
    if client is None and time.monotonic() < _down_until:
        return None  # falhou há pouco: não faz cada pedido esperar por ele de novo
    shared = client is None
    client = client or _shared()
    began = time.monotonic()
    for model in models[:TRIES]:
        try:
            response = client.post(
                URL.format(model=model), headers={"x-goog-api-key": key}, json=body
            )
            if response.status_code != 200:
                log.warning("modelo rápido %s respondeu %s", model, response.status_code)
                continue
            raw = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(raw)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
            log.warning("modelo rápido %s falhou: %s", model, type(error).__name__)
            continue
        say = " ".join(str(data.get("fala") or "").split())[:600]
        if not say:
            continue
        return {
            "fala": say,
            "repassa": data.get("repassa") is not False,  # na dúvida, vai ao executor
            "modelo": model,
            "ms": int((time.monotonic() - began) * 1000),
        }
    if shared:
        _down_until = time.monotonic() + REST
    return None
