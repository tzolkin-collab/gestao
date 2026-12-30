"""A tela própria de um pacote: o documento isolado e o que ela pede ao gestão.

A tela é código que não é nosso (de um arquivo ou escrito pela IA), então:

- roda numa moldura com `sandbox` e sem `allow-same-origin`: a origem dela é vazia, e a API
  recusa qualquer pedido que ela tente fazer sozinha;
- não alcança a internet (`CSP`), e a página em volta não deixa a moldura sair do gestão
  (`HOST_CSP`): o que ela lê não tem para onde ir;
- fala só por mensagem com a página em volta (`js/package-page.js`), que repassa a `call`.

A página por endereço (`endereco`) é outro caso: um site com servidor e login próprios, numa
moldura na origem dele. Não há ponte, e ele não lê nem muda nada do gestão.

A permissão é conferida aqui, no servidor, pelo que a pessoa viu ao instalar. Excluir não
existe para um pacote, e cada gravação entra no histórico com o nome dele.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from functools import cache
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.domain.formats import format_brl, format_date
from gestao.domain.packages import properties_of, slug
from gestao.domain.properties import Kind, Property, read_cell
from gestao.models import Record
from gestao.services import app_keys, icon_words, writes
from gestao.services.knowledge import KnowledgeError
from gestao.services.records import RecordService
from gestao.services.vault import Vault

CSP = (
    "sandbox allow-scripts allow-forms; default-src 'none'; "
    "script-src 'unsafe-inline' 'unsafe-eval'; "
    "style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)
HOST_CSP = "frame-src 'self'"


def host_csp(page: Mapping[str, Any]) -> str:
    """Aonde a moldura pode ir: o gestão, ou só o site de uma página por endereço."""
    address = page.get("endereco")
    return f"frame-src https://{urlsplit(address).netloc}" if address else HOST_CSP


_STATIC = Path(__file__).resolve().parents[1] / "web" / "static"
_ICON = re.compile(r'<i data-icone="([a-z0-9-]+)"></i>')


class PageError(ValueError):
    """O pedido da tela não vale; a mensagem diz por quê."""


class Forbidden(PageError):
    """A tela pediu o que o pacote não declarou."""


@cache
def _file(name: str, _changed: float) -> str:
    return (_STATIC / name).read_text(encoding="utf-8")


def _asset(name: str) -> str:
    return _file(name, (_STATIC / name).stat().st_mtime)


def _drawn(html: str, icon: Callable[[str], str]) -> str:
    def one(found: re.Match[str]) -> str:  # um nome que não existe deixaria um buraco
        name = icon_words.resolve(found[1])
        return icon(name) if name else ""

    return _ICON.sub(one, html)


_HEAD = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_TYPE = re.compile(r"\s*<!doctype[^>]*>", re.IGNORECASE)


def _first(html: str, code: str) -> str:
    """O nosso script antes de qualquer outro, sem mexer no resto da página."""
    if head := _HEAD.search(html):
        return html[: head.end()] + code + html[head.end() :]
    kind = _TYPE.match(html)
    rest = html[kind.end() :] if kind else html
    return f'<!DOCTYPE html><meta charset="utf-8">{code}{rest}'


def document(spec: Mapping[str, Any], dark: bool, icon: Callable[[str], str]) -> str:
    """A tela completa: as cores do gestão, a ponte e, por último, o html do pacote."""
    if spec["pagina"].get("completa"):
        theme = "dark" if dark else "light"
        start = f"document.documentElement.dataset.theme={json.dumps(theme)};"
        return _first(spec["pagina"]["html"], f"<script>{start}{_asset('pacote/tela.js')}</script>")
    body = _drawn(spec["pagina"]["html"], icon)
    return (
        f'<!doctype html><html lang="pt-BR" data-theme="{"dark" if dark else "light"}"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<style>{_asset('css/tokens.css')}\n{_asset('pacote/tela.css')}</style>"
        f"<script>{_asset('pacote/tela.js')}</script></head><body>{body}</body></html>"
    )


def _reach(spec: Mapping[str, Any], name: Any, write: bool) -> Collection:
    page = spec["pagina"]
    if "html" not in page:
        raise Forbidden(f"O pacote {spec['nome']} abre outro site e não alcança o gestão.")
    allowed = {item["chave"] for item in spec["listas"]} | set(page["escrever"])
    if not write:
        allowed |= set(page["ler"])
    if name not in allowed or name not in COLLECTIONS:
        verb = "mudar" if write else "ler"
        raise Forbidden(f"O pacote {spec['nome']} não tem permissão para {verb} “{name}”.")
    return COLLECTIONS[name]


def _utc(when: datetime | None) -> str | None:
    """O banco guarda em UTC sem dizer; sem o fuso, a tela leria como hora local."""
    return when.replace(tzinfo=UTC).isoformat() if when else None


def _shown(collection: Collection, record: Record) -> dict[str, Any]:
    cells = {prop.name: read_cell(record, prop) for prop in collection.properties}
    return {
        "id": record.id,
        "titulo": str(record),
        "criado": _utc(record.created_at),
        "valores": {name: cell.raw for name, cell in cells.items()},
        "textos": {name: str(cell.text) for name, cell in cells.items()},
    }


def _fields(properties: Iterable[Property]) -> list[dict[str, Any]]:
    return [
        {
            "chave": prop.name,
            "nome": prop.label,
            "tipo": prop.kind.value,
            "opcoes": [
                {"valor": o.value, "nome": o.label, "cor": o.color}
                for o in prop.choices
                if not o.archived
            ],
        }
        for prop in properties
    ]


_RELATIVE = re.compile(r"[+-]\d{1,3}")


def _example_cell(prop: Property, value: Any, today: date) -> tuple[Any, str]:
    """O valor de um exemplo como a ponte o entregaria: (bruto, legível)."""
    if value in (None, ""):
        return (None if prop.kind in (Kind.RELATION, Kind.MONEY, Kind.NUMBER) else ""), ""
    if prop.kind is Kind.DATE:
        text = str(value)
        try:
            if _RELATIVE.fullmatch(text):
                day = today + timedelta(days=int(text))
            else:
                day = date.fromisoformat(text)
        except ValueError:
            return "", ""
        return day.isoformat(), format_date(day)
    if prop.kind is Kind.MONEY and isinstance(value, int | float):
        return round(value * 100), format_brl(round(value * 100))
    if prop.kind in (Kind.SELECT, Kind.STATUS):
        wanted = str(value).casefold()
        for option in prop.choices:
            if wanted in (option.value.casefold(), option.label.casefold()):
                return option.value, option.label
    if prop.kind is Kind.RELATION:
        return slug(str(value)), str(value)
    return value, str(value)


def examples(spec: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """As listas que a tela alcança, só com os registros de exemplo do pacote. É o que o
    Marketplace mostra antes de instalar: nada daqui sai do banco nem entra nele."""
    page, rows = spec.get("pagina") or {}, spec.get("exemplos") or {}
    reach = {item["chave"]: properties_of(item) for item in spec["listas"]}
    names = {item["chave"]: item["nome"] for item in spec["listas"]}
    for name in (*page.get("escrever", ()), *page.get("ler", ())):
        reach.setdefault(name, COLLECTIONS[name].properties)
    today, now = date.today(), datetime.now(UTC)
    found = {}
    for name, properties in reach.items():
        title = next(p for p in properties if p.kind is Kind.TITLE)
        records = []
        for index, row in enumerate(rows.get(name, ()), 1):
            cells = {p.name: _example_cell(p, row.get(p.name), today) for p in properties}
            records.append(
                {
                    "id": f"exemplo-{index}",
                    "titulo": cells[title.name][1],
                    "criado": (now - timedelta(days=index)).isoformat(),
                    "valores": {key: raw for key, (raw, _) in cells.items()},
                    "textos": {key: text for key, (_, text) in cells.items()},
                }
            )
        found[name] = {
            "nome": names.get(name) or COLLECTIONS[name].label,
            "campos": _fields(properties),
            "registros": records,
        }
    return found


def preview(spec: Mapping[str, Any], dark: bool, icon: Callable[[str], str]) -> str | None:
    """A tela para experimentar. Sem tela própria, a primeira lista vira um quadro; uma
    página por endereço é outro site e não se experimenta aqui."""
    page = spec.get("pagina") or {}
    if {"endereco", "nativa", "tela"} & set(page):
        return None
    if not page:
        spec = {**spec, "pagina": {"html": _asset("pacote/quadro.html")}}
    return document(spec, dark, icon)


_LOOSE = (
    "[data-exemplos] { position: fixed; right: 16px; bottom: 16px; z-index: 50; display: flex; "
    "flex-wrap: wrap; align-items: center; gap: 6px 12px; max-width: calc(100vw - 32px); "
    "padding: 8px 8px 8px 14px; border-radius: 10px; background: var(--bg); font-size: 13px; "
    "box-shadow: var(--shadow-pop); }"
)


def standalone(spec: Mapping[str, Any], icon: Callable[[str], str]) -> str | None:
    """O app num arquivo só, para abrir no navegador ou levar a outro lugar, como o Claude.
    Leva os registros de exemplo do pacote e nunca os do banco."""
    page = spec.get("pagina") or {}
    if {"endereco", "nativa", "tela"} & set(page):
        return None
    if page.get("completa"):  # já abre sozinha, como veio
        return page["html"]
    body = _drawn(page.get("html") or _asset("pacote/quadro.html"), icon)
    # Um "</script>" num texto fecharia a etiqueta antes da hora.
    data = json.dumps({"chave": spec["chave"], "listas": examples(spec)}, ensure_ascii=False)
    data = data.replace("<", "\\u003c")
    about = " ".join(filter(None, (spec["nome"] + ".", spec["descricao"])))
    by = f"Feito por {escape(spec['autor'])}. " if spec["autor"] else ""
    memory = _asset("pacote/exemplo.js").replace("export function", "function", 1)
    return (
        '<!DOCTYPE html>\n<html lang="pt-BR"><head><meta charset="utf-8">'
        f"<title>{escape(spec['nome'])}</title>"
        f'<meta name="claude:search" content="{escape(about)}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<style>{_asset('css/tokens.css')}\n{_asset('pacote/tela.css')}\n{_LOOSE}</style></head><body>"
        f'<script type="application/json" id="gestao-dados">{data}</script>'
        f"<script>{memory}\n{_asset('pacote/solto.js')}</script>\n"
        # Fora do fluxo e no fim: há telas que ocupam a janela inteira e contam com isso.
        f'{body}\n<p class="nota" data-exemplos hidden>{by}Os dados são de exemplo. '
        '<button type="button" data-comecar-vazio>Começar vazio</button></p>'
        "</body></html>\n"
    )


def call(session: Session, vault: Vault, spec: Mapping[str, Any], ask: Mapping[str, Any]) -> Any:
    """Um pedido da tela: `listar`, `criar` ou `editar`."""
    op, data = ask.get("op"), ask.get("dados") or {}
    if op == "chamar" and isinstance(data, Mapping):
        try:
            return app_keys.request(session, spec, data)
        except app_keys.KeyProblem as error:
            raise PageError(str(error)) from None
    if op not in ("listar", "criar", "editar") or not isinstance(data, Mapping):
        raise PageError("Pedido desconhecido. Vale listar, criar ou editar.")
    collection = _reach(spec, ask.get("lista"), write=op != "listar")
    if op == "listar":
        records = RecordService(session).find(
            collection,
            exclude=dict(collection.done) if data.get("abertos") and collection.done else None,
            query=str(data.get("texto") or ""),
        )
        return {
            "campos": _fields(collection.properties),
            "registros": [_shown(collection, record) for record in records],
        }
    author = f"pacote-{spec['chave']}"
    try:
        if op == "criar":
            record, _, _ = writes.create(session, vault, collection, data, author)
        else:
            record_id = str(ask.get("id") or "")
            RecordService(session).get(collection, record_id)  # só pelo id, nunca pelo título
            record, _, _ = writes.update(session, vault, collection, record_id, data, author)
    except (writes.WriteError, KnowledgeError) as error:
        raise PageError(str(error)) from None
    return _shown(collection, record)
