"""Chat com as IAs da máquina: Claude Code e Antigravity na mesma conversa.

Cada turno roda os agentes escolhidos em sequência: o segundo lê a resposta do
primeiro antes de responder. Os agentes rodam pelos próprios CLIs (`claude -p`,
`agy -p`), na pasta da sessão, com acesso à máquina. Cada agente mantém a própria
sessão do CLI entre os turnos (o que leu, o que rodou), e só recebe as mensagens
novas. Cada conversa escolhe o projeto, a pasta de trabalho, pastas extras, o
modelo de cada agente, o modo, o esforço e quantas rodadas os agentes discutem
entre si sem esperar o usuário.

As conversas ficam no cofre: `Chats/.dados/<id>.json` é a fonte, e
`Chats/<data> <título>.md` é a versão legível, que as IAs também leem.

Este módulo é o turno: quem responde, em que ordem, e o que acontece quando alguém
falha ou é parado. O resto está ao lado:

- `agent_engines`: o que é de cada CLI (modelos, modos, comando, ambiente);
- `agent_prompts`: o que cada agente recebe;
- `agent_process`: os processos em execução, parar, ler a saída;
- `agent_failures`: cota, login e permissão;
- `chat_store`: as conversas no disco;
- `chat_text`: a conversa como texto (a nota e o que os agentes leem).
"""

import json
import logging
import queue
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from gestao.services import agent_defaults, ai_sheet, attachments, mesa, work_diff
from gestao.services.agent_engines import _MAX_ROUNDS, AGENTS, Agent, clean_env

# O que os outros módulos ainda pedem por aqui.
from gestao.services.agent_engines import CLAUDE_MODELS as CLAUDE_MODELS
from gestao.services.agent_engines import EFFORTS as EFFORTS
from gestao.services.agent_engines import MODES as MODES
from gestao.services.agent_engines import agent_label as agent_label
from gestao.services.agent_engines import build_agents as build_agents
from gestao.services.agent_engines import clean_options as clean_options
from gestao.services.agent_engines import default_options as default_options
from gestao.services.agent_engines import fit_effort as fit_effort
from gestao.services.agent_engines import pick_agents as pick_agents
from gestao.services.agent_failures import _failure_note, cli_failure, is_down
from gestao.services.agent_process import (
    _lock,
    _stopped,
    _stream,
    _turns,
    _was_stopped,
    turn_active,
)
from gestao.services.agent_process import kill_tree as kill_tree
from gestao.services.agent_process import stop as stop
from gestao.services.agent_prompts import NO_WORK, _prompt
from gestao.services.agent_prompts import local_apps as local_apps
from gestao.services.agent_prompts import shared_context as shared_context
from gestao.services.agent_stream import Reader
from gestao.services.chat_store import ChatStore, workdir_of
from gestao.services.chat_store import chat_note as chat_note
from gestao.services.chat_text import (
    AGREED,
    internal_part,
    is_agreed,
    parse_delivery,
    parse_plan,
)
from gestao.services.chat_text import transcript as transcript

log = logging.getLogger("gestao.agents")


_debates: dict[str, dict[str, Any]] = {}  # rodadas pedidas por um agente no meio do turno


_DRAFT_SECONDS = 3


def recover(store: ChatStore, chat: dict, busy: bool = False) -> dict:
    """Turno que morreu junto com o app: a resposta parcial guardada vira uma resposta
    interrompida, para a tela mostrar o que houve e oferecer repetir."""
    if busy or turn_active(chat["id"]):
        return chat
    if not any(m.get("partial") for m in chat["messages"]):
        return chat

    def mark(fresh: dict) -> None:
        for message in fresh["messages"]:
            if message.pop("partial", None):
                message["interrupted"] = True

    return store.update(chat["id"], mark)


def ask_debate(chat_id: str, by: str, rounds: int, why: str) -> dict[str, Any]:
    """Um agente pede rodadas de discussão (ferramenta discussao_pedir): valem quando a
    rodada atual terminar."""
    with _lock:
        if chat_id not in _turns:
            raise ValueError("Esta sessão não tem um turno rodando.")
        rounds = max(1, min(rounds, 3))
        other = next((label for key, label in AGENTS.items() if key != by), "o outro agente")
        _debates[chat_id] = {"by": by, "rounds": rounds, "why": why.strip()[:600]}
    return {"rounds": rounds, "with": other}


def _session_of(chat: dict, agent: Agent, workdir: Path) -> dict | None:
    """A sessão do CLI deste agente nesta conversa, se ainda serve (mesma pasta)."""
    session = chat.get("sessions", {}).get(agent.key)
    usable = agent.cli and session and session.get("id") and session.get("cwd") == str(workdir)
    return session if usable else None


def _compact(steps: list[dict]) -> list[dict]:
    """Os passos como ficam guardados: o suficiente para reler, sem saídas enormes."""
    return [{**step, "output": step.get("output", "")[:1200]} for step in steps]


def _asked(flags: list[str]) -> dict[str, str]:
    """O modelo e o esforço que foram pedidos ao programa do agente neste turno."""
    out = {}
    for name in ("model", "effort"):
        if f"--{name}" in flags[:-1]:
            out[name] = flags[flags.index(f"--{name}") + 1]
    return out


def _answer(
    chat: dict,
    agent: Agent,
    others: list[str],
    vault: Path,
    workdir: Path,
    extra: list[Path],
    timeout: int,
    project: dict[str, str] | None,
    phase: str,
    owner: str = "",
    plan: dict | None = None,
) -> Iterator[dict]:
    """Roda um agente. Devolve os eventos e, no fim (`return`), o leitor com o resultado.
    Se a sessão retomada falhar, tenta de novo do zero, com a conversa inteira."""
    session = _session_of(chat, agent, workdir)
    attempts = [session, None] if session else [None]
    reader = Reader()
    asked: dict[str, str] = {}
    plain = False  # sem modelo nem esforço escolhidos: os padrões do CLI
    while attempts:
        attempt = attempts.pop(0)
        reader = Reader(own=not agent.env)
        if _was_stopped(chat["id"]):  # parado antes de o processo começar
            break
        try:
            since = attempt["seen"] if attempt else 0
            prompt = _prompt(
                chat, agent, others, vault, workdir, since, project, phase, owner, plan
            )
            options = agent_defaults.effective(typed_after_voice(chat, chat["options"]), vault)
            if plain:
                models = {k: v for k, v in options.get("models", {}).items() if k != agent.key}
                options = {**options, "effort": "", "models": models}
            if options.get("mode") == "auto":
                prompt += f"\n\n({agent_defaults.AUTO_NOTE})"
            sheet = ai_sheet.sheet_of(agent)
            if sheet["files"] is False and sheet["image"] is not False:
                options = {**options, "pictures": attachments.pictures(vault, chat)}
            flags = agent.flags(options, extra, attempt["id"] if attempt else "")
            asked = _asked(flags)
            for piece in _stream(agent, prompt, flags, workdir, timeout, chat["id"]):
                yield from reader.feed(piece)
            yield from reader.close()
        except Exception as error:  # o CLI faltando ou travado vira uma mensagem no chat
            log.exception("%s não rodou na sessão %s", agent.label, chat["id"])
            yield from reader.note(f"\n[não consegui rodar o {agent.label}: {error}]")
        refused = (cli_failure(reader.answer) or {}).get("kind") == "modelo"
        if refused and not plain and not _was_stopped(chat["id"]):
            # O CLI recusou o modelo ou o esforço escolhido: em vez de o turno morrer com
            # um aviso, roda de novo com os padrões dele (aconteceu em 10 e 12/12/2026).
            log.warning(
                "%s recusou modelo/esforço na sessão %s; sigo com o padrão", agent.label, chat["id"]
            )
            plain = True
            attempts.insert(0, attempt)
            yield {"reset": True}
            continue
        broken = (reader.failed or not reader.answer) and not cli_failure(reader.answer)
        if attempt and broken and not _was_stopped(chat["id"]):
            chat.get("sessions", {}).pop(agent.key, None)
            yield {"reset": True}
            continue
        break
    # Com que modelo e esforço o turno rodou de verdade: o que o programa informou, ou o que
    # foi pedido a ele. Sem isto, "o agente piorou" não tinha como virar um dado.
    reader.ran = {
        "model": reader.model or asked.get("model") or "padrão do programa",
        "effort": asked.get("effort") or "padrão do programa",
    }
    log.info(
        "turno de %s na sessão %s: modelo %s, esforço %s",
        agent.label,
        chat["id"],
        reader.ran["model"],
        reader.ran["effort"],
    )
    return reader


_MENTION = re.compile(r"@(claude|antigravity|agy)\b", re.I)
_ACTION = re.compile(
    r"\b(fa[zç]a?|corrig|cri[ae]|implement|mud[ae]|arrum|constr[oó]i|adicion|remov|apag|"
    r"escrev|refator|instal|rod[ae]|test[ae]|atualiz|troqu|troc[ae]|coloqu|ponha|pon[hd]a|"
    r"revis|refin|melhor|otimiz|organiz|inspecion)",
    re.I,
)


def route(text: str, agents: list[Agent], chat: dict, files: list | None = None) -> list[Agent]:
    """Quem responde. @Claude ou @Antigravity chama só esse; uma mensagem curta, de uma
    linha, sem anexo e sem pedido de ação (uma pergunta, um "e aí?", "preciso ver local")
    vai para um agente só, o dono da vez, que responde direto; o resto vai para a dupla."""
    if len(agents) < 2:
        return agents
    named = {m.lower().replace("agy", "antigravity") for m in _MENTION.findall(text)}
    if named:
        picked = [a for a in agents if a.key in named]
        if picked:
            return picked
    short = len(text) <= 200 and "\n" not in text.strip()
    if short and not files and not _ACTION.search(text):
        return [_last_speaker(chat, agents) or _owner(chat, agents)]
    return agents


_PAIR = re.compile(
    r"\b(em dupla|os dois|as duas|voc[eê]s dois|dividam|em paralelo)\b|"
    r"@claude\b.*@(antigravity|agy)\b|@(antigravity|agy)\b.*@claude\b",
    re.I | re.S,
)
_WRITES = {
    "Edit", "Write", "MultiEdit", "NotebookEdit",
    "edit_file", "write_file", "replace_file_content", "write_to_file",
}  # fmt: skip
_VOICE = ("sonnet", "low")  # o que a conversa falada grava (desktop_voice.VOICE_OPTIONS)


def wants_pair(text: str) -> bool:
    """O usuário pediu as duas executando ("em dupla", "os dois", @Claude e @Antigravity).
    Sem isso, com dois agentes escolhidos, um executa e o outro só confere."""
    return bool(_PAIR.search(text or ""))


def changed_files(steps: list[dict]) -> list[str]:
    """Os arquivos que um turno escreveu, pelo nome das ferramentas que ele usou."""
    found: list[str] = []
    for step in steps:
        if step.get("name") in _WRITES:
            args = step.get("args") if isinstance(step.get("args"), dict) else {}
            path = next((str(v) for k, v in args.items() if "path" in k.lower()), "")
            path = path or str(step.get("detail") or "arquivo")[:160]
            if path not in found:
                found.append(path)
    return found


def _approved(text: str) -> bool:
    text = text.strip().lower()
    return text.startswith(AGREED) and len(text) < 400


def typed_after_voice(chat: dict, options: dict[str, Any]) -> dict[str, Any]:
    """A conversa falada roda no Sonnet com esforço baixo, para responder rápido, e ficava
    assim para sempre: o trabalho digitado depois, na mesma conversa, rodava fraco (13 das
    35 conversas de dezembro/2026). Pedido digitado numa conversa que nasceu falada usa o
    esforço médio e o modelo padrão; o falado segue rápido."""
    models = options.get("models") or {}
    if (models.get("claude"), options.get("effort")) != _VOICE:
        return options
    asks = [m for m in chat.get("messages", []) if m.get("role") == "user"]
    if not asks or asks[-1].get("voice") or not any(m.get("voice") for m in asks):
        return options
    rest = {k: v for k, v in models.items() if k != "claude"}
    return {**options, "effort": "medium", "models": rest}


def _last_speaker(chat: dict, agents: list[Agent]) -> Agent | None:
    """Quem deu a última resposta de verdade nesta conversa. "Deixa eu ver", "cadê os
    vídeos?" e outras continuações curtas voltam para ele: é quem fez o trabalho e sabe do
    que se fala. Alternando a cada pedido, a continuação caía no agente que não tinha
    feito nada e respondia outra coisa (sessão do onboarding do Aurora, 21/12/2026)."""
    by_key = {a.key: a for a in agents}
    for message in reversed(chat.get("messages", [])):
        aside = message.get("phase") in ("mesa", "conferir")
        if message.get("role") in by_key and not aside and not _dead(message):
            return by_key[message["role"]]
    return None


def _owner(chat: dict, agents: list[Agent]) -> Agent:
    """Quem executa o que as duas propostas têm em comum: alterna a cada pedido do
    usuário, para nenhum dos dois ficar sempre na frente."""
    asks = sum(1 for m in chat["messages"] if m["role"] == "user" and not m.get("auto"))
    return sorted(agents, key=lambda a: a.key)[asks % len(agents)]


_AFTER_NEXT = re.compile(r"(```proximo[^\n]*\n.*?\n```)\s*\S.*\Z", re.S)


def _closed(answer: str) -> str:
    """A resposta acaba na caixa `proximo`. O que vem depois dela é o agente respondendo
    ao aviso automático de fim de turno (commits parados, arquivos do cofre), repetido a
    cada resposta: não vai para a conversa."""
    return _AFTER_NEXT.sub(r"\1", answer)


_NO_ANSWER = re.compile(r"^\[(interrompido|.{1,40} não respondeu)\]$")


def _dead(message: dict) -> bool:
    """Uma resposta que não respondeu: aviso de cota, login ou permissão, turno
    interrompido, CLI que saiu mudo."""
    if message.get("role") == "user":
        return False
    text = str(message.get("text", "")).strip()
    flagged = message.get("error") or message.get("interrupted") or message.get("partial")
    return bool(flagged or not text or _NO_ANSWER.match(text) or cli_failure(text))


def _retried(chat: dict, text: str, files: list[dict[str, Any]] | None) -> dict | None:
    """O pedido é o mesmo que acabou de falhar? Então é uma repetição: as respostas mortas
    saem e a mensagem que já está lá é reaproveitada. Antes, cada "Repetir" (ou o usuário
    redigitando depois de uma falha) gravava a mesma mensagem de novo: havia 16 pares
    assim nas conversas de 09 a 19/12/2026, todos logo depois de um aviso de falha."""
    messages = chat["messages"]
    at = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), -1)
    if at < 0:
        return None
    last = messages[at]
    same = last.get("text") == text and (last.get("attachments") or []) == (files or [])
    if not same or last.get("auto") or not all(_dead(m) for m in messages[at + 1 :]):
        return None
    del messages[at + 1 :]
    for session in chat.get("sessions", {}).values():  # o agente relê a partir do pedido
        session["seen"] = min(session.get("seen", 0), at)
    last["retries"] = last.get("retries", 0) + 1
    return last


def _open_turn(
    store: ChatStore,
    chat_id: str,
    text: str,
    files: list[dict[str, Any]] | None,
    meta: dict[str, Any] | None,
    guard: threading.Lock,
) -> dict:
    """Grava a mensagem que abre o turno e entrega a conversa a ele: daqui em diante
    quem escreve nela escreve na cópia do turno (`ChatStore.update`)."""
    chat = store.get(chat_id)
    now = datetime.now().isoformat(timespec="seconds")
    again = None if (meta or {}).get("auto") else _retried(chat, text, files)
    message = again or {"role": "user", "text": text, "at": now}
    message["at"] = now
    if files:
        message["attachments"] = files
    if meta:  # veio de outra sessão (mãe ou filhas), não do usuário
        message.update(meta)
    # Quantas vezes seguidas a sessão continuou sozinha; uma mensagem do usuário zera.
    chat["auto"] = chat.get("auto", 0) + 1 if (meta or {}).get("auto") == "filhas" else 0
    chat.pop("failure", None)  # a falha do turno anterior já foi vista
    if again is None:
        chat["messages"].append(message)
    if chat["title"] == "Nova conversa":
        first = text.strip().splitlines()[0][:60] if text.strip() else ""
        chat["title"] = first or (files[0]["name"][:60] if files else "") or "Nova conversa"
    store.save(chat)
    store.checkout(chat_id, chat, guard)
    return chat


def run_turn(
    store: ChatStore,
    chat_id: str,
    text: str,
    agents: list[Agent],
    vault: Path,
    timeout: int,
    files: list[dict[str, Any]] | None = None,
    project: dict[str, str] | None = None,
    meta: dict[str, Any] | None = None,
    pool: dict[str, Agent] | None = None,
) -> Iterator[str]:
    """Grava a mensagem e roda os agentes. Com dois, eles trabalham juntos e ao mesmo
    tempo: primeiro analisam em paralelo, sem ver um ao outro; depois cada um lê a
    proposta do outro e executa a sua (ou abre sessões filhas). Rodadas de discussão
    pedidas por um deles vêm depois, uma resposta de cada vez. Devolve linhas NDJSON com
    `agent` e um de: `start`, `delta`, `think`, `thought`, `step`, `reset`, `done`."""
    guard = threading.Lock()  # a conversa é escrita por mais de um agente ao mesmo tempo
    opening = store.locked(chat_id)
    opening.acquire()  # ninguém grava por fora entre ler a conversa e o turno assumi-la
    try:
        chat = _open_turn(store, chat_id, text, files, meta, guard)
    finally:
        opening.release()
    try:
        workdir = workdir_of(chat, vault)
        # Fora do cofre, o agente ganha acesso a ele também (contexto e notas).
        extra = [vault] if workdir.resolve() != vault.resolve() else []
        extra += [Path(d) for d in chat["options"].get("dirs", []) if Path(d).is_dir()]
        # As outras pastas do projeto também ficam liberadas para o agente.
        for raw in (project or {}).get("others", []):
            folder = Path(raw)
            if folder.is_dir() and folder.resolve() != workdir.resolve() and folder not in extra:
                extra.append(folder)
        for key in [k for k in chat.get("down", {}) if not is_down(chat, k)]:
            del chat["down"][key]  # a hora chegou: volta a ser chamado
        # Quem está sem cota ou sem login não é chamado enquanto houver outro para responder.
        chosen = [a for a in agents if not is_down(chat, a.key)] or list(agents)
        agents = route(text, chosen, chat, files)
        mesa.open_board(chat_id)
        if chat.get("recados"):  # o que um agente deixou depois do último turno
            mesa.restore(chat_id, chat.pop("recados"))
        with _lock:
            _stopped.discard(chat_id)
            _turns.add(chat_id)
            _debates.pop(chat_id, None)
    except BaseException:
        store.release(chat_id)  # o turno não chegou a começar: a conversa volta ao disco
        mesa.close_board(chat_id)
        raise

    def line(agent: Agent, **event: Any) -> str:
        return json.dumps({"agent": agent.key, **event}, ensure_ascii=False) + "\n"

    def one(
        agent: Agent, round_: int, phase: str, owner: str = "", plan: dict | None = None
    ) -> Iterator[str]:
        """Um agente responde; no fim a resposta fica guardada na conversa."""
        if _was_stopped(chat_id):  # parado entre uma fase e outra
            return
        others = [a.label for a in agents if a is not agent]
        with guard:
            seen = len(chat["messages"])
        start: dict[str, Any] = {"start": True, "round": round_, "phase": phase}
        if phase == "execucao" and plan and len(plan["etapas"]) > 1:
            start["stage"] = plan.get("atual", 0) + 1
        yield line(agent, **start)
        run = _answer(
            chat, agent, others, vault, workdir, extra, timeout, project, phase, owner, plan
        )
        # O que já chegou fica guardado a cada poucos segundos: se o app cair no meio
        # (reinício, queda), a resposta parcial continua na conversa.
        draft: dict[str, Any] | None = None
        partial, saved_at = "", time.monotonic()
        work: dict[str, Any] = {"steps": {}, "think": 0, "thought": ""}
        while True:
            try:
                event = next(run)
            except StopIteration as end:
                reader: Reader = end.value
                break
            if "delta" in event:
                partial += event["delta"]
            elif event.get("reset"):
                partial = ""
                work = {"steps": {}, "think": 0, "thought": ""}
            elif "step" in event:
                work["steps"][event["step"].get("id")] = event["step"]
            elif "think" in event:
                work["think"] = event["think"]
            elif "thought" in event:
                work["thought"] += event["thought"]
            busy = partial or work["steps"] or work["thought"]
            if busy and time.monotonic() - saved_at > _DRAFT_SECONDS:
                with guard:
                    if draft is None:
                        draft = {"role": agent.key, "text": "", "partial": True}
                        draft["at"] = datetime.now().isoformat(timespec="seconds")
                        chat["messages"].append(draft)
                    draft["text"] = partial
                    draft["steps"] = _compact(list(work["steps"].values()))
                    if work["think"]:
                        draft["think"] = work["think"]
                    if work["thought"]:
                        draft["thought"] = work["thought"][:20_000]
                    store.save(chat)
                saved_at = time.monotonic()
            yield line(agent, **event)
        stopped = _was_stopped(chat_id)
        answer = reader.answer or (
            "[interrompido]" if stopped else f"[{agent.label} não respondeu]"
        )
        idle = phase == "analise" and NO_WORK in answer
        if idle:
            answer = answer.replace(NO_WORK, "").rstrip(" .\n") or answer
        answer = _closed(answer)
        failure = None if stopped else cli_failure(answer)
        if failure:
            with guard:
                alone = [a.label for a in chosen if a is not agent and not is_down(chat, a.key)]
                if failure["kind"] == "permissao" and not phase:
                    # Sozinho e barrado num comando: quem tem checagem própria assume.
                    alone = [a.label for a in _stand_ins(agent)]
            answer = _failure_note(agent, failure, alone[0] if alone else "")
        if phase == "mesa" and not failure:
            answer = internal_part(answer)
        reply: dict[str, Any] = {
            "role": agent.key,
            "text": answer,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        if steps := reader.steps:
            if answer != reader.answer:
                # O texto guardado não é o que o agente escreveu (nota de falha, parte
                # da mesa): as posições não valem nele, e o chat mostra a trilha inteira.
                steps = [{k: v for k, v in step.items() if k != "at"} for step in steps]
            reply["steps"] = _compact(steps)
        if reader.ran:
            reply["ran"] = reader.ran
        if reader.think:
            reply["think"] = reader.think
        if reader.thought:
            reply["thought"] = reader.thought[:20_000]
        if round_:
            reply["round"] = round_
        if phase in (
            "analise", "execucao", "propor", "revisar", "entrega", "mesa", "unir",
            "conferir", "corrigir",
        ):  # fmt: skip
            reply["phase"] = phase
        if phase == "execucao" and plan and len(plan["etapas"]) > 1:
            reply["stage"] = plan.get("atual", 0) + 1
        if phase in ("entrega", "unir") and (delivered := parse_delivery(answer)):
            reply["delivery"] = delivered
        if phase in ("propor", "revisar") and (found := parse_plan(answer)):
            reply["plan"] = found
        if idle:
            reply["idle"] = True
        if failure:
            reply["error"] = failure["kind"]
        with guard:
            if draft is not None:
                chat["messages"].remove(draft)
            chat["messages"].append(reply)
            if failure and failure.get("until"):
                chat.setdefault("down", {})[agent.key] = failure
            if reader.session:
                # O que entrou na conversa enquanto ele trabalhava ele ainda não viu: na
                # próxima vez recebe a partir dali (as próprias mensagens ficam de fora).
                chat.setdefault("sessions", {})[agent.key] = {
                    "id": reader.session,
                    "cwd": str(workdir),
                    "seen": seen,
                }
            store.save(chat)
        if failure:
            yield line(agent, done=True, stopped=False, error=failure["kind"], note=answer)
        else:
            yield line(agent, done=True, stopped=stopped)

    def up() -> list[Agent]:
        with guard:
            return [a for a in agents if not is_down(chat, a.key)]

    def together(
        round_: int, phase: str, owner: str = "", plan: dict | None = None
    ) -> Iterator[str]:
        """Os agentes respondem ao mesmo tempo; as linhas saem na ordem em que chegam."""
        lines: queue.Queue[str | None] = queue.Queue()

        def work(agent: Agent) -> None:
            try:
                for item in one(agent, round_, phase, owner, plan):
                    lines.put(item)
            except Exception as error:  # noqa: BLE001 — um agente caindo não derruba o outro
                log.exception("%s caiu no meio do turno da sessão %s", agent.label, chat_id)
                lines.put(line(agent, delta=f"\n[erro: {error}]"))
                lines.put(line(agent, done=True, stopped=False))
            finally:
                lines.put(None)

        # Com a divisão, só trabalha quem ficou com alguma tarefa nesta etapa.
        stage = plan["etapas"][plan.get("atual", 0)] if plan else {}
        busy = [a for a in agents if not plan or stage.get(a.key, {}).get("tarefas")]
        threads = [threading.Thread(target=work, args=(a,), daemon=True) for a in busy]
        for thread in threads:
            thread.start()
        left = len(threads)
        while left:
            item = lines.get()
            if item is None:
                left -= 1
            else:
                yield item

    def last_answers(count: int) -> list[dict]:
        replies = [m for m in chat["messages"] if m["role"] != "user" and not m.get("partial")]
        return replies[-count:]

    def _stand_ins(failed: Agent) -> list[Agent]:
        """Quem pode assumir o pedido de um agente barrado: outro que esteja instalado e
        com cota. Fica de fora quem já está no turno."""
        return [
            a
            for k, a in (pool or {}).items()
            if k != failed.key and a.available and not is_down(chat, k)
        ]

    def backed(agent: Agent) -> Iterator[str]:
        """A resposta cita arquivo que não existe: o app devolve ao agente, uma vez, para
        ele fazer de verdade. Não depende de conferente nem de boa vontade."""
        with guard:
            last = chat["messages"][-1]
            mine = last.get("role") == agent.key and not last.get("error")
            missing = work_diff.ghosts(last.get("text", "")) if mine else []
        if missing and not _was_stopped(chat_id) and not is_down(chat, agent.key):
            log.warning("%s citou arquivo que não existe na sessão %s", agent.label, chat_id)
            yield from one(agent, 1, "corrigir", "; ".join(missing))

    def checked() -> Iterator[str]:
        """Um executa e o outro confere. Executa quem já vinha trabalhando na conversa (ou
        o dono da vez); o outro só entra se o turno escreveu em arquivo, e só para abrir
        o resultado e apontar erro. Com erro apontado, quem executou corrige uma vez.
        Pergunta, conversa e retoque (um arquivo, poucos bytes) custam um turno de uma
        IA só: no teste de 22/12 a conferência de uma linha levou 90 dos 111 segundos."""
        doer = _last_speaker(chat, agents) or _owner(chat, agents)
        checker = next(a for a in agents if a is not doer)
        # A pasta é fotografada antes: arquivo escrito por comando (cat >, script, build)
        # não passa por Edit nem Write, e a conferência não disparava (teste de 22/12).
        before = work_diff.snapshot(workdir)
        yield from one(doer, 0, "", checker.label)
        yield from backed(doer)
        with guard:
            last = chat["messages"][-1]
            failed = bool(last.get("error"))  # sem login, sem cota ou barrado num comando
            named = [] if failed else changed_files(last.get("steps") or [])
        moved = {} if failed else work_diff.deltas(before, workdir)
        files = list(moved) or named  # sem foto (pasta grande, fora dela): o que ele disse
        if work_diff.is_touch_up(moved):
            files = []
        if _was_stopped(chat_id) or is_down(chat, checker.key):
            return
        if failed or is_down(chat, doer.key):
            yield from one(checker, 0, "")  # quem executava parou: o outro assume o pedido
            return
        if not files:
            return
        listed = "; ".join(files[:12])
        if not work_diff.has_screen(files):
            listed += " (nenhum é de tela: não tire capturas, leia a mudança e rode os testes)"
        yield from one(checker, 1, "conferir", listed)
        with guard:
            review = chat["messages"][-1]
            judged = review.get("role") == checker.key and not review.get("error")
            faults = judged and not _dead(review) and not _approved(review.get("text", ""))
        if faults and not _was_stopped(chat_id) and not is_down(chat, doer.key):
            yield from one(doer, 1, "corrigir")

    def respond() -> Iterator[str]:
        nonlocal agents
        round_ = 0
        limit = 0
        asked_now = next(
            (m.get("text", "") for m in reversed(chat["messages"]) if m["role"] == "user"), ""
        )
        if len(agents) > 1 and not wants_pair(asked_now):
            yield from checked()
            limit = round_ = 1
        elif len(agents) > 1:
            # A dupla, só quando ele pede as duas executando: os dois trabalham ao mesmo
            # tempo e se coordenam pela mesa do turno; o dono da vez junta as duas partes
            # numa resposta só.
            lead = _owner(chat, agents)
            yield from together(0, "mesa", lead.label)
            if _was_stopped(chat_id):
                return
            agents = up()
            if not agents:
                return
            if len(agents) == 1:
                # O outro ficou sem cota no meio: a parte de quem sobrou já é a resposta.
                with guard:
                    mine = [m for m in chat["messages"] if m["role"] == agents[0].key]
                    if mine and mine[-1].get("phase") == "mesa":
                        del mine[-1]["phase"]
                        store.save(chat)
            else:
                round_ = 1
                yield from one(lead if lead in agents else agents[0], round_, "unir")
                limit = round_
        else:
            yield from one(agents[0], 0, "")
            yield from backed(agents[0])
            with guard:
                denied = chat["messages"][-1].get("error") == "permissao"
                stand_in = _stand_ins(agents[0]) if denied else []
            if stand_in and not _was_stopped(chat_id):
                # O Antigravity sem tela não roda commit, push nem script, e o turno dele
                # acaba ali. O pedido não fica sem fazer: o outro agente assume.
                agents = stand_in[:1]
                yield from one(agents[0], 0, "")
            if not up():
                # Ficou sem cota agora: outro agente escolhido assume o pedido sozinho.
                with guard:
                    cover = [a for a in chosen if a not in agents and not is_down(chat, a.key)]
                if not cover:
                    return
                agents = cover[:1]
                yield from one(agents[0], 0, "")
        # Rodadas de discussão: quem pede são os agentes, com a ferramenta discussao_pedir.
        while not _was_stopped(chat_id):
            with _lock:
                asked = _debates.pop(chat_id, None)
            if not asked:
                break
            agents = up()
            if len(agents) == 1 and pool:  # o outro entra como revisor
                other = [
                    a
                    for k, a in pool.items()
                    if k != agents[0].key and a.available and not is_down(chat, k)
                ]
                agents += other[:1]
            if len(agents) < 2:
                break
            # Quem pediu a revisão fala por último: primeiro o outro revisa.
            agents.sort(key=lambda a: a.key == asked["by"])
            limit = min(max(limit, round_ + asked["rounds"]), _MAX_ROUNDS)
            who = agent_label(asked["by"])
            count = asked["rounds"]
            note = {
                "role": "user",
                "auto": "debate",
                "by": asked["by"],
                "text": f"{who} pediu {count} rodada{'s' if count > 1 else ''} de "
                f"discussão: {asked['why'] or 'revisar o que foi feito'}",
                "at": datetime.now().isoformat(timespec="seconds"),
            }
            with guard:
                chat["messages"].append(note)
                store.save(chat)
            yield json.dumps({"agent": asked["by"], "debate": note}, ensure_ascii=False) + "\n"
            while round_ < limit and not _was_stopped(chat_id):
                round_ += 1
                agreed = 0
                for agent in agents:
                    if _was_stopped(chat_id):
                        return
                    yield from one(agent, round_, "debate")
                    agreed += is_agreed(last_answers(1)[0]["text"])
                if agreed == len(agents):
                    break

    try:
        while True:
            yield from respond()
            if _was_stopped(chat_id):
                break
            # Recados do usuário que chegaram depois da última ação de todos: viram a
            # próxima mensagem, no mesmo turno.
            missed = mesa.take_unanswered(chat_id)
            if not missed:
                break
            later = "\n\n".join(n["text"] for n in missed)
            follow = {"role": "user", "text": later, "recado": True}
            follow["at"] = datetime.now().isoformat(timespec="seconds")
            with guard:
                chat["messages"].append(follow)
                store.save(chat)
            yield json.dumps({"agent": "", "followup": later}, ensure_ascii=False) + "\n"
            agents = route(later, list(chosen), chat)
        notes = mesa.notes(chat_id)
        if notes:
            # A conversa da mesa fica na resposta final, para reler (e para os próximos turnos).
            with guard:
                last = next((m for m in reversed(chat["messages"]) if m["role"] != "user"), None)
                if last is not None:
                    last["mesa"] = [{k: n[k] for k in ("by", "text", "at")} for n in notes]
                    store.save(chat)
    finally:
        store.release(chat_id)
        mesa.close_board(chat_id)
        with _lock:
            _stopped.discard(chat_id)
            _turns.discard(chat_id)
            _debates.pop(chat_id, None)


ASK_SECONDS = 95  # cabe no tempo que a ferramenta espera o app responder


def ask_once(agent: Agent, request: str, workdir: Path) -> str:
    """Uma pergunta curta ao Claude Code, fora de qualquer conversa: usada quando o
    Antigravity precisa de um conector que só o Claude tem."""
    prompt = (
        "O Antigravity, que trabalha com você num chat do app de gestão, "
        "precisa de um dado que só os seus conectores alcançam. Busque e responda só com "
        "o resultado, objetivo e completo, em português do Brasil. Só leia; não crie, "
        f"edite nem envie nada. Pedido: {request}"
    )
    argv, stdin = agent.argv(prompt, ["--permission-mode", "auto", "--output-format", "text"])
    try:
        done = subprocess.run(
            argv,
            cwd=workdir,
            input=stdin.encode("utf-8") if stdin is not None else None,
            stdin=subprocess.DEVNULL if stdin is None else None,
            capture_output=True,
            timeout=ASK_SECONDS,
            env=clean_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("O Claude demorou demais para responder.") from None
    except OSError as error:
        raise RuntimeError(f"Não consegui rodar o Claude Code: {error}") from None
    answer = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode != 0 or not answer:
        error = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(error[-1] if error else "O Claude não respondeu.")
    return answer[:8000]
