"""Automações do WhatsApp: respostas que o app manda sozinho quando uma mensagem
recebida bate com o gatilho cadastrado.

Regras que protegem o número: só responde a mensagem que acabou de chegar (nunca ao
histórico), nunca em grupo, no máximo uma automação por mensagem (a primeira da lista
que bate) e respeita o intervalo por pessoa de cada automação.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.integrations.evolution import Evolution, EvolutionProblem
from gestao.models.whatsapp import WaAutomation, WaAutomationRun, WaChat
from gestao.services import whatsapp

TRIGGERS = {
    "keyword": "Mensagem contém uma palavra",
    "first": "Primeira mensagem da pessoa",
    "hours": "Mensagem fora do expediente",
    "any": "Toda mensagem recebida",
}
_FRESH = timedelta(minutes=3)  # mais velha que isto é histórico: não responde
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


class AutomationError(ValueError):
    pass


def _plain(text: str) -> str:
    """Minúsculas e sem acento: "Orçamento" bate com "orcamento"."""
    return "".join(
        c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn"
    )


def words_of(automation: WaAutomation) -> list[str]:
    return [w for w in (_plain(p).strip() for p in re.split(r"[,;\n]", automation.words)) if w]


def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:])


def outside_hours(automation: WaAutomation, moment: datetime) -> bool:
    """Fora do expediente: antes de `start`, depois de `end`, ou no fim de semana."""
    local = moment.astimezone()
    if local.weekday() >= 5:
        return True
    now, start, end = (
        local.hour * 60 + local.minute,
        _minutes(automation.start),
        _minutes(automation.end),
    )
    return not (start <= now < end) if start <= end else end <= now < start


def matches(automation: WaAutomation, message: dict) -> bool:
    if automation.trigger == "any":
        return True
    if automation.trigger == "first":
        return bool(message.get("first"))
    if automation.trigger == "hours":
        return outside_hours(automation, message["at"])
    text = _plain(message.get("text") or "")
    return any(word in text for word in words_of(automation))


def render(reply: str, name: str) -> str:
    """`{nome}` vira o primeiro nome de quem escreveu."""
    first = (name or "").strip().split(" ")[0]
    text = reply.replace("{nome}", first)
    return re.sub(r"[ \t]+([,.!?])", r"\1", text).replace("  ", " ").strip() if not first else text


def view(automation: WaAutomation) -> dict[str, Any]:
    return {
        "id": automation.id,
        "name": automation.name,
        "active": automation.active,
        "trigger": automation.trigger,
        "trigger_label": TRIGGERS.get(automation.trigger, automation.trigger),
        "words": automation.words,
        "start": automation.start,
        "end": automation.end,
        "reply": automation.reply,
        "cooldown_minutes": automation.cooldown_minutes,
        "runs": automation.runs or 0,
        "last_run_at": whatsapp._aware(automation.last_run_at).isoformat()
        if automation.last_run_at
        else None,
    }


def listing(session: Session, account: str) -> list[WaAutomation]:
    return list(
        session.scalars(
            select(WaAutomation).where(WaAutomation.account == account).order_by(WaAutomation.id)
        )
    )


def save(session: Session, account: str, data: dict, automation: WaAutomation | None = None):
    """Cria ou altera, conferindo o que a automação precisa para funcionar."""
    name = str(data.get("name") or "").strip()
    trigger = str(data.get("trigger") or "keyword")
    reply = str(data.get("reply") or "").strip()
    words = str(data.get("words") or "").strip()
    start, end = str(data.get("start") or "09:00"), str(data.get("end") or "18:00")
    if not name:
        raise AutomationError("Dê um nome à automação.")
    if trigger not in TRIGGERS:
        raise AutomationError("Gatilho desconhecido.")
    if not reply:
        raise AutomationError("Escreva a resposta que a automação manda.")
    if not (_CLOCK.fullmatch(start) and _CLOCK.fullmatch(end)):
        raise AutomationError("Horário no formato 09:00.")
    try:
        cooldown = max(0, min(int(data.get("cooldown_minutes", 60)), 60 * 24 * 30))
    except (TypeError, ValueError) as failure:
        raise AutomationError("Intervalo em minutos.") from failure
    if automation is None:
        automation = WaAutomation(account=account)
        session.add(automation)
    automation.name, automation.trigger, automation.reply = name[:120], trigger, reply[:4000]
    automation.words, automation.start, automation.end = words[:1000], start, end
    automation.cooldown_minutes = cooldown
    automation.active = bool(data.get("active"))
    if trigger == "keyword" and not words_of(automation):
        raise AutomationError("Informe ao menos uma palavra.")
    session.flush()
    return automation


def pick(
    session: Session, account: str, message: dict, now: datetime | None = None
) -> WaAutomation | None:
    """A automação que responderia a esta mensagem, ou None."""
    now = now or datetime.now(UTC)
    if message.get("from_me") or not message["jid"].endswith(("@s.whatsapp.net", "@lid")):
        return None
    for automation in listing(session, account):
        if not automation.active or not matches(automation, message):
            continue
        last = session.scalars(
            select(WaAutomationRun.at)
            .where(
                WaAutomationRun.automation_id == automation.id,
                WaAutomationRun.jid == message["jid"],
                WaAutomationRun.ok.is_(True),
            )
            .order_by(WaAutomationRun.at.desc())
            .limit(1)
        ).first()
        if last and now - whatsapp._aware(last) < timedelta(minutes=automation.cooldown_minutes):
            continue  # já respondeu a esta pessoa há pouco: tenta a próxima da lista
        return automation
    return None


def run(evolution: Evolution, session: Session, messages: list[dict]) -> int:
    """Responde às mensagens recém-chegadas que batem com uma automação ligada."""
    account, now, sent = evolution.account, datetime.now(UTC), 0
    for message in sorted(messages, key=lambda m: m["at"]):
        if message.get("from_me") or now - message["at"] > _FRESH:
            continue
        automation = pick(session, account, message, now)
        if automation is None:
            continue
        chat = session.get(WaChat, (account, message["jid"]))
        text = render(automation.reply, message.get("sender") or (chat.name if chat else ""))
        number = (
            message["jid"]
            if message["jid"].endswith("@lid")
            else whatsapp.digits(message["jid"].split("@")[0])
        )
        record = WaAutomationRun(automation_id=automation.id, account=account, jid=message["jid"])
        try:
            answer = evolution.send_text(number, text)
        except EvolutionProblem as problem:
            record.ok, record.detail = False, str(problem)[:250]
            session.add(record)
            continue
        session.add(record)
        automation.runs = (automation.runs or 0) + 1
        automation.last_run_at = now
        sent += 1
        if isinstance(answer, dict) and answer.get("key"):
            answer["key"]["remoteJid"] = message["jid"]
            whatsapp.ingest(session, account, [answer])
        session.flush()
    return sent


def history(session: Session, automation_id: int, limit: int = 20) -> list[dict]:
    rows = session.scalars(
        select(WaAutomationRun)
        .where(WaAutomationRun.automation_id == automation_id)
        .order_by(WaAutomationRun.at.desc())
        .limit(limit)
    )
    return [
        {
            "jid": r.jid,
            "phone": whatsapp._pretty(whatsapp.phone_of(r.jid)),
            "at": whatsapp._aware(r.at).isoformat(),
            "ok": r.ok,
            "detail": r.detail,
        }
        for r in rows
    ]
