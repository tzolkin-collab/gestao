"""A mesa do turno: um quadro que os agentes e o usuário dividem enquanto o turno roda.

Os dois agentes trabalham ao mesmo tempo e se coordenam escrevendo aqui (ferramentas
`mesa_escrever` e `mesa_ler`); o usuário escreve no meio do trabalho e o recado chega a
eles depois da próxima ação (hook do Claude Code) ou junto do resultado da próxima
ferramenta da Gestão (Antigravity). Fica na memória do app: no fim do turno as notas vão
para a resposta unificada, guardadas na conversa.
"""

import threading
from datetime import datetime
from typing import Any

from gestao.services.agent_engines import agent_label

USER = "user"
_lock = threading.Lock()
_boards: dict[str, list[dict[str, Any]]] = {}
_seen: dict[tuple[str, str], int] = {}  # (sessão, agente) -> quantas notas ele já leu
_open: set[str] = set()

NAMES = {"claude": "Claude Code", "antigravity": "Antigravity", USER: "Usuário"}


def open_board(chat_id: str) -> None:
    """Começa a mesa do turno, limpa."""
    with _lock:
        _boards[chat_id] = []
        for key in [k for k in _seen if k[0] == chat_id]:
            del _seen[key]
        _open.add(chat_id)


def is_open(chat_id: str) -> bool:
    with _lock:
        return chat_id in _open


NOTE_LIMIT = 900  # nota de agente: coordenação curta, não relatório


def check_note(text: str) -> None:
    """A mesa é o canal entre os agentes: nota curta e sem nada que vire botão para o usuário."""
    if any(f"```{kind}" in text for kind in ("opcoes", "widget", "sessao", "proximo")):
        raise ValueError(
            "A mesa é só entre os agentes: opções, quadros e perguntas ao usuário vão na "
            "resposta única do turno. Reescreva a nota sem o bloco."
        )
    if len(text) > NOTE_LIMIT:
        raise ValueError(
            f"Nota longa demais ({len(text)} caracteres; o limite é {NOTE_LIMIT}). Escreva em "
            "até 5 linhas só o que o outro agente precisa: o que você pegou, o arquivo, o "
            "achado ou a pergunta. O detalhe vai no seu relato final."
        )


def write(chat_id: str, by: str, text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ValueError("A nota está vazia.")
    if by != USER:
        check_note(text)
    text = text[:4000]
    note = {"by": by, "text": text, "at": datetime.now().isoformat(timespec="seconds")}
    with _lock:
        board = _boards.setdefault(chat_id, [])
        board.append(note)
        if by != USER:
            # Quem escreve já leu o que veio antes (respondeu a isso) e a própria nota.
            _seen[(chat_id, by)] = len(board)
            note.setdefault("read_by", []).append(by)
    return note


def note(by: str, text: str) -> dict[str, Any]:
    """Um recado deixado fora do turno (a mesa fechada): quem guarda é a conversa."""
    text = (text or "").strip()[:4000]
    if not text:
        raise ValueError("A nota está vazia.")
    return {"by": by, "text": text, "at": datetime.now().isoformat(timespec="seconds")}


def restore(chat_id: str, left: list[dict[str, Any]]) -> None:
    """Põe na mesa recém-aberta os recados guardados desde o último turno: cada agente
    recebe os do outro na primeira leitura, como qualquer nota."""
    with _lock:
        board = _boards.setdefault(chat_id, [])
        for item in left:
            if item.get("text") and item.get("by"):
                board.append({"by": item["by"], "text": item["text"], "at": item.get("at", "")})
                board[-1]["read_by"] = [item["by"]]


def unread(chat_id: str, agent: str) -> list[dict[str, Any]]:
    """As notas que este agente ainda não viu (as dele ficam de fora), e marca como lidas."""
    with _lock:
        board = _boards.get(chat_id, [])
        start = _seen.get((chat_id, agent), 0)
        fresh = [n for n in board[start:] if n["by"] != agent]
        _seen[(chat_id, agent)] = len(board)
        for note in fresh:
            readers = note.setdefault("read_by", [])
            if agent not in readers:
                readers.append(agent)
        return [dict(n) for n in fresh]


def notes(chat_id: str) -> list[dict[str, Any]]:
    with _lock:
        return [dict(n) for n in _boards.get(chat_id, [])]


def close_board(chat_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Fecha a mesa: devolve (todas as notas, recados do usuário que ninguém leu). Os não
    lidos continuam guardados para o próximo turno, que começa com eles."""
    with _lock:
        board = _boards.get(chat_id, [])
        missed = [dict(n) for n in board if n["by"] == USER and not n.get("read_by")]
        everything = [dict(n) for n in board]
        _boards[chat_id] = [n for n in board if n["by"] == USER and not n.get("read_by")]
        _open.discard(chat_id)
        for key in [k for k in _seen if k[0] == chat_id]:
            del _seen[key]
    return everything, missed


def take_unanswered(chat_id: str) -> list[dict[str, Any]]:
    """Recados do usuário que nenhum agente chegou a ver: o turno responde a eles em
    seguida. Ficam marcados, para não voltarem."""
    with _lock:
        fresh = [n for n in _boards.get(chat_id, []) if n["by"] == USER and not n.get("read_by")]
        for note in fresh:
            note["read_by"] = ["app"]
        return [dict(n) for n in fresh]


def take_missed(chat_id: str) -> list[dict[str, Any]]:
    """Recados guardados de um turno que já acabou: saem da mesa (viram a próxima mensagem)."""
    with _lock:
        if chat_id in _open:
            return []
        missed = [dict(n) for n in _boards.get(chat_id, []) if n["by"] == USER]
        _boards.pop(chat_id, None)
        return missed


def as_text(items: list[dict[str, Any]]) -> str:
    """Notas para o agente ler: quem escreveu, quando e o quê."""
    lines = []
    for note in items:
        who = NAMES.get(note["by"]) or agent_label(note["by"])
        lines.append(f"[{note['at'][5:16].replace('T', ' ')}] {who}: {note['text']}")
    return "\n".join(lines)


def delivery(items: list[dict[str, Any]]) -> str:
    """O bloco que vai junto de uma ferramenta (ou pelo hook): só quando há algo novo."""
    if not items:
        return ""
    users = any(n["by"] == USER for n in items)
    head = "Novas na mesa do turno"
    if users:
        head += " (o usuário escreveu enquanto você trabalhava: leve isso em conta agora)"
    return f"{head}:\n{as_text(items)}"
