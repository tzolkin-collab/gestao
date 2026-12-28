"""Quanto do contexto do Claude Code uma conversa ocupa.

Conversa que já rodou: o número é o que o próprio Claude Code registrou na última
resposta (`measured`), com os arquivos lidos e as saídas de comandos, que são quase
tudo numa sessão de trabalho. Conversa nova ainda não tem medida: entra uma estimativa
(cerca de 3,6 caracteres por token em português) do que o Claude Code carrega ao abrir:
o CLAUDE.md global e os da pasta de trabalho e acima dela, o índice de memória do
projeto, o custo fixo dos plugins ligados e das skills pessoais, e o texto da conversa.
"""

import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_CHARS_PER_TOKEN = 3.6
# Prompt de sistema e definição das ferramentas do Claude Code: não dá para medir
# daqui, então entra um valor fixo e marcado como estimativa.
SYSTEM_TOKENS = 18_000
# Janela de cada modelo. Os atuais têm 1 milhão; o Haiku 4.5 ficou nos 200 mil.
WINDOW = 1_000_000
_SMALL_WINDOW = {"claude-haiku-4": 200_000}
_USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_TAIL = 512 * 1024  # o registro passa de 100 MB: lê do fim para o começo, aos pedaços
_MAX_READ = 32 * 1024 * 1024
_SESSION_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
_IMPORT = re.compile(r"^@(\S+)\s*$", re.M)


def tokens(text: str) -> int:
    return math.ceil(len(text) / _CHARS_PER_TOKEN)


def _read(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _with_imports(file: Path, seen: set[Path]) -> str:
    """O arquivo e os `@arquivo.md` que ele importa (um nível de profundidade a mais)."""
    if file in seen or not file.is_file():
        return ""
    seen.add(file)
    text = _read(file)
    for name in _IMPORT.findall(text):
        target = (file.parent / name.replace("~", str(Path.home()))).resolve()
        if len(seen) < 40:
            text += _with_imports(target, seen)
    return text


def instruction_files(home: Path, cwd: Path) -> list[Path]:
    files = [home / ".claude" / "CLAUDE.md"]
    for folder in [cwd, *cwd.parents]:
        files += [folder / "CLAUDE.md", folder / "CLAUDE.local.md"]
    return [f for f in files if f.is_file()]


def memory_file(home: Path, cwd: Path) -> Path:
    """O Claude Code guarda a memória em ~/.claude/projects/<pasta codificada>/memory."""
    encoded = re.sub(r"[^A-Za-z0-9]", "-", str(cwd))
    return home / ".claude" / "projects" / encoded / "memory" / "MEMORY.md"


def window_of(model: str) -> int:
    return next((size for key, size in _SMALL_WINDOW.items() if model.startswith(key)), WINDOW)


def _session_file(home: Path, cwd: str, session: str) -> Path | None:
    if not _SESSION_ID.fullmatch(session):  # vira nome de arquivo: nada de `..` ou `*`
        return None
    projects = home / ".claude" / "projects"
    file = projects / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{session}.jsonl"
    # Pasta de nome longo ganha um sufixo no Claude Code: procura pelo id.
    return file if file.is_file() else next(projects.glob(f"*/{session}.jsonl"), None)


def _lines_from_end(file: Path) -> Iterator[bytes]:
    with file.open("rb") as handle:
        at = floor = handle.seek(0, 2)
        floor = max(floor - _MAX_READ, 0)
        rest = b""
        while at > floor:
            step = min(_TAIL, at - floor)
            at -= step
            handle.seek(at)
            first, *lines = (handle.read(step) + rest).split(b"\n")
            yield from reversed(lines)
            rest = first
        if at == 0:
            yield rest


def measured(home: Path, cwd: str, session: str) -> dict[str, Any] | None:
    """O contexto que o Claude Code registrou na última resposta desta sessão."""
    file = _session_file(home, cwd, session)
    if file is None:
        return None
    compacted: int | None = None  # resumiu depois da última resposta: vale o que sobrou
    try:
        for line in _lines_from_end(file):
            boundary = b'"compact_boundary"' in line
            if not boundary and not (b'"usage"' in line and b'"assistant"' in line):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("isSidechain"):  # subagente: o contexto é dele, não da conversa
                continue
            if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
                after = (row.get("compactMetadata") or {}).get("postTokens")
                if compacted is None and isinstance(after, int):
                    compacted = after
                continue
            message = row.get("message")
            if row.get("type") != "assistant" or not isinstance(message, dict):
                continue
            use = message.get("usage") or {}
            total = sum(int(use.get(key) or 0) for key in _USAGE_KEYS)
            if not total:  # aviso que o próprio CLI escreveu (limite, erro)
                continue
            return {
                "tokens": total if compacted is None else compacted,
                "model": str(message.get("model") or ""),
                "at": str(row.get("timestamp") or ""),
            }
    except OSError:
        return None
    return None


def _personal_skills(home: Path) -> int:
    total = 0
    for skill in (home / ".claude" / "skills").glob("*/SKILL.md"):
        head = _read(skill)[:1200]  # só nome e descrição ficam sempre carregados
        match = re.search(r"\A---\s*\n(.*?)\n---", head, re.S)
        total += tokens(match.group(1) if match else head[:300])
    return total


def estimate(
    home: Path,
    cwd: Path,
    conversation: str,
    plugin_costs: dict[str, int],
    window: int,
    *,
    measuring: bool = False,
    real: dict[str, Any] | None = None,
) -> dict[str, Any]:
    seen: set[Path] = set()
    files = instruction_files(home, cwd)
    instructions = sum(tokens(_with_imports(f, seen)) for f in files)
    memory = memory_file(home, cwd)
    memory_tokens = tokens(_read(memory)) if memory.is_file() else 0
    plugins = sum(plugin_costs.values()) + _personal_skills(home)
    parts = [
        ("Sistema e ferramentas", SYSTEM_TOKENS, "estimativa fixa do Claude Code"),
        ("Instruções", instructions, f"{len(seen)} arquivo(s) CLAUDE.md e importados"),
        ("Memória", memory_tokens, "MEMORY.md do projeto" if memory_tokens else "sem memória"),
        (
            "Plugins e skills",
            plugins,
            f"{len(plugin_costs)} plugin(s) medidos"
            + (", medindo os demais…" if measuring else ""),
        ),
    ]
    window = window or window_of(real["model"] if real else "")
    if real:
        # O total é medido; o que se carrega ao abrir segue estimado, e o resto é a
        # conversa com os arquivos lidos e as saídas de comandos.
        total = real["tokens"]
        rest = max(total - sum(p[1] for p in parts), 0)
        parts.append(("Conversa, arquivos e comandos", rest, "o que não é carga inicial"))
    else:
        parts.append(("Conversa", tokens(conversation), "histórico enviado no turno"))
        total = sum(p[1] for p in parts)
    return {
        "measured": bool(real),
        "model": real["model"] if real else "",
        "at": real["at"] if real else "",
        "window": window,
        "total": total,
        "percent": round(100 * total / window, 1) if window else 0,
        "free": max(window - total, 0),
        "files": [str(f) for f in sorted(seen)],
        "parts": [
            {
                "label": label,
                "tokens": value,
                "percent": round(100 * value / window, 1) if window else 0,
                "detail": detail,
            }
            for label, value, detail in parts
        ],
    }
