"""Dados de exemplo para ver a interface funcionando: `python -m gestao.seed`.

Só grava num banco vazio. Os dois projetos vêm do CLAUDE.md da Tzolkin; as
despesas e tarefas marcadas com "(exemplo)" são ilustrativas.
"""

from datetime import date, timedelta

from sqlalchemy import func, select

from gestao.config import Settings
from gestao.db import Database
from gestao.domain.collections import GOALS, PROJECTS, TASKS, TRANSACTIONS
from gestao.models import Project
from gestao.services.records import RecordService


def seed(database: Database) -> bool:
    session = database.session()
    try:
        if session.scalar(select(func.count()).select_from(Project)):
            return False
        records = RecordService(session)
        today = date.today()
        day = lambda offset: (today + timedelta(days=offset)).isoformat()  # noqa: E731

        assinatura = records.create(
            PROJECTS,
            {
                "name": "Loja Horizonte",
                "client": "Horizonte",
                "status": "ativo",
                "contract_value_cents": "18.000,00",
                "started_on": "2026-04-01",
            },
        )
        advocacia = records.create(
            PROJECTS,
            {
                "name": "Clínica Aurora",
                "client": "Clínica Aurora",
                "status": "ativo",
                "contract_value_cents": "30.000,00",
            },
        )
        session.flush()

        for data in (
            {
                "description": "Sinal",
                "kind": "receita",
                "status": "pago",
                "amount_cents": "2.000,00",
                "due_on": "2026-04-01",
                "category": "projeto",
                "project_id": assinatura.id,
            },
            {
                "description": "Parcela 2",
                "kind": "receita",
                "status": "pendente",
                "amount_cents": "4.000,00",
                "due_on": "2026-05-15",
                "category": "projeto",
                "project_id": assinatura.id,
            },
            {
                "description": "Parcela 1",
                "kind": "receita",
                "status": "pendente",
                "amount_cents": "5.000,00",
                "due_on": "2026-06-10",
                "category": "projeto",
                "project_id": advocacia.id,
            },
            {
                "description": "Hospedagem (exemplo)",
                "kind": "despesa",
                "status": "pago",
                "amount_cents": "120,00",
                "due_on": day(-3),
                "category": "infraestrutura",
            },
            {
                "description": "Ferramentas de IA (exemplo)",
                "kind": "despesa",
                "status": "pago",
                "amount_cents": "550,00",
                "due_on": day(-32),
                "category": "ferramentas",
            },
            {
                "description": "Entrega avulsa (exemplo)",
                "kind": "receita",
                "status": "pago",
                "amount_cents": "1.500,00",
                "due_on": day(-40),
                "category": "projeto",
            },
        ):
            records.create(TRANSACTIONS, data)

        for data in (
            {
                "title": "Enviar cobrança da parcela 1",
                "status": "a_fazer",
                "priority": "alta",
                "assignee": "eu",
                "due_on": day(-2),
                "project_id": advocacia.id,
            },
            {
                "title": "Confirmar pagamento da parcela 2",
                "status": "em_andamento",
                "priority": "alta",
                "assignee": "eu",
                "due_on": day(1),
                "project_id": assinatura.id,
            },
            {
                "title": "Revisar pendências da semana (exemplo)",
                "status": "a_fazer",
                "priority": "media",
                "assignee": "equipe",
                "due_on": day(4),
            },
            {
                "title": "Conectar a chave da Stripe (exemplo)",
                "status": "a_fazer",
                "priority": "baixa",
            },
            {
                "title": "Fechar o mês anterior (exemplo)",
                "status": "concluida",
                "assignee": "equipe",
                "due_on": day(-6),
            },
        ):
            records.create(TASKS, data)

        for data in (
            {
                "name": "Correr 5 km (exemplo)",
                "area": "saude",
                "status": "em_andamento",
                "progress": "40",
            },
            {"name": "Ler um livro por mês (exemplo)", "area": "aprendizado"},
        ):
            records.create(GOALS, data)

        session.commit()
        return True
    finally:
        session.close()


if __name__ == "__main__":
    database = Database(Settings().database_url)
    database.create_schema()
    print(
        "Dados de exemplo criados."
        if seed(database)
        else "O banco já tem dados; nada foi alterado."
    )
