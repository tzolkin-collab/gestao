"""Blocos `gestao`: uma lista viva da Gestão dentro de uma nota.

    ```gestao
    tarefas abertas projeto:este
    ```

A primeira palavra é a coleção (tarefas, projetos, reuniões…). Depois vêm filtros:

- `abertas` / `abertos`: tira o que já foi concluído;
- `campo:valor` para qualquer campo de opção (`status:em andamento`, `prioridade:alta`,
  `responsavel:equipe`); valores com espaço vão entre aspas (`status:"em andamento"`);
- `projeto:Nome`, ou `projeto:este` na página de um projeto (ou de uma tarefa dele);
- `texto:palavra` procura no título; `limite:10` muda o máximo (padrão 20).
"""

import shlex
import unicodedata
from dataclasses import dataclass, field
from html import escape
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.domain.properties import Kind, read_cell
from gestao.models.project import family_ids
from gestao.services import knowledge, record_pages

_DEFAULT_LIMIT = 20
_SHOW = (Kind.STATUS, Kind.SELECT, Kind.DATE, Kind.RELATION, Kind.MONEY)


class BlockError(ValueError):
    pass


def _key(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass
class Query:
    collection: Collection
    open_only: bool = False
    filters: dict[str, str] = field(default_factory=dict)  # nome da propriedade → valor
    project: str = ""
    text: str = ""
    limit: int = _DEFAULT_LIMIT


def parse(source: str) -> Query:
    try:
        words = shlex.split(" ".join(source.split()))
    except ValueError as error:
        raise BlockError(f"Aspas sem fechar no bloco: {error}.") from None
    if not words:
        raise BlockError("Escreva a coleção no bloco, por exemplo: tarefas abertas.")
    try:
        collection = knowledge.collection_of(words[0])
    except knowledge.KnowledgeError as error:
        raise BlockError(str(error)) from None
    query = Query(collection)
    for word in words[1:]:
        if ":" not in word:
            if _key(word) in ("abertas", "abertos", "aberta", "aberto", "pendentes"):
                query.open_only = True
                continue
            raise BlockError(f"Não entendi “{word}”. Use campo:valor ou “abertas”.")
        name, value = (part.strip() for part in word.split(":", 1))
        name = _key(name)
        if name == "limite":
            if not value.isdigit():
                raise BlockError("O limite precisa ser um número.")
            query.limit = max(1, min(int(value), 200))
        elif name in ("projeto", "project"):
            query.project = value
        elif name in ("texto", "busca"):
            query.text = value
        else:
            prop = _property(collection, name)
            query.filters[prop.name] = _option(prop, value)
    return query


def _property(collection: Collection, name: str):
    for prop in collection.properties:
        if prop.kind in (Kind.STATUS, Kind.SELECT, Kind.TAGS) and name in (
            _key(prop.name),
            _key(prop.label),
        ):
            return prop
    names = ", ".join(
        _key(p.label) for p in collection.properties if p.kind in (Kind.STATUS, Kind.SELECT)
    )
    raise BlockError(f"{collection.label} não têm o campo “{name}”. Campos: {names}.")


def _option(prop, value: str) -> str:
    wanted = _key(value)
    for option in prop.choices:
        if wanted in (_key(option.value), _key(option.label)):
            return option.value
    labels = ", ".join(o.label for o in prop.choices if not o.archived)
    raise BlockError(f"“{value}” não é opção de {prop.label}. Opções: {labels}.")


def run(
    session: Session, query: Query, front: str = "", vault=None, path: str = ""
) -> tuple[list[Any], bool]:
    """(registros, há mais do que o limite)."""
    collection, model = query.collection, query.collection.model
    statement = select(model).where(model.deleted_at.is_(None))
    if query.open_only and collection.done:
        for name, value in collection.done.items():
            statement = statement.where(getattr(model, name).is_distinct_from(value))
    tags = {}
    for name, value in query.filters.items():
        prop = next(p for p in collection.properties if p.name == name)
        if prop.kind is Kind.TAGS:  # lista guardada em JSON: filtra depois
            tags[name] = value
        else:
            statement = statement.where(getattr(model, name) == value)
    if query.project:
        if not hasattr(model, "project_id"):
            raise BlockError(f"{collection.label} não têm projeto.")
        if _key(query.project) in ("este", "esta", "atual"):
            project_id = record_pages.project_for(session, vault, path, front) if vault else None
            if project_id is None:
                raise BlockError("“projeto:este” só funciona na página ou na pasta de um projeto.")
        else:
            try:
                project_id = knowledge.find_record(
                    session, COLLECTIONS["projetos"], query.project
                ).id
            except knowledge.KnowledgeError as error:
                raise BlockError(str(error)) from None
        statement = statement.where(model.project_id.in_(family_ids(session, project_id)))
    if query.text:
        statement = statement.where(getattr(model, collection.title.name).icontains(query.text))
    if collection.date_field:
        column = getattr(model, collection.date_field)
        statement = statement.order_by(column.is_(None), column)
    rows = [
        r
        for r in session.scalars(statement).unique()
        if all(v in (getattr(r, k, None) or []) for k, v in tags.items())
    ]
    return rows[: query.limit], len(rows) > query.limit


def render(collection: Collection, rows: list[Any], more: bool, icon=None, skip: tuple = ()) -> str:
    """HTML da lista (o mesmo no editor e na leitura)."""
    done = collection.done or {}
    is_task = collection.slug == "tarefas"
    items = []
    for record in rows:
        finished = bool(done) and all(getattr(record, k, None) == v for k, v in done.items())
        cells = []
        for prop in collection.properties:
            if prop.kind not in _SHOW or prop.name in skip:
                continue
            cell = read_cell(record, prop)
            if not cell.text:
                continue
            if prop.kind in (Kind.STATUS, Kind.SELECT):
                color = cell.color or "gray"
                cells.append(
                    f'<span class="tag pill tag-{color}"><i></i>{escape(cell.text)}</span>'
                )
            else:
                cells.append(f'<span class="gb-meta">{escape(cell.text)}</span>')
        check = ""
        if is_task:
            state = "checked" if finished else ""
            check = (
                f'<input type="checkbox" class="gb-check" {state} '
                f'aria-label="Concluir tarefa" data-gb-toggle>'
            )
        glyph = f'<span class="gb-icon">{icon(record, collection)}</span>' if icon else ""
        title = escape(record_pages.title_of(collection, record))
        items.append(
            f'<li class="gb-row{" done" if finished else ""}" '
            f'data-collection="{collection.slug}" data-id="{record.id}">'
            f'{check}<a class="gb-title" href="/c/{collection.slug}?open={record.id}" '
            f"data-gb-open>{glyph}<span>{title}</span></a>"
            f'<span class="gb-cells">{"".join(cells)}</span></li>'
        )
    count = f"{len(rows)}{'+' if more else ''}"
    head = (
        f'<div class="gb-head"><span>{escape(collection.label)}</span>'
        f'<span class="gb-count">{count}</span>'
        f'<a class="gb-all" href="/c/{collection.slug}">Abrir na Gestão</a></div>'
    )
    body = (
        f'<ul class="gb-list">{"".join(items)}</ul>'
        if items
        else '<p class="gb-empty">Nada aqui com esses filtros.</p>'
    )
    return f'<div class="gestao-block">{head}{body}</div>'


def error_html(message: str) -> str:
    return f'<div class="gestao-block gb-error">{escape(message)}</div>'
