"""As coleções do workspace: tarefas, lançamentos, projetos, contatos, reuniões e metas.

Para criar uma coluna nova, adicione o campo no modelo e uma `Property` aqui;
tabela, quadro, painel lateral, busca e API passam a enxergá-la sozinhos.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.domain.properties import Kind, Option, Property
from gestao.i18n import Ui, ui
from gestao.models import Contact, Goal, Meeting, Project, Record, Task, Transaction


@dataclass(frozen=True, slots=True)
class View:
    id: str
    label: str
    layout: str = "table"  # table | board | list (lista agrupada por prazo)
    group_by: str | None = None
    filters: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    exclude: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    sort: tuple[str, str] | None = None
    done: Mapping[str, str] | None = None  # o que o botão de concluir grava
    period: str | None = None  # recorte de datas fixo da visão (ver `periods`)


@dataclass(frozen=True, slots=True)
class Collection:
    slug: str
    label: str
    singular: str
    new_label: str
    icon: str
    model: type[Record]
    properties: tuple[Property, ...]
    views: tuple[View, ...]
    # Preenche o que não veio na criação (a cor de um projeto novo, por exemplo).
    prepare: Callable[[Session, Record], None] | None = None
    # Campos que o sub-item copia do pai: ao nascer, ao entrar nele e quando o pai
    # muda (o sub-item que estava igual ao pai, ou vazio, acompanha).
    inherits: tuple[str, ...] = ()
    # Data principal: é por ela que o filtro de período recorta.
    date_field: str | None = None
    # O que concluir significa nesta coleção (seleção em massa, botão de concluir).
    done: Mapping[str, str] | None = None
    # Sub-itens, como no Notion: a relação que diz dentro de quem o registro mora.
    # A tabela desenha a árvore e cada linha ganha o “+” para criar um filho.
    parent: str | None = None
    child_label: str = ""  # "Novo subprojeto", "Nova subtarefa"
    # Chave do pacote que trouxe a lista (Marketplace); vazio nas bases do gestão.
    package: str | None = None

    @property
    def icon_field(self) -> str | None:
        return next((p.name for p in self.properties if p.kind is Kind.ICON), None)

    @property
    def title(self) -> Property:
        return next(p for p in self.properties if p.kind is Kind.TITLE)

    def prop(self, name: str) -> Property:
        for candidate in self.properties:
            if candidate.name == name:
                return candidate
        raise KeyError(name)

    def view(self, view_id: str | None) -> View:
        return next((v for v in self.views if v.id == view_id), self.views[0])


_PROJECT = dict(kind=Kind.RELATION, target="projetos", relation_attr="project", width=200)
_ICON = Property("icon", "Ícone", Kind.ICON)
_TAGS = Property(
    "tags",
    "Etiquetas",
    Kind.TAGS,
    width=200,
    catalog="etiquetas",
    options=(
        Option("cliente", "Cliente", "blue"),
        Option("interno", "Interno", "purple"),
        Option("ideia", "Ideia", "yellow"),
        Option("urgente", "Urgente", "red"),
    ),
)


# O que a subtarefa copia da tarefa de cima (ver `RecordService.update`).
TASK_INHERITS = ("project_id", "priority", "due_on", "due_time")


def _same_project(session: Session, task: Record) -> None:
    """A subtarefa nasce com o projeto, a prioridade, o prazo e a hora da tarefa de
    cima, no que não veio preenchido."""
    if not task.parent_id:
        return
    parent = session.get(Task, task.parent_id)
    if parent is None:
        return
    for name in TASK_INHERITS:
        if getattr(task, name) in (None, ""):
            setattr(task, name, getattr(parent, name))


_CATEGORIES = (
    Option("projeto", "Projeto", "blue"),
    Option("infraestrutura", "Infraestrutura", "purple"),
    Option("ferramentas", "Ferramentas", "orange"),
    Option("impostos", "Impostos", "brown"),
    Option("contabilidade", "Contabilidade", "yellow"),
    Option("pessoal", "Pessoal", "pink"),
    Option("outros", "Outros", "gray"),
)

TASKS = Collection(
    slug="tarefas",
    label="Tarefas",
    singular="tarefa",
    new_label="Nova tarefa",
    icon="check",
    model=Task,
    properties=(
        Property("title", "Tarefa", Kind.TITLE, width=340),
        Property(
            "status",
            "Status",
            Kind.STATUS,
            required=True,
            width=150,
            options=(
                Option("a_fazer", "A fazer", "gray"),
                Option("em_andamento", "Em andamento", "blue"),
                Option("concluida", "Concluída", "green"),
            ),
        ),
        Property(
            "priority",
            "Prioridade",
            Kind.SELECT,
            width=130,
            options=(
                Option("alta", "Alta", "red"),
                Option("media", "Média", "yellow"),
                Option("baixa", "Baixa", "gray"),
            ),
        ),
        Property(
            "assignee",
            "Responsável",
            Kind.SELECT,
            width=140,
            catalog="responsaveis",
            options=(Option("eu", "Eu", "blue"), Option("equipe", "Equipe", "purple")),
        ),
        Property("due_on", "Prazo", Kind.DATE, width=150),
        Property("due_time", "Hora", Kind.TIME, width=110),
        Property("project_id", "Projeto", **_PROJECT),
        Property(
            "parent_id",
            "Subtarefa de",
            Kind.RELATION,
            target="tarefas",
            relation_attr="parent",
            width=200,
        ),
        _TAGS,
        _ICON,
        Property("notes", "Anotações", Kind.LONG_TEXT),
    ),
    prepare=_same_project,
    inherits=TASK_INHERITS,
    date_field="due_on",
    done=MappingProxyType({"status": "concluida"}),
    parent="parent_id",
    child_label="Nova subtarefa",
    views=(
        View(
            "prazo",
            "Por prazo",
            layout="list",
            group_by="due_on",
            sort=("due_on", "asc"),
            exclude=MappingProxyType({"status": "concluida"}),
            done=MappingProxyType({"status": "concluida"}),
        ),
        View("quadro", "Quadro", layout="board", group_by="status"),
        View("todas", "Tabela", sort=("due_on", "asc")),
        View(
            "concluidas",
            "Concluídas",
            sort=("due_on", "desc"),
            filters=MappingProxyType({"status": "concluida"}),
        ),
        View("responsavel", "Por responsável", layout="board", group_by="assignee"),
    ),
)

TRANSACTIONS = Collection(
    slug="lancamentos",
    label="Lançamentos",
    singular="lançamento",
    new_label="Novo lançamento",
    icon="list",
    model=Transaction,
    properties=(
        Property("description", "Descrição", Kind.TITLE, width=320),
        Property(
            "kind",
            "Tipo",
            Kind.SELECT,
            required=True,
            width=120,
            options=(Option("receita", "Receita", "green"), Option("despesa", "Despesa", "red")),
        ),
        Property("amount_cents", "Valor", Kind.MONEY, width=140),
        Property(
            "status",
            "Status",
            Kind.STATUS,
            required=True,
            width=130,
            options=(Option("pendente", "Pendente", "yellow"), Option("pago", "Pago", "green")),
        ),
        Property("due_on", "Data", Kind.DATE, width=150),
        Property(
            "category",
            "Categoria",
            Kind.SELECT,
            width=150,
            catalog="categorias",
            options=_CATEGORIES,
        ),
        Property("project_id", "Projeto", **_PROJECT),
        Property(
            "recurrence",
            "Repete",
            Kind.SELECT,
            width=120,
            options=(Option("mensal", "Todo mês", "blue"),),
        ),
        _TAGS,
        _ICON,
        Property("notes", "Anotações", Kind.LONG_TEXT),
    ),
    date_field="due_on",
    done=MappingProxyType({"status": "pago"}),
    views=(
        View("todos", "Todos", sort=("due_on", "desc")),
        View(
            "a-receber",
            "A receber",
            sort=("due_on", "asc"),
            filters=MappingProxyType({"kind": "receita", "status": "pendente"}),
        ),
        View(
            "despesas",
            "Despesas",
            sort=("due_on", "desc"),
            filters=MappingProxyType({"kind": "despesa"}),
        ),
        View("por-status", "Por status", layout="board", group_by="status"),
    ),
)

# Ordem fixa das cores de projeto. Cinza fica para "sem projeto" e vermelho por
# último, para não ser confundido com atraso.
PROJECT_COLORS = ("blue", "purple", "pink", "orange", "yellow", "green", "brown", "red")
_COLOR_NAMES = {
    "blue": "Azul",
    "purple": "Roxo",
    "pink": "Rosa",
    "orange": "Laranja",
    "yellow": "Amarelo",
    "green": "Verde",
    "brown": "Marrom",
    "red": "Vermelho",
    "gray": "Cinza",
}


def _next_color(session: Session, project: Record) -> None:
    """Projeto novo sem cor recebe a cor menos usada, na ordem fixa."""
    if getattr(project, "color", None):
        return
    used = dict(
        session.execute(
            select(Project.color, func.count())
            .where(Project.deleted_at.is_(None), Project.color.is_not(None))
            .group_by(Project.color)
        ).all()
    )
    project.color = min(PROJECT_COLORS, key=lambda color: used.get(color, 0))


PROJECTS = Collection(
    slug="projetos",
    label="Projetos",
    singular="projeto",
    new_label="Novo projeto",
    icon="folder",
    model=Project,
    properties=(
        Property("name", "Projeto", Kind.TITLE, width=280),
        Property(
            "parent_id",
            "Dentro de",
            Kind.RELATION,
            target="projetos",
            relation_attr="parent",
            width=200,
        ),
        Property("client", "Cliente", Kind.TEXT, width=180),
        Property(
            "contact_ids",
            "Contatos",
            Kind.RELATIONS,
            target="contatos",
            relation_attr="contacts",
            mirror="project_ids",
            width=220,
        ),
        Property(
            "status",
            "Status",
            Kind.STATUS,
            required=True,
            width=140,
            options=(
                Option("proposta", "Proposta", "gray"),
                Option("ativo", "Ativo", "blue"),
                Option("pausado", "Pausado", "yellow"),
                Option("concluido", "Concluído", "green"),
            ),
        ),
        Property(
            "color",
            "Cor",
            Kind.SELECT,
            width=120,
            options=tuple(Option(c, _COLOR_NAMES[c], c) for c in (*PROJECT_COLORS, "gray")),
        ),
        Property("contract_value_cents", "Contratado", Kind.MONEY, width=140),
        # Daqui para baixo, as contas somam os subprojetos (um projeto sem filhos fica igual).
        Property(
            "total_contract_cents",
            "Com subprojetos",
            Kind.MONEY,
            width=150,
            compute=lambda p: p.total_contract_cents,
        ),
        Property(
            "received_cents",
            "Recebido",
            Kind.MONEY,
            width=140,
            compute=lambda p: p.total_received_cents,
        ),
        Property(
            "outstanding_cents",
            "A receber",
            Kind.MONEY,
            width=140,
            compute=lambda p: p.total_outstanding_cents,
        ),
        Property(
            "progress", "Recebimento", Kind.PROGRESS, width=160, compute=lambda p: p.total_progress
        ),
        Property("started_on", "Início", Kind.DATE, width=150),
        Property("folder", "Pasta do código", Kind.TEXT, width=220),
        _TAGS,
        _ICON,
        Property("notes", "Anotações", Kind.LONG_TEXT),
    ),
    prepare=_next_color,
    date_field="started_on",
    done=MappingProxyType({"status": "concluido"}),
    parent="parent_id",
    child_label="Novo subprojeto",
    views=(
        View("todos", "Todos", sort=("name", "asc")),
        View("por-status", "Por status", layout="board", group_by="status"),
    ),
)

GOALS = Collection(
    slug="metas",
    label="Metas",
    singular="meta",
    new_label="Nova meta",
    icon="target",
    model=Goal,
    properties=(
        Property("name", "Meta", Kind.TITLE, width=320),
        Property(
            "area",
            "Área da vida",
            Kind.SELECT,
            width=170,
            catalog="areas",
            options=(
                Option("trabalho", "Trabalho", "blue"),
                Option("dinheiro", "Dinheiro", "green"),
                Option("saude", "Saúde", "red"),
                Option("aprendizado", "Aprendizado", "purple"),
                Option("relacionamentos", "Relacionamentos", "pink"),
                Option("familia", "Família", "orange"),
                Option("lazer", "Lazer", "yellow"),
                Option("espiritualidade", "Espiritualidade", "brown"),
            ),
        ),
        Property(
            "status",
            "Status",
            Kind.STATUS,
            required=True,
            width=150,
            options=(
                Option("nao_iniciada", "Não iniciada", "gray"),
                Option("em_andamento", "Em andamento", "blue"),
                Option("pausada", "Pausada", "yellow"),
                Option("concluida", "Concluída", "green"),
            ),
        ),
        Property("progress", "Progresso", Kind.PROGRESS, width=160),
        Property("target_on", "Prazo", Kind.DATE, width=150),
        Property("amount_cents", "Valor", Kind.MONEY, width=130),
        _ICON,
        Property("notes", "Por quê e como", Kind.LONG_TEXT),
    ),
    date_field="target_on",
    done=MappingProxyType({"status": "concluida"}),
    views=(
        View("por-area", "Por área", layout="board", group_by="area"),
        View("todas", "Tabela", sort=("target_on", "asc")),
        View("por-status", "Por status", layout="board", group_by="status"),
    ),
)

CONTACTS = Collection(
    slug="contatos",
    label="Contatos",
    singular="contato",
    new_label="Novo contato",
    icon="users",
    model=Contact,
    properties=(
        Property("name", "Nome", Kind.TITLE, width=240),
        Property("role", "Papel", Kind.TEXT, width=180),
        Property("email", "E-mail", Kind.TEXT, width=220),
        Property("phone", "Telefone", Kind.TEXT, width=150),
        Property(
            "project_ids",
            "Projetos",
            Kind.RELATIONS,
            target="projetos",
            relation_attr="projects",
            width=240,
        ),
        Property(
            "parent_id",
            "Subcontato de",
            Kind.RELATION,
            target="contatos",
            relation_attr="parent",
            width=200,
        ),
        _TAGS,
        _ICON,
        Property("notes", "Anotações", Kind.LONG_TEXT),
    ),
    parent="parent_id",
    child_label="Novo subcontato",
    views=(View("todos", "Todos", sort=("name", "asc")),),
)

MEETINGS = Collection(
    slug="reunioes",
    label="Reuniões",
    singular="reunião",
    new_label="Nova reunião",
    icon="video",
    model=Meeting,
    properties=(
        Property("title", "Reunião", Kind.TITLE, width=300),
        Property("day", "Data", Kind.DATE, width=150),
        Property("time", "Hora", Kind.TIME, width=110),
        Property(
            "status",
            "Status",
            Kind.STATUS,
            required=True,
            width=140,
            options=(
                Option("agendada", "Agendada", "blue"),
                Option("realizada", "Realizada", "green"),
                Option("cancelada", "Cancelada", "gray"),
            ),
        ),
        Property("project_id", "Projeto", **_PROJECT),
        Property("attendees", "Participantes", Kind.TEXT, width=240),
        Property("link", "Sala", Kind.URL, width=160),
        Property("notes_url", "Anotações do Meet", Kind.URL, width=170),
        Property("recording_url", "Gravação", Kind.URL, width=170),
        Property("transcript_url", "Transcrição", Kind.URL, width=170),
        _TAGS,
        _ICON,
        Property("notes", "Ata", Kind.LONG_TEXT),
    ),
    date_field="day",
    done=MappingProxyType({"status": "realizada"}),
    views=(
        View("proximas", "Próximas", sort=("day", "asc"), period="futuro"),
        View("passadas", "Passadas", sort=("day", "desc"), period="passado"),
        View("todas", "Todas", sort=("day", "desc")),
        View(
            "gravadas",
            "Gravadas",
            sort=("day", "desc"),
            exclude=MappingProxyType({"recording_url": ""}),
        ),
        View("por-status", "Por status", layout="board", group_by="status"),
    ),
)


def _mark(item: Collection | Property | View | Option) -> None:
    """Os rótulos das bases do gestão podem ser traduzidos na tela (`gestao.i18n`). Os dos
    cadastros e os das listas de pacotes são de quem os escreveu e ficam como estão."""
    for name in ("label", "singular", "new_label", "child_label"):
        if hasattr(item, name):
            object.__setattr__(item, name, Ui(getattr(item, name)))


for _base in (TASKS, TRANSACTIONS, PROJECTS, MEETINGS, CONTACTS, GOALS):
    for _item in (_base, *_base.views, *_base.properties):
        _mark(_item)
    for _prop in _base.properties:
        for _option in () if _prop.catalog else _prop.options:
            _mark(_option)

_ALL = {c.slug: c for c in (TASKS, TRANSACTIONS, PROJECTS, MEETINGS, CONTACTS, GOALS)}
CORE = tuple(_ALL)  # as bases do gestão, que a nuvem também conhece
# As bases e, depois delas, as listas dos pacotes ligados (`services/packages.py`).
COLLECTIONS: Mapping[str, Collection] = MappingProxyType(_ALL)


def register(collection: Collection) -> None:
    _ALL[collection.slug] = collection


def unregister(slug: str) -> None:
    if slug not in CORE:
        _ALL.pop(slug, None)


def get_collection(slug: str) -> Collection:
    return COLLECTIONS[slug]


def catalogs() -> dict[str, Property]:
    """Cada cadastro e a primeira propriedade que o usa (rótulo e opções-semente)."""
    found: dict[str, Property] = {}
    for collection in COLLECTIONS.values():
        for prop in collection.properties:
            if prop.catalog:
                found.setdefault(prop.catalog, prop)
    return found


CATALOG_LABELS = ui(
    {
        "etiquetas": ("Etiquetas", "Marcam tarefas, projetos, lançamentos, contatos e reuniões."),
        "categorias": ("Categorias", "Separam receitas e despesas no financeiro."),
        "responsaveis": ("Responsáveis", "Quem cuida de cada tarefa."),
        "areas": ("Áreas da vida", "Agrupam as metas."),
    }
)
