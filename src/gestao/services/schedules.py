"""Tarefas agendadas dos agentes: um pedido que roda sozinho em dias e hora marcados.

Cada agendamento escreve as respostas sempre na mesma conversa do chat, então o
histórico fica lá para ler. Os agendamentos ficam em
`Chats/.dados/agendadas.json`, no cofre.
"""

from __future__ import annotations  # `list` também é um método do ScheduleStore

import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from gestao.i18n import ui
from gestao.services import ai_sheet
from gestao.services.agents import (
    AGENTS,
    Agent,
    ChatStore,
    clean_options,
    pick_agents,
    run_turn,
)

log = logging.getLogger("gestao.schedules")

_FILE = "Chats/.dados/agendadas.json"
DAYS = ui(("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"))
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
_running: set[str] = set()
_lock = threading.Lock()


class ScheduleError(ValueError):
    pass


class ScheduleStore:
    def __init__(self, vault_root: Path) -> None:
        self.root = vault_root
        self.file = vault_root / _FILE

    def list(self) -> list[dict[str, Any]]:
        if not self.file.exists():
            return []
        items = json.loads(self.file.read_text(encoding="utf-8"))
        for item in items:
            item["running"] = item["id"] in _running
        return items

    def _write(self, items: list[dict[str, Any]]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        clean = [{k: v for k, v in i.items() if k != "running"} for i in items]
        self.file.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")

    def get(self, schedule_id: str) -> dict[str, Any]:
        found = next((i for i in self.list() if i["id"] == schedule_id), None)
        if found is None:
            raise LookupError("Agendamento não encontrado.")
        return found

    def save(self, data: dict[str, Any], schedule_id: str | None = None) -> dict[str, Any]:
        items = self.list()
        current = next((i for i in items if i["id"] == schedule_id), None) if schedule_id else None
        if schedule_id and current is None:
            raise LookupError("Agendamento não encontrado.")
        merged = {**(current or {}), **data}
        item = validate(merged)
        item.update(
            id=current["id"] if current else uuid4().hex[:12],
            last_run=(current or {}).get("last_run", ""),
            chat_id=(current or {}).get("chat_id", ""),
        )
        items = [i for i in items if i["id"] != item["id"]] + [item]
        self._write(items)
        return item

    def update_run(self, schedule_id: str, **fields: Any) -> None:
        items = self.list()
        for item in items:
            if item["id"] == schedule_id:
                item.update(fields)
        self._write(items)

    def delete(self, schedule_id: str) -> None:
        self._write([i for i in self.list() if i["id"] != schedule_id])


def validate(data: dict[str, Any]) -> dict[str, Any]:
    title = str(data.get("title", "")).strip()
    prompt = str(data.get("prompt", "")).strip()
    if not title or not prompt:
        raise ScheduleError("Dê um nome e escreva o pedido.")
    days = sorted({int(d) for d in data.get("days", []) if str(d).isdigit() and int(d) < 7})
    if not days:
        raise ScheduleError("Escolha ao menos um dia.")
    time = str(data.get("time", "")).strip()
    if not _TIME.fullmatch(time):
        raise ScheduleError("Hora no formato 08:30.")
    able = {**AGENTS, **ai_sheet.allowed("agendar")}
    agents = [a for a in data.get("agents", []) if a in able]
    if not agents:
        raise ScheduleError("Escolha ao menos uma IA que possa rodar sozinha.")
    try:
        options = clean_options(data.get("options"))
    except ValueError as error:
        raise ScheduleError(str(error)) from None
    return {
        "title": title[:80],
        "prompt": prompt,
        "days": days,
        "time": time,
        "agents": agents,
        "options": options,
        "enabled": bool(data.get("enabled", True)),
    }


def due(item: dict[str, Any], now: datetime) -> bool:
    if not item.get("enabled") or now.weekday() not in item["days"]:
        return False
    if now.strftime("%H:%M") < item["time"]:
        return False
    return not str(item.get("last_run", "")).startswith(now.date().isoformat())


def run(
    store: ScheduleStore,
    item: dict[str, Any],
    agents: dict[str, Agent],
    timeout: int,
    turn: Callable[[str, str, list[Agent]], Any] | None = None,
) -> str:
    """Roda o agendamento agora, na conversa dele. Devolve o id da conversa.
    `turn` é a porta dos turnos do app (o executor das sessões): por ela o agendamento
    respeita a sessão ocupada e fica gravado como qualquer outro turno. Sem ela (uso
    avulso, testes), o turno roda direto."""
    with _lock:
        if item["id"] in _running:
            return item.get("chat_id", "")
        _running.add(item["id"])
    try:
        chats = ChatStore(store.root)
        chat_id = item.get("chat_id", "")
        try:
            chat = chats.get(chat_id) if chat_id else None
        except (LookupError, ValueError):
            chat = None
        if chat is None:
            chat = chats.create(item["options"], title=f"Agendada: {item['title']}")
        else:
            chat = chats.update(chat["id"], lambda fresh: fresh.update(options=item["options"]))
        store.update_run(
            item["id"], chat_id=chat["id"], last_run=datetime.now().isoformat(timespec="minutes")
        )
        chosen = pick_agents(agents, item["agents"])
        if not chosen:  # a IA dele foi apagada
            raise ScheduleError(f"“{item['title']}” ficou sem IA. Edite e escolha outra.")
        if turn is not None:
            turn(chat["id"], item["prompt"], chosen)
        else:
            for _ in run_turn(chats, chat["id"], item["prompt"], chosen, store.root, timeout):
                pass
        return chat["id"]
    finally:
        with _lock:
            _running.discard(item["id"])


def run_due(
    store: ScheduleStore,
    agents: dict[str, Agent],
    timeout: int,
    now: datetime,
    turn: Callable[[str, str, list[Agent]], Any] | None = None,
) -> int:
    count = 0
    for item in store.list():
        if due(item, now):
            try:
                run(store, item, agents, timeout, turn)
            except Exception:  # noqa: BLE001 — um agendamento com erro não segura os outros
                log.exception("agendamento %s (%s) falhou", item.get("id"), item.get("title"))
            count += 1
    return count
