"""O idioma das telas. O português é o original; os outros são dicionários em `idiomas/`.

Nada é marcado no código das telas. Ao servir em outro idioma, o app troca os textos fixos
no *código-fonte* do template e do script, antes de os dados entrarem. Por isso o que a
pessoa escreveu nunca é traduzido, nem quando é igual a um texto da tela. Rótulos que nascem
no Python passam por `t()` ou são marcados com `Ui`, e só o que tem a marca é traduzido.

O que não está no dicionário aparece em português. `python -m gestao.i18n en` lista o que falta.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import BaseLoader, Environment, FileSystemLoader, select_autoescape

LANGUAGES = {"pt": "Português", "en": "English"}
_HERE = Path(__file__).parent
_FOLDER = _HERE / "idiomas"
_language: ContextVar[str] = ContextVar("idioma", default="pt")


class Ui(str):
    """Um texto do próprio app, que pode ser traduzido ao aparecer na tela."""

    __slots__ = ()


def ui(value: Any) -> Any:
    """Marca os textos de uma tabela de rótulos (os valores; as chaves ficam como estão)."""
    if isinstance(value, str):
        return Ui(value)
    if isinstance(value, dict):
        return {k: ui(v) for k, v in value.items()}
    if isinstance(value, tuple | list):
        return type(value)(ui(v) for v in value)
    return value


def current() -> str:
    return _language.get()


def use(language: str) -> None:
    _language.set(language if language in LANGUAGES else "pt")


def choose(preference: str, accept: str) -> str:
    """O escolhido em Configurações; no automático, o do navegador ou do Windows."""
    if preference in LANGUAGES:
        return preference
    first = accept.split(",")[0].split(";")[0].strip().lower()
    return "en" if first and first != "*" and not first.startswith("pt") else "pt"


@contextmanager
def original() -> Iterator[None]:
    """Em português, qualquer que seja a tela: o que é gravado no cofre não muda de idioma."""
    before = _language.set("pt")
    try:
        yield
    finally:
        _language.reset(before)


def dictionaries() -> list[Path]:
    return sorted(_FOLDER.glob("*.json"))


@lru_cache(maxsize=4)
def _read(language: str, _stamp: int) -> dict[str, str]:
    return json.loads((_FOLDER / f"{language}.json").read_text(encoding="utf-8"))


def catalog(language: str) -> dict[str, str]:
    file = _FOLDER / f"{language}.json"
    return _read(language, file.stat().st_mtime_ns) if file.is_file() else {}


def t(text: str, **values: Any) -> str:
    """O texto no idioma da tela. Com valores: `t("Faltam {n} dias", n=3)`."""
    if current() != "pt":
        text = catalog(current()).get(text, text)
    return text.format(**values) if values else str(text)


def shown(value: Any) -> Any:
    """Só o que é do app: um `Ui` traduzido; o que a pessoa escreveu, como está."""
    return t(value) if isinstance(value, Ui) else value


@lru_cache(maxsize=4)
def _patterns(language: str, stamp: int) -> list[tuple[re.Pattern[str], str]]:
    found = []
    for key, value in _read(language, stamp).items():
        if "{" in key and len(re.sub(r"\{\w+\}", "", key).strip()) > 7:
            parts = re.split(r"\{(\w+)\}", key)
            names = parts[1::2]
            if len(set(names)) == len(names):
                body = "".join(
                    f"(?P<g{p}>.+?)" if i % 2 else re.escape(p) for i, p in enumerate(parts)
                )
                found.append((re.compile(body, re.S), value))
    return found


def message(text: str) -> str:
    """Um aviso já montado, com nomes e números no meio (erros da API)."""
    if current() == "pt" or not isinstance(text, str):
        return text
    known = catalog(current())
    if text in known:
        return known[text]
    stamp = (_FOLDER / f"{current()}.json").stat().st_mtime_ns
    for pattern, value in _patterns(current(), stamp):
        if match := pattern.fullmatch(text):
            return re.sub(r"\{(\w+)\}", lambda m, f=match: f.groupdict().get(f"g{m[1]}", ""), value)
    return text


def marked(value: Any) -> Any:
    """Traduz os `Ui` de uma estrutura que vai virar JSON na tela."""
    if isinstance(value, Ui):
        return t(value)
    if isinstance(value, dict):
        return {k: marked(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [marked(v) for v in value]
    return value


_LABELS = frozenset({"label", "detail", "about", "said", "hint", "note", "error", "message"})


def payload(value: Any) -> Any:
    """Uma resposta da API: só os campos que levam texto do app, e só se estão no dicionário."""
    if isinstance(value, list):
        return [payload(v) for v in value]
    if isinstance(value, dict):
        return {
            k: message(v) if (k in _LABELS or k == "") and isinstance(v, str) else payload(v)
            for k, v in value.items()
        }
    return value


# ---- o tradutor de código-fonte ------------------------------------------------------------

Lookup = Callable[[str], str | None]
_TOKEN = re.compile("\ue000(\\d+)\ue001")
_WALL = "\ue002"  # um `{% ... %}`: separa frases, não entra nelas
_ATTRIBUTES = re.compile(
    r"""(?<=\s)(title|placeholder|aria-label|alt|lang|data-[a-z-]+)=("[^"]*"|'[^']*')"""
)
_TAG = re.compile(r"<!--.*?-->|</?[a-zA-Z](?:\"[^\"]*\"|'[^']*'|[^<>\"'])*>", re.S)


def _phrase(text: str, find: Lookup) -> str:
    """Um trecho sem marcação: `Abrir ⟦7⟧` procura "Abrir {0}" e devolve o ⟦7⟧ no lugar."""
    core = text.strip()
    if not re.search(r"[^\W\d_]", _TOKEN.sub("", core)):
        return text
    tokens: list[str] = []

    def number(match: re.Match[str]) -> str:
        tokens.append(match[0])
        return "{" + str(len(tokens) - 1) + "}"

    key = re.sub(r"\s+", " ", _TOKEN.sub(number, core))
    found = find(key)
    if found is None:
        return text
    for i, token in enumerate(tokens):
        found = found.replace("{" + str(i) + "}", token)
    start = text.index(core)
    return text[:start] + found + text[start + len(core) :]


def _markup(text: str, find: Lookup) -> str:
    """Texto com HTML: cada trecho entre marcas, e os atributos que a pessoa lê."""

    def plain(chunk: str) -> str:
        return "".join(
            part if part == _WALL else _phrase(part, find) for part in re.split(f"({_WALL})", chunk)
        )

    def attribute(match: re.Match[str]) -> str:
        quote = match[2][0]
        inner = "".join(
            part if part == _WALL else _phrase(part, find)
            for part in re.split(f"({_WALL})", match[2][1:-1])
        )
        return f"{match[1]}={quote}{inner}{quote}"

    out, at = [], 0
    for tag in _TAG.finditer(text):
        out += [plain(text[at : tag.start()]), _ATTRIBUTES.sub(attribute, tag[0])]
        at = tag.end()
    return "".join([*out, plain(text[at:])])


_JINJA = re.compile(r"\{#.*?#\}|\{%.*?%\}|\{\{.*?\}\}", re.S)
_JINJA_TEXT = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'")
_CODE = re.compile(r"(<(script|style)\b[^>]*>)(.*?)(</\2>)", re.S)


def translate_template(source: str, find: Lookup) -> str:
    kept: list[str] = []

    def literal(match: re.Match[str], block: str) -> str:
        if re.search(r"[=!]=\s*$", block[: match.start()]) or re.match(
            r"\s*(?:[=!]=|:)", block[match.end() :]
        ):
            return match[0]  # comparação ou chave de tabela: é um valor, não um texto
        quote = match[0][0]
        found = _markup(match[0][1:-1], find)
        same = found == match[0][1:-1]
        return match[0] if same else quote + found.replace(quote, "\\" + quote) + quote

    def keep(match: re.Match[str]) -> str:
        block = match[0]
        if not block.startswith("{#"):
            block = _JINJA_TEXT.sub(lambda m: literal(m, match[0]), block)
        kept.append(block)
        token = f"\ue000{len(kept) - 1}\ue001"
        return token if block.startswith("{{") else _WALL + token + _WALL

    def code(match: re.Match[str]) -> str:
        body = match[3]
        if match[2] == "script" and "application/json" not in match[1]:
            body = translate_script(body, find)
        kept.append(body)
        return f"{match[1]}{_WALL}\ue000{len(kept) - 1}\ue001{_WALL}{match[4]}"

    text = _markup(_CODE.sub(code, _JINJA.sub(keep, source)), find).replace(_WALL, "")
    while _TOKEN.search(text):  # um script guarda blocos dentro dele
        text = _TOKEN.sub(lambda m: kept[int(m[1])], text).replace(_WALL, "")
    return text


_BEFORE_REGEX = re.compile(r"(?:^|[(,=:\[!&|?{};+\-*%~^<>]|\b(?:return|typeof|case|in|of))\s*$")
# Texto comparado é um valor (o nome de uma pasta, uma tecla): traduzir quebraria a comparação.
_COMPARED_BEFORE = re.compile(r"[=!]==?\s*$")
_COMPARED_AFTER = re.compile(r"\s*[=!]==?")
_REGEX = re.compile(r"/(?![*/])(?:[^\\/\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*")


def translate_script(source: str, find: Lookup) -> str:
    """Troca os textos de um script: aspas e crases, nunca comentário nem expressão regular."""
    out: list[str] = []
    end = _script(source, 0, out, find, nested=False)
    return "".join(out) + source[end:]


def _script(src: str, at: int, out: list[str], find: Lookup, *, nested: bool) -> int:
    depth, start = 0, at
    while at < len(src):
        char = src[at]
        if char in "\"'":
            stop = at + 1
            while stop < len(src) and src[stop] != char:
                stop += 2 if src[stop] == "\\" else 1
            body = src[at + 1 : stop]
            clean = body.replace("\\" + char, char)
            compared = _COMPARED_BEFORE.search(src[max(0, at - 8) : at])
            compared = compared or _COMPARED_AFTER.match(src, stop + 1)
            found = clean if compared else _markup(clean, find)
            out.append(src[start:at])
            out.append(
                src[at : stop + 1]
                if found == clean
                else char + found.replace(char, "\\" + char) + char
            )
            at = start = stop + 1
        elif char == "`":
            out.append(src[start:at])
            at = start = _crase(src, at + 1, out, find)
        elif src.startswith("//", at):
            at = src.find("\n", at) if "\n" in src[at:] else len(src)
        elif src.startswith("/*", at):
            at = src.find("*/", at) + 2 or len(src)
        elif char == "/" and _BEFORE_REGEX.search(src[max(0, at - 40) : at]):
            match = _REGEX.match(src, at)
            at = match.end() if match else at + 1
        elif nested and char == "{":
            depth, at = depth + 1, at + 1
        elif nested and char == "}":
            if depth == 0:
                break
            depth, at = depth - 1, at + 1
        else:
            at += 1
    out.append(src[start:at])
    return at


def _crase(src: str, at: int, out: list[str], find: Lookup) -> int:
    """Um texto entre crases: as partes `${...}` viram {0}, {1}… na frase do dicionário."""
    kept: list[str] = []
    text: list[str] = []
    while at < len(src) and src[at] != "`":
        if src[at] == "\\":
            text.append(src[at : at + 2])
            at += 2
        elif src.startswith("${", at):
            inner: list[str] = []
            at = _script(src, at + 2, inner, find, nested=True) + 1
            kept.append("${" + "".join(inner) + "}")
            text.append(f"\ue000{len(kept) - 1}\ue001")
        else:
            text.append(src[at])
            at += 1
    done = _markup("".join(text), find)
    out.append("`" + _TOKEN.sub(lambda m: kept[int(m[1])], done) + "`")
    return at + 1


# ---- servir ---------------------------------------------------------------------------------


def environment(folder: Path, language: str, base: Environment) -> Environment:
    """O Jinja de um idioma: os templates traduzidos e os rótulos marcados com `Ui`."""

    def first(change: Callable[..., Any]) -> Callable[..., Any]:
        """Traduz antes de o filtro perder a marca."""
        return lambda value, *a, **kw: change(shown(value), *a, **kw)

    env = Environment(
        loader=Loader(folder, language),
        autoescape=select_autoescape(),
        finalize=lambda value: t(value) if isinstance(value, Ui) else value,
    )
    env.globals = base.globals  # o mesmo dicionário: o que entrar depois vale nos dois
    changed = ("lower", "capitalize", "safe", "uncapitalize")
    env.filters = {**base.filters, **{name: first(base.filters[name]) for name in changed}}
    env.policies["json.dumps_function"] = lambda value, **kw: json.dumps(marked(value), **kw)
    return env


class Loader(BaseLoader):
    """Os templates de sempre, com os textos trocados antes de o Jinja compilar."""

    def __init__(self, folder: Path, language: str) -> None:
        self.files = FileSystemLoader(folder)
        self.language = language

    def get_source(self, environment: Environment, template: str):
        source, name, fresh = self.files.get_source(environment, template)
        known = catalog(self.language)
        return (
            translate_template(source, known.get),
            name,
            lambda: fresh() and catalog(self.language) is known,
        )

    def list_templates(self) -> list[str]:
        return self.files.list_templates()


@lru_cache(maxsize=256)
def _script_file(path: Path, language: str, _stamp: int, _words: int) -> str:
    return translate_script(path.read_text(encoding="utf-8"), catalog(language).get)


def script(path: Path, language: str) -> str:
    words = (_FOLDER / f"{language}.json").stat().st_mtime_ns
    return _script_file(path, language, path.stat().st_mtime_ns, words)


# ---- o que falta ----------------------------------------------------------------------------

_HUMAN = re.compile(r"[À-ú]|^[A-Z{][^_/#.]*[a-zà-ú]{2}|[a-zà-ú]{2,} [a-zà-ú]{2,}")


def phrases(files: Iterable[Path]) -> dict[str, list[str]]:
    """Cada frase das telas e em que arquivos ela aparece."""
    found: dict[str, list[str]] = {}
    for file in files:

        def note(key: str, name: str = file.name) -> None:
            if _HUMAN.search(key) and name not in found.setdefault(key, []):
                found[key].append(name)

        change = translate_template if file.suffix == ".html" else translate_script
        change(file.read_text(encoding="utf-8"), note)
    return found


def screens() -> list[Path]:
    web = _HERE / "web"
    return sorted((web / "templates").rglob("*.html")) + sorted((web / "static/js").glob("*.js"))


if __name__ == "__main__":
    known = catalog(sys.argv[1] if len(sys.argv) > 1 else "en")
    sys.stdout.reconfigure(encoding="utf-8")
    for phrase, where in phrases(screens()).items():
        if phrase not in known:
            print(f"{phrase}\t{', '.join(where)}")
