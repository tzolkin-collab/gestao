"""O que a voz resolve sem chamar agente nenhum.

Um pedido falado que vira turno de agente leva de 8 a 16 segundos mesmo quando a resposta
é uma frase (medido nas conversas faladas de 17 e 18/12). Duas coisas não precisam disso:

- `noise`: o que o whisper inventa no silêncio ou tira do barulho ("Transcrição e Legendas
  pela comunidade Amara.org", a mesma palavra repetida). Não é pedido: some.
- `instant`: perguntas de resposta certa e curta (que horas são, que dia é hoje, quantas
  tarefas atrasadas, o que tem para hoje). A resposta sai na hora, dos dados do sistema.

Tudo aqui é função de texto, sem rede e sem áudio, e tem teste. O casamento é estreito de
propósito: na dúvida o pedido segue para o agente, que entende o resto.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import date, datetime
from typing import Any

from gestao.services import brand

# Frases que o whisper escreve quando não há fala (vêm das legendas com que foi treinado).
_HALLUCINATIONS = (
    "legendas pela comunidade",
    "transcricao e legendas",
    "amara org",
    "legendado por",
    "legendas por",
    "obrigado por assistir",
    "obrigada por assistir",
    "inscreva se no canal",
    "se inscreva no canal",
    "ate o proximo video",
    "ative o sininho",
)
_OPEN = {"a_fazer", "em_andamento"}
_WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
_MONTHS = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
_POLITE = {"por", "favor", "ai", "agora", "me", "diz", "fala", "sabe", "e"}


# Voltar a uma conversa falada de antes: "volta naquela conversa do onboarding".
_BACK = re.compile(
    r"\b(volta|voltar|volte|retoma|retomar|retome|continua|continuar|continue|abre|abrir|reabre)\b"
)
_CHAT = re.compile(r"\b(conversa|sessao|instancia|assunto|papo|aquela|naquela|aquilo|naquilo)\b")
_LAST = re.compile(r"\b(ultima|anterior|passada|de antes)\b")
_FILLER = {
    "volta", "voltar", "volte", "retoma", "retomar", "retome", "continua", "continuar",
    "continue", "abre", "abrir", "reabre", "conversa", "sessao", "instancia", "assunto",
    "papo", "aquela", "naquela", "aquilo", "naquilo", "ultima", "anterior", "passada",
    "antes", "para", "pela", "pelo", "sobre", "onde", "como", "quando", "esse",
    "essa", "isso", "aqui", "favor", "voce", "gente", "nossa", "nosso", "minha", "tinha",
    "estava", "estavamos", "falando", "falamos", "falou", "falei", "fazendo", "pediu", "pedi",
}  # fmt: skip


def wants_back(text: str) -> bool:
    """O pedido fala em voltar a uma conversa? (Barato: decide se vale buscar a lista.)"""
    said = plain(text)
    return bool(_BACK.search(said) and _CHAT.search(said)) and len(said.split()) <= 16


def resume_target(text: str, chats: list[dict[str, Any]], current: str = "") -> str:
    """A conversa falada a que o pedido quer voltar, ou vazio. `chats` são as conversas do
    Atom, a mais recente primeiro, cada uma com id e título (o primeiro pedido dela).

    Só vale quando ele pede para voltar ("volta", "retoma", "continua") e fala de uma
    conversa. Escolhe pelo assunto (palavras do pedido que estão no título); "a última"
    ou "a anterior", sem assunto, é a mais recente que não é a atual."""
    said = plain(text)
    if not wants_back(text):
        return ""
    others = [c for c in chats if c.get("id") and c.get("id") != current]
    topic = {w for w in said.split() if len(w) >= 4 and w not in _FILLER}
    best, score = "", 0
    for chat in others:
        title = set(plain(str(chat.get("title") or "")).split())
        hits = len(topic & title)
        if hits > score:
            best, score = str(chat["id"]), hits
    if best:
        return best
    if _LAST.search(said) and not topic and others:
        return str(others[0]["id"])
    return ""


def plain(text: str) -> str:
    """Minúsculo, sem acento, só palavras separadas por um espaço."""
    bare = unicodedata.normalize("NFKD", text.lower())
    return " ".join(re.findall(r"\w+", "".join(c for c in bare if not unicodedata.combining(c))))


def noise(text: str) -> bool:
    """A transcrição é invenção do whisper, e não algo que alguém pediu?"""
    said = plain(text)
    if not said:
        return True
    if any(phrase in said for phrase in _HALLUCINATIONS):
        return True
    words = said.split()
    # A mesma palavra tomando a frase ("não não não não não"): laço do modelo no barulho.
    return len(words) >= 4 and Counter(words).most_common(1)[0][1] / len(words) >= 0.7


def clean(text: str) -> str:
    """O ditado sem as frases que o whisper inventa no silêncio ("Legendas pela comunidade
    Amara.org", "Inscreva-se no canal"): elas entravam no pedido como se o usuário tivesse
    falado. Cada frase é julgada sozinha; o que ele disse fica como veio."""
    kept = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s and not noise(s)]
    return " ".join(kept)


def _day(day: date) -> str:
    return f"{day.day} de {_MONTHS[day.month - 1]}"


def _clock(now: datetime) -> str:
    if now.minute == 0:
        return f"São {now.hour} horas." if now.hour != 1 else "É uma hora."
    return f"São {now.hour} e {now.minute}."


def _due(task: dict[str, Any]) -> date | None:
    try:
        return date.fromisoformat(str(task.get("due_on") or "")[:10])
    except ValueError:
        return None


def open_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in tasks if t.get("status") in _OPEN and not t.get("deleted_at")]


def _names(tasks: list[dict[str, Any]], most: int = 3) -> str:
    titles = [str(t.get("title") or "").strip().rstrip(".") for t in tasks[:most]]
    titles = [t for t in titles if t]
    if not titles:
        return ""
    listed = titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + " e " + titles[-1]
    more = len(tasks) - len(titles)
    return listed + (f", e mais {more}" if more > 0 else "")


def _overdue(tasks: list[dict[str, Any]], today: date) -> str:
    late = sorted(
        (t for t in open_tasks(tasks) if (_due(t) or today) < today),
        key=lambda t: _due(t) or today,
    )
    if not late:
        return "Nenhuma tarefa atrasada."
    oldest = late[0]
    count = "Uma tarefa atrasada" if len(late) == 1 else f"{len(late)} tarefas atrasadas"
    title = str(oldest.get("title") or "").strip().rstrip(".")
    return f"{count}. A mais antiga é {title}, de {_day(_due(oldest) or today)}."


def _today(tasks: list[dict[str, Any]], today: date) -> str:
    opened = open_tasks(tasks)
    due = [t for t in opened if _due(t) == today]
    late = sum(1 for t in opened if (_due(t) or today) < today)
    tail = ""
    if late:
        tail = " Tem também uma atrasada." if late == 1 else f" Tem também {late} atrasadas."
    if not due:
        return "Nada com prazo para hoje." + tail
    count = "Uma tarefa para hoje" if len(due) == 1 else f"{len(due)} tarefas para hoje"
    return f"{count}: {_names(due)}." + tail


def camera(text: str) -> str:
    """O pedido é para o modo câmera? "abrir", "fechar" ou vazio. Só a frase curta e
    direta ("modo câmera", "abre a câmera", "fecha o modo câmera"): o resto é do agente."""
    words = [w for w in plain(text).split() if w not in _POLITE and w != brand.call_word()]
    said = " ".join(words)
    if not words or len(words) > 6:
        return ""
    if re.fullmatch(r"(fech\w+|sai\w*|deslig\w+|encerr\w+) (d?[ao] )?(modo )?camera", said):
        return "fechar"
    verb = r"(abr\w+|lig\w+|ativ\w+|entr\w+|inici\w+)"
    if re.fullmatch(rf"{verb} ((n?[ao]|em) )?(modo )?camera|((n?[ao]|em) )?modo camera", said):
        return "abrir"
    return ""


_BOARD = r"(quadro|desenho|explicacao|diagrama|modelo|visualizacao|widget)s?"


def bring(text: str) -> str:
    """O nome do quadro que ele pediu para trazer de volta ("traz o quadro do foguete",
    "reabre o foguete"), ou vazio. Quem decide se existe é o app: sem achar um quadro
    com esse nome, o pedido segue para o agente como qualquer outro."""
    words = [w for w in plain(text).split() if w not in _POLITE and w != brand.call_word()]
    said = " ".join(words)
    if not 2 <= len(words) <= 10:
        return ""
    verb = r"(traz\w*|tras|abr[ae]\w*|mostr\w+|reabr\w+|volt\w+|poe|coloc\w+|puxa\w*)"
    again = r"( (de novo|de volta|ai|pra mim|para mim|na tela|pra ca))*"
    art = r"( (o|a|os|as|aquele|aquela|esse|essa|meu|minha|no|na|pro|para o|para a))?"
    named = re.fullmatch(
        rf"{verb}{again}{art} {_BOARD}( (do|da|de|dos|das|sobre|sobre o|sobre a))? (.+)", said
    )
    tail = r" (de novo|de volta|ai|na tela|pra mim|para mim)$"
    if named:
        return re.sub(tail, "", named.group(named.lastindex))
    # Sem dizer "quadro": só os verbos que falam de trazer de volta.
    back = re.fullmatch(rf"(traz\w*|tras|reabr\w+|puxa\w*){again}{art} (.+)", said)
    return re.sub(tail, "", back.group(back.lastindex)) if back else ""


def kind(text: str) -> str:
    """Que pergunta instantânea é esta: "hora", "data", "atrasadas", "hoje" ou vazio."""
    words = [w for w in plain(text).split() if w not in _POLITE and w != brand.call_word()]
    said = " ".join(words)
    if not words or len(words) > 9:
        return ""
    if re.fullmatch(r"que horas? (sao|tem|temos)?|que horas|horas", said.strip()):
        return "hora"
    if re.fullmatch(
        r"(que dia hoje|hoje que dia|qual a data( de hoje)?|que dia|qual a data)", said
    ):
        return "data"
    asks = bool({"quantas", "quais", "tem", "tenho", "temos", "alguma"} & set(words))
    if asks and "taref" in said and "atrasad" in said:
        return "atrasadas"
    plan = re.search(r"\b(pra|para|de) (fazer )?hoje\b", said) or said.endswith("tarefas hoje")
    wants = re.match(r"(o que|quais|que tarefas|tarefas)\b", said)
    if plan and wants and "ontem" not in words and "amanha" not in words:
        return "hoje"
    return ""


def needs_tasks(text: str) -> bool:
    return kind(text) in {"atrasadas", "hoje"}


def instant(text: str, now: datetime, tasks: list[dict[str, Any]] | None = None) -> str:
    """A resposta falada, pronta, ou vazio quando o pedido é para o agente. `tasks` são as
    tarefas do sistema; sem elas, as perguntas sobre tarefas seguem para o agente."""
    what = kind(text)
    if what == "hora":
        return _clock(now)
    if what == "data":
        return f"Hoje é {_WEEKDAYS[now.weekday()]}, {_day(now.date())}."
    if tasks is None:
        return ""
    if what == "atrasadas":
        return _overdue(tasks, now.date())
    if what == "hoje":
        return _today(tasks, now.date())
    return ""
