"""Sessões filhas: um agente abre outra sessão, ela roda sozinha em segundo plano e, ao
terminar, o relatório volta para a sessão mãe, que continua o trabalho sem o usuário
precisar pedir.

Limites, para a divisão de trabalho não virar um laço sem fim:

- uma filha não abre outras sessões;
- no máximo `MAX_PER_PARENT` filhas rodando por mãe e `MAX_RUNNING` no total;
- a mãe continua sozinha no máximo `MAX_AUTO` vezes seguidas; depois disso os relatórios
  ficam guardados na conversa e ela espera o usuário.
"""

import json
import logging
import queue
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import Any

from gestao.services import agent_engines, agents, ai_sheet, turns

log = logging.getLogger("gestao.sessions")

MAX_PER_PARENT = 4
MAX_RUNNING = 6
MAX_AUTO = 5
_TICK = 1.5
_REPORT = 6000  # o que cabe de cada relatório na mensagem para a mãe
# O que ainda falta entregar às mães. Numa subpasta: a lista de conversas lê todo .json
# solto em .dados, e este arquivo aparece e some o tempo todo.
_REPORTS_FILE = "Chats/.dados/_fila/relatorios.json"
_HOW = {
    "stopped": " (interrompida)",
    "failed": " (falhou)",
    "interrupted": " (interrompida: o app foi fechado no meio)",
}


class SessionError(ValueError):
    """Vai para o agente como erro da ferramenta."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _blank(phase: str) -> dict[str, Any]:
    # `cut`: quanto do começo do texto ficou de fora (só os últimos 8000 vão à tela);
    # a tela desconta isso da posição de cada passo.
    return {"phase": phase, "text": "", "cut": 0, "steps": {}, "think": 0, "thought": ""}


class Runner:
    def __init__(
        self,
        store: Callable[[], agents.ChatStore],
        settings: Any,
        project_of: Callable[[str], dict[str, str] | None],
    ) -> None:
        self._store = store
        self._settings = settings
        self._project_of = project_of
        self._lock = threading.Lock()
        self._live: dict[str, dict[str, Any]] = {}  # sessão rodando aqui -> o que já saiu
        self._ended: dict[str, dict[str, Any]] = {}  # como terminou a última rodada
        self._reports: dict[str, list[dict[str, str]]] = {}  # mãe -> relatórios a entregar
        # Filhas que já pararam de rodar mas ainda não gravaram o relatório: sem isto a
        # entrega via "nenhuma rodando" nesse intervalo e mandava à mãe um relatório só.
        self._closing_out: set[str] = set()
        self._watcher: threading.Thread | None = None
        self._closing = False  # o app está fechando: o que roda é interrompido, não parado
        # Chamado quando uma sessão termina (a delegação de tarefas anota o resultado).
        self.on_finish: Callable[[dict[str, Any], str], None] | None = None
        self.took: dict[str, float] = {}  # quantos segundos levou o último turno da sessão

    # -- rodar um turno em segundo plano ---------------------------------------------

    def running(self, chat_id: str) -> bool:
        return chat_id in self._live or agents.turn_active(chat_id)

    def turn_log(self) -> turns.TurnLog:
        return turns.TurnLog(self._store().root)

    # -- o app subiu, o app vai fechar -------------------------------------------------

    def recover(self) -> None:
        """Ao subir: o turno que o app anterior deixou rodando vira interrompido (os
        eventos ficam), a mãe de uma filha interrompida é avisada e os relatórios que
        estavam por entregar voltam para a fila."""
        with self._lock:
            for parent, reports in self._load_reports().items():
                self._reports.setdefault(parent, []).extend(reports)
        for meta in self.turn_log().interrupt_orphans():
            chat_id = meta["chat"]
            log.warning("sessão %s: turno %s interrompido pelo reinício", chat_id, meta["id"])
            self._ended[chat_id] = {"state": meta["state"], "at": _now(), "turn": meta["id"]}
            self._finished(chat_id, meta["state"])
        if self._reports:
            self._watch()

    def shutdown(self, wait: float = 5.0) -> None:
        """Ao fechar: os agentes vivos são encerrados (não ficam órfãos gastando cota) e
        os turnos terminam como interrompidos."""
        self._closing = True
        for chat_id in list(self._live):
            agents.stop(chat_id)
        deadline = time.monotonic() + wait
        while self._live and time.monotonic() < deadline:
            time.sleep(0.05)

    def _reports_file(self):
        return self._store().root / _REPORTS_FILE

    def _load_reports(self) -> dict[str, list[dict[str, str]]]:
        try:
            data = json.loads(self._reports_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return (
            {k: v for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}
        )

    def _save_reports(self) -> None:
        """Chamado com a trava: a fila de relatórios sobrevive a um reinício."""
        try:
            file = self._reports_file()
            if not self._reports:
                file.unlink(missing_ok=True)
                return
            file.parent.mkdir(parents=True, exist_ok=True)
            draft = file.with_name(f"{file.name}.tmp")
            draft.write_text(json.dumps(self._reports, ensure_ascii=False), encoding="utf-8")
            draft.replace(file)
        except OSError:
            log.exception("não consegui gravar os relatórios pendentes das sessões filhas")

    def start(self, chat_id: str, text: str, agent_key: str, meta: dict | None = None) -> None:
        available = {**agents.build_agents(self._settings), **agent_engines.EXTRAS}
        agent = available.get(agent_key)
        if agent is None or not agent.available:
            raise SessionError(f"O agente “{agent_key}” não está disponível.")
        self.start_turn(chat_id, text, [agent], meta=meta)

    def start_turn(
        self,
        chat_id: str,
        text: str,
        chosen: list[agents.Agent],
        files: list[dict[str, Any]] | None = None,
        meta: dict | None = None,
        listener: "queue.Queue[str | None] | None" = None,
    ) -> str:
        """Roda o turno numa thread própria: ele termina e fica guardado mesmo que a tela
        feche. `listener` recebe as linhas NDJSON (e None no fim) para quem está olhando.
        Devolve o id do turno, para acompanhar pelos eventos gravados."""
        turn = self._claim(chat_id, chosen, meta)
        thread = threading.Thread(
            target=self._work,
            args=(chat_id, text, chosen, meta, files, listener, turn),
            daemon=True,
        )
        thread.start()
        self._watch()
        return turn.id

    def run(
        self,
        chat_id: str,
        text: str,
        chosen: list[agents.Agent],
        meta: dict | None = None,
        origin: str = "",
    ) -> str:
        """O mesmo turno, esperando terminar (o agendador roda um de cada vez). Passa
        pela mesma porta: respeita a sessão ocupada e fica gravado como os outros."""
        turn = self._claim(chat_id, chosen, meta, origin)
        self._work(chat_id, text, chosen, meta, None, None, turn)
        return turn.id

    def _claim(
        self, chat_id: str, chosen: list[agents.Agent], meta: dict | None, origin: str = ""
    ) -> turns.Turn:
        """Reserva a conversa e abre a ficha do turno. Uma conversa, um turno por vez."""
        with self._lock:
            if self._closing:
                raise SessionError("O app está fechando; tente de novo em instantes.")
            if self.running(chat_id):
                raise SessionError("Esta sessão está trabalhando; espere terminar ou pare o turno.")
            # Um quadro por agente: com dois, eles trabalham ao mesmo tempo.
            self._live[chat_id] = {"since": _now(), "turn": 0, "agents": {}}
            self._ended.pop(chat_id, None)
        try:
            turn = self.turn_log().open(
                chat_id, [a.key for a in chosen], origin or str((meta or {}).get("auto") or "user")
            )
        except Exception:
            with self._lock:
                self._live.pop(chat_id, None)
            raise
        self._live[chat_id]["id"] = turn.id
        return turn

    @staticmethod
    def _note_failure(store: agents.ChatStore, chat_id: str, why: str) -> None:
        """A falha fica na conversa: quem abrir depois vê o que houve, não só quem
        estava olhando na hora."""
        try:
            store.update(chat_id, lambda chat: chat.update(failure={"at": _now(), "error": why}))
        except Exception:  # noqa: BLE001 — a anotação não pode esconder a falha original
            log.exception("sessão %s: não consegui anotar a falha na conversa", chat_id)

    def _work(
        self,
        chat_id: str,
        text: str,
        chosen: list[agents.Agent],
        meta: dict | None,
        files: list[dict[str, Any]] | None = None,
        listener: "queue.Queue[str | None] | None" = None,
        turn: turns.Turn | None = None,
    ) -> None:
        store = self._store()
        state, stopped, why = "done", False, ""
        began = time.monotonic()
        log.info("sessão %s: turno começou (%s)", chat_id, ", ".join(a.key for a in chosen))
        try:
            chat = store.get(chat_id)
            project = self._project_of(chat["options"].get("project", ""))
            lines = agents.run_turn(
                store,
                chat_id,
                text,
                chosen,
                store.root,
                self._settings.ai_timeout_seconds,
                files,
                project,
                meta=meta,
                pool=agents.build_agents(self._settings),
            )
            for line in lines:
                if listener is not None:
                    listener.put(line)
                event = json.loads(line)
                if turn is not None:
                    turn.append(event)  # o mesmo que foi à tela, gravado e numerado
                live = self._live.get(chat_id)
                if live is None:
                    continue
                key = event.get("agent", "")
                if event.get("start"):  # um agente (ou outra rodada) começa a responder
                    live["agents"][key] = _blank(event.get("phase", ""))
                    live["turn"] += 1
                    continue
                if event.get("done"):  # a resposta dele já está guardada na conversa
                    stopped = stopped or bool(event.get("stopped"))
                    live["agents"].pop(key, None)
                    live["turn"] += 1
                    continue
                board = live["agents"].get(key)
                if board is None:
                    continue
                if "think" in event:
                    board["think"] = event["think"]
                elif "thought" in event:
                    board["thought"] = (board["thought"] + event["thought"])[-6000:]
                elif "delta" in event:
                    text = board["text"] + event["delta"]
                    board["cut"] = board.get("cut", 0) + max(len(text) - 8000, 0)
                    board["text"] = text[-8000:]
                elif "step" in event:
                    step_id = event["step"]["id"]
                    started = board["steps"].get(step_id, {}).get("started") or time.time()
                    step = event["step"]
                    board["steps"][step_id] = {
                        **{k: step.get(k) for k in ("id", "name", "detail", "state")},
                        **{k: step[k] for k in ("at", "label", "sub", "plan") if k in step},
                        "started": started,  # para a tela dizer há quanto tempo roda
                    }
                elif event.get("reset"):
                    live["agents"][key] = _blank(board["phase"])
            # Parado porque o app está fechando não é escolha do usuário: é interrupção.
            state = "interrupted" if self._closing else "stopped" if stopped else "done"
        except Exception as error:  # noqa: BLE001 — a falha vira estado da sessão
            state = "failed"
            self._ended[chat_id] = {"state": state, "at": _now(), "error": str(error)}
            log.exception("sessão %s: o turno falhou", chat_id)
            why = f"{type(error).__name__}: {error}"[:600]
            self._note_failure(store, chat_id, why)
            failed = {"agent": "", "failed": why}
            if turn is not None:
                turn.append(failed)
            if listener is not None:
                listener.put(json.dumps(failed, ensure_ascii=False) + "\n")
        finally:
            self.took[chat_id] = time.monotonic() - began
            log.info("sessão %s: turno %s em %.0f s", chat_id, state, self.took[chat_id])
            if turn is not None:
                turn.finish(state, why)
            if listener is not None:
                listener.put(None)
            with self._lock:
                self._live.pop(chat_id, None)
                self._closing_out.add(chat_id)
                self._ended.setdefault(chat_id, {"state": state, "at": _now()})
                if turn is not None:
                    self._ended[chat_id]["turn"] = turn.id
            try:
                self._finished(chat_id, state)
            finally:
                with self._lock:
                    self._closing_out.discard(chat_id)

    def debate(self, chat_id: str, by: str, rounds: Any, why: str) -> dict[str, Any]:
        try:
            count = int(rounds)
        except (TypeError, ValueError):
            count = 1
        try:
            return agents.ask_debate(chat_id, by, count, why)
        except ValueError as error:
            raise SessionError(str(error)) from None

    def ask_claude(self, chat_id: str, by: str, request: str) -> dict[str, Any]:
        """O Antigravity pede ao Claude um dado de conector que só o Claude tem (Notion,
        Gmail, Stripe… do claude.ai). Uma execução curta e separada, sem mexer na conversa."""
        if by == "claude":
            raise SessionError("Você já é o Claude: use o conector direto.")
        if not request.strip():
            raise SessionError("Diga o que precisa buscar.")
        store = self._store()
        try:
            chat = store.get(chat_id) if chat_id else None
        except (LookupError, ValueError):
            chat = None
        workdir = agents.workdir_of(chat, store.root) if chat else store.root
        claude = agents.build_agents(self._settings).get("claude")
        if claude is None:
            raise SessionError("O Claude Code não está configurado neste app.")
        try:
            answer = agents.ask_once(claude, request.strip()[:4000], workdir)
        except RuntimeError as error:
            raise SessionError(str(error)) from None
        return {"answer": answer}

    # -- abrir uma filha ---------------------------------------------------------------

    def children(self, parent_id: str) -> list[dict[str, Any]]:
        if not parent_id:  # conversa solta não é filha de ninguém
            return []
        return [self.describe(c) for c in self._store().list() if c.get("parent") == parent_id]

    def describe(self, item: dict[str, Any]) -> dict[str, Any]:
        chat_id = item["id"]
        ended = self._ended.get(chat_id, {})
        state = "running" if self.running(chat_id) else ended.get("state", "idle")
        return {
            "id": chat_id,
            "title": item["title"],
            "agent": item.get("agent", ""),
            "state": state,
            "parent": item.get("parent", ""),
        }

    def _who(self, asked: str, by: str) -> str:
        """A chave de quem faz a filha: pela chave ou pelo nome que o usuário deu à IA. Só
        entra quem mexe em arquivos; sem escolha, o mesmo agente que abriu."""
        able = ai_sheet.allowed("tarefa", agents.build_agents(self._settings))
        wanted = asked.strip().casefold()
        if not wanted:
            return by if by in able else "claude"
        found = next((k for k, a in able.items() if wanted in (k, a.label.casefold())), "")
        if not found:
            names = ", ".join(a.label for a in able.values())
            raise SessionError(f"“{asked[:40]}” não pode fazer uma filha. Escolha entre: {names}.")
        return found

    def spawn(
        self, parent_id: str, by: str, title: str, request: str, agent: str = "", model: str = ""
    ) -> dict[str, Any]:
        store = self._store()
        try:
            parent = store.get(parent_id)
        except (LookupError, ValueError):
            raise SessionError(
                "Não sei de qual sessão este pedido veio; abra a sessão pelo app da Gestão."
            ) from None
        if parent.get("parent"):
            raise SessionError("Uma sessão filha não abre outras; devolva o trabalho à sua mãe.")
        request = request.strip()
        if not request:
            raise SessionError("Diga o pedido da sessão filha: ela começa sem o seu contexto.")
        agent = self._who(agent, by)
        busy = [c for c in self.children(parent_id) if c["state"] == "running"]
        if len(busy) >= MAX_PER_PARENT:
            raise SessionError(f"Já há {len(busy)} filhas rodando; espere alguma terminar.")
        if len(self._live) >= MAX_RUNNING:
            raise SessionError("Muitas sessões rodando ao mesmo tempo; espere alguma terminar.")
        options = dict(parent["options"])
        options["rounds"] = 0
        if model:
            options["models"] = {**options.get("models", {}), agent: model[:80]}
        child = store.create(
            agents.clean_options(options),
            title=(title.strip() or request.splitlines()[0])[:80],
            extra={"parent": parent_id, "agent": agent, "spawned_by": by or "claude"},
        )
        self.start(child["id"], request, agent, {"auto": "mae"})
        return self.describe({**child, "parent": parent_id, "agent": agent})

    def message(self, parent_id: str, child_id: str, text: str) -> dict[str, Any]:
        child = self._own(parent_id, child_id)
        if not text.strip():
            raise SessionError("Escreva a mensagem para a sessão filha.")
        self.start(child_id, text.strip(), child.get("agent") or "claude", {"auto": "mae"})
        return self.describe(child)

    def stop(self, parent_id: str, child_id: str) -> bool:
        self._own(parent_id, child_id)
        return agents.stop(child_id)

    def read(self, parent_id: str, child_id: str) -> dict[str, Any]:
        child = self._own(parent_id, child_id)
        info = self.describe(child)
        live = self._live.get(child_id)
        boards = list(live["agents"].values()) if live else []
        if boards:
            info["partial"] = "\n\n".join(b["text"][-2000:] for b in boards if b["text"])
            info["steps"] = [s["name"] for b in boards for s in b["steps"].values()][-8:]
        replies = [m for m in child["messages"] if m["role"] != "user"]
        info["answer"] = replies[-1]["text"] if replies else ""
        return info

    def _own(self, parent_id: str, child_id: str) -> dict[str, Any]:
        try:
            child = self._store().get(child_id)
        except (LookupError, ValueError):
            raise SessionError("Sessão filha não encontrada. Veja sessao_listar.") from None
        if not parent_id or child.get("parent") != parent_id:
            raise SessionError("Essa sessão não é filha desta.")
        return child

    # -- o relatório volta para a mãe ------------------------------------------------------

    def _finished(self, chat_id: str, state: str) -> None:
        store = self._store()
        try:
            chat = store.get(chat_id)
        except (LookupError, ValueError):
            return
        if self.on_finish is not None:
            with suppress(Exception):  # anotar o resultado não derruba a sessão
                self.on_finish(chat, state)
        parent = chat.get("parent")
        if not parent or chat.get("manual"):  # sub-sessão aberta pelo usuário não reporta
            return
        replies = [m for m in chat["messages"] if m["role"] != "user"]
        answer = replies[-1]["text"] if replies else "(sem resposta)"
        how = _HOW.get(state, "")
        report = {
            "id": chat_id,
            "title": chat["title"] + how,
            "agent": agents.agent_label(chat.get("agent", "")),
            "by": chat.get("spawned_by", "claude"),
            "text": answer[-_REPORT:],
        }
        with self._lock:
            self._reports.setdefault(parent, []).append(report)
            self._save_reports()
        self._watch()

    def _watch(self) -> None:
        with self._lock:
            if self._watcher and self._watcher.is_alive():
                return
            self._watcher = threading.Thread(target=self._deliver_loop, daemon=True)
            self._watcher.start()

    def _deliver_loop(self) -> None:
        failed: dict[str, str] = {}
        while (self._live or self._reports) and not self._closing:
            for parent in list(self._reports):
                try:
                    self._deliver(parent)
                    failed.pop(parent, None)
                except Exception as error:  # noqa: BLE001 — uma conversa ruim não para as outras
                    seen = f"{type(error).__name__}: {error}"
                    if failed.get(parent) != seen:  # o mesmo erro, a cada volta, uma vez só
                        failed[parent] = seen
                        log.exception("sessão %s: a entrega dos relatórios falhou", parent)
            time.sleep(_TICK)

    def _deliver(self, parent_id: str) -> None:
        """Entrega quando todas as filhas pararam e a mãe está livre."""
        if self.running(parent_id):
            return
        kids = self.children(parent_id)
        if any(c["state"] == "running" for c in kids):
            return
        with self._lock:  # depois do "rodando": quem saiu de lá já está aqui ou já relatou
            if any(c["id"] in self._closing_out for c in kids):
                return
        with self._lock:
            reports = self._reports.pop(parent_id, [])
            self._save_reports()
        if not reports:
            return
        store = self._store()
        try:
            parent = store.get(parent_id)
        except (LookupError, ValueError):
            return  # a mãe foi apagada: os relatórios ficam nas próprias filhas
        parts = [f"### {r['title']} ({r['agent']})\n\n{r['text']}" for r in reports]
        text = (
            "Relatórios das sessões filhas que você abriu. Confira o trabalho, junte os "
            "resultados e siga com o que falta; se estiver tudo pronto, responda ao usuário.\n\n"
            + "\n\n".join(parts)
        )
        meta = {"auto": "filhas", "children": [r["id"] for r in reports]}
        if parent.get("auto", 0) >= MAX_AUTO:
            note = {"role": "user", "text": text, "at": _now(), **meta, "held": True}
            store.update(parent_id, lambda chat: chat["messages"].append(note))
            return
        try:
            self.start(parent_id, text, reports[0]["by"], meta)
        except SessionError as error:
            if self.running(parent_id):
                with self._lock:  # a mãe ficou ocupada neste instante: tenta na próxima volta
                    self._reports.setdefault(parent_id, [])[:0] = reports
                    self._save_reports()
                return
            # O agente da mãe não está disponível (sem login, CLI fora do lugar): tentar de
            # novo a cada volta não resolve. Os relatórios ficam na conversa, esperando.
            log.warning("sessão %s: relatórios guardados sem continuar: %s", parent_id, error)
            held = {"role": "user", "text": text, "at": _now(), **meta, "held": True}
            store.update(parent_id, lambda chat: chat["messages"].append(held))

    # -- para a tela -----------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        live = {
            chat_id: {
                "turn": data["turn"],
                "id": data.get("id", ""),  # o turno gravado, para acompanhar pelos eventos
                "since": data["since"],
                "agents": [
                    {
                        "agent": key,
                        "phase": board["phase"],
                        "think": board["think"],
                        "thought": board["thought"],
                        "text": board["text"],
                        "steps": list(board["steps"].values())[-12:],
                    }
                    for key, board in list(data["agents"].items())
                ],
            }
            for chat_id, data in list(self._live.items())
        }
        return {"running": live, "ended": dict(self._ended)}
