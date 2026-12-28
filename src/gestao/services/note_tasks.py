"""Tarefas no texto: cada `- [ ] fazer x` de uma nota vira uma tarefa da Gestão.

A linha ganha no fim a marca `^t-<id da tarefa>` (um id de bloco do Obsidian, que lá
fica apagado e aqui o editor esconde). Com ela, a nota e a tarefa ficam em sincronia
nos dois sentidos:

- ao salvar a nota, marcar `[x]` conclui a tarefa, desmarcar reabre e mudar o texto
  renomeia;
- ao abrir a nota, o que mudou na Gestão (concluída lá, renomeada) volta para a linha.

Apagar a linha não apaga a tarefa: apagar registro é sempre uma decisão na Gestão.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS
from gestao.models import Task
from gestao.services import record_pages

TASK_LINE = re.compile(
    r"^(?P<lead>\s*[-*+]\s+\[)(?P<mark>[ xX])(?P<gap>\]\s+)(?P<text>.*?)"
    r"(?:\s+\^t-(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}))?\s*$"
)
_FENCE = re.compile(r"^\s*(```|~~~)")
_LINK = re.compile(r"\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]")
# Arquivos de instrução das IAs: as caixas ali são exemplos, não tarefas.
_SKIP_FILES = {"agents.md", "gemini.md", "claude.md"}
DONE = "concluida"


@dataclass
class Line:
    number: int
    checked: bool
    text: str  # sem a marca
    task_id: str | None
    indent: int = 0  # recuo da caixa: a de baixo, mais recuada, é subtarefa desta


def task_lines(body: str) -> Iterator[Line]:
    """As caixas de tarefa do texto, fora dos blocos de código."""
    fenced = False
    for number, raw in enumerate(body.split("\n")):
        if _FENCE.match(raw):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = TASK_LINE.match(raw.rstrip("\r"))
        if match:
            lead = match["lead"]
            indent = (
                len(lead)
                - len(lead.lstrip())
                + lead[: len(lead) - len(lead.lstrip())].count("\t") * 3
            )
            yield Line(number, match["mark"] != " ", match["text"].strip(), match["id"], indent)


# A marcação do Markdown não entra no título: **negrito**, `código`, ~~riscado~~, _itálico_.
_MARKS = [
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"__(.+?)__"), r"\1"),
    (re.compile(r"~~(.+?)~~"), r"\1"),
    (re.compile(r"`([^`]+)`"), r"\1"),
    (re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])"), r"\1"),
    (re.compile(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])"), r"\1"),
]


def plain(text: str) -> str:
    """Título da tarefa a partir da linha: [[Nota|rótulo]] vira só o rótulo e a
    marcação do Markdown sai."""
    text = _LINK.sub(lambda m: m[2] or m[1], text)
    for pattern, repl in _MARKS:
        text = pattern.sub(repl, text)
    return " ".join(text.split())


def _page_task(front: str) -> str | None:
    """A nota é a página de uma tarefa (`gestao: tarefas/<id>`): as caixas dela são
    subtarefas dessa tarefa."""
    match = re.search(r"^gestao:\s*tarefas/([\w-]+)\s*$", front or "", re.M)
    return match[1] if match else None


def _parents(body: str, front: str) -> dict[int, str | None]:
    """Para cada caixa (pela linha), a tarefa pai: a caixa mais próxima acima com recuo
    menor; sem ela, a tarefa da página. Para a caixa sem tarefa ainda, a chave é a
    linha da caixa pai (resolvida na hora de criar)."""
    page = _page_task(front)
    parents: dict[int, str | None] = {}
    stack: list[Line] = []
    for line in task_lines(body):
        while stack and stack[-1].indent >= line.indent:
            stack.pop()
        parents[line.number] = f"line:{stack[-1].number}" if stack else page
        stack.append(line)
    return parents


def _adopt(session: Session, service, task: Task, parent: str | None) -> None:
    """Põe a tarefa sob o pai certo, se ela ainda não tem pai (o que a pessoa escolheu
    na Gestão vale mais) e o pai existe e não é ela mesma nem uma filha dela."""
    if not parent or task.parent_id or parent == task.id:
        return
    above = _alive(session, parent)
    seen = set()
    while above is not None and above.id not in seen:
        if above.id == task.id:
            return  # viraria um ciclo
        seen.add(above.id)
        above = _alive(session, above.parent_id) if above.parent_id else None
    if _alive(session, parent) is not None:
        service.update(COLLECTIONS["tarefas"], task.id, {"parent_id": parent})


def applies(path: str) -> bool:
    name = path.replace("\\", "/").split("/")[-1].lower()
    return name not in _SKIP_FILES and not path.startswith(".")


def _alive(session: Session, task_id: str) -> Task | None:
    task = session.get(Task, task_id)
    return task if task is not None and task.deleted_at is None else None


def on_save(
    session: Session,
    service,
    path: str,
    front: str,
    body: str,
    editing: int | None = None,
    old: str = "",
    vault=None,
) -> tuple[str, list[dict]]:
    """Leva as caixas da nota para a Gestão. Devolve o texto com as marcas novas e a
    lista de marcas acrescentadas ({line: texto original da linha, suffix: marca}).

    `editing` é a linha onde está o cursor: a tarefa só nasce quando a pessoa sai dela,
    para não criar uma tarefa a cada letra digitada. `old` é o texto salvo antes: uma
    marca que sumiu dele (desfazer, edição no meio do caminho) volta para a mesma caixa
    em vez de criar outra tarefa."""
    if not applies(path):
        return body, []
    collection = COLLECTIONS["tarefas"]
    rows = body.split("\n")
    added: list[dict] = []
    project = None
    project_known = False
    present = {line.task_id for line in task_lines(body) if line.task_id}
    lost = [line for line in task_lines(old) if line.task_id and line.task_id not in present]
    parents = _parents(body, front)
    ids: dict[int, str] = {}  # linha da caixa -> tarefa dela

    def parent_of(line: Line) -> str | None:
        ref = parents.get(line.number)
        if ref and ref.startswith("line:"):
            return ids.get(int(ref[5:]))
        return ref

    for line in task_lines(body):
        title = plain(line.text)
        if not line.task_id and title:
            again = next((o for o in lost if plain(o.text) == title), None) or next(
                (o for o in lost if o.number == line.number), None
            )
            if again is not None:
                lost.remove(again)
                original = rows[line.number]
                suffix = f" ^t-{again.task_id}"
                rows[line.number] = original.rstrip() + suffix
                added.append({"line": original, "suffix": suffix})
                line.task_id = again.task_id
        if line.task_id:
            task = _alive(session, line.task_id)
            if task is None:
                continue
            ids[line.number] = task.id
            patch: dict = {}
            if line.checked != (task.status == DONE):
                patch["status"] = DONE if line.checked else "a_fazer"
            if title and title != task.title:
                patch["title"] = title
            if patch:
                service.update(collection, task.id, patch)
            _adopt(session, service, task, parent_of(line))
            continue
        if not title or line.number == editing:
            continue
        if not project_known:
            project = record_pages.project_for(session, vault, path, front) if vault else None
            project_known = True
        data = {"title": title, "status": DONE if line.checked else "a_fazer"}
        if project:
            data["project_id"] = project
        if parent := parent_of(line):
            data["parent_id"] = parent
        task = service.create(collection, data)
        ids[line.number] = task.id
        original = rows[line.number]
        suffix = f" ^t-{task.id}"
        rows[line.number] = original.rstrip() + suffix
        added.append({"line": original, "suffix": suffix})
    return "\n".join(rows), added


def on_read(session: Session, body: str, front: str = "", service=None) -> str:
    """Traz para a nota o que mudou nas tarefas pela Gestão (concluída, renomeada).
    Com `service`, também acerta as tarefas da nota: título sem a marcação do
    Markdown e o pai certo (a caixa acima, mais à esquerda, ou a tarefa da página)."""
    rows = body.split("\n")
    changed = False
    parents = _parents(body, front) if service is not None else {}
    ids = {line.number: line.task_id for line in task_lines(body) if line.task_id}
    for line in task_lines(body):
        if not line.task_id:
            continue
        task = _alive(session, line.task_id)
        if task is None:
            continue
        if service is not None:
            title = plain(line.text)
            if title and task.title != title and plain(task.title or "") == title:
                service.update(COLLECTIONS["tarefas"], task.id, {"title": title})
            ref = parents.get(line.number)
            _adopt(
                session,
                service,
                task,
                ids.get(int(ref[5:])) if ref and ref.startswith("line:") else ref,
            )
        match = TASK_LINE.match(rows[line.number].rstrip("\r"))
        mark = "x" if task.status == DONE else " "
        text = line.text
        # Linha com [[ligações]] guarda o texto dela; só o nome sem ligações é trocado.
        if task.title and plain(text) != task.title and "[[" not in text:
            text = task.title
        new = f"{match['lead']}{mark}{match['gap']}{text} ^t-{task.id}"
        if new != rows[line.number].rstrip("\r"):
            rows[line.number] = new
            changed = True
    return "\n".join(rows) if changed else body


def source_of(vault, task_id: str) -> str | None:
    """A nota onde a tarefa foi escrita, se houver."""
    marker = f"^t-{task_id}"
    for note in vault.notes():
        try:
            if marker in vault.read(note.path):
                return note.path
        except Exception:  # noqa: BLE001 — nota ilegível não impede a busca
            continue
    return None
