"""Escrita dos agentes nos registros, e o desfazer de qualquer mudança.

Os agentes escrevem pelo mesmo `RecordService` da tela (mesmas validações, mesmo log),
com o nome deles como autor. Aqui fica o que a tela não precisa: aceitar o rótulo no
lugar do nome interno ("Prazo" ou `due_on`, "Em andamento" ou `em_andamento`, o nome
do projeto no lugar do id), recusar registro sem título ou repetido, e voltar um
registro ao retrato anterior que o log guarda.

Não há exclusão por aqui: apagar continua sendo da pessoa, na tela.
"""

from __future__ import annotations

import contextlib
import unicodedata
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.domain.properties import Kind, Property
from gestao.models import Change, PackageRecord, Record
from gestao.services import icon_words, knowledge, logos, record_pages
from gestao.services.records import RecordError, RecordNotFound, RecordService
from gestao.services.timeline import author_label
from gestao.services.vault import Vault, VaultError

# Coleções em que dois registros vivos com o mesmo título são quase sempre engano.
_UNIQUE = ("tarefas", "projetos", "contatos", "metas")
# Onde o agente que grava sem ícone ganha um pelo assunto. Lançamentos (nota com + ou −),
# reuniões (telefone) e contatos (foto) já têm a cara do tipo; subtarefas, a seta de passo.
_AUTO_ICON = ("tarefas", "projetos", "metas")
_KEEP = ("id", "created_at", "updated_at")  # o desfazer não mexe nestes


class WriteError(ValueError):
    """Pedido de escrita recusado, com a explicação para o agente corrigir."""


def author_of(client: Mapping[str, Any] | None) -> str:
    """O autor a partir do cliente MCP que se apresentou (`clientInfo.name`)."""
    name = _plain(str((client or {}).get("name") or ""))
    if "claude" in name:
        return "claude"
    if any(word in name for word in ("antigravity", "gemini", "jetski")):
        return "antigravity"
    return "".join(c for c in name if c.isalnum() or c in "-_")[:40] or "agente"


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(c for c in text if not unicodedata.combining(c))


# -- do que o agente escreve para o que o RecordService aceita ------------------------


_TITLE_WORDS = ("titulo", "title", "nome", "name")


def field_names(collection: Collection) -> str:
    return ", ".join(p.label for p in collection.properties if _writable(p))


def _writable(prop: Property) -> bool:
    return prop.editable


def _prop(collection: Collection, key: str) -> Property:
    wanted = _plain(str(key)).strip("'\"“”` ")  # o agente às vezes manda o nome entre aspas
    if wanted in _TITLE_WORDS and not any(
        wanted in (p.name, _plain(p.label)) for p in collection.properties
    ):
        wanted = collection.title.name  # "Título" vale para o campo de nome da coleção
    for prop in collection.properties:
        if wanted in (prop.name, _plain(prop.label)):
            if not prop.editable:
                raise WriteError(f"“{prop.label}” é calculado e não pode ser editado.")
            return prop
    raise WriteError(
        f"{collection.label} não têm o campo “{key}”. Campos: {field_names(collection)}."
    )


def _option(prop: Property, raw: Any) -> str:
    wanted = _plain(str(raw))
    for option in prop.choices:
        if wanted in (_plain(option.value), _plain(option.label)) and not option.archived:
            return option.value
    labels = ", ".join(o.label for o in prop.choices if not o.archived)
    raise WriteError(f"“{raw}” não é opção de “{prop.label}”. Opções: {labels}.")


def _items(raw: Any) -> list[Any]:
    if raw in (None, "", []):
        return []
    return [v for v in (raw.split(",") if isinstance(raw, str) else list(raw)) if str(v).strip()]


def _value(session: Session, prop: Property, raw: Any, left: list[str] | None = None) -> Any:
    empty = raw is None or (isinstance(raw, str) and not raw.strip()) or raw == []
    match prop.kind:
        case Kind.SELECT | Kind.STATUS:
            return raw if empty else _option(prop, raw)
        case Kind.TAGS:
            return _tags(prop, raw, left)
        case Kind.RELATION:
            return None if empty else _related(session, prop, raw)
        case Kind.RELATIONS:
            return [_related(session, prop, item) for item in _items(raw)]
    return raw


def _tags(prop: Property, raw: Any, left: list[str] | None) -> list[str]:
    """Etiqueta que não existe não derruba a gravação inteira: o registro é gravado com as
    que existem e a resposta diz qual ficou de fora. Antes o agente perdia o turno por uma
    etiqueta que inventou ("Onboarding"), e criar etiqueta sozinho encheria o catálogo."""
    found = []
    for item in _items(raw):
        try:
            found.append(_option(prop, item))
        except WriteError:
            if left is None:
                raise
            labels = ", ".join(o.label for o in prop.choices if not o.archived)
            left.append(f"“{item}” não é opção de “{prop.label}” e ficou de fora ({labels}).")
    return found


def _related(session: Session, prop: Property, raw: Any) -> str:
    return knowledge.find_record(session, COLLECTIONS[prop.target or ""], str(raw)).id


def resolve(
    session: Session,
    collection: Collection,
    fields: Mapping[str, Any],
    left: list[str] | None = None,
) -> dict[str, Any]:
    """Campos como o agente escreveu → nomes e valores que o `RecordService` valida."""
    if not isinstance(fields, Mapping) or not fields:
        raise WriteError(f"Informe os campos. Campos: {field_names(collection)}.")
    return {
        (prop := _prop(collection, key)).name: _value(session, prop, raw, left)
        for key, raw in fields.items()
    }


# -- ícone pelo assunto -------------------------------------------------------------


def _icon(collection: Collection, data: dict[str, Any], record: Record | None = None) -> None:
    """Põe em `data` o ícone do registro: o que o agente pediu (nome da biblioteca ou
    palavra em português) ou, sem pedido e sem ícone, um que combine com o assunto.
    Um ícone que já está no registro nunca é trocado."""
    field = collection.icon_field
    if not field:
        return
    title = str(data.get(collection.title.name) or getattr(record, collection.title.name, ""))
    notes = str(data.get("notes") or getattr(record, "notes", "") or "")
    if field in data:
        if data[field]:  # vazio limpa, como em qualquer campo
            chosen = icon_words.resolve(str(data[field]), title, notes)
            if chosen is None:
                raise WriteError(
                    f"Não conheço o ícone “{data[field]}”. Use um nome da biblioteca Lucide "
                    "(rocket, mail, calendar…) ou uma palavra do assunto (reunião, site, "
                    "contrato), ou deixe sem: o gestão escolhe pelo título."
                )
            data[field] = chosen
        return
    if collection.slug not in _AUTO_ICON or (record is not None and getattr(record, field, None)):
        return
    parent = collection.parent
    if parent and (data.get(parent) if parent in data else getattr(record, parent, None)):
        return  # subtarefa e subprojeto: a seta de passo e o logo do projeto de cima
    if logos.brand(logos._index["by_key"], title):
        return  # o logo da marca no título já é o ícone
    if icon := icon_words.pick(title, notes):
        data[field] = icon


def fill_icons(session: Session, author: str | None, dry_run: bool = False) -> list[dict[str, str]]:
    """Põe o ícone do assunto nos registros que ainda não têm (as mesmas regras de quando
    um agente grava). Devolve o que mudou (ou mudaria, em `dry_run`)."""
    done: list[dict[str, str]] = []
    service = RecordService(session, author)
    for slug in _AUTO_ICON:
        collection = COLLECTIONS[slug]
        model, field = collection.model, collection.icon_field
        rows = session.scalars(
            select(model).where(
                model.deleted_at.is_(None),
                (getattr(model, field).is_(None)) | (getattr(model, field) == ""),
            )
        ).all()
        for record in rows:
            data: dict[str, Any] = {}
            _icon(collection, data, record)
            if not data.get(field):
                continue
            title = str(getattr(record, collection.title.name))
            done.append({"colecao": slug, "id": record.id, "titulo": title, "icone": data[field]})
            if not dry_run:
                service.update(collection, record.id, {field: data[field]})
    if not dry_run:
        session.commit()
    return done


# -- criar, editar, concluir ---------------------------------------------------------


def last_seq(session: Session, record_id: str) -> int:
    return session.scalar(select(func.max(Change.seq)).where(Change.entity_id == record_id)) or 0


def _pages(session: Session, vault: Vault | None, collection: Collection, record: Record) -> None:
    """O cofre acompanha, como na tela: página para quem sempre tem, e o nome novo."""
    if vault is None or collection.slug not in record_pages.FOLDERS:
        return
    try:
        vault.ensure()
        if collection.slug in record_pages.ALWAYS:
            record_pages.ensure_page(session, vault, collection.slug, record.id)
        record_pages.follow(session, vault, collection.slug, record.id)
    except (VaultError, OSError):
        pass  # o cofre fora do ar não desfaz a gravação; o app põe em dia depois


def _noted(notice: str | None, left: list[str]) -> str | None:
    return " ".join([notice, *left] if notice else left) or None


def create(
    session: Session,
    vault: Vault | None,
    collection: Collection,
    fields: Mapping[str, Any],
    author: str | None,
) -> tuple[Record, int, str | None]:
    left: list[str] = []
    data = resolve(session, collection, fields, left)
    title_name = collection.title.name
    title = str(data.get(title_name) or "").strip()
    if not title:
        raise WriteError(f"Dê um título: preencha “{collection.title.label}”.")
    if collection.slug in _UNIQUE:
        model = collection.model
        same = session.scalars(
            select(model).where(
                model.deleted_at.is_(None), func.lower(getattr(model, title_name)) == title.lower()
            )
        ).first()
        if same is not None:
            raise WriteError(
                f"Já existe {collection.singular} com esse título (`{collection.slug}:{same.id}`). "
                "Use `editar` nele, ou outro título se for mesmo outro."
            )
    _icon(collection, data)
    service = RecordService(session, author)
    try:
        record = service.create(collection, data)
    except RecordError as error:
        raise WriteError(str(error)) from None
    session.commit()
    _pages(session, vault, collection, record)
    return record, last_seq(session, record.id), _noted(service.notice, left)


def update(
    session: Session,
    vault: Vault | None,
    collection: Collection,
    key: str,
    fields: Mapping[str, Any],
    author: str | None,
) -> tuple[Record, int, str | None]:
    record = knowledge.find_record(session, collection, key)
    left: list[str] = []
    data = resolve(session, collection, fields, left)
    title_name = collection.title.name
    if title_name in data and not str(data[title_name] or "").strip():
        raise WriteError(f"“{collection.title.label}” não pode ficar vazio.")
    _icon(collection, data, record)
    service = RecordService(session, author)
    try:
        record = service.update(collection, record.id, data)
    except RecordError as error:
        raise WriteError(str(error)) from None
    session.commit()
    if title_name in data or (collection.parent and collection.parent in data):
        _pages(session, vault, collection, record)
    return record, last_seq(session, record.id), _noted(service.notice, left)


def finish(
    session: Session, vault: Vault | None, collection: Collection, key: str, author: str | None
) -> tuple[Record, int, str | None]:
    """Concluir, no sentido da coleção: tarefa concluída, lançamento pago, reunião realizada."""
    if not collection.done:
        raise WriteError(f"{collection.label} não têm conclusão.")
    return update(session, vault, collection, key, dict(collection.done), author)


# -- desfazer -------------------------------------------------------------------------


def _typed(column, value: Any) -> Any:
    if isinstance(value, str) and isinstance(column.type, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(value, str) and isinstance(column.type, Date):
        return date.fromisoformat(value)
    return value


def undo(
    session: Session,
    vault: Vault | None,
    seq: int,
    author: str | None = None,
    *,
    own_only: bool = False,
) -> str:
    """Volta um registro ao que era antes da mudança `seq`. Só vale para a última
    mudança do registro: desfazer no meio apagaria o que veio depois. `own_only`
    restringe o agente às mudanças que ele mesmo fez."""
    change = session.get(Change, seq)
    if change is None or change.entity not in COLLECTIONS:
        raise WriteError(f"Não há mudança nº {seq}.")
    if own_only and change.author != author:
        who = author_label(change.author) or "o usuário, na tela"
        raise WriteError(f"A mudança nº {seq} foi feita por {who}: só quem fez desfaz por aqui.")
    latest = last_seq(session, change.entity_id)
    if latest != change.seq:
        raise WriteError(
            f"O registro mudou depois da mudança nº {seq} (a última é a nº {latest}). "
            "Desfaça a mais recente primeiro."
        )
    collection = COLLECTIONS[change.entity]
    record = session.get(collection.model, change.entity_id)
    if record is None:
        raise WriteError("O registro não existe mais.")
    title = record_pages.title_of(collection, record)
    service = RecordService(session, author)

    if change.op == "create":
        try:
            service.delete(collection, record.id)
        except RecordNotFound:
            raise WriteError("O registro já foi excluído.") from None
        session.commit()
        if vault is not None:
            with contextlib.suppress(VaultError, OSError):
                record_pages.sweep_deleted(session, vault)
        return f"Desfeito: {collection.singular} “{title}” foi para a lixeira."

    previous = session.scalars(
        select(Change)
        .where(Change.entity_id == change.entity_id, Change.seq < change.seq)
        .order_by(Change.seq.desc())
    ).first()
    if previous is None:
        raise WriteError("Não há retrato anterior deste registro para voltar.")
    was_deleted = record.deleted_at is not None
    before = previous.payload or {}
    for column in record.__table__.columns:
        if column.key in _KEEP or column.key not in before:
            continue
        setattr(record, column.key, _typed(column, before[column.key]))
    if isinstance(record, PackageRecord):  # os campos moram juntos, em JSON
        record.stored = {k: v for k, v in before.items() if k not in (*_KEEP, "deleted_at")}
    service._log(collection, record, "restore" if was_deleted else "update")  # noqa: SLF001
    session.commit()
    if record.deleted_at is None:
        _pages(session, vault, collection, record)
    what = "voltou da lixeira" if was_deleted else "voltou ao que era antes"
    return f"Desfeito: {collection.singular} “{title}” {what}."
