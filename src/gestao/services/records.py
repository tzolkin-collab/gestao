"""Leitura e escrita de registros de qualquer coleção.

Toda escrita passa por aqui: os valores são validados pelas propriedades da
coleção e a mudança entra no log que alimenta a sincronização.
"""

from collections.abc import Mapping
from datetime import date
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection, get_collection
from gestao.domain.properties import Kind
from gestao.models import Change, Record
from gestao.models.base import new_id, utcnow
from gestao.models.package import PackageRecord
from gestao.models.project import family_ids


class RecordError(ValueError):
    """Dado recusado: propriedade desconhecida, valor inválido, relação quebrada."""


class RecordNotFound(LookupError):
    pass


class RecordService:
    def __init__(self, session: Session, author: str | None = None) -> None:
        self.session = session
        self.author = author  # quem grava; vazio é a pessoa na tela
        self.notice: str | None = None  # aviso da última gravação, para a tela

    # -- leitura -----------------------------------------------------------

    def find(
        self,
        collection: Collection,
        *,
        filters: Mapping[str, Any] | None = None,
        exclude: Mapping[str, Any] | None = None,
        query: str = "",
        sort: tuple[str, str] | None = None,
        between: tuple[str, date | None, date | None] | None = None,
    ) -> list[Record]:
        model = collection.model
        statement = select(model).where(model.deleted_at.is_(None))
        tags = {p.name for p in collection.properties if p.kind is Kind.TAGS}
        many = {p.name for p in collection.properties if p.kind is Kind.RELATIONS}
        mirrors = {p.name for p in collection.properties if p.mirror}
        for name, value in (filters or {}).items():
            column = getattr(model, name)
            if value == EMPTY:  # "Sem …": o campo não foi preenchido
                statement = statement.where(self._empty(collection, name))
                continue
            if name in tags:  # a lista guardada em JSON contém a etiqueta
                statement = statement.where(cast(column, String).contains(f'"{value}"'))
            elif name in mirrors and value:  # a lista mora no outro lado
                prop = collection.prop(name)
                other = self.session.get(get_collection(prop.target or "").model, value)
                ids = list(getattr(other, prop.mirror or "", None) or []) if other else []
                statement = statement.where(model.id.in_(ids))
            elif name in many and value:  # contém o projeto ou um subprojeto dele
                ids = family_ids(self.session, value) if name == "project_ids" else [value]
                statement = statement.where(
                    or_(*(cast(column, String).contains(f'"{i}"') for i in ids))
                )
            elif name == "project_id" and value:  # o projeto vem com os subprojetos
                statement = statement.where(column.in_(family_ids(self.session, value)))
            else:
                statement = statement.where(column == value)
        for name, value in (exclude or {}).items():
            column = getattr(model, name)
            if value == "":  # "tirar os vazios" tira também os que nunca foram preenchidos
                statement = statement.where(func.coalesce(column, "") != "")
            else:
                statement = statement.where(column.is_distinct_from(value))
        if between:
            column, start, end = getattr(model, between[0]), between[1], between[2]
            if start is None and end is None:
                statement = statement.where(column.is_(None))
            else:
                statement = statement.where(column.between(start, end))
        if query:
            statement = statement.where(getattr(model, collection.title.name).icontains(query))

        if sort and self._sortable(collection, sort[0]):
            column = getattr(model, sort[0])
            ordered = column.desc() if sort[1] == "desc" else column.asc()
            statement = statement.order_by(column.is_(None), ordered)
        statement = statement.order_by(model.created_at)
        return list(self.session.scalars(statement).unique())

    def get(self, collection: Collection, record_id: str) -> Record:
        record = self.session.get(collection.model, record_id)
        if record is None or record.deleted_at is not None:
            raise RecordNotFound(f"{collection.singular.capitalize()} não encontrado.")
        return record

    def options(self, collection: Collection) -> dict[str, list[dict[str, Any]]]:
        """Opções de cada propriedade de escolha, para os menus da interface.
        Opções arquivadas ficam de fora; cadastros levam o nome, para criar opção."""
        result: dict[str, list[dict[str, Any]]] = {}
        for prop in collection.properties:
            if prop.kind in (Kind.SELECT, Kind.STATUS, Kind.TAGS):
                result[prop.name] = [
                    {
                        "value": o.value,
                        "label": o.label,
                        "color": o.color,
                        "pill": prop.kind is Kind.STATUS,
                        **({"catalog": prop.catalog} if prop.catalog else {}),
                        **({"multi": True} if prop.kind is Kind.TAGS else {}),
                    }
                    for o in prop.choices
                    if not o.archived
                ]
            elif prop.kind in (Kind.RELATION, Kind.RELATIONS) and prop.target:
                target = get_collection(prop.target)
                rows = self.find(target, sort=(target.title.name, "asc"))
                many = {"multi": True} if prop.kind is Kind.RELATIONS else {}
                result[prop.name] = [
                    {
                        "value": r.id,
                        "label": str(r),
                        "color": getattr(r, "tone", None),
                        # Quem tem pai (subprojeto): o filtro separa os dois níveis.
                        **({"parent": pid} if (pid := getattr(r, "parent_id", None)) else {}),
                        **many,
                    }
                    for r in rows
                ]
        return result

    def search(
        self, query: str, limit: int = 12, lista: str = ""
    ) -> list[tuple[Collection, Record]]:
        if not query.strip():
            return []
        asked = query.strip().casefold()
        found: list[tuple[Collection, Record]] = []
        for collection in [COLLECTIONS[lista]] if lista else COLLECTIONS.values():
            hits = self.find(collection, query=query.strip())
            # O nome igual e o que começa pelo que se escreveu vêm antes de quem só contém.
            hits.sort(key=lambda r: not str(r).casefold().startswith(asked))
            hits.sort(key=lambda r: str(r).casefold() != asked)
            # Numa busca geral, uma lista grande não toma o lugar das outras.
            found += [(collection, r) for r in hits[: limit if lista else 4]]
        return found[:limit]

    # -- escrita -----------------------------------------------------------

    def create(
        self,
        collection: Collection,
        data: Mapping[str, Any],
        *,
        internal: Mapping[str, Any] | None = None,
    ) -> Record:
        """Cria um registro. `internal` define campos que não são propriedades
        editáveis (origem, id externo) e é reservado a código do servidor."""
        record = collection.model(**(internal or {}))
        self._apply(collection, record, data)
        self._one_per_person(collection, record, data)
        if collection.prepare:
            collection.prepare(self.session, record)
        self.session.add(record)
        self._log(collection, record, "create")
        if getattr(record, "recurrence", None) and not getattr(record, "series_id", None):
            from gestao.services import recurrence  # evita import circular

            recurrence.changed(self, record)
        return record

    def update(self, collection: Collection, record_id: str, data: Mapping[str, Any]) -> Record:
        record = self.get(collection, record_id)
        repeating = getattr(record, "recurrence", None)
        before = {name: getattr(record, name) for name in collection.inherits}
        old_parent = getattr(record, collection.parent) if collection.parent else None
        self._apply(collection, record, data)
        if collection.inherits:
            self._inherit(collection, record, before, old_parent)
        self._one_per_person(collection, record, data)
        self._log(collection, record, "update")
        if "recurrence" in data and getattr(record, "recurrence", None) != repeating:
            from gestao.services import recurrence  # evita import circular

            recurrence.changed(self, record)
        return record

    def duplicate(self, collection: Collection, record_id: str) -> Record:
        """Cópia de um registro, com “(cópia)” no título e fora de qualquer série."""
        source = self.get(collection, record_id)
        title = collection.title.name
        # Os valores já guardados vão direto, sem passar pela validação de novo
        # (um valor em centavos lido como reais viraria cem vezes maior).
        copied = {
            p.name: list(value) if isinstance(value := getattr(source, p.name), list) else value
            for p in collection.properties
            if p.editable and not p.mirror and p.name not in (title, "recurrence")
        }
        return self.create(
            collection,
            {title: f"{getattr(source, title) or 'Sem título'} (cópia)"},
            internal=copied,
        )

    def delete(self, collection: Collection, record_id: str) -> None:
        record = self.get(collection, record_id)
        record.deleted_at = utcnow()
        self._log(collection, record, "delete")
        if collection.parent:
            # Os sub-itens não somem junto nem ficam presos a quem foi para a lixeira:
            # sobem um nível, para dentro do pai de quem foi apagado.
            field = collection.parent
            model = collection.model
            kids = self.session.scalars(
                select(model).where(getattr(model, field) == record.id, model.deleted_at.is_(None))
            )
            for kid in kids:
                setattr(kid, field, getattr(record, field))
                self._log(collection, kid, "update")

    # -- interno -----------------------------------------------------------

    def _inherit(self, collection: Collection, record: Record, before: dict, old_parent) -> None:
        """Sub-item e pai andam juntos nos campos de `inherits`: quem entra num pai
        recebe o que estiver vazio; quando o pai muda, os sub-itens que tinham o mesmo
        valor (ou nenhum) acompanham, e assim por diante para baixo."""
        parent_name = collection.parent or ""
        parent_id = getattr(record, parent_name)
        if parent_id and parent_id != old_parent:
            parent = self.session.get(collection.model, parent_id)
            if parent is not None:
                for name in collection.inherits:
                    if getattr(record, name) in (None, ""):
                        setattr(record, name, getattr(parent, name))
        changed = {
            name: (old, getattr(record, name))
            for name, old in before.items()
            if getattr(record, name) != old
        }
        if not changed:
            return
        kids = self.session.scalars(
            select(collection.model).where(
                getattr(collection.model, parent_name) == record.id,
                collection.model.deleted_at.is_(None),
            )
        )
        for kid in kids:
            follow = {
                name: new
                for name, (old, new) in changed.items()
                if getattr(kid, name) in (old, None, "")
            }
            if follow:
                kid_before = {name: getattr(kid, name) for name in collection.inherits}
                for name, value in follow.items():
                    setattr(kid, name, value)
                self._log(collection, kid, "update")
                self._inherit(collection, kid, kid_before, getattr(kid, parent_name))

    def _one_per_person(self, collection: Collection, record: Record, data) -> None:
        """Contatos: e-mail ou telefone repetido é recusado, mesmo nome vira subcontato
        (`contact_identity`). O aviso fica em `notice`, para a tela mostrar."""
        if collection.slug != "contatos":
            return
        from gestao.services import contact_identity  # evita import circular

        try:
            self.notice = contact_identity.guard(self.session, record, set(data))
        except ValueError as error:
            raise RecordError(str(error)) from None

    def _apply(self, collection: Collection, record: Record, data: Mapping[str, Any]) -> None:
        for name, raw in data.items():
            try:
                prop = collection.prop(name)
                value = prop.parse(raw)
            except KeyError:
                raise RecordError(f"Propriedade desconhecida: {name!r}.") from None
            except ValueError as error:
                raise RecordError(str(error)) from None

            if prop.kind is Kind.RELATION and value is not None:
                try:
                    self.get(get_collection(prop.target or ""), value)
                except RecordNotFound:
                    raise RecordError(
                        f"“{prop.label}” aponta para um registro inexistente."
                    ) from None
            if prop.kind is Kind.RELATIONS:
                target = get_collection(prop.target or "")
                for item in value:
                    try:
                        self.get(target, item)
                    except RecordNotFound:
                        raise RecordError(
                            f"“{prop.label}” aponta para um registro inexistente."
                        ) from None
            if name == collection.parent and value is not None:
                _check_parent(self.session, collection, record, value)
            if prop.mirror:
                self._mirror(record, prop, value)
                continue
            setattr(record, name, value)

    def _empty(self, collection: Collection, name: str):
        """Condição de "campo vazio" para o filtro "Sem …", conforme o tipo."""
        model, prop = collection.model, collection.prop(name)
        if prop.mirror:  # vazio aqui = ninguém do outro lado aponta para este registro
            target = get_collection(prop.target or "").model
            used = {
                i
                for ids in self.session.scalars(
                    select(getattr(target, prop.mirror)).where(target.deleted_at.is_(None))
                )
                for i in ids or []
            }
            return model.id.not_in(used)
        column = getattr(model, name)
        if prop.kind in (Kind.TAGS, Kind.RELATIONS):
            return func.coalesce(cast(column, String), "").in_(("", "[]", "null"))
        if prop.kind is Kind.RELATION:
            return column.is_(None)
        return func.coalesce(column, "") == ""

    def _mirror(self, record: Record, prop, wanted: list[str]) -> None:
        """Põe ou tira este registro da lista que mora em cada registro do outro lado."""
        if record.id is None:  # registro novo: já ganha o id que vai ter
            record.id = new_id()
        target = get_collection(prop.target or "")
        current = set(getattr(record, prop.name) or [])
        for other_id in current | set(wanted):
            other = self.session.get(target.model, other_id)
            if other is None:
                continue
            ids = list(getattr(other, prop.mirror) or [])
            if other_id in wanted and record.id not in ids:
                ids.append(record.id)
            elif other_id not in wanted and record.id in ids:
                ids.remove(record.id)
            else:
                continue
            setattr(other, prop.mirror, ids)
            self._log(target, other, "update")

    def _log(self, collection: Collection, record: Record, op: str) -> None:
        self.session.flush()
        self.session.add(
            Change(
                entity=collection.slug,
                entity_id=record.id,
                op=op,
                payload=record.to_dict(),
                author=self.author,
                # A nuvem só conhece as bases do gestão: lista de pacote não entra na fila.
                synced_at=utcnow() if collection.package else None,
            )
        )

    @staticmethod
    def _sortable(collection: Collection, name: str) -> bool:
        stored = name in collection.model.__table__.c or issubclass(collection.model, PackageRecord)
        return stored and any(
            p.name == name and p.editable and p.kind is not Kind.RELATIONS
            for p in collection.properties
        )


EMPTY = "_vazio"  # valor do filtro "Sem …"

_CYCLE = {
    "projetos": "Um projeto não pode ficar dentro dele mesmo nem de um subprojeto seu.",
    "tarefas": "Uma tarefa não pode ficar dentro dela mesma nem de uma subtarefa sua.",
    "contatos": "Um contato não pode ficar dentro dele mesmo nem de um subcontato seu.",
}


def _check_parent(session: Session, collection: Collection, record: Record, parent_id: str) -> None:
    """Um registro não pode ficar dentro dele mesmo nem de um filho seu: sobe do pai
    escolhido até o topo e recusa se passar pelo próprio registro."""
    if record.id is None:  # registro novo ainda não tem filhos
        return
    field, seen, current = collection.parent or "", set(), parent_id
    while current and current not in seen:
        if current == record.id:
            raise RecordError(
                _CYCLE.get(collection.slug, "Isso colocaria o registro dentro dele mesmo.")
            )
        seen.add(current)
        above = session.get(collection.model, current)
        current = getattr(above, field, None) if above is not None else None
