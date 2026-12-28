"""O briefing do dia: o que pede atenção agora, por gravidade, o que tem hoje e o que
mudou desde ontem. É o que o sistema diz sem ser perguntado: abre a tela Início, sai
por `/briefing` no chat e pela ferramenta `briefing` dos agentes.

Três gravidades, e a regra de cada uma está aqui e em nenhum outro lugar:

- crítico: dinheiro vencido, tarefa de prioridade alta atrasada, tarefa atrasada há
  mais de uma semana;
- atenção: as demais atrasadas, reunião com transcrição sem ata, contrato com valor
  sem parcela, projeto ativo sem nenhuma tarefa aberta;
- aviso: o que vence nos próximos dias e não tem dono.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.formats import format_brl, format_date
from gestao.i18n import t, ui
from gestao.models import Meeting, Project, Task
from gestao.services import finance, knowledge, minutes, timeline
from gestao.services.vault import Vault

CRITICAL, WARNING, NOTE = "critico", "atencao", "aviso"
LABELS = ui({CRITICAL: "Crítico", WARNING: "Atenção", NOTE: "Aviso"})
_OLD = 7  # dias de atraso a partir dos quais qualquer tarefa é crítica
_LIST = 6  # itens citados por nome num alerta que junta vários


@dataclass(frozen=True, slots=True)
class Alert:
    level: str
    text: str
    href: str
    detail: tuple[str, ...] = ()  # os nomes por trás do número, para os agentes e a tela

    @property
    def label(self) -> str:
        return LABELS[self.level]


@dataclass(slots=True)
class Briefing:
    today: date
    alerts: list[Alert] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)  # as de hoje
    meetings: list[Meeting] = field(default_factory=list)  # as de hoje
    coming: list[Meeting] = field(default_factory=list)  # próximos 7 dias
    changed: list[str] = field(default_factory=list)  # desde ontem, uma linha por autor
    money: Any = None

    def count(self, level: str) -> int:
        return sum(1 for alert in self.alerts if alert.level == level)

    @property
    def quiet(self) -> bool:
        return not (self.alerts or self.tasks or self.meetings)


def _names(items: list[Any]) -> tuple[str, ...]:
    return tuple(str(item) for item in items)


def _plural(count: int, one: str, many: str) -> str:
    return t(one) if count == 1 else t(many, n=count)


def _task_alerts(tasks: list[Task], today: date) -> list[Alert]:
    late = [t for t in tasks if t.due_on and t.due_on < today]
    urgent = [t for t in late if t.priority == "alta"]
    old = [t for t in late if t not in urgent and (today - t.due_on).days > _OLD]
    rest = [t for t in late if t not in urgent and t not in old]
    out = []
    if urgent:
        out.append(
            Alert(
                CRITICAL,
                _plural(
                    len(urgent),
                    "1 tarefa de prioridade alta em atraso.",
                    "{n} tarefas de prioridade alta em atraso.",
                ),
                "/c/tarefas",
                _names(urgent),
            )
        )
    if old:
        oldest = max((today - t.due_on).days for t in old)
        out.append(
            Alert(
                CRITICAL,
                _plural(len(old), "1 tarefa atrasada", "{n} tarefas atrasadas")
                + t(
                    " há mais de uma semana (a mais antiga, {dias} dias): conclua, "
                    "remarque ou apague.",
                    dias=oldest,
                ),
                "/c/tarefas",
                _names(old),
            )
        )
    if rest:
        out.append(
            Alert(
                WARNING,
                _plural(len(rest), "1 tarefa atrasada", "{n} tarefas atrasadas")
                + t(" nesta semana."),
                "/c/tarefas",
                _names(rest),
            )
        )
    soon = [
        t
        for t in tasks
        if t.due_on and today < t.due_on <= today + timedelta(days=3) and not t.assignee
    ]
    if soon:
        out.append(
            Alert(
                NOTE,
                _plural(
                    len(soon),
                    "1 tarefa vence em até 3 dias e não tem responsável.",
                    "{n} tarefas vencem em até 3 dias e não têm responsável.",
                ),
                "/c/tarefas",
                _names(soon),
            )
        )
    return out


def _money_alerts(money: Any) -> list[Alert]:
    """Os alertas do financeiro: o que já venceu é crítico, o resto pede atenção."""
    late = bool(money.receivable.overdue_count) + bool(money.payable.overdue_count)
    return [
        Alert(CRITICAL if index < late else WARNING, alert.text, alert.href)
        for index, alert in enumerate(finance._alerts(money))  # noqa: SLF001
    ]


def _project_alerts(session: Session, tasks: list[Task]) -> list[Alert]:
    busy = {t.project_id for t in tasks if t.project_id}
    idle = [
        p
        for p in session.scalars(
            select(Project).where(Project.deleted_at.is_(None), Project.status == "ativo")
        )
        if p.id not in busy
    ]
    if not idle:
        return []
    return [
        Alert(
            WARNING,
            _plural(
                len(idle),
                "1 projeto ativo sem nenhuma tarefa aberta: falta o próximo passo.",
                "{n} projetos ativos sem nenhuma tarefa aberta: falta o próximo passo.",
            ),
            "/c/projetos",
            _names(idle),
        )
    ]


def _changed(session: Session, today: date) -> list[str]:
    """O que mudou de ontem para cá, por quem: 'Claude: 12 mudanças (tarefas, reuniões)'."""
    found = timeline.events(session, today - timedelta(days=1), today)
    by: dict[str, dict[str, int]] = {}
    for event in found:
        who = timeline.author_label(event.author) or t("Você")
        kinds = by.setdefault(who, {})
        kinds[event.kind.lower()] = kinds.get(event.kind.lower(), 0) + event.count
    lines = []
    for who, kinds in sorted(by.items(), key=lambda item: -sum(item[1].values())):
        total = sum(kinds.values())
        top = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda i: -i[1])[:3])
        lines.append(f"{who}: {_plural(total, '1 mudança', '{n} mudanças')} ({top})")
    return lines


def build(session: Session, vault: Vault | None, today: date | None = None) -> Briefing:
    today = today or date.today()
    tasks = knowledge.open_tasks(session)
    money = finance.overview(session, today)
    brief = Briefing(today=today, money=money)
    brief.alerts += _money_alerts(money)
    brief.alerts += _task_alerts(tasks, today)
    if vault is not None:
        waiting = minutes.pending(session, vault)
        if waiting:
            brief.alerts.append(
                Alert(
                    WARNING,
                    _plural(
                        len(waiting),
                        "1 reunião gravada sem ata: as decisões ainda não viraram tarefa.",
                        "{n} reuniões gravadas sem ata: as decisões ainda não viraram tarefa.",
                    ),
                    "/c/reunioes",
                    _names(waiting),
                )
            )
    brief.alerts += _project_alerts(session, tasks)
    order = {CRITICAL: 0, WARNING: 1, NOTE: 2}
    brief.alerts.sort(key=lambda alert: order[alert.level])

    brief.tasks = [t for t in tasks if t.due_on == today]
    upcoming = list(
        session.scalars(
            select(Meeting)
            .where(
                Meeting.deleted_at.is_(None),
                Meeting.day >= today,
                Meeting.day <= today + timedelta(days=7),
                Meeting.status == "agendada",
            )
            .order_by(Meeting.day, Meeting.time)
        )
    )
    brief.meetings = [m for m in upcoming if m.day == today]
    brief.coming = [m for m in upcoming if m.day != today][:5]
    brief.changed = _changed(session, today)
    return brief


def text(brief: Briefing) -> str:
    """O briefing em Markdown, para o chat e para os agentes."""
    out = [f"# Briefing de {format_date(brief.today)}"]
    if brief.quiet:
        out.append("\nNada pede atenção hoje.")
    for level in (CRITICAL, WARNING, NOTE):
        group = [a for a in brief.alerts if a.level == level]
        if not group:
            continue
        out.append(f"\n## {LABELS[level]} ({len(group)})")
        for alert in group:
            out.append(f"- {alert.text}")
            out += [f"  - {name}" for name in alert.detail[:_LIST]]
            if len(alert.detail) > _LIST:
                out.append(f"  - e mais {len(alert.detail) - _LIST}")
    out.append("\n## Hoje")
    out += [f"- Reunião {m.time or ''} · {m.title}".replace("  ", " ") for m in brief.meetings]
    out += [f"- Tarefa · {t}" for t in brief.tasks]
    if not (brief.meetings or brief.tasks):
        out.append("- Nada marcado para hoje.")
    if brief.coming:
        out.append("\n## Próximos 7 dias")
        out += [f"- {format_date(m.day)} {m.time or ''} · {m.title}" for m in brief.coming]
    money = brief.money
    out.append(
        f"\n## Dinheiro\n- Caixa: {format_brl(money.balance_cents)}. {money.current.label}: "
        f"entrou {format_brl(money.current.income_cents)}, saiu "
        f"{format_brl(money.current.expense_cents)}."
    )
    if brief.changed:
        out.append("\n## Desde ontem")
        out += [f"- {line}" for line in brief.changed]
    return "\n".join(out)
