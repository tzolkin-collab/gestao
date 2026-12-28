"""O que liga o chat da IA à Gestão do lado de quem escreve.

Duas coisas que os agentes já tinham e o usuário não:

- Referências: um `[[Nome]]` na mensagem (o `@` da caixa do chat escreve isso) vira,
  para o agente, o registro ou a nota exata (id, estado, caminho da página), sem ele
  precisar adivinhar nem buscar.
- Comandos: `/tarefa`, `/concluir`, `/buscar`, `/panorama`… rodam na hora, sem gastar
  um turno de agente, pelas mesmas funções que as ferramentas do MCP usam. O que grava
  entra no log como feito na tela (sem autor) e tem desfazer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS
from gestao.services import knowledge, quota, record_pages, writes
from gestao.services.vault import Vault

_LINK = re.compile(r"\[\[([^\]|\n]+)(?:\|[^\]\n]+)?\]\]")
_MAX_REFS = 8


# -- referências ------------------------------------------------------------------------


def links(text: str) -> list[str]:
    """Os nomes entre [[ ]] de um texto, na ordem, sem repetir."""
    seen: dict[str, None] = {}
    for found in _LINK.finditer(text or ""):
        seen.setdefault(found.group(1).strip())
    return [name for name in seen if name]


def _plain(text: str) -> str:
    return writes._plain(text)  # noqa: SLF001 (a mesma comparação sem acento das gravações)


def references(session: Session, vault: Vault, text: str) -> list[str]:
    """Uma linha por [[ ]] da mensagem, dizendo ao agente o que é: o registro (com o id
    que as ferramentas aceitam e o estado) ou a nota (com o caminho). O que não existe
    é dito também, para ele não inventar."""
    names = links(text)[:_MAX_REFS]
    if not names:
        return []
    records = record_pages.catalog(session, vault)
    notes = {_plain(note.title): note for note in vault.notes()}
    out = []
    for name in names:
        wanted = _plain(name)
        hits = [r for r in records if _plain(r["title"]) == wanted]
        if hits:
            for item in hits[:3]:
                line = f"[[{name}]] é {item['singular']} `{item['collection']}:{item['id']}`"
                if item.get("status"):
                    line += f" ({item['status']['label']})"
                if item.get("path"):
                    line += f", página em {item['path']}"
                out.append(line)
        elif wanted in notes:
            out.append(f"[[{name}]] é a nota {notes[wanted].path}")
        else:
            out.append(f"[[{name}]] não existe na Gestão nem no cofre")
    return out


# -- comandos ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Command:
    name: str
    args: str  # o que vem depois, para a ajuda e a lista da caixa do chat
    about: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "args": self.args, "about": self.about}


COMMANDS = (
    Command("tarefa", "título [[Projeto]] até AAAA-MM-DD", "Cria uma tarefa."),
    Command("concluir", "tarefa", "Conclui uma tarefa pelo título ou [[ ]]."),
    Command("lancamento", "descrição valor [[Projeto]]", "Cria um lançamento (receita pendente)."),
    Command("briefing", "", "O que pede atenção hoje, por gravidade, e o que mudou desde ontem."),
    Command("panorama", "", "O estado de hoje: tarefas, projetos, dinheiro, reuniões."),
    Command("contexto", "projeto ou pessoa", "Tudo sobre um projeto ou um contato."),
    Command("buscar", "texto", "Procura nos registros, nas anotações e nas notas."),
    Command("listar", "coleção [texto]", "Lista tarefas, projetos, reuniões, lançamentos…"),
    Command("ver", "[[registro]]", "Mostra um registro por inteiro."),
    Command("reunioes", "", "Reuniões com transcrição e ainda sem ata."),
    Command("linha", "[dias]", "O que mudou nos últimos dias, e quem mudou."),
    Command("cota", "", "Quanto resta do limite do Claude Code e do Antigravity."),
    Command("desfazer", "número", "Desfaz uma mudança pelo número dela."),
    Command("previas", "", "Receitas de prévia salvas e pastas liberadas para produção."),
    Command("liberar-previa", "pasta", "Deixa uma prévia dessa pasta rodar contra produção."),
    Command("travar-previa", "pasta", "Volta a recusar prévia dessa pasta contra produção."),
    Command("ajuda", "", "Mostra estes comandos."),
)
_ALIASES = {
    "t": "tarefa",
    "task": "tarefa",
    "feito": "concluir",
    "lançamento": "lancamento",
    "busca": "buscar",
    "lista": "listar",
    "reuniões": "reunioes",
    "atas": "reunioes",
    "linha-do-tempo": "linha",
    "undo": "desfazer",
    "hoje": "briefing",
    "bom-dia": "briefing",
    "help": "ajuda",
    "comandos": "ajuda",
}
_DUE = re.compile(r"\s+at[ée]\s+(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\s*$", re.I)
_MONEY = re.compile(r"(?:R\$\s*)?(\d[\d.]*(?:,\d{1,2})?)\s*$")


class CommandError(ValueError):
    """O comando não pôde rodar; a mensagem diz como escrever."""


def is_command(text: str) -> bool:
    return bool(re.match(r"^/[^\s/]", (text or "").strip()))


def help_text() -> str:
    lines = ["Comandos (rodam na hora, sem chamar um agente):", ""]
    lines += [f"- `/{c.name}{' ' + c.args if c.args else ''}`: {c.about}" for c in COMMANDS]
    lines += ["", "Digite `@` para citar um registro ou uma nota: vira `[[Nome]]`."]
    return "\n".join(lines)


def _split(text: str) -> tuple[str, str]:
    head, _, rest = text.strip()[1:].partition(" ")
    name = head.strip().lower()
    return _ALIASES.get(name, name), rest.strip()


def _date(raw: str) -> str:
    """AAAA-MM-DD ou DD/MM[/AAAA] (sem ano: o próximo dia com essa data)."""
    from datetime import date

    if "-" in raw:
        return raw
    parts = [int(p) for p in raw.split("/")]
    today = date.today()
    year = parts[2] if len(parts) > 2 else today.year
    year += 2000 if year < 100 else 0
    try:
        day = date(year, parts[1], parts[0])
        if len(parts) == 2 and day < today:
            day = date(year + 1, parts[1], parts[0])
    except ValueError:
        raise CommandError(f"“{raw}” não é uma data.") from None
    return day.isoformat()


def _project(session: Session, rest: str, default: str | None) -> tuple[str, str | None]:
    """Tira do texto o [[Projeto]] citado (o primeiro que for mesmo um projeto) e devolve
    o resto e o id; sem citação, vale o projeto da sessão."""
    for name in links(rest):
        try:
            project = knowledge.find_record(session, COLLECTIONS["projetos"], name)
        except knowledge.KnowledgeError:
            continue
        if _plain(str(getattr(project, "name", ""))) != _plain(name):
            continue
        cleaned = re.sub(r"\s*\[\[" + re.escape(name) + r"(?:\|[^\]]+)?\]\]", "", rest, count=1)
        return cleaned.strip(), project.id
    return rest, default


def _key(rest: str) -> str:
    """Um registro citado com [[ ]] ou escrito direto."""
    found = links(rest)
    return found[0] if found else rest.strip()


def _done(verb: str, collection, result) -> str:
    record, seq, notice = result
    text = f"{verb}. Mudança nº {seq} (`/desfazer {seq}` volta atrás).\n\n"
    text += knowledge.describe(collection, record)
    return f"{text}\n\n{notice}" if notice else text


def run(gestao: Any, session: Session, vault: Vault, text: str, project_id: str | None) -> str:
    """Roda um comando e devolve o texto da resposta. `gestao` é o servidor MCP do app
    (as leituras são as mesmas ferramentas dos agentes), já com `session` aberta."""
    name, rest = _split(text)
    tasks, entries = COLLECTIONS["tarefas"], COLLECTIONS["lancamentos"]
    try:
        if name == "ajuda":
            return help_text()
        if name in ("previas", "liberar-previa", "travar-previa"):
            return _previews(name, rest, vault)
        if name == "briefing":
            return gestao.briefing()
        if name == "cota":
            return quota.text()
        if name == "panorama":
            return gestao.panorama()
        if name == "reunioes":
            return gestao.reunioes_sem_ata()
        if name == "linha":
            return gestao.linha_do_tempo(dias=int(rest) if rest.isdigit() else 3)
        if name == "contexto":
            if not rest:
                raise CommandError("Diga de quem: `/contexto [[Projeto]]`.")
            return gestao.contexto(_key(rest))
        if name == "buscar":
            if not rest:
                raise CommandError("Diga o que buscar: `/buscar nota fiscal`.")
            return gestao.buscar(rest)
        if name == "listar":
            slug, _, query = rest.partition(" ")
            if not slug:
                raise CommandError("Diga a coleção: `/listar tarefas`.")
            return gestao.listar(slug, texto=query.strip())
        if name == "ver":
            key = _key(rest)
            if not key:
                raise CommandError("Diga o registro: `/ver [[Nome]]`.")
            hits = [
                r for r in record_pages.catalog(session, vault) if _plain(r["title"]) == _plain(key)
            ]
            if not hits:
                raise CommandError(f"Não achei “{key}”. Use `/buscar {key}`.")
            return gestao.ver(hits[0]["collection"], hits[0]["id"])
        if name == "tarefa":
            rest, project = _project(session, rest, project_id)
            fields: dict[str, Any] = {}
            if due := _DUE.search(rest):
                fields["due_on"] = _date(due.group(1))
                rest = rest[: due.start()]
            if not rest.strip():
                raise CommandError("Diga o título: `/tarefa Enviar a proposta até 20/12`.")
            fields["title"] = rest.strip()
            if project:
                fields["project_id"] = project
            return _done("Tarefa criada", tasks, writes.create(session, vault, tasks, fields, None))
        if name == "concluir":
            if not rest:
                raise CommandError("Diga a tarefa: `/concluir Enviar a proposta`.")
            return _done(
                "Tarefa concluída", tasks, writes.finish(session, vault, tasks, _key(rest), None)
            )
        if name == "lancamento":
            rest, project = _project(session, rest, project_id)
            money = _MONEY.search(rest)
            if not money or not rest[: money.start()].strip():
                raise CommandError("Diga a descrição e o valor: `/lancamento NF Aurora 1600`.")
            fields = {
                "description": rest[: money.start()].strip(),
                "amount_cents": money.group(1),
            }
            if project:
                fields["project_id"] = project
            return _done(
                "Lançamento criado", entries, writes.create(session, vault, entries, fields, None)
            )
        if name == "desfazer":
            if not rest.isdigit():
                raise CommandError("Diga o número da mudança: `/desfazer 1153`.")
            return writes.undo(session, vault, int(rest))
    except (knowledge.KnowledgeError, writes.WriteError) as error:
        raise CommandError(str(error)) from None
    raise CommandError(f"Não conheço `/{name}`. Digite `/ajuda` para ver os comandos.")


def _previews(name: str, rest: str, vault: Vault) -> str:
    """A trava de produção das prévias é do usuário: só ele libera uma pasta."""
    from pathlib import Path

    from gestao.services import preview_guard

    book = preview_guard.Book(Path(vault.root) / ".gestao" / "previas.json")
    if name == "previas":
        rows = [
            f"- `{r['name']}`: `{r['command']}` em {r['cwd']}"
            + (f", porta {r['port']}" if r.get("port") else "")
            + (" (liberada para produção)" if book.allowed(Path(r["cwd"])) else "")
            for r in book.recipes()
        ]
        return "Receitas de prévia salvas:\n\n" + ("\n".join(rows) or "- Nenhuma ainda.")
    folder = Path(rest.strip().strip('"'))
    if not rest.strip() or not folder.is_dir():
        raise CommandError(f"Diga a pasta do programa: `/{name} D:\\pasta\\do\\projeto`.")
    if name == "travar-previa":
        book.allow(folder, on=False)
        return f"Travada: prévia em {folder} volta a ser recusada se o .env apontar para produção."
    found = preview_guard.findings(folder)
    book.allow(folder)
    why = "; ".join(found) if found else "hoje o .env dela não aponta para produção"
    return (
        f"Liberada: prévias em {folder} podem rodar com o .env como está ({why}). "
        f"`/travar-previa {folder}` desfaz."
    )
