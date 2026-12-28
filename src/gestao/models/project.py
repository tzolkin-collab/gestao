from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, Text, select
from sqlalchemy.orm import Mapped, mapped_column, object_session, relationship

from gestao.models.base import Record

if TYPE_CHECKING:
    from gestao.models.transaction import Transaction


class Project(Record):
    __tablename__ = "projects"

    name: Mapped[str] = mapped_column(default="")
    client: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="ativo")
    contract_value_cents: Mapped[int] = mapped_column(default=0)
    started_on: Mapped[date | None] = mapped_column(default=None)
    notes: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str | None] = mapped_column(default=None)  # cor de etiqueta do Notion
    icon: Mapped[str | None] = mapped_column(default=None)  # ícone ou logo do cliente
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    # Pasta do código (onde fica a base de conhecimento do projeto), lida pelas IAs.
    folder: Mapped[str | None] = mapped_column(default="")
    # Outras pastas do mesmo projeto (site, app, materiais): entrar em qualquer uma delas
    # numa sessão liga a sessão ao projeto.
    folders: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    # Projeto pai: um subprojeto (serviço, cliente) mora dentro de outro, quantos níveis
    # forem preciso. Tzolkin 2027 › Criativos › Rafael.
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )

    transactions: Mapped[list[Transaction]] = relationship(
        back_populates="project", lazy="selectin"
    )
    parent: Mapped[Project | None] = relationship(
        remote_side="Project.id", lazy="joined", join_depth=1
    )

    def __str__(self) -> str:
        return self.name or "Sem título"

    @property
    def contacts(self) -> list:
        """As pessoas ligadas ao projeto: a lista mora no contato (`project_ids`)."""
        from sqlalchemy import String, cast

        from gestao.models.people import Contact

        session = object_session(self)
        if session is None or self.id is None:
            return []
        query = select(Contact).where(
            Contact.deleted_at.is_(None),
            cast(Contact.project_ids, String).contains(f'"{self.id}"'),
        )
        return list(session.scalars(query.order_by(Contact.name)))

    @property
    def contact_ids(self) -> list[str]:
        return [c.id for c in self.contacts]

    @property
    def tone(self) -> str:
        """Cor que identifica o projeto em toda a interface."""
        return self.color or "gray"

    @property
    def received_cents(self) -> int:
        return sum(
            t.amount_cents
            for t in self.transactions
            if t.deleted_at is None and t.kind == "receita" and t.status == "pago"
        )

    @property
    def scheduled_cents(self) -> int:
        """Receitas já lançadas para o projeto e ainda não pagas."""
        return sum(
            t.amount_cents
            for t in self.transactions
            if t.deleted_at is None and t.kind == "receita" and t.status == "pendente"
        )

    @property
    def outstanding_cents(self) -> int:
        return max(self.contract_value_cents - self.received_cents, 0)

    @property
    def progress(self) -> float | None:
        if not self.contract_value_cents:
            return None
        return min(self.received_cents / self.contract_value_cents, 1.0)

    # -- subprojetos -------------------------------------------------------
    # Os filhos são lidos do banco na hora (sem relação recursiva carregada): fora de uma
    # sessão o projeto só sabe de si.

    @property
    def subprojects(self) -> list[Project]:
        """Os filhos diretos, por nome."""
        session = object_session(self)
        if session is None or self.id is None:
            return []
        return list(
            session.scalars(
                select(Project)
                .where(Project.parent_id == self.id, Project.deleted_at.is_(None))
                .order_by(Project.name)
            )
        )

    @property
    def family(self) -> list[Project]:
        """Este projeto e todos os que estão dentro dele, em qualquer nível."""
        found, queue = [self], [self]
        seen = {self.id}
        while queue:
            for child in queue.pop(0).subprojects:
                if child.id not in seen:  # um ciclo antigo no banco não trava a conta
                    seen.add(child.id)
                    found.append(child)
                    queue.append(child)
        return found

    @property
    def path(self) -> list[Project]:
        """Do projeto de cima até este: [Tzolkin 2027, Criativos, Rafael]."""
        chain, current, seen = [], self, set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            chain.insert(0, current)
            current = current.parent
        return chain

    @property
    def total_contract_cents(self) -> int:
        """Contratado somando os subprojetos."""
        return sum(p.contract_value_cents for p in self.family)

    @property
    def total_received_cents(self) -> int:
        return sum(p.received_cents for p in self.family)

    @property
    def total_outstanding_cents(self) -> int:
        return max(self.total_contract_cents - self.total_received_cents, 0)

    @property
    def total_progress(self) -> float | None:
        contract = self.total_contract_cents
        if not contract:
            return None
        return min(self.total_received_cents / contract, 1.0)


def family_ids(session, project_id: str) -> list[str]:
    """O projeto e os subprojetos dele, em qualquer nível: é o que “filtrar pelo
    projeto” quer dizer em toda a Gestão."""
    project = session.get(Project, project_id)
    if project is None:
        return [project_id]
    return [p.id for p in project.family]
