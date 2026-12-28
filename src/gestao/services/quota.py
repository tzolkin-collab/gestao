"""Cota dos agentes, como os próprios CLIs informam.

- Antigravity: `agy usage --json` diz quanto resta de cada grupo de modelos (semanal e
  de 5 horas) e quando renova.
- Claude Code: não tem comando para isso; cada turno traz um evento `rate_limit_event`
  com o estado do limite (dentro, perto do fim, bloqueado), a janela e a hora em que
  renova. O app guarda o último e diz há quanto tempo foi lido. Ele só traz percentual
  quando o limite está perto.
"""

import json
import shlex
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_lock = threading.Lock()
_file: Path | None = None
_agy = ""
_claude: dict[str, Any] = {}
_cache: tuple[float, dict[str, Any]] | None = None
_TTL = 60  # segundos: a tela pergunta de novo a cada abertura do painel
_asking = threading.Event()  # uma consulta ao CLI por vez, em segundo plano

WINDOWS = {
    "five_hour": "5 horas",
    "seven_day": "semanal",
    "seven_day_opus": "semanal (Opus)",
    "seven_day_sonnet": "semanal (Sonnet)",
    "weekly": "semanal",
    "5h": "5 horas",
    "overage": "uso extra",
}
_PARTS = {"overage": "uso extra", "opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku"}


def window_label(key: str) -> str:
    """Nome de um limite para a tela. Os serviços criam chaves novas sem avisar
    (`seven_day_overage_included`): a base conhecida vira o nome e o resto, um detalhe
    entre parênteses, em vez de a chave crua aparecer no painel."""
    key = str(key or "")
    if key in WINDOWS:
        return WINDOWS[key]
    for base in sorted(WINDOWS, key=len, reverse=True):
        if key.startswith(base + "_"):
            extra = [_PARTS[p] for p in key[len(base) + 1 :].split("_") if p in _PARTS]
            return WINDOWS[base] + (f" ({', '.join(extra)})" if extra else "")
    return key.replace("_", " ") or "limite"


STATES = {"allowed": "ok", "allowed_warning": "perto", "rejected": "bloqueado"}


def configure(file: Path | None, antigravity_command: str = "") -> None:
    """Onde a última leitura do Claude fica guardada e qual é o executável do Antigravity."""
    global _file, _agy, _claude, _cache
    with _lock:
        _file, _cache, _claude = file, None, {}
        try:
            _agy = shlex.split(antigravity_command, posix=False)[0].strip('"')
        except (ValueError, IndexError):
            _agy = ""
        if file is not None and file.exists():
            try:
                _claude = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _claude = {}


def note_claude(info: Any) -> None:
    """Guarda o `rate_limit_info` que o Claude Code mandou no turno."""
    if not isinstance(info, dict) or not info.get("status"):
        return
    reset = info.get("resetsAt")
    entry = {
        "status": str(info["status"]),
        "window": str(info.get("rateLimitType") or ""),
        "resets_at": (
            datetime.fromtimestamp(reset, UTC).isoformat(timespec="seconds")
            if isinstance(reset, (int, float))
            else ""
        ),
        "seen_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    used = info.get("utilization")
    if isinstance(used, (int, float)):
        entry["used_percent"] = round(used * 100 if used <= 1 else used)
    with _lock:
        # Uma janela bloqueada ou perto do fim não é apagada por outra que está folgada.
        _claude[entry["window"] or "geral"] = entry
        if _file is not None:
            try:
                _file.parent.mkdir(parents=True, exist_ok=True)
                _file.write_text(json.dumps(_claude, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass


def claude(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    with _lock:
        entries = [dict(e) for e in _claude.values()]
    rows = []
    for e in sorted(entries, key=lambda e: e.get("window", "")):
        renewed = bool(e["resets_at"]) and datetime.fromisoformat(e["resets_at"]) <= now
        state = "ok" if renewed else STATES.get(e["status"], "ok")
        rows.append(
            {
                "window": window_label(e["window"]),
                "state": state,
                "renewed": renewed,  # a hora de renovar já passou desde a leitura
                "resets_at": "" if renewed else e["resets_at"],
                "used_percent": None if renewed else e.get("used_percent"),
                "seen_at": e["seen_at"],
            }
        )
    return {"rows": rows, "known": bool(rows)}


def _run_agy() -> dict[str, Any]:
    if not _agy or not Path(_agy).exists():
        return {"rows": [], "error": "O Antigravity não está instalado nesta máquina."}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        done = subprocess.run(  # noqa: S603 — executável configurado, argumentos fixos
            [_agy, "usage", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        data = json.loads(done.stdout[done.stdout.index("{") :])
        groups = data["command"]["data"]["groups"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return {"rows": [], "error": "O Antigravity não informou a cota (agy usage falhou)."}
    rows = []
    for group in groups:
        for bucket in group.get("buckets", []):
            left = bucket.get("remaining_fraction")
            if bucket.get("disabled") or not isinstance(left, (int, float)):
                continue  # limite desligado para este grupo
            percent = round(left * 100)
            rows.append(
                {
                    "group": str(group.get("name", "")),
                    "window": window_label(bucket.get("window", "")),
                    "left_percent": percent,
                    "state": "bloqueado" if percent <= 0 else "perto" if percent <= 15 else "ok",
                    "resets_at": str(bucket.get("reset_time") or ""),
                }
            )
    return {"rows": rows}


def antigravity(fresh: bool = False) -> dict[str, Any]:
    global _cache
    with _lock:
        if not fresh and _cache and time.time() - _cache[0] < _TTL:
            return _cache[1]
    data = _run_agy()
    with _lock:
        _cache = (time.time(), data)
    return data


def peek_antigravity() -> dict[str, Any]:
    """A última leitura, sem esperar o CLI (ele leva uns 4 s). Se ela está velha ou não
    existe, a consulta roda por trás e `checking` diz à tela para perguntar de novo."""
    with _lock:
        kept = _cache
        if kept and time.time() - kept[0] < _TTL:
            return kept[1]
        if not _asking.is_set():
            _asking.set()
            threading.Thread(target=_ask, name="cota", daemon=True).start()
    return {**(kept[1] if kept else {"rows": []}), "checking": True}


def _ask() -> None:
    try:
        antigravity(fresh=True)
    finally:
        _asking.clear()


def snapshot(fresh: bool = False, wait: bool = True) -> dict[str, Any]:
    agy = antigravity(fresh) if fresh or wait else peek_antigravity()
    return {"claude": claude(), "antigravity": agy}


def _when(iso: str) -> str:
    if not iso:
        return ""
    local = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    today = datetime.now().astimezone().date()
    day = "" if local.date() == today else f"{local:%d/%m} "
    return f", renova {day}às {local:%H:%M}"


def text(fresh: bool = True) -> str:
    """A cota em Markdown, para o comando /cota do chat."""
    data = snapshot(fresh)
    words = {"ok": "dentro do limite", "perto": "perto do limite", "bloqueado": "sem cota"}
    lines = ["**Claude Code**"]
    for row in data["claude"]["rows"]:
        used = f" ({row['used_percent']}% usado)" if row["used_percent"] is not None else ""
        note = " (a janela já renovou desde a leitura)" if row["renewed"] else ""
        seen = datetime.fromisoformat(row["seen_at"]).astimezone()
        lines.append(
            f"- Limite {row['window']}: {words[row['state']]}{used}{_when(row['resets_at'])}"
            f"{note}. Lido em {seen:%d/%m %H:%M}."
        )
    if not data["claude"]["rows"]:
        lines.append("- Sem leitura ainda: o Claude informa o limite a cada turno que roda.")
    lines.append("")
    lines.append("**Antigravity**")
    for row in data["antigravity"]["rows"]:
        lines.append(
            f"- {row['group']}, limite {row['window']}: resta {row['left_percent']}%"
            f"{_when(row['resets_at'])}."
        )
    if data["antigravity"].get("error"):
        lines.append(f"- {data['antigravity']['error']}")
    return "\n".join(lines)
