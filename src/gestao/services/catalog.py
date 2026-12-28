"""Cadastro de opções: categorias, etiquetas, responsáveis e áreas da vida.

As opções ficam na tabela `choices`. Na primeira abertura, cada cadastro recebe
as opções-semente do código; depois disso só muda pelo app. Arquivar esconde a
opção dos menus sem apagar o que os registros já usam.
"""

import re
import unicodedata
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import CATALOG_LABELS, PROJECT_COLORS, catalogs
from gestao.domain.properties import Option, set_catalog
from gestao.models import Choice

COLORS = (*PROJECT_COLORS, "gray")


class CatalogError(ValueError):
    pass


def ensure(session: Session) -> None:
    """Semeia os cadastros vazios e carrega todos na memória."""
    for name, prop in catalogs().items():
        exists = session.scalar(select(func.count()).where(Choice.catalog == name))
        if not exists:
            for position, option in enumerate(prop.options):
                session.add(
                    Choice(
                        catalog=name,
                        value=option.value,
                        label=option.label,
                        color=option.color,
                        position=position,
                    )
                )
    session.flush()
    reload(session)


def reload(session: Session) -> None:
    rows = session.scalars(select(Choice).order_by(Choice.catalog, Choice.position, Choice.label))
    grouped: dict[str, list[Option]] = {name: [] for name in catalogs()}
    for row in rows:
        grouped.setdefault(row.catalog, []).append(
            Option(row.value, row.label, row.color, row.archived)
        )
    for name, options in grouped.items():
        set_catalog(name, options)


def listing(session: Session) -> list[dict[str, Any]]:
    """Os cadastros com as suas opções, para a página de cadastros."""
    result = []
    for name in catalogs():
        label, description = CATALOG_LABELS.get(name, (name.capitalize(), ""))
        rows = session.scalars(
            select(Choice).where(Choice.catalog == name).order_by(Choice.position, Choice.label)
        )
        result.append(
            {
                "name": name,
                "label": label,
                "description": description,
                "options": [r.to_dict() for r in rows],
            }
        )
    return result


def add(session: Session, catalog: str, label: str, color: str | None = None) -> Choice:
    if catalog not in catalogs():
        raise CatalogError(f"Cadastro desconhecido: {catalog}.")
    label = label.strip()
    if not label:
        raise CatalogError("Dê um nome à opção.")
    rows = list(session.scalars(select(Choice).where(Choice.catalog == catalog)))
    same = next((r for r in rows if r.label.casefold() == label.casefold()), None)
    if same:  # criar de novo o que já existe só traz a opção de volta
        same.archived = False
        session.flush()
        reload(session)
        return same

    taken = {r.value for r in rows}
    value = base = _slug(label) or "opcao"
    counter = 2
    while value in taken:
        value, counter = f"{base}-{counter}", counter + 1
    used = {c: sum(r.color == c for r in rows) for c in PROJECT_COLORS}
    choice = Choice(
        catalog=catalog,
        value=value,
        label=label,
        color=color if color in COLORS else min(PROJECT_COLORS, key=lambda c: used[c]),
        position=max((r.position for r in rows), default=-1) + 1,
    )
    session.add(choice)
    session.flush()
    reload(session)
    return choice


def update(session: Session, choice_id: str, data: dict[str, Any]) -> Choice:
    choice = session.get(Choice, choice_id)
    if choice is None:
        raise CatalogError("Opção não encontrada.")
    if "label" in data:
        label = str(data["label"]).strip()
        if not label:
            raise CatalogError("Dê um nome à opção.")
        choice.label = label
    if "color" in data:
        if data["color"] not in COLORS:
            raise CatalogError("Cor desconhecida.")
        choice.color = data["color"]
    if "archived" in data:
        choice.archived = bool(data["archived"])
    if "position" in data:
        choice.position = int(data["position"])
    session.flush()
    reload(session)
    return choice


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:60]
