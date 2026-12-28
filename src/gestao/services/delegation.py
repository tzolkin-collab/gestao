"""Delegar uma tarefa aos agentes: o pedido que abre a sessão e a anotação do resultado.

Uma tarefa vira uma sessão do chat com o contexto dela; uma subtarefa vira uma subsessão
da sessão da tarefa mãe. O app (e não o agente) marca a tarefa como em andamento ao
delegar e anota o resultado nela quando a sessão termina, para isso não depender de o
agente lembrar.
"""

from datetime import datetime
from typing import Any

MARK = "IA ·"  # começo de cada anotação de resultado nas notas da tarefa
_ANSWER = 1200


def _line(task: Any) -> str:
    due = f", prazo {task.due_on:%d/%m/%Y}" if getattr(task, "due_on", None) else ""
    return f"- {task.title} (id `{task.id}`{due})"


def _about(task: Any, project: str) -> list[str]:
    lines = [f"Tarefa: {task.title} (id `{task.id}`, coleção `tarefas`)"]
    if project:
        lines.append(f"Projeto: {project}")
    if getattr(task, "due_on", None):
        lines.append(f"Prazo: {task.due_on:%d/%m/%Y}")
    notes = (task.notes or "").strip()
    if notes:
        lines.append(f"Anotações da tarefa:\n{notes[:3000]}")
    return lines


_RULES = (
    "Como trabalhar:\n"
    "1. Antes de planejar, leia o contexto do projeto na Gestão (ferramenta `contexto`) e a "
    "página da tarefa (`ver`): é a base do sistema, com decisões, reuniões e o que já foi feito.\n"
    "2. Faça o trabalho de verdade e confira como o usuário usaria (rodar, abrir, testar).\n"
    "3. Ao terminar, grave na Gestão: `editar` a tarefa pondo nas anotações o que foi feito, "
    "como foi conferido e o que ficou pendente; `concluir` só o que você conferiu. O que não "
    "deu para conferir fica aberto, com o motivo nas anotações.\n"
    "4. Pendência nova que aparecer vira tarefa (`criar`), não um aviso solto na resposta.\n"
    "O app já marcou a tarefa como em andamento e vai anexar a sua resposta final a ela."
)

_MANAGE = (
    "Esta tarefa tem subtarefas. Você gerencia o conjunto:\n"
    "- Para cada subtarefa que dá para fazer em separado, abra uma subsessão com "
    "`sessao_abrir`: título da subtarefa, pedido completo (a subsessão começa sem o seu "
    "contexto: diga pasta, arquivos, o que é pronto e o id da subtarefa), o agente e o "
    "modelo. Escolha o modelo pelo tamanho do trabalho: o mais forte para desenho e decisão, "
    "um mais leve para mudança mecânica. Subtarefas que mexem nos mesmos arquivos vão uma "
    "de cada vez.\n"
    "- Quando uma subsessão devolver, confira o resultado você mesmo (não aceite só o "
    "relato), `concluir` a subtarefa e `editar` as anotações dela com o que foi feito e "
    "como foi conferido. Se veio errado, mande corrigir com `sessao_mensagem`.\n"
    "- No fim, conclua a tarefa mãe só se todas as subtarefas estiverem conferidas; senão "
    "deixe aberta e escreva nas anotações o que falta."
)

_PAIR = (
    "Vocês dois receberam esta tarefa. Dividam pela mesa do turno (quem gerencia, quem "
    "confere) e não mexam no mesmo arquivo; quem não executou confere o trabalho do outro "
    "antes de qualquer coisa ser concluída."
)


def brief(task: Any, kids: list[Any], project: str, both: bool) -> str:
    """O pedido que abre a sessão de uma tarefa (com ou sem subtarefas)."""
    parts = ["Tarefa delegada pela Gestão.", "\n".join(_about(task, project))]
    if kids:
        parts.append("Subtarefas em aberto:\n" + "\n".join(_line(k) for k in kids))
        parts.append(_MANAGE)
    if both:
        parts.append(_PAIR)
    parts.append(_RULES)
    return "\n\n".join(parts)


def child_brief(task: Any, parent: Any, siblings: list[Any], project: str, both: bool) -> str:
    """O pedido de uma subtarefa: ela roda como subsessão da sessão da tarefa mãe e recebe
    o contexto geral junto, porque começa sem conversa nenhuma."""
    parts = [
        "Subtarefa delegada pela Gestão.",
        "\n".join(_about(task, project)),
        "Contexto geral (tarefa mãe):\n" + "\n".join(_about(parent, "")),
    ]
    if siblings:
        parts.append(
            "Outras subtarefas da mesma tarefa (não são suas; só para você não pisar nelas):\n"
            + "\n".join(_line(s) for s in siblings)
        )
    if both:
        parts.append(_PAIR)
    parts.append(_RULES)
    return "\n\n".join(parts)


def result_note(who: str, chat_id: str, answer: str, state: str, now: datetime) -> str:
    """O bloco que o app acrescenta às anotações da tarefa quando a sessão termina."""
    how = {"stopped": "interrompida", "failed": "falhou"}.get(state, "terminou")
    answer = (answer or "").strip() or "(sem resposta)"
    if len(answer) > _ANSWER:
        answer = answer[:_ANSWER].rstrip() + "…"
    head = f"**{MARK} {who} · {now:%d/%m %H:%M}** ({how}) · [abrir a sessão](/ia#{chat_id})"
    return f"{head}\n\n{answer}"


def with_note(notes: str, block: str) -> str:
    notes = (notes or "").rstrip()
    return f"{notes}\n\n---\n\n{block}" if notes else block


def describe(is_child: bool, kids: int, chosen: list[str]) -> dict[str, Any]:
    """O que a delegação fez, para a tela dizer em uma linha."""
    who = " e ".join(chosen)
    if is_child:
        text = f"{who}: subsessão aberta dentro da sessão da tarefa mãe."
    elif kids:
        text = f"{who}: sessão aberta para gerenciar a tarefa e as {kids} subtarefas."
    else:
        text = f"{who}: sessão aberta para a tarefa."
    return {"text": text}
