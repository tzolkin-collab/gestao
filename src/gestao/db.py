"""Conexão com o banco. A aplicação fala só com esta classe, não com o SQLite."""

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# O mesmo Request do fastapi, sem carregar o fastapi todo: o servidor MCP abre mais rápido.
from starlette.requests import Request

from gestao.models import Base

_SQLITE_FILE = "sqlite:///"
_BUSY_SECONDS = 15


class Database:
    def __init__(self, url: str) -> None:
        options: dict = {}
        if url.startswith("sqlite"):
            # O app e o servidor MCP de cada agente gravam no mesmo arquivo: quem
            # encontra o banco ocupado espera a vez (o padrão do Python são 5 s).
            options["connect_args"] = {"check_same_thread": False, "timeout": _BUSY_SECONDS}
            if url.startswith(_SQLITE_FILE) and ":memory:" not in url:
                Path(url.removeprefix(_SQLITE_FILE)).parent.mkdir(parents=True, exist_ok=True)
            else:
                options["poolclass"] = StaticPool

        self.engine = create_engine(url, **options)
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _enable_foreign_keys)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)
        self._add_missing_columns()
        self._add_missing_indexes()
        self._contacts_with_many_projects()
        self._drop_first_whatsapp_tables()

    def ensure_columns(self) -> None:
        """Para quem abre o banco sem subir o app (o servidor MCP): garante as tabelas e colunas
        novas antes de gravar, sem refazer o resto do esquema."""
        Base.metadata.create_all(self.engine)
        self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """Coluna nova num modelo entra sozinha num banco já criado. Só acrescenta
        colunas que aceitam vazio; renomear ou remover continua sendo à mão."""
        inspector = inspect(self.engine)
        with self.engine.begin() as connection:
            for table in Base.metadata.sorted_tables:
                existing = {column["name"] for column in inspector.get_columns(table.name)}
                for column in table.columns:
                    if column.name in existing or not column.nullable:
                        continue
                    kind = column.type.compile(self.engine.dialect)
                    connection.execute(
                        text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}')
                    )

    def _add_missing_indexes(self) -> None:
        """create_all não cria o índice de uma coluna que entrou depois (ALTER TABLE):
        por isso o pai das tarefas, dos projetos e dos contatos estava sem índice."""
        for table in Base.metadata.sorted_tables:
            for index in table.indexes:
                index.create(self.engine, checkfirst=True)

    def _drop_first_whatsapp_tables(self) -> None:
        """As primeiras tabelas do WhatsApp (`wa_chats`, `wa_messages`) não separavam a
        conta pessoal da oficial. Saem se estiverem vazias; com dados, ficam onde estão."""
        existing = set(inspect(self.engine).get_table_names())
        with self.engine.begin() as connection:
            for table in ("wa_chats", "wa_messages"):
                if (
                    table in existing
                    and not connection.execute(text(f'SELECT 1 FROM "{table}" LIMIT 1')).first()
                ):
                    connection.execute(text(f'DROP TABLE "{table}"'))

    def _contacts_with_many_projects(self) -> None:
        """Contato tinha um projeto só (`project_id`); agora tem uma lista. Copia o
        antigo uma vez, para quem ainda não tem a lista."""
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE contacts SET project_ids = json_array(project_id), project_id = NULL "
                    "WHERE project_id IS NOT NULL "
                    "AND (project_ids IS NULL OR project_ids IN ('[]', 'null'))"
                )
            )
            # O ícone de pessoa escolhido à mão é o mesmo do automático: limpa, para
            # o contato que vira empresa (tem subcontatos) ganhar o de fábrica.
            connection.execute(text("UPDATE contacts SET icon = NULL WHERE icon = 'user'"))

    def session(self) -> Session:
        return self._sessions()


def _enable_foreign_keys(connection, _record) -> None:
    connection.execute("PRAGMA foreign_keys=ON")


def get_session(request: Request) -> Iterator[Session]:
    """Dependência do FastAPI. Quem altera dados chama `session.commit()`."""
    session = request.app.state.db.session()
    try:
        yield session
    finally:
        session.close()
