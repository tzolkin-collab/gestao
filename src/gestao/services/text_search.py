"""Busca dentro do texto das páginas, como a busca de mensagens do WhatsApp: cada
linha que tem as palavras vira um resultado, com o trecho e a palavra marcada.

Sem acento e sem diferença de maiúsculas: "reuniao" acha "Reunião". Várias palavras
valem em qualquer ordem, todas na mesma linha. Entre barras (`/fatura \\d+/`) a busca
é uma expressão regular de verdade.
"""

from __future__ import annotations

import functools
import re
import unicodedata

from gestao.services import record_pages
from gestao.services.vault import Vault, VaultError

_CONTEXT = 50  # letras antes e depois do trecho achado
_PER_PAGE = 3  # linhas por página, para uma página não tomar a lista toda


@functools.lru_cache(maxsize=4096)  # as letras se repetem: a primeira busca fica bem mais rápida
def _fold_char(char: str) -> str:
    base = unicodedata.normalize("NFKD", char)
    plain = "".join(c for c in base if not unicodedata.combining(c))
    return (plain[:1] or char).lower()


def fold(text: str) -> str:
    """O texto sem acento e em minúsculas, com o mesmo tamanho (uma letra por letra),
    para a posição achada valer no texto original."""
    return "".join(_fold_char(c) for c in text)


def pattern(query: str) -> tuple[list[re.Pattern], bool] | None:
    """As expressões a achar e se valem sobre o texto dobrado (sem acento)."""
    query = query.strip()
    if len(query) >= 3 and query.startswith("/") and query.endswith("/"):
        try:
            return [re.compile(query[1:-1], re.I)], False
        except re.error:
            return None
    words = fold(query).split()
    if not words:
        return None
    return [re.compile(re.escape(w)) for w in dict.fromkeys(words)], True


def _snippet(line: str, spans: list[tuple[int, int]]) -> list[list]:
    """Pedaços do trecho, `[texto, marcado]`, em volta da primeira palavra achada."""
    first = min(s for s, _ in spans)
    start = max(0, first - _CONTEXT)
    last = max(e for s, e in spans if s - start < 160)
    end = min(len(line), last + _CONTEXT)
    end = min(end, start + 200)
    pieces: list[list] = []
    cursor = start
    for s, e in sorted(spans):
        s, e = max(s, cursor), min(e, end)
        if s >= e:
            continue
        if s > cursor:
            pieces.append([line[cursor:s], False])
        pieces.append([line[s:e], True])
        cursor = e
    if cursor < end:
        pieces.append([line[cursor:end], False])
    if start > 0:
        pieces.insert(0, ["…", False])
    if end < len(line):
        pieces.append(["…", False])
    return pieces


# As linhas de cada nota (com a versão sem acentos), guardadas enquanto a nota não
# muda: o Ctrl K busca a cada letra digitada e reler o cofre inteiro a cada vez pesava.
_LINES: dict[str, tuple[float, int, list[tuple[int, str, str]]]] = {}


def _lines(vault: Vault, note) -> list[tuple[int, str, str]] | None:
    key = f"{vault.root}|{note.path}"
    stamp = (note.modified.timestamp(), note.size)
    cached = _LINES.get(key)
    if cached is not None and cached[:2] == stamp:
        return cached[2]
    try:
        text = (vault.root / note.path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, VaultError):
        return None
    # Sem o topo, como o editor mostra: a linha achada é a mesma que ele abre.
    body = record_pages.split_front(text.replace("\r\n", "\n"))[1]
    lines = [
        (number, line, fold(line))
        for number, line in enumerate(body.split("\n"), start=1)
        if line.strip() and not line.lstrip().startswith(("<!--", "```"))
    ]
    _LINES[key] = (*stamp, lines)
    return lines


def search(vault: Vault, query: str, limit: int = 40, skip=lambda path: False) -> list[dict]:
    found = pattern(query)
    if found is None:
        return []
    regexes, folded = found
    hits: list[dict] = []
    for note in vault.notes():
        if skip(note.path):
            continue
        lines = _lines(vault, note)
        if lines is None:
            continue
        per_page = 0
        for number, line, plain in lines:
            haystack = plain if folded else line
            spans = []
            for regex in regexes:
                matches = [m.span() for m in regex.finditer(haystack) if m.end() > m.start()]
                if not matches:
                    break
                spans += matches
            else:
                spans = _shift(line, spans)
                if not spans:  # a regex só achou os espaços do começo da linha
                    continue
                hits.append(
                    {
                        "path": note.path,
                        "title": note.title,
                        "line": number,
                        "pieces": _snippet(line.strip(), spans),
                    }
                )
                per_page += 1
                if len(hits) >= limit:
                    return hits
                if per_page >= _PER_PAGE:
                    break
    return hits


def _shift(line: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """As posições na linha, já sem os espaços do começo que o trecho tira."""
    lead = len(line) - len(line.lstrip())
    return [(s - lead, e - lead) for s, e in spans if s >= lead]
