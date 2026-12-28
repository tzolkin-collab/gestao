"""Pacotes instalados e os registros das listas que eles trazem.

As seis bases do gestão têm tabela própria. As listas de pacote dividem uma só, com os
campos em JSON: instalar ou remover um pacote não muda o esquema do banco.

Cada lista vira uma classe (`model_for`) sobre essa tabela, com um atributo por campo.
Assim `RecordService`, filtros e ordenação funcionam nelas como nas outras bases.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, ClassVar

from sqlalchemy import JSON, Date, DateTime, Float, Integer, String, func, type_coerce
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, object_session

from gestao.models.base import Base, Record, _jsonable, utcnow


class Package(Base):
    __tablename__ = "packages"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    # O que está instalado. Vazio enquanto é só uma proposta (de um arquivo ou da IA).
    spec: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), default=None)
    # Versão à espera do seu sim: a primeira ou uma atualização.
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), default=None)
    draft_from: Mapped[str | None] = mapped_column(String(40), default=None)
    enabled: Mapped[bool] = mapped_column(default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class PackageRecord(Record):
    __tablename__ = "package_records"
    __mapper_args__ = {"polymorphic_on": "list_slug"}

    list_icon: ClassVar[str | None] = None  # o que aparece em quem não escolheu ícone
    list_slug: Mapped[str] = mapped_column(String(40), index=True)
    stored: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    @property
    def project(self) -> Record | None:
        return self._linked("project_id")

    @property
    def contact(self) -> Record | None:
        return self._linked("contact_id")

    def _linked(self, name: str) -> Record | None:
        from gestao.models.people import Contact
        from gestao.models.project import Project

        session, key = object_session(self), (self.stored or {}).get(name)
        if session is None or not key:
            return None
        return session.get(Project if name == "project_id" else Contact, key)

    def to_dict(self) -> dict[str, Any]:
        """Achatado como os outros: o log, a linha do tempo e os webhooks leem os campos."""
        stamps = ("id", "created_at", "updated_at", "deleted_at")
        return {**(self.stored or {}), **{name: _jsonable(getattr(self, name)) for name in stamps}}

    def __str__(self) -> str:
        return (self.stored or {}).get("title") or "Sem título"


# Tipo do campo → (tipo no SQL, valor de quem nunca foi preenchido).
_SQL = {
    "date": (Date, None),
    "money": (Integer, 0),
    "progress": (Integer, None),
    "number": (Float, None),
    "title": (String, ""),
    "text": (String, ""),
    "long_text": (String, ""),
    "url": (String, ""),
}


def _field(name: str, kind: str) -> hybrid_property:
    sql, blank = _SQL.get(kind, (String, None))

    def read(self):
        value = (self.stored or {}).get(name)
        if value is None:
            return blank
        if kind == "date":
            try:
                return date.fromisoformat(str(value)[:10])
            except ValueError:  # o campo era de outro tipo numa versão anterior do pacote
                return None
        return value

    def write(self, value) -> None:
        self.stored = {**(self.stored or {}), name: _jsonable(value)}

    def column(cls):
        return type_coerce(func.json_extract(cls.stored, f'$."{name}"'), sql)

    return hybrid_property(read, fset=write, expr=column)


# O SQLAlchemy não desfaz um mapeamento: a classe de uma lista é criada uma vez e, se o
# pacote mudar, só os campos dela são trocados.
_models: dict[str, type[PackageRecord]] = {}


def model_for(slug: str, icon: str, fields: dict[str, str]) -> type[PackageRecord]:
    """A classe de uma lista. `fields` é nome do campo → tipo (`Kind`)."""
    model = _models.get(slug)
    if model is None:
        name = "Lista_" + slug.replace("-", "_")
        model = _models[slug] = type(
            name,
            (PackageRecord,),
            {"__mapper_args__": {"polymorphic_identity": slug}, "__module__": __name__},
        )
    model.list_icon = icon
    for old in [k for k, v in vars(model).items() if isinstance(v, hybrid_property)]:
        if old not in fields:
            delattr(model, old)
    for field, kind in fields.items():
        setattr(model, field, _field(field, kind))
    return model


RESERVED = frozenset(name for name in dir(PackageRecord) if not name.startswith("__"))
