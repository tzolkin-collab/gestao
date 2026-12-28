"""Transforma registros no que os templates desenham: linhas, grupos e somas."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from gestao.domain.collections import Collection, View, get_collection
from gestao.domain.formats import format_brl
from gestao.domain.periods import PERIODS, bounds
from gestao.domain.properties import Cell, Kind, Option, Property, read_cell
from gestao.i18n import Ui, shown, t, ui
from gestao.models import Record
from gestao.services.records import EMPTY, RecordService

_CARD_PROPERTIES = 4

# Como os sub-itens aparecem na tabela, como no Notion.
NESTS = ui(
    {
        "aninhados": "Aninhados",
        "lista": "Lista corrida",
        "principais": "Só os principais",
    }
)


@dataclass(slots=True)
class Row:
    record: Record
    cells: dict[str, Cell]
    # Sub-itens (tabela aninhada): nível na árvore, quantos filhos aparecem e o pai.
    depth: int = 0
    kids: int = 0
    parent: str | None = None
    child_defaults: dict[str, Any] = field(default_factory=dict)
    # Quadro e lista: as subtarefas que aparecem dentro do cartão do pai, quantas
    # existem e quantas já foram concluídas (contando as que o filtro esconde), e o
    # nome do pai quando a subtarefa aparece sozinha (o pai ficou fora do resultado).
    subrows: list["Row"] = field(default_factory=list)
    sub_total: int = 0
    sub_done: int = 0
    parent_title: str = ""


@dataclass(slots=True)
class Group:
    option: Option | None
    label: str
    rows: list[Row] = field(default_factory=list)
    defaults: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Pick:
    """Um filtro de escolha na barra da visão."""

    prop: Property
    value: str
    choices: list[dict[str, Any]]
    # Quando as opções têm dois níveis (projeto e subprojeto), cada nível é um filtro.
    roots: list[dict[str, Any]] = field(default_factory=list)
    subs: list[dict[str, Any]] = field(default_factory=list)
    root_value: str = ""
    sub_value: str = ""


@dataclass(slots=True)
class DatabaseView:
    collection: Collection
    view: View
    columns: list[Property]
    rows: list[Row]
    groups: list[Group]
    sums: dict[str, str]
    defaults: dict[str, Any]
    options: dict[str, list[dict[str, Any]]]
    picks: list["Pick"] = field(default_factory=list)
    period: str = ""  # recorte de datas escolhido no filtro
    periods: dict[str, str] = field(default_factory=dict)
    nest: str = ""  # como os sub-itens aparecem (ver NESTS); vazio quando não há

    @property
    def width(self) -> int:
        return sum(p.width for p in self.columns)

    @property
    def card_columns(self) -> list[Property]:
        hidden = {self.collection.title.name, self.view.group_by}
        return [p for p in self.columns if p.name not in hidden][:_CARD_PROPERTIES]


def to_row(collection: Collection, record: Record) -> Row:
    cells = {p.name: read_cell(record, p) for p in collection.properties}
    if collection.slug == "projetos" and record.subprojects:
        # Quem tem subprojetos: o contratado é a soma deles, e não se edita à mão.
        total = record.total_contract_cents
        prop = cells["contract_value_cents"].prop
        cells["contract_value_cents"] = Cell(prop, total, format_brl(total), locked=True)
    return Row(record, cells)


PROJECT_FILTER = get_collection("tarefas").prop("project_id")


def _levels(pick: Pick) -> Pick:
    """Separa as opções em dois filtros quando elas têm pai: o de cima (projeto) e o de
    dentro (subprojeto). Com um projeto escolhido, o segundo lista só os dele."""
    by = {o["value"]: o for o in pick.choices}
    if not any(o.get("parent") in by for o in pick.choices):
        return pick

    def chain(value: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while value in by and len(out) < 8:  # 8: trava contra um ciclo gravado errado
            out.insert(0, by[value])
            value = by[value].get("parent") or ""
        return out

    picked = chain(pick.value)
    pick.root_value = picked[0]["value"] if picked else pick.value
    pick.sub_value = pick.value if len(picked) > 1 else ""
    pick.roots = [o for o in pick.choices if o.get("parent") not in by]
    for option in pick.choices:
        path = chain(option["value"])
        if len(path) < 2 or (picked and path[0]["value"] != pick.root_value):
            continue
        shown = path[1:] if picked else path  # sem projeto escolhido, o nome do pai vai junto
        pick.subs.append({**option, "label": " › ".join(o["label"] or "Sem nome" for o in shown)})
    return pick


def project_levels(projects: list[Any], value: str) -> Pick:
    """Os dois filtros (projeto e subprojeto) das telas que não são coleção: Financeiro,
    Calendário e Linha do tempo. `value` é o que está escolhido, de qualquer nível."""
    choices = [
        {"value": p.id, "label": str(p), **({"parent": p.parent_id} if p.parent_id else {})}
        for p in projects
    ]
    pick = _levels(Pick(PROJECT_FILTER, value, choices))
    if not pick.roots:  # nenhum subprojeto cadastrado: um filtro só, com todos
        pick.roots, pick.root_value = choices, value
    return pick


def build_view(
    service: RecordService,
    collection: Collection,
    view: View,
    *,
    query: str = "",
    sort: tuple[str, str] | None = None,
    picked: dict[str, str] | None = None,
    today: date | None = None,
    period: str = "",
    nest: str = "",
    order: list[str] | None = None,
) -> DatabaseView:
    options = service.options(collection)
    # Só vale o filtro de uma propriedade que existe, com um valor que existe.
    picked = {
        name: value
        for name, value in (picked or {}).items()
        if name not in view.filters
        and name in options
        and (value == EMPTY or any(o["value"] == value for o in options[name]))
    }
    filters = {**view.filters, **picked}
    today = today or date.today()
    between = None
    if collection.date_field:
        period = period if period in PERIODS else ""
        window = bounds(period or view.period, today)
        if window is not None:
            between = (collection.date_field, *window)
    records = service.find(
        collection,
        filters=filters,
        exclude=view.exclude,
        query=query,
        sort=sort or view.sort,
        between=between,
    )
    rows = [to_row(collection, record) for record in records]
    nesting = bool(collection.parent) and view.layout == "table"
    nest = (nest if nest in NESTS else "aninhados") if nesting else ""
    if nesting:
        rows = _tree(collection, rows, dict(view.filters), nest)
    columns = [p for p in collection.properties if p.kind not in (Kind.LONG_TEXT, Kind.ICON)]
    if order:  # a ordem que você arrastou; o título fica sempre na frente
        place = {name: i for i, name in enumerate(order)}
        title, rest = columns[0], columns[1:]
        start = {p.name: len(place) + i for i, p in enumerate(rest)}  # as novas vão no fim
        rest.sort(key=lambda p: place.get(p.name, start[p.name]))
        columns = [title, *rest]
    defaults = dict(filters)
    groups = _groups(collection, view, rows, defaults, today)
    if collection.parent and view.layout in ("board", "list"):
        _fold_children(service, collection, rows, groups)

    return DatabaseView(
        collection=collection,
        view=view,
        columns=columns,
        rows=rows,
        groups=groups,
        sums={
            p.name: format_brl(_sum(collection, rows, p)) for p in columns if p.kind is Kind.MONEY
        },
        defaults=defaults,
        options=options,
        picks=[
            _levels(Pick(p, picked.get(p.name, ""), options[p.name]))
            for p in columns
            if p.name in options
            and p.name not in view.filters
            and p.name not in view.exclude
            and p.name != collection.parent  # a árvore já mostra quem está dentro de quem
        ],
        period=period if collection.date_field and not view.period else "",
        periods=PERIODS if collection.date_field and not view.period else {},
        nest=nest,
    )


def _fold_children(
    service: RecordService, collection: Collection, rows: list[Row], groups: list[Group]
) -> None:
    """No quadro e na lista, a subtarefa não vira um cartão solto: aparece dentro do
    cartão da tarefa de cima, com o progresso (2/8). Só fica sozinha quando o pai não
    está no resultado, e aí mostra de quem é."""
    field_name = collection.parent or ""
    by_id = {row.record.id: row for row in rows}
    # A coluna (ou o grupo) de cada linha: a subtarefa só entra no cartão do pai
    # quando está na mesma coluna; noutra (outro status, outro responsável), ela é um
    # cartão daquela coluna, que dá para arrastar, com o nome do pai.
    column = {row.record.id: index for index, group in enumerate(groups) for row in group.rows}
    for row in rows:
        parent = getattr(row.record, field_name)
        if (
            parent in by_id
            and parent != row.record.id
            and column.get(parent) == column.get(row.record.id)
        ):
            by_id[parent].subrows.append(row)
        elif parent:
            above = getattr(row.record, "parent", None)
            row.parent_title = str(above) if above is not None else ""
    done = dict(collection.done or {})
    parents = [row for row in rows if row.subrows] or []
    if parents or any(getattr(r.record, field_name) is None for r in rows):
        # O progresso conta todas as subtarefas, também as que o filtro escondeu.
        ids = [row.record.id for row in rows]
        model = collection.model
        kids = service.session.scalars(
            select(model).where(getattr(model, field_name).in_(ids), model.deleted_at.is_(None))
        ).all()
        for kid in kids:
            owner = by_id.get(getattr(kid, field_name))
            if owner is None:
                continue
            owner.sub_total += 1
            if done and all(getattr(kid, k) == v for k, v in done.items()):
                owner.sub_done += 1
    folded = {kid.record.id for row in rows for kid in row.subrows}
    for group in groups:
        group.rows = [row for row in group.rows if row.record.id not in folded]


def _sum(collection: Collection, rows: list[Row], prop: Property) -> int:
    """Soma da coluna. As calculadas de uma base com sub-itens já incluem os filhos
    (Com subprojetos, Recebido, A receber): contam só quem não tem o pai na tabela,
    senão o filho entraria duas vezes."""
    if collection.parent and (not prop.editable or any(r.cells[prop.name].locked for r in rows)):
        ids = {r.record.id for r in rows}
        rows = [r for r in rows if getattr(r.record, collection.parent) not in ids]
    if collection.slug == "lancamentos" and prop.name == "amount_cents":
        # Receita soma, despesa desconta: o total é o saldo das linhas.
        return sum(
            -(r.cells[prop.name].raw or 0)
            if r.record.kind == "despesa"
            else (r.cells[prop.name].raw or 0)
            for r in rows
        )
    return sum(r.cells[prop.name].raw or 0 for r in rows)


def _tree(collection: Collection, rows: list[Row], fixed: dict, nest: str) -> list[Row]:
    """Põe cada sub-item logo abaixo do pai, na ordem da visão. Quem tem o pai fora
    do resultado (filtrado, buscado) aparece no primeiro nível, como no Notion."""
    field_name = collection.parent or ""
    ids = {row.record.id for row in rows}
    children: dict[str | None, list[Row]] = {}
    for row in rows:
        parent = getattr(row.record, field_name)
        row.parent = parent
        row.child_defaults = {**fixed, field_name: row.record.id}
        project = getattr(row.record, "project_id", None)
        if collection.slug == "contatos":  # o subcontato entra nos mesmos projetos
            if row.record.project_ids:
                row.child_defaults.setdefault("project_ids", list(row.record.project_ids))
        elif project and collection.slug != "projetos":
            row.child_defaults.setdefault("project_id", project)
        children.setdefault(parent if parent in ids else None, []).append(row)
    for row in rows:
        row.kids = len(children.get(row.record.id, []))
    if nest == "lista":
        return rows
    if nest == "principais":
        return list(children.get(None, []))
    ordered: list[Row] = []
    seen: set[str] = set()

    def walk(row: Row, depth: int) -> None:
        if row.record.id in seen:  # um ciclo antigo no banco não trava a tabela
            return
        seen.add(row.record.id)
        row.depth = depth
        ordered.append(row)
        for child in children.get(row.record.id, []):
            walk(child, depth + 1)

    for row in children.get(None, []):
        walk(row, 0)
    ordered += [row for row in rows if row.record.id not in seen]  # restos de um ciclo
    return ordered


def _groups(
    collection: Collection, view: View, rows: list[Row], defaults: dict, today: date
) -> list[Group]:
    if not view.group_by:
        return []
    if view.layout == "list":
        return _by_deadline(view.group_by, rows, defaults, today)
    return _group(collection, view, rows, defaults)


def _by_deadline(name: str, rows: list[Row], defaults: dict, today: date) -> list[Group]:
    """Agrupa por prazo: o que venceu, hoje, a semana, o resto e o que não tem data."""
    week = today + timedelta(days=7)
    with_date = lambda day: {**defaults, name: day.isoformat()}  # noqa: E731
    groups = {
        "late": Group(None, Ui("Atrasadas"), defaults=with_date(today)),
        "today": Group(None, Ui("Hoje"), defaults=with_date(today)),
        "week": Group(None, Ui("Próximos 7 dias"), defaults=with_date(today + timedelta(days=1))),
        "later": Group(None, Ui("Depois"), defaults=with_date(week + timedelta(days=1))),
        "none": Group(None, Ui("Sem prazo"), defaults=dict(defaults)),
    }
    for row in rows:
        due = getattr(row.record, name)
        if due is None:
            key = "none"
        elif due < today:
            key = "late"
        elif due == today:
            key = "today"
        else:
            key = "week" if due <= week else "later"
        groups[key].rows.append(row)
    # "Atrasadas" some quando está vazia; os outros grupos ficam para receber tarefas novas.
    return [g for key, g in groups.items() if g.rows or key != "late"]


def _group(collection: Collection, view: View, rows: list[Row], defaults: dict) -> list[Group]:
    prop = collection.prop(view.group_by or "")
    groups = {
        option.value: Group(option, option.label, defaults={**defaults, prop.name: option.value})
        for option in prop.choices
        if not option.archived
    }
    unset = Group(None, t("Sem {campo}", campo=shown(prop.label).lower()), defaults=defaults)
    for row in rows:
        groups.get(row.cells[prop.name].raw, unset).rows.append(row)
    return [*groups.values(), *([unset] if unset.rows or not prop.required else [])]
