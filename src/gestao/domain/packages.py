"""O formato de um pacote: um arquivo JSON que descreve listas, visões e instruções.

As listas são só dados: o pior que uma ruim faz é aparecer feia, e remover apaga tudo o que
o pacote trouxe. A tela própria (`pagina`) é código, então roda isolada e sem internet, e só
alcança as listas do pacote e as que ele declarar aqui (`services/package_page.py`).

`parse` confere o arquivo e devolve a versão completa (com as chaves que faltavam); quem
escreveu errado recebe uma frase dizendo onde. `collections_of` transforma as listas nas
mesmas `Collection` das bases do gestão, então tabela, quadro, busca, API, webhooks e as
ferramentas da IA já sabem lidar com elas.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from gestao.domain.collections import (
    _COLOR_NAMES,
    _ICON,
    _PROJECT,
    _TAGS,
    CORE,
    PROJECT_COLORS,
    Collection,
    View,
)
from gestao.domain.properties import Kind, Option, Property
from gestao.models.package import RESERVED, model_for

FORMAT = 1
TYPES = {
    "texto": Kind.TEXT,
    "opcao": Kind.SELECT,
    "status": Kind.STATUS,
    "data": Kind.DATE,
    "hora": Kind.TIME,
    "dinheiro": Kind.MONEY,
    "numero": Kind.NUMBER,
    "progresso": Kind.PROGRESS,
    "link": Kind.URL,
    "projeto": Kind.RELATION,
    "contato": Kind.RELATION,
    "etiquetas": Kind.TAGS,
}
LAYOUTS = {"tabela": "table", "quadro": "board", "prazo": "list"}
_WIDTHS = {"texto": 200, "projeto": 200, "contato": 200, "etiquetas": 200, "link": 170}
# Tipos que existem uma vez só por lista, com o nome que o resto do app já conhece.
_ONLY = {"status": "status", "projeto": "project_id", "contato": "contact_id", "etiquetas": "tags"}
_CONTACT = dict(kind=Kind.RELATION, target="contatos", relation_attr="contact", width=200)
_COLORS = {name.lower(): color for color, name in _COLOR_NAMES.items()}
# Nomes que o menu e os endereços do gestão já usam.
_TAKEN = frozenset(CORE) | {
    "home", "comunicacoes", "calendario", "linha", "drive", "financeiro", "pc", "cadastros",
    "integracoes", "marketplace", "ia", "projeto", "contato", "nota", "registro",
}  # fmt: skip
_MAX = {
    "exemplos": 40,
    "listas": 5,
    "campos": 20,
    "opcoes": 30,
    "visoes": 8,
    "ler": 6,
    "escrever": 6,
    "chaves": 6,
    "passos": 12,
}
_MAX_HTML = 300_000
_MAX_WHOLE = 8_000_000  # uma página trazida de fora, com as bibliotecas dela dentro
_PRIVATE = re.compile(r"^[\d.]+$|\.(local|localhost|internal|test)$|^gestao\.tzolkin\.cloud$")
# O que só funcionaria com internet: dizer aqui é melhor que uma tela quebrada sem aviso.
_OUTSIDE = re.compile(
    r"<(?:script|link|img|iframe)\b[^>]*\s(?:src|href)\s*=(?!\s*[\"']?data:)", re.IGNORECASE
)

_CODE = re.compile(r"<script\b(?![^>]*\ssrc\s*=)[^>]*>.*?</script\s*>", re.IGNORECASE | re.DOTALL)


class PackageError(ValueError):
    """O arquivo do pacote tem um erro; a mensagem diz onde."""


def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:30].strip("-")


def _map(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise PackageError(f"{where} precisa ser um objeto JSON.")
    return value


def _items(source: Mapping[str, Any], name: str, where: str) -> list[Any]:
    value = source.get(name) or []
    if not isinstance(value, list):
        raise PackageError(f"{where}: “{name}” precisa ser uma lista.")
    if len(value) > _MAX[name]:
        raise PackageError(f"{where}: no máximo {_MAX[name]} em “{name}”.")
    return value


def _text(
    source: Mapping[str, Any], name: str, where: str, limit: int, default: str | None = None
) -> str:
    value = source.get(name)
    if value is None or value == "":
        if default is None:
            raise PackageError(f"{where}: falta “{name}”.")
        return default
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        raise PackageError(f"{where}: “{name}” precisa ser um texto.")
    text = str(value).strip()
    if len(text) > limit:
        raise PackageError(f"{where}: “{name}” passa de {limit} letras.")
    return text


def _known(source: Mapping[str, Any], names: tuple[str, ...], where: str) -> None:
    if extra := [str(k) for k in source if k not in names]:
        raise PackageError(f"{where}: não conheço “{extra[0]}”. Vale: {', '.join(names)}.")


def _icon(source: Mapping[str, Any], where: str, default: str) -> str:
    icon = _text(source, "icone", where, 40, default)
    if not re.fullmatch(r"[a-z0-9-]+", icon):
        raise PackageError(f"{where}: “icone” é um nome da biblioteca Lucide, como `megaphone`.")
    return icon


def _options(field: Mapping[str, Any], where: str) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for index, raw in enumerate(_items(field, "opcoes", where)):
        option = {"nome": raw} if isinstance(raw, str) else _map(raw, f"{where}, opção")
        _known(option, ("chave", "nome", "cor"), f"{where}, opção")
        name = _text(option, "nome", f"{where}, opção", 40)
        color = _text(option, "cor", where, 20, "").lower()
        color = _COLORS.get(color, color) or PROJECT_COLORS[index % len(PROJECT_COLORS)]
        if color not in _COLOR_NAMES:
            raise PackageError(f"{where}: cor “{color}” não existe. Use {', '.join(_COLORS)}.")
        key = slug(_text(option, "chave", where, 40, name)).replace("-", "_")
        if not key or key in found:
            raise PackageError(f"{where}: a opção “{name}” está repetida ou sem nome.")
        found[key] = {"chave": key, "nome": name, "cor": color}
    if not found:
        raise PackageError(f"{where}: diga as opções em “opcoes”.")
    return list(found.values())


def _fields(source: Mapping[str, Any], where: str) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for raw in _items(source, "campos", where):
        raw = _map(raw, f"{where}, campo")
        _known(raw, ("chave", "nome", "tipo", "opcoes"), f"{where}, campo")
        name = _text(raw, "nome", f"{where}, campo", 40)
        here = f"{where}, campo “{name}”"
        kind = _text(raw, "tipo", here, 20, "texto").lower()
        if kind not in TYPES:
            raise PackageError(f"{here}: tipo “{kind}” não existe. Use {', '.join(TYPES)}.")
        key = _ONLY.get(kind)
        if key is None:
            key = slug(_text(raw, "chave", here, 40, name)).replace("-", "_")
            if not key or not key[0].isalpha():
                key = f"campo_{key}"
            if key in RESERVED or key in ("title", "icon", "notes", *_ONLY.values()):
                key = f"{key}_campo"
        if any(f["chave"] == key for f in fields):
            why = "só cabe um campo deste tipo" if kind in _ONLY else "o nome está repetido"
            raise PackageError(f"{here}: {why} na lista.")
        field = {"chave": key, "nome": name, "tipo": kind}
        if kind in ("opcao", "status"):
            field["opcoes"] = _options(raw, here)
        fields.append(field)
    return fields


def _find(fields: list[dict[str, Any]], name: Any, where: str) -> dict[str, Any]:
    wanted = slug(str(name))
    for field in fields:
        if wanted in (slug(field["chave"]), slug(field["nome"])):
            return field
    raise PackageError(f"{where}: a lista não tem o campo “{name}”.")


def _choice(field: dict[str, Any], name: Any, where: str) -> str:
    wanted = slug(str(name))
    for option in field.get("opcoes") or []:
        if wanted in (slug(option["chave"]), slug(option["nome"])):
            return option["chave"]
    raise PackageError(f"{where}: “{field['nome']}” não tem a opção “{name}”.")


_TITLE = {"chave": "title", "nome": "titulo", "tipo": "texto"}


def _views(source: Mapping[str, Any], fields: list[dict[str, Any]], where: str) -> list[dict]:
    views: list[dict[str, Any]] = []
    for raw in _items(source, "visoes", where):
        raw = _map(raw, f"{where}, visão")
        _known(
            raw,
            ("chave", "nome", "tipo", "agrupar", "filtros", "esconder", "ordem"),
            f"{where}, visão",
        )
        name = _text(raw, "nome", f"{where}, visão", 40)
        here = f"{where}, visão “{name}”"
        layout = _text(raw, "tipo", here, 20, "tabela").lower()
        if layout not in LAYOUTS:
            raise PackageError(f"{here}: tipo “{layout}” não existe. Use {', '.join(LAYOUTS)}.")
        view: dict[str, Any] = {"chave": slug(name) or "visao", "nome": name, "tipo": layout}
        if any(v["chave"] == view["chave"] for v in views):
            raise PackageError(f"{here}: o nome está repetido.")
        if layout != "tabela":
            wanted = ("opcao", "status") if layout == "quadro" else ("data",)
            group = raw.get("agrupar") or next(
                (f["chave"] for f in reversed(fields) if f["tipo"] in wanted), None
            )
            if layout == "quadro" and not raw.get("agrupar"):
                group = next((f["chave"] for f in fields if f["tipo"] == "status"), group)
            field = _find(fields, group, here) if group else None
            if field is None or field["tipo"] not in wanted:
                raise PackageError(
                    f"{here}: “agrupar” precisa ser um campo do tipo {' ou '.join(wanted)}."
                )
            view["agrupar"] = field["chave"]
        for part in ("filtros", "esconder"):
            chosen = {}
            for key, value in _map(raw.get(part) or {}, f"{here}, {part}").items():
                field = _find(fields, key, here)
                chosen[field["chave"]] = _choice(field, value, here)
            if chosen:
                view[part] = chosen
        if order := _text(raw, "ordem", here, 60, ""):
            field = _find([_TITLE, *fields], order.lstrip("-"), here)
            view["ordem"] = ("-" if order.startswith("-") else "") + field["chave"]
        views.append(view)
    if not views:
        views = [{"chave": "todos", "nome": "Todos", "tipo": "tabela"}]
        if any(f["tipo"] == "status" for f in fields):
            views.append(
                {"chave": "quadro", "nome": "Quadro", "tipo": "quadro", "agrupar": "status"}
            )
    return views


def _address(raw: dict[str, Any]) -> str:
    """O site que a página abre. Ele roda na origem dele, então não pode ser este gestão."""
    parts = urlsplit(_text(raw, "endereco", "Página", 300))
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or parts.username or _PRIVATE.search(host):
        raise PackageError("Página: o “endereco” precisa ser um site https, como https://site.com.")
    if raw.get("html") or raw.get("ler") or raw.get("escrever"):
        raise PackageError(
            "Página: com “endereco” a tela é de outro site e não alcança o gestão. Tire "
            "“html”, “ler” e “escrever”."
        )
    return urlunsplit(parts)


def _site(source: Mapping[str, Any], name: str, where: str, default: str | None = None) -> str:
    """Um endereço https da internet, nunca de dentro da rede."""
    text = _text(source, name, where, 300, default)
    if not text:
        return ""
    parts = urlsplit(text)
    host = parts.hostname or ""
    if parts.scheme != "https" or "." not in host or parts.username or _PRIVATE.search(host):
        raise PackageError(
            f"{where}: “{name}” precisa ser um endereço https, como https://site.com."
        )
    return urlunsplit(parts)


def _keys(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """As chaves que o app pede em Integrações. O valor nunca entra no arquivo."""
    found: list[dict[str, Any]] = []
    for item in _items(raw, "chaves", "O pacote"):
        item = _map(item, "Chave")
        _known(item, ("chave", "nome", "segredo", "opcional", "ajuda", "onde"), "Chave")
        name = _text(item, "nome", "Chave", 60)
        where = f"Chave “{name}”"
        key = slug(_text(item, "chave", where, 40, name)).replace("-", "_")
        if not key or any(k["chave"] == key for k in found):
            raise PackageError(f"{where}: o nome está repetido ou vazio.")
        found.append(
            {
                "chave": key,
                "nome": name,
                # Na dúvida é segredo: a tela mostraria inteiro o que não é.
                "segredo": item.get("segredo") is not False,
                "opcional": item.get("opcional") is True,
                "ajuda": _text(item, "ajuda", where, 300, ""),
                "onde": _site(item, "onde", where, ""),
            }
        )
    return found


def _steps(raw: Mapping[str, Any]) -> list[dict[str, str]]:
    steps = []
    for item in _items(raw, "passos", "O pacote"):
        item = _map({"texto": item} if isinstance(item, str) else item, "Passo")
        _known(item, ("texto", "link", "botao"), "Passo")
        link = _site(item, "link", "Passo", "")
        steps.append(
            {
                "texto": _text(item, "texto", "Passo", 500),
                "link": link,
                "botao": _text(item, "botao", "Passo", 40, "Abrir a página" if link else ""),
            }
        )
    return steps


def _service(raw: Any, keys: list[dict[str, Any]]) -> dict[str, Any]:
    """O serviço da internet com que a tela fala, sempre pelo servidor (services/app_keys.py)."""
    where = "Api"
    raw = _map(raw, where)
    _known(raw, ("endereco", "envio", "escrever"), where)
    address = _site(raw, "endereco", where)
    if urlsplit(address).query or urlsplit(address).fragment:
        raise PackageError(f"{where}: “endereco” vai sem ? e sem #.")
    send: dict[str, str] = {}
    if raw.get("envio"):
        given = _map(raw["envio"], f"{where}, envio")
        _known(given, ("onde", "nome", "valor"), f"{where}, envio")
        send = {
            "onde": _text(given, "onde", f"{where}, envio", 20, "cabecalho"),
            "nome": _text(given, "nome", f"{where}, envio", 60),
            "valor": _text(given, "valor", f"{where}, envio", 200),
        }
        if send["onde"] not in ("cabecalho", "parametro"):
            raise PackageError(f"{where}, envio: “onde” é cabecalho ou parametro.")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", send["nome"]) or not send["valor"].isprintable():
            raise PackageError(f"{where}, envio: “nome” leva só letras, números, - e _.")
        wanted = re.findall(r"\{(\w+)\}", send["valor"])
        if not wanted or any(w not in [k["chave"] for k in keys] for w in wanted):
            raise PackageError(
                f"{where}, envio: “valor” usa uma chave de “chaves”, como {{token}}."
            )
    return {"endereco": address, "envio": send, "escrever": raw.get("escrever") is True}


# Telas que são do próprio gestão, com servidor (services/social.py). Só os pacotes que vêm
# com ele podem pedir uma: um arquivo de fora nunca ganha código daqui.
NATIVE = ("youtube", "instagram")
# Telas que o gestão sempre teve e que viraram apps: já vêm instaladas, e tirar uma só a
# esconde. Os dados são do gestão, não do pacote.
SCREENS = {"contatos": "/c/contatos", "comunicacoes": "/comunicacoes", "drive": "/drive"}


def _page(raw: Any, name: str, icon: str, own: list[str], ours: bool = False) -> dict[str, Any]:
    """A tela do pacote e o que ela pode alcançar. As listas do próprio pacote não se
    declaram: são dele."""
    where = "Página"
    raw = _map(raw, where)
    names = ("nome", "icone", "html", "endereco", "completa", "ler", "escrever")
    _known(raw, (*names, "nativa", "tela") if ours else names, where)
    face = {"nome": _text(raw, "nome", where, 40, name), "icone": _icon(raw, where, icon)}
    if raw.get("tela"):
        if raw["tela"] not in SCREENS:
            raise PackageError("Página: esta tela do gestão não existe.")
        return {**face, "tela": raw["tela"]}
    if raw.get("nativa"):
        if raw["nativa"] not in NATIVE:
            raise PackageError("Página: esta tela do gestão não existe.")
        return {**face, "nativa": raw["nativa"]}
    if raw.get("endereco"):
        return {**face, "endereco": _address(raw)}
    html = raw.get("html")
    if not isinstance(html, str) or not html.strip():
        raise PackageError("Página: falta o “html”.")
    # Completa: a página traz o próprio estilo e abre como foi feita (`services/page_import.py`).
    whole = raw.get("completa") is True
    limit = _MAX_WHOLE if whole else _MAX_HTML
    if len(html) > limit:
        raise PackageError(f"Página: o “html” passa de {limit // 1000} mil letras.")
    # Dentro de uma biblioteca há etiquetas em texto; o que vale é a página em si.
    if _OUTSIDE.search(_CODE.sub("<script>", html) if whole else html):
        raise PackageError(
            "Página: a tela não alcança a internet nem outros arquivos. Ponha o script e o "
            "estilo dentro do html, e as imagens como data:."
        )
    access: dict[str, list[str]] = {}
    for part in ("escrever", "ler"):
        chosen = []
        for item in _items(raw, part, where):
            key = slug(str(item))
            if key not in CORE and key not in own:
                raise PackageError(f"Página: “{item}” não é uma lista. Use {', '.join(CORE)}.")
            if key not in (*own, *chosen, *access.get("escrever", ())):
                chosen.append(key)
        access[part] = chosen
    return {
        **face,
        "html": html,
        **({"completa": True} if whole else {}),
        "ler": access["ler"],
        "escrever": access["escrever"],
    }


def _examples(raw: Any, own: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Registros inventados, só para experimentar o pacote antes de instalar. Nunca entram no
    banco. Uma data pode ser relativa a hoje: "+2" ou "-10"."""
    where = "Exemplos"
    found: dict[str, list[dict[str, Any]]] = {}
    for name, rows in _map(raw, where).items():
        key = slug(str(name))
        if key not in own and key not in CORE:
            raise PackageError(f"{where}: “{name}” não é uma lista.")
        if not isinstance(rows, list) or len(rows) > _MAX["exemplos"]:
            raise PackageError(f"{where}, “{name}”: uma lista de até {_MAX['exemplos']} registros.")
        for row in rows:
            for value in _map(row, f"{where}, “{name}”").values():
                if not isinstance(value, str | int | float) or len(str(value)) > 300:
                    raise PackageError(f"{where}, “{name}”: cada campo é um texto ou número.")
        found[key] = [dict(row) for row in rows]
    return found


def parse(raw: Any, ours: bool = False) -> dict[str, Any]:
    """Confere o pacote e devolve ele completo. Recusa o que não conhece: um campo com o
    nome errado seria ignorado em silêncio, e quem escreveu acharia que funcionou."""
    raw = _map(raw, "O pacote")
    _known(
        raw,
        (
            "pacote", "chave", "nome", "versao", "icone", "descricao", "autor", "listas",
            "pagina", "instrucoes", "exemplos", "chaves", "passos", "api",
        ),
        "O pacote",
    )  # fmt: skip
    if raw.get("pacote", FORMAT) != FORMAT:
        raise PackageError("Este pacote é de uma versão mais nova do gestão.")
    name = _text(raw, "nome", "O pacote", 40)
    key = slug(_text(raw, "chave", "O pacote", 40, name))
    if not key:
        raise PackageError("O pacote: “chave” precisa ter letras.")
    icon = _icon(raw, "O pacote", "package")
    lists: list[dict[str, Any]] = []
    for item in _items(raw, "listas", "O pacote"):
        item = _map(item, "Lista")
        _known(
            item,
            (
                "chave", "nome", "singular", "novo", "icone", "titulo", "campos", "visoes",
                "concluido",
            ),
            "Lista",
        )  # fmt: skip
        label = _text(item, "nome", "Lista", 40)
        where = f"Lista “{label}”"
        list_key = slug(_text(item, "chave", where, 40, label))
        if not list_key or not list_key[0].isalpha():
            raise PackageError(f"{where}: “chave” precisa começar com uma letra.")
        if list_key in _TAKEN or any(x["chave"] == list_key for x in lists):
            raise PackageError(f"{where}: o nome “{list_key}” já é usado. Escolha outra “chave”.")
        fields = _fields(item, where)
        singular = _text(item, "singular", where, 40, label.lower())
        entry = {
            "chave": list_key,
            "nome": label,
            "singular": singular,
            "novo": _text(item, "novo", where, 40, f"Adicionar {singular}"),
            "icone": _icon(item, where, icon),
            "titulo": _text(item, "titulo", where, 40, "Título"),
            "campos": fields,
            "visoes": _views(item, fields, where),
        }
        if done := _text(item, "concluido", where, 40, ""):
            status = next((f for f in fields if f["tipo"] == "status"), None)
            if status is None:
                raise PackageError(f"{where}: “concluido” precisa de um campo do tipo status.")
            entry["concluido"] = _choice(status, done, where)
        lists.append(entry)
    if not lists and not raw.get("pagina"):
        raise PackageError("O pacote precisa de uma lista em “listas” ou de uma “pagina”.")
    spec = {
        "pacote": FORMAT,
        "chave": key,
        "nome": name,
        "versao": _text(raw, "versao", "O pacote", 20, "1.0"),
        "icone": icon,
        "descricao": _text(raw, "descricao", "O pacote", 300, ""),
        "autor": _text(raw, "autor", "O pacote", 60, ""),
        "listas": lists,
        "instrucoes": _text(raw, "instrucoes", "O pacote", 4000, ""),
    }
    if raw.get("pagina"):
        spec["pagina"] = _page(raw["pagina"], name, icon, [x["chave"] for x in lists], ours)
    if raw.get("exemplos"):
        spec["exemplos"] = _examples(raw["exemplos"], [x["chave"] for x in lists])
    if keys := _keys(raw):
        spec["chaves"] = keys
    if steps := _steps(raw):
        spec["passos"] = steps
    if raw.get("api"):
        if "html" not in spec.get("pagina", {}):
            raise PackageError("Api: só um pacote com tela própria fala com um serviço.")
        spec["api"] = _service(raw["api"], keys)
    return spec


def _property(field: dict[str, Any]) -> Property:
    kind = field["tipo"]
    if kind == "projeto":
        return Property("project_id", field["nome"], **_PROJECT)
    if kind == "contato":
        return Property("contact_id", field["nome"], **_CONTACT)
    if kind == "etiquetas":
        return _TAGS
    return Property(
        field["chave"],
        field["nome"],
        TYPES[kind],
        options=tuple(Option(o["chave"], o["nome"], o["cor"]) for o in field.get("opcoes") or []),
        required=kind == "status",
        width=_WIDTHS.get(kind, 150),
    )


def _view(view: dict[str, Any]) -> View:
    order = view.get("ordem") or ""
    return View(
        view["chave"],
        view["nome"],
        layout=LAYOUTS[view["tipo"]],
        group_by=view.get("agrupar"),
        filters=MappingProxyType(view.get("filtros") or {}),
        exclude=MappingProxyType(view.get("esconder") or {}),
        sort=(order.lstrip("-"), "desc" if order.startswith("-") else "asc") if order else None,
    )


def _first_status(options: tuple[Option, ...]):
    def prepare(_session, record) -> None:
        if not record.status:
            record.status = options[0].value

    return prepare


def properties_of(item: dict[str, Any]) -> tuple[Property, ...]:
    """Os campos de uma lista de pacote, com os que toda lista tem."""
    return (
        Property("title", item["titulo"], Kind.TITLE, width=320),
        *(_property(field) for field in item["campos"]),
        _ICON,
        Property("notes", "Anotações", Kind.LONG_TEXT),
    )


def collections_of(spec: dict[str, Any]) -> list[Collection]:
    """As listas de um pacote já conferido, prontas para entrar em `COLLECTIONS`."""
    found = []
    for item in spec["listas"]:
        properties = properties_of(item)
        status = next((p for p in properties if p.kind is Kind.STATUS), None)
        done = item.get("concluido")
        found.append(
            Collection(
                slug=item["chave"],
                label=item["nome"],
                singular=item["singular"],
                new_label=item["novo"],
                icon=item["icone"],
                model=model_for(
                    item["chave"], item["icone"], {p.name: p.kind.value for p in properties}
                ),
                properties=properties,
                views=tuple(_view(view) for view in item["visoes"]),
                prepare=_first_status(status.options) if status else None,
                date_field=next((p.name for p in properties if p.kind is Kind.DATE), None),
                done=MappingProxyType({"status": done}) if done else None,
                package=spec["chave"],
            )
        )
    return found
