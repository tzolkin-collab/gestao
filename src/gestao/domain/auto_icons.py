"""Ícone automático de um registro, para quando ninguém escolheu um.

O ícone escolhido (ou a foto, ou o logo da marca no título) sempre ganha; este é só o
que aparece no lugar do vazio, para cada tipo de coisa ter cara própria.
"""

from __future__ import annotations

from typing import Any


def auto_icon(record: Any) -> str | None:
    """Nome do ícone da biblioteca (Lucide) que combina com o registro."""
    table = getattr(record, "__tablename__", "")
    if table == "meetings":
        return "phone"
    if table == "transactions":  # nota com + para receita, com − para despesa
        return "file-plus" if getattr(record, "kind", "") == "receita" else "file-minus"
    if table == "contacts":  # quem tem subcontatos é uma empresa
        return "factory" if getattr(record, "is_company", False) else "user"
    if table == "tasks" and getattr(record, "parent_id", None):
        return "corner-down-right"  # subtarefa (um passo de outra tarefa)
    if table == "package_records":  # lista de um pacote: o ícone da própria lista
        return getattr(record, "list_icon", None)
    return None
