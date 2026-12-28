"""Aviso no celular quando uma resposta demorada da IA fica pronta.

O PC pede o aviso à nuvem (`/api/v1/push/send`), que entrega aos aparelhos que
ligaram os avisos. Resposta rápida não avisa: quem perguntou ainda está olhando.
Quem liga e desliga esse aviso é a tela de avisos do celular (a nuvem confere).
"""

import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from gestao.config import Settings
from gestao.services import preferences

log = logging.getLogger(__name__)

# Abaixo disso a resposta chegou enquanto a pessoa ainda olhava a tela (o valor de fábrica
# de "aviso_segundos", em Configurações › Avisos).
SLOW_SECONDS = 60
_TITLES = {"done": "A IA terminou", "failed": "A IA parou com erro"}

Send = Callable[[dict[str, str]], Any]


def notice_for(
    chat: dict[str, Any], state: str, seconds: float, slow: float = SLOW_SECONDS
) -> dict[str, str] | None:
    """O aviso deste fim de turno, ou nada se ele não merece um."""
    if state not in _TITLES or seconds < slow:
        return None
    # Sub-sessão aberta por outra IA entrega o resultado à mãe, não ao usuário.
    if chat.get("parent") and not chat.get("manual"):
        return None
    replies = [m for m in chat.get("messages", []) if m.get("role") != "user"]
    answer = _plain(replies[-1].get("text", "")) if replies else ""
    title = str(chat.get("title") or "Conversa").strip()
    body = title if state == "failed" or not answer else f"{title}\n{answer}"
    chat_id = str(chat.get("id", ""))
    return {
        "kind": "ia",
        "title": _TITLES[state],
        "body": body[:400],
        "url": f"/ia#{chat_id}" if chat_id else "/ia",
        "tag": f"ia-{chat_id}"[:40],
    }


def _plain(text: str) -> str:
    """O começo da resposta, sem blocos de código nem marcação."""
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"[#*_`>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()[:200]


def ai_finished(
    settings: Settings,
    chat: dict[str, Any],
    state: str,
    seconds: float,
    send: Send | None = None,
    show: Callable[[str, str], None] | None = None,
) -> threading.Thread | None:
    """Pede o aviso sem segurar o turno: a rede fica numa linha própria. `show` mostra o
    mesmo aviso no Windows."""
    wanted = preferences.load(settings.vault_dir)
    notice = notice_for(chat, state, seconds, wanted["aviso_segundos"])
    if notice is None:
        return None
    if show is not None and wanted["aviso_windows"]:
        show(notice["title"], notice["body"])
    if not settings.remote_notify_ai or not wanted["aviso_celular"]:
        return None
    if send is None:
        from gestao.sync import build_remote

        remote = build_remote(settings)
        if remote is None:
            return None
        send = remote.notify

    def work() -> None:
        try:
            send(notice)
        except Exception as error:  # noqa: BLE001 — aviso que falha não derruba nada
            log.warning("aviso no celular não saiu: %s", error)

    thread = threading.Thread(target=work, name="aviso-celular", daemon=True)
    thread.start()
    return thread
