"""Contrato de um conector e a rotina que o executa registrando o resultado."""

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.models import IntegrationRun
from gestao.models.base import utcnow


@dataclass(frozen=True, slots=True)
class RunResult:
    ok: bool
    message: str


class Connector(Protocol):
    name: str
    label: str
    description: str
    env_var: str

    @property
    def configured(self) -> bool: ...

    def run(self, session: Session) -> RunResult:
        """Busca dados na API e grava pelo RecordService. Não faz commit."""
        ...


def run_connector(connector: Connector, session: Session, *, quiet: bool = False) -> RunResult:
    """Executa e registra. Com `quiet` (sincronização automática), um resultado
    igual ao anterior só atualiza a hora da última execução, sem linha nova."""
    if not connector.configured:
        result = RunResult(False, f"Defina {connector.env_var} no .env para ativar.")
    else:
        try:
            result = connector.run(session)
        except Exception as error:  # a falha de uma API não pode derrubar o app
            session.rollback()
            result = RunResult(False, f"Falhou: {error}")
    previous = last_run(session, connector.name) if quiet else None
    if previous and (previous.ok, previous.message) == (result.ok, result.message):
        previous.ran_at = utcnow()
    else:
        session.add(IntegrationRun(connector=connector.name, ok=result.ok, message=result.message))
    session.commit()
    return result


def last_run(session: Session, name: str) -> IntegrationRun | None:
    return session.scalars(
        select(IntegrationRun)
        .where(IntegrationRun.connector == name)
        .order_by(IntegrationRun.id.desc())
        .limit(1)
    ).first()
