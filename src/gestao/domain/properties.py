"""Propriedades tipadas, no modelo de um banco de dados do Notion.

Uma `Property` descreve uma coluna uma única vez: como validar o que chega,
como exibir o que está guardado e que ícone ela tem. Tabela, quadro, painel
lateral e API leem todos daqui.

Propriedades com `catalog` têm opções cadastradas pelo usuário (categorias,
etiquetas, áreas da vida). As opções do código são só a semente do cadastro;
depois de carregado, vale o que está no banco (ver `services/catalog.py`).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any

from gestao.domain.formats import format_brl, format_date, format_number, parse_brl, parse_number


class Kind(StrEnum):
    TITLE = "title"
    TEXT = "text"
    LONG_TEXT = "long_text"
    SELECT = "select"
    STATUS = "status"
    TAGS = "tags"  # várias opções de um cadastro
    DATE = "date"
    TIME = "time"  # hora do dia, guardada como "HH:MM"
    MONEY = "money"
    NUMBER = "number"
    RELATION = "relation"
    RELATIONS = "relations"  # vários registros de outra base (lista de ids)
    PROGRESS = "progress"
    URL = "url"
    ICON = "icon"  # ícone da biblioteca ou imagem enviada (logo, foto)


@dataclass(frozen=True, slots=True)
class Option:
    value: str
    label: str
    color: str = "gray"
    archived: bool = False
    # Em relações: o registro do outro lado, para a etiqueta levar a foto ou o logo dele.
    record: Any = field(default=None, compare=False, repr=False)


# Opções cadastradas, por catálogo. Preenchido por `services.catalog.reload`.
_CATALOGS: dict[str, tuple[Option, ...]] = {}


def set_catalog(name: str, options: Iterable[Option]) -> None:
    _CATALOGS[name] = tuple(options)


@dataclass(frozen=True, slots=True)
class Property:
    name: str
    label: str
    kind: Kind
    options: tuple[Option, ...] = ()  # fixas, ou a semente de um catálogo
    required: bool = False
    width: int = 160
    # Relação: slug da coleção de destino e atributo do modelo que a carrega.
    target: str | None = None
    relation_attr: str | None = None
    # Lista que mora no outro lado: o campo de `target` que guarda os ids deste
    # registro. Ler e gravar aqui muda lá, e os dois lados nunca se desencontram.
    mirror: str | None = None
    # Propriedade calculada (como um rollup): somente leitura.
    compute: Callable[[Any], Any] | None = None
    # Nome do cadastro de onde vêm as opções; o usuário cria, renomeia e recolore.
    catalog: str | None = None

    @property
    def editable(self) -> bool:
        return self.compute is None

    @property
    def choices(self) -> tuple[Option, ...]:
        """Todas as opções, inclusive as arquivadas (que ainda aparecem nos registros)."""
        if self.catalog:
            return _CATALOGS.get(self.catalog, self.options)
        return self.options

    def option(self, value: str | None) -> Option | None:
        return next((o for o in self.choices if o.value == value), None)

    def parse(self, raw: Any) -> Any:
        """Valida e converte um valor vindo da interface ou da API."""
        if not self.editable:
            raise ValueError(f"“{self.label}” é calculado e não pode ser editado.")
        if isinstance(raw, str):
            raw = raw.strip()
        empty = raw is None or raw == "" or raw == []

        match self.kind:
            case Kind.TITLE | Kind.TEXT | Kind.LONG_TEXT | Kind.URL:
                return "" if empty else str(raw)
            case Kind.ICON:
                return None if empty else str(raw)
            case Kind.SELECT | Kind.STATUS:
                if empty:
                    if self.required:
                        raise ValueError(f"“{self.label}” não pode ficar vazio.")
                    return None
                if self.option(raw) is None:
                    raise ValueError(f"Opção inválida para “{self.label}”: {raw!r}.")
                return raw
            case Kind.TAGS:
                if empty:
                    return []
                values = raw.split(",") if isinstance(raw, str) else list(raw)
                values = list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
                for value in values:
                    if self.option(value) is None:
                        raise ValueError(f"Opção inválida para “{self.label}”: {value!r}.")
                return values
            case Kind.DATE:
                if empty:
                    return None
                try:
                    return date.fromisoformat(str(raw))
                except ValueError:
                    raise ValueError(f"Data inválida em “{self.label}”: {raw!r}.") from None
            case Kind.TIME:
                if empty:
                    return None
                # Aceita 9, 9h, 9:5, 9h30, 09:30 e 0930.
                text = str(raw).lower().replace("h", ":").replace(".", ":").rstrip(":")
                if text.isdigit() and len(text) in (3, 4):
                    text = f"{text[:-2]}:{text[-2:]}"
                hours, _, minutes = text.partition(":")
                try:
                    h, m = int(hours), int(minutes or 0)
                except ValueError:
                    raise ValueError(f"Hora inválida em “{self.label}”: {raw!r}.") from None
                if not (0 <= h <= 23 and 0 <= m <= 59):
                    raise ValueError(f"Hora inválida em “{self.label}”: {raw!r}.")
                return f"{h:02d}:{m:02d}"
            case Kind.MONEY:
                return parse_brl(raw)
            case Kind.NUMBER:
                try:
                    return None if empty else parse_number(raw)
                except ValueError:
                    raise ValueError(f"Use um número em “{self.label}”.") from None
            case Kind.PROGRESS:
                if empty:
                    return None
                try:
                    number = float(str(raw).replace("%", "").replace(",", "."))
                except ValueError:
                    raise ValueError(f"Use um número de 0 a 100 em “{self.label}”.") from None
                return round(min(max(number, 0), 100))
            case Kind.RELATION:
                return None if empty else str(raw)
            case Kind.RELATIONS:
                if empty:
                    return []
                values = raw.split(",") if isinstance(raw, str) else list(raw)
                return list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
        raise ValueError(f"“{self.label}” não aceita edição.")


@dataclass(frozen=True, slots=True)
class Cell:
    """O valor de uma propriedade em um registro, pronto para exibir."""

    prop: Property
    raw: Any
    text: str
    color: str | None = None
    items: tuple[Option, ...] = ()  # etiquetas, para `Kind.TAGS`
    locked: bool = False  # calculado neste registro (o contratado de quem tem subprojetos)


def read_cell(record: Any, prop: Property) -> Cell:
    value = prop.compute(record) if prop.compute else getattr(record, prop.name)

    match prop.kind:
        case Kind.MONEY:
            return Cell(prop, value, format_brl(value))
        case Kind.NUMBER:
            return Cell(prop, value, format_number(value))
        case Kind.DATE:
            return Cell(prop, value.isoformat() if value else "", format_date(value))
        case Kind.SELECT | Kind.STATUS:
            option = prop.option(value)
            if option is None:
                return Cell(prop, value, value or "")
            return Cell(prop, value, option.label, option.color)
        case Kind.TAGS:
            items = tuple(o for o in (prop.option(v) for v in value or []) if o)
            return Cell(prop, list(value or []), ", ".join(o.label for o in items), items=items)
        case Kind.RELATIONS:
            related = [r for r in getattr(record, prop.relation_attr or "", None) or []]
            items = tuple(
                Option(r.id, str(r), getattr(r, "tone", None) or "gray", record=r)
                for r in related
                if r.deleted_at is None
            )
            return Cell(
                prop, [o.value for o in items], ", ".join(o.label for o in items), items=items
            )
        case Kind.RELATION:
            related = getattr(record, prop.relation_attr or "", None)
            if related is None or related.deleted_at is not None:
                return Cell(prop, None, "")
            return Cell(prop, value, str(related), getattr(related, "tone", None))
        case Kind.PROGRESS:
            if value is None:
                return Cell(prop, None, "")
            fraction = value if prop.compute else value / 100
            return Cell(prop, fraction, f"{round(fraction * 100)}%")
    return Cell(prop, value, value or "")
