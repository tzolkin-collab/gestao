"""Quando o CLI não respondeu: cota, login, permissão. Reconhece a falha na saída do
agente, diz quando ele volta e escreve o aviso que vai para a conversa.
"""

import re
from datetime import datetime, timedelta

from gestao.services.agent_engines import Agent

# -- o CLI não respondeu: cota, login, permissão ---------------------------------------
# A saída do CLI nesses casos é uma linha de erro, não uma resposta. Vira um aviso curto;
# sem cota ou sem login, o agente fica fora dos próximos turnos da conversa até voltar.

_FAILURES = (
    ("limite", re.compile(r"hit your .{0,40}limit|usage limit|RESOURCE_EXHAUSTED", re.I)),
    (
        "login",
        re.compile(
            r"oauth.{0,60}expired|authentication_error|please run /login|not logged in", re.I
        ),
    ),
    ("permissao", re.compile(r"auto-denied|headless mode", re.I)),
    ("modelo", re.compile(r"invalid model selection|is not supported for model", re.I)),
)
# Sem hora na mensagem. Login não tem espera: assim que a pessoa entra de novo, o próximo
# pedido já chama o agente (antes ele ficava 10 minutos de fora mesmo com o login refeito).
_DOWN = {"limite": timedelta(hours=1)}
_WEEKLY = timedelta(hours=12)
_MAX_FAILURE = 800  # uma resposta de verdade que cita o erro é maior que isso
_RESET = re.compile(r"resets?\b(?:\s+at)?\s+(.{1,60})", re.I)
_RESET_DAY = re.compile(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\b")
_RESET_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b(\d{1,2}):(\d{2})\b", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


_RESET_IN = re.compile(
    r"resets?\s+in\s+(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?", re.I
)


def _reset_at(text: str, now: datetime) -> datetime | None:
    """Quando a cota volta, se a mensagem diz ("resets 3pm", "resets Dec 14, 9am",
    "Resets in 66h21m4s")."""
    span = _RESET_IN.search(text)
    if span and any(span.groups()):
        days, hours, minutes, seconds = (int(x or 0) for x in span.groups())
        return now + timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
    found = _RESET.search(text)
    if not found:
        return None
    rest = found.group(1)
    day = _RESET_DAY.search(rest)
    name = day.group(1).lower() if day else ""
    month = _MONTHS.index(name) + 1 if name in _MONTHS else 0
    if month:
        rest = rest.replace(day.group(0), " ")
    clock = _RESET_TIME.search(rest)
    if not clock:
        return None
    hour = int(clock.group(1) or clock.group(4))
    minute = int(clock.group(2) or clock.group(5) or 0)
    half = (clock.group(3) or "").lower()
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    try:
        if month:
            when = datetime(now.year, month, int(day.group(2)), hour, minute)
            return when if when > now - timedelta(days=1) else when.replace(year=now.year + 1)
        when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        return None
    return when if when > now else when + timedelta(days=1)


def cli_failure(text: str, now: datetime | None = None) -> dict[str, str] | None:
    """Se a "resposta" é só um erro conhecido do CLI: o tipo, a linha do erro e, para
    cota e login, até quando o agente fica fora (`until`, ISO)."""
    text = (text or "").strip()
    if not text or len(text) > _MAX_FAILURE:
        return None
    kind = next((name for name, pattern in _FAILURES if pattern.search(text)), "")
    if not kind:
        return None
    why = next(x.strip() for x in text.splitlines() if x.strip())[:200]
    failure = {"kind": kind, "why": why}
    if kind in _DOWN:
        now = now or datetime.now()
        wait = _WEEKLY if kind == "limite" and "weekly" in text.lower() else _DOWN[kind]
        until = (_reset_at(text, now) if kind == "limite" else None) or now + wait
        failure["until"] = until.isoformat(timespec="minutes")
    return failure


def is_down(chat: dict, key: str, now: datetime | None = None) -> bool:
    """O agente está fora desta conversa (sem cota ou sem login) e a hora ainda não chegou."""
    until = chat.get("down", {}).get(key, {}).get("until", "")
    return bool(until) and until > (now or datetime.now()).isoformat(timespec="minutes")


def _failure_note(agent: Agent, failure: dict[str, str], alone: str) -> str:
    """O aviso que fica no lugar da linha de erro do CLI."""
    when = ""
    if failure.get("until"):
        until = datetime.fromisoformat(failure["until"])
        when = f" Tento de novo a partir de {until:%H:%M} de {until:%d/%m}."
    cover = f" {alone} segue sozinho até lá." if alone else ""
    if failure["kind"] == "limite":
        return f"{agent.label} ficou sem cota.{when}{cover}"
    if failure["kind"] == "login":
        if agent.env:  # cadastrada em Integrações
            return (
                f"{agent.label} não aceitou a credencial. Apague e cadastre de novo em "
                "Integrações → Inteligência artificial."
            )
        cover = f" {alone} respondeu sozinho desta vez." if alone else ""
        return (
            f"{agent.label} está sem login: rode `claude` num terminal e use /login."
            f"{cover} Chamo ele de novo no próximo pedido, sem espera."
        )
    if failure["kind"] == "permissao":
        if alone:
            return (
                f"{agent.label} não pode rodar esse comando sem tela (commit, push, script). "
                f"{alone} assume o pedido."
            )
        return (
            f"{agent.label} não executou: sem tela, o CLI nega essa ação (push, rede, comando "
            f"fora da lista). Troque o modo da conversa ou rode você. Erro: {failure['why']}"
        )
    return (
        f"{agent.label} não rodou: o modelo escolhido não aceita o esforço escolhido. "
        f"Troque um dos dois nas opções da conversa. Erro: {failure['why']}"
    )
