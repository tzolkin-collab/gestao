"""Hook do Claude Code que entrega a mesa do turno no meio do trabalho.

O app liga isto só nas execuções dele (pela opção --settings, nada é salvo):
- depois de cada ação (PostToolUse), as notas novas do outro agente e os recados do
  usuário entram como contexto, sem o Claude precisar pedir;
- quando ele vai terminar (Stop) e o usuário escreveu algo que ele ainda não viu, ele
  não termina: recebe o recado e continua.

Roda como arquivo solto (sem importar o app), para custar pouco a cada ação.
Uso: python mesa_hook.py <porta> <pasta-de-estado> post|stop
"""

import json
import os
import sys
import urllib.request
from pathlib import Path


def news(port: str, state: str) -> dict:
    chat, by = os.environ.get("GESTAO_CHAT_ID", ""), os.environ.get("GESTAO_AGENT", "")
    if not chat or not by:
        return {}
    token = (Path(state) / "ponte.token").read_text(encoding="utf-8").strip()
    body = json.dumps({"action": "board_read", "params": {"chat": chat, "by": by}}).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/ai/sessions/call",
        data=body,
        headers={"Content-Type": "application/json", "x-gestao-token": token},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        answer = json.loads(response.read())
    return answer.get("data") or {} if answer.get("ok") else {}


def main() -> None:
    port, state, event = sys.argv[1], sys.argv[2], sys.argv[3]
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    try:
        data = news(port, state)
    except Exception:  # noqa: BLE001 — o hook nunca atrapalha o Claude
        return
    text = str(data.get("delivery") or "")
    if not text:
        return
    if event == "stop":
        from_user = "usuário escreveu" in text
        if from_user or not payload.get("stop_hook_active"):
            print(json.dumps({"decision": "block", "reason": text}))
        return
    out = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
