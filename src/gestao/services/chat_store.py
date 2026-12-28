"""As conversas no cofre: `Chats/.dados/<id>.json` é a fonte e
`Chats/<data> <título>.md` é a cópia legível, que as IAs também leem.
"""

import json
import logging
import re
import shutil
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from gestao.services import attachments
from gestao.services.agent_engines import agent_label, default_options
from gestao.services.chat_text import _AUTO, note_messages

log = logging.getLogger("gestao.agents")
_DATA = "Chats/.dados"


def is_atom(chat: dict) -> bool:
    """Conversa do Atom: algum pedido dela veio por voz."""
    return any(m.get("role") == "user" and m.get("voice") for m in chat.get("messages", []))


# Um escritor por conversa. Enquanto um turno roda, a conversa dele em memória é a
# verdade: quem precisa mudar algo (a tela, uma rota, outra sessão) muda essa mesma
# cópia, debaixo da trava do turno, em vez de gravar por fora e ser sobrescrito depois.
_chat_registry = threading.Lock()
_chat_locks: dict[str, threading.RLock] = {}  # arquivo da conversa -> trava dela
_chat_open: dict[str, tuple[dict, threading.Lock]] = {}  # conversa com turno -> (cópia, trava)


# O que `list` e `peek` já leram, pela data e tamanho do arquivo: relê só o que mudou.
_listed: dict[str, tuple[tuple[int, int], dict | None]] = {}
_peeked: dict[str, tuple[tuple[int, int], Any]] = {}


def _read_unchanged(file: Path) -> Any:
    stat = file.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    kept = _peeked.get(str(file))
    if kept and kept[0] == stamp:
        return kept[1]
    data = _read_json(file)
    if len(_peeked) > 64:
        _peeked.clear()
    _peeked[str(file)] = (stamp, data)
    return data


def _read_json(file: Path) -> Any:
    """Lê um arquivo de conversa. No Windows, abrir o arquivo no instante em que outra
    thread o troca (a gravação é uma troca atômica) dá PermissionError por alguns
    milissegundos: tenta de novo em vez de derrubar o turno ou a tela."""
    for attempt in range(20):
        try:
            return json.loads(file.read_text(encoding="utf-8"))
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.02)
    raise AssertionError("inalcançável")


class ChatStore:
    def __init__(self, vault_root: Path) -> None:
        self.root = vault_root

    def locked(self, chat_id: str) -> threading.RLock:
        """A trava da conversa: ler, mudar e gravar acontecem debaixo dela."""
        key = str(self._file(chat_id))
        with _chat_registry:
            return _chat_locks.setdefault(key, threading.RLock())

    def update(self, chat_id: str, change: Callable[[dict], Any]) -> dict:
        """Lê a conversa, aplica `change` e grava, sem disputa com ninguém. É por aqui
        que tudo o que não é o próprio turno escreve numa conversa. Devolve uma cópia
        do que ficou gravado."""
        key = str(self._file(chat_id))
        with self.locked(chat_id):
            held = _chat_open.get(key)
            if held is None:
                chat = self.get(chat_id)
                change(chat)
                self.save(chat)
                return chat
            chat, guard = held
            with guard:  # o turno está escrevendo nesta mesma cópia
                change(chat)
                self.save(chat)
                return json.loads(json.dumps(chat))

    def checkout(self, chat_id: str, chat: dict, guard: threading.Lock) -> None:
        """Um turno começou: daqui até `release`, `update` escreve na cópia dele."""
        with self.locked(chat_id):
            _chat_open[str(self._file(chat_id))] = (chat, guard)

    def release(self, chat_id: str) -> None:
        with self.locked(chat_id):
            _chat_open.pop(str(self._file(chat_id)), None)

    def _file(self, chat_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", chat_id):
            raise ValueError("Conversa inválida.")
        return self.root / _DATA / f"{chat_id}.json"

    def peek(self, chat_id: str) -> dict:
        """A conversa só para LER, sem reler o arquivo se ele não mudou. As telas que
        consultam a cada poucos segundos usam esta; quem vai alterar usa `get`."""
        file = self._file(chat_id)
        try:
            return _read_unchanged(file)
        except FileNotFoundError:
            raise LookupError("Conversa não encontrada.") from None

    def list(self) -> list[dict]:
        """As conversas, resumidas. Só relê do disco a que mudou: são megabytes de JSON,
        e o wallpaper e as telas pedem esta lista a cada poucos segundos."""
        folder = self.root / _DATA
        chats = []
        seen = set()
        for file in folder.glob("*.json") if folder.exists() else []:
            key = str(file)
            seen.add(key)
            try:
                stat = file.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                kept = _listed.get(key)
                if kept and kept[0] == stamp:
                    if kept[1] is not None:
                        chats.append({**kept[1], "delegated": list(kept[1]["delegated"])})
                    continue
                data = _read_json(file)
            except (OSError, ValueError):
                continue  # excluída neste instante por outra thread: não está mais na lista
            if "id" not in data:  # agendadas.json e afins
                _listed[key] = (stamp, None)
                continue
            options = data.get("options", {})
            cwd = options.get("cwd", "")
            item = {k: data[k] for k in ("id", "title", "created", "updated")}
            item["project"] = Path(cwd).name if cwd else "Cofre"
            item["project_id"] = options.get("project", "")
            item["cwd"] = cwd
            item["parent"] = data.get("parent", "")
            item["manual"] = bool(data.get("manual"))
            item["agent"] = data.get("agent", "")
            item["task"] = data.get("task", "")  # tarefa da Gestão delegada a esta sessão
            item["delegated"] = data.get("delegated") or []
            item["atom"] = is_atom(data)
            _listed[key] = (stamp, item)
            chats.append({**item, "delegated": list(item["delegated"])})
        for gone in [k for k in _listed if k.startswith(str(folder)) and k not in seen]:
            _listed.pop(gone, None)
        return sorted(chats, key=lambda c: c["updated"], reverse=True)

    def get(self, chat_id: str) -> dict:
        file = self._file(chat_id)
        if not file.exists():
            raise LookupError("Conversa não encontrada.")
        chat = _read_json(file)
        chat["options"] = {**default_options(), **chat.get("options", {})}
        return chat

    def create(
        self,
        options: dict[str, Any] | None = None,
        title: str = "Nova conversa",
        extra: dict[str, Any] | None = None,
    ) -> dict:
        now = datetime.now().isoformat(timespec="seconds")
        chat = {
            "id": uuid4().hex,
            "title": title,
            "created": now,
            "updated": now,
            "options": options or default_options(),
            "messages": [],
            **(extra or {}),
        }
        self.save(chat)
        return chat

    def save(self, chat: dict) -> None:
        chat["updated"] = datetime.now().isoformat(timespec="seconds")
        file = self._file(chat["id"])
        file.parent.mkdir(parents=True, exist_ok=True)
        # Um turno em andamento guarda a cópia que leu no começo; projeto e pasta trocados
        # no meio (pela tela ou por um agente) valem mais que essa cópia velha.
        # O mesmo para o título, renomeado na tela enquanto o agente trabalha.
        with suppress(OSError, ValueError):
            disk = _read_json(file)
            for field in ("options", "title"):
                rev = f"{field}_rev"
                if disk.get(rev, 0) > chat.get(rev, 0):
                    chat[field], chat[rev] = disk[field], disk[rev]
        # Sessões rodam em paralelo e a tela lê enquanto isso: o arquivo troca de uma vez,
        # para ninguém ler uma conversa pela metade.
        draft = file.with_name(f"{file.name}.{uuid4().hex[:8]}.tmp")
        draft.write_text(json.dumps(chat, ensure_ascii=False, indent=1), encoding="utf-8")
        for attempt in range(20):
            try:
                draft.replace(file)
                break
            except PermissionError:  # no Windows, alguém está lendo neste instante
                if attempt == 19:
                    draft.unlink(missing_ok=True)
                    raise
                time.sleep(0.02)
        self._write_markdown(chat)

    def trash(self, chat_id: str) -> None:
        """Tira a conversa da lista: o JSON, os turnos gravados e a nota legível vão
        para a lixeira do cofre. Nada é apagado de vez."""
        bin_ = self.root / ".lixeira" / "chats"
        bin_.mkdir(parents=True, exist_ok=True)
        data = self.root / _DATA / f"{chat_id}.json"
        data.replace(bin_ / data.name)
        turns_dir = data.with_suffix("")  # os turnos gravados vão junto
        if turns_dir.is_dir():
            shutil.rmtree(bin_ / chat_id, ignore_errors=True)
            with suppress(OSError):
                turns_dir.replace(bin_ / chat_id)
        for note in (self.root / "Chats").glob(f"*{chat_id[:8]}.md"):
            note.replace(bin_ / note.name)

    def _write_markdown(self, chat: dict) -> None:
        """A versão legível da conversa. É uma cópia: se não der para escrever agora
        (alguém está com o arquivo aberto), a conversa em JSON já está salva e o turno
        segue; a nota é refeita na próxima gravação."""
        try:
            self._markdown(chat)
        except OSError as error:
            log.warning("sessão %s: a nota Markdown não foi atualizada: %s", chat["id"], error)

    def _markdown(self, chat: dict) -> None:
        folder = self.root / "Chats"
        stale = list(folder.glob(f"*{chat['id'][:8]}.md"))
        if not chat["messages"]:
            for old in stale:
                old.unlink(missing_ok=True)
            return
        title = re.sub(r'[\\/:*?"<>|]+', " ", chat["title"]).strip()[:60]
        day = chat["created"][:10]
        lines = [f"# {chat['title']}", "", f"Conversa de {day}. #chat", ""]
        for message, text in note_messages(chat["messages"]):
            who = (
                "Aviso"
                if message.get("error")
                else _AUTO.get(message.get("auto", ""))
                or ("Você" if message["role"] == "user" else agent_label(message["role"]))
            )
            lines += [f"### {who}", "", text, ""]
            if message.get("attachments"):
                lines += [*attachments.markdown(message["attachments"]), ""]
        note = folder / f"{day} {title} {chat['id'][:8]}.md"
        # Troca de uma vez: quem lê (o agente, o índice de busca) nunca encontra a nota
        # apagada nem pela metade.
        draft = note.with_name(f".{chat['id'][:8]}.{uuid4().hex[:8]}.tmp")
        draft.write_text("\n".join(lines), encoding="utf-8")
        try:
            draft.replace(note)
        except OSError:
            draft.unlink(missing_ok=True)
            raise
        for old in stale:  # o título mudou: a nota com o nome antigo sai
            if old != note:
                with suppress(OSError):
                    old.unlink()


def workdir_of(chat: dict, vault: Path) -> Path:
    cwd = chat.get("options", {}).get("cwd", "")
    return Path(cwd) if cwd and Path(cwd).is_dir() else vault


def chat_note(vault: Path, chat_id: str) -> Path | None:
    """A versão legível (Markdown) de uma conversa, se já existe."""
    found = sorted((vault / "Chats").glob(f"*{chat_id[:8]}.md"))
    return found[-1] if found else None
