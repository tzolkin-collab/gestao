"""Os processos dos agentes: quem está rodando, como parar e como ler a saída."""

import codecs
import logging
import os
import queue
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from gestao.services.agent_engines import Agent

log = logging.getLogger("gestao.agents")


# -- parar um turno ------------------------------------------------------------------

_lock = threading.Lock()
_running: dict[str, set[subprocess.Popen]] = {}  # conversa -> processos dos agentes
_stopped: set[str] = set()
_turns: set[str] = set()  # conversas com um turno em andamento (na tela ou em segundo plano)


def turn_active(chat_id: str) -> bool:
    with _lock:
        return chat_id in _turns


class _Job:
    """No Windows, o grupo do CLI com tudo o que ele abrir (terminais, servidores, o
    servidor MCP). Encerrar o grupo alcança os netos mesmo depois de o CLI ter saído,
    o que `taskkill /T` não faz: sem o pai, ele não acha mais a árvore."""

    def __init__(self, process: subprocess.Popen) -> None:
        self._handle = None
        if os.name != "nt":
            return
        try:
            import ctypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.restype = ctypes.c_void_p
            kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            kernel.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.CreateJobObjectW(None, None)
            if not handle:
                return
            if kernel.AssignProcessToJobObject(handle, int(process._handle)):  # type: ignore[attr-defined]
                self._kernel, self._handle = kernel, handle
            else:
                kernel.CloseHandle(handle)
        except (OSError, AttributeError, ValueError):
            self._handle = None

    def kill(self) -> bool:
        return bool(self._handle and self._kernel.TerminateJobObject(self._handle, 1))

    def close(self) -> None:
        # Fechar o grupo não encerra ninguém: o que o agente deixou aberto de propósito
        # (um programa para o usuário ver) continua depois do turno.
        if self._handle:
            self._kernel.CloseHandle(self._handle)
            self._handle = None


def kill_tree(process: subprocess.Popen) -> None:
    """Encerra o processo e os filhos dele (o CLI abre terminais e servidores)."""
    job: _Job | None = getattr(process, "job", None)
    if job is not None and job.kill():
        with suppress(OSError):
            process.kill()
        return
    if process.poll() is not None:
        return
    if os.name == "nt":
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    with suppress(OSError):
        process.kill()


def stop(chat_id: str) -> bool:
    """Interrompe o turno em andamento da conversa. Devolve se havia algo rodando.
    Entre uma fase e outra não há processo vivo, mas o turno continua: a parada fica
    marcada e a próxima fase não começa."""
    with _lock:
        processes = list(_running.get(chat_id, ()))
        active = chat_id in _turns
        if processes or active:
            _stopped.add(chat_id)
    for process in processes:
        kill_tree(process)
    return bool(processes or active)


def _was_stopped(chat_id: str) -> bool:
    with _lock:
        return chat_id in _stopped


_GRACE_SECONDS = 2.0  # CLI já saiu: quanto esperar pela saída de quem herdou o cano
_IDLE_SECONDS = 20 * 60  # sem nenhuma saída por este tempo, o agente é dado como travado


def _minutes(seconds: float) -> str:
    return f"{max(round(seconds / 60), 1)} min"


def _stream(
    agent: Agent, prompt: str, flags: list[str], workdir: Path, timeout: int, chat_id: str = ""
) -> Iterator[str]:
    argv, stdin = agent.argv(prompt, flags)
    process = subprocess.Popen(
        argv,
        cwd=workdir,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # O servidor MCP que o CLI abre herda isto e sabe de qual sessão o pedido veio.
        env={**agent.environment(), "GESTAO_CHAT_ID": chat_id, "GESTAO_AGENT": agent.key},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    job = _Job(process)
    process.job = job  # type: ignore[attr-defined]
    if chat_id:
        with _lock:
            _running.setdefault(chat_id, set()).add(process)
    began = time.monotonic()
    log.info("sessão %s: %s começou (pid %s)", chat_id or "-", agent.label, process.pid)

    # A leitura fica numa thread: quem consome nunca espera por um fim de arquivo que
    # pode não vir (um servidor que o CLI abriu herda a saída e a mantém aberta).
    chunks: queue.Queue[bytes | None] = queue.Queue()

    def pump() -> None:
        try:
            assert process.stdout is not None
            for raw in iter(lambda: process.stdout.read1(4096), b""):  # type: ignore[union-attr]
                chunks.put(raw)
        except (OSError, ValueError):
            pass
        finally:
            chunks.put(None)

    def feed() -> None:
        # Um CLI que não lê a entrada inteira (ou sai cedo) fecha o cano: segue lendo
        # o que ele escreveu em vez de perder a resposta. Fora da thread de quem lê,
        # para um CLI que nunca lê a entrada não segurar também os limites de tempo.
        assert stdin is not None and process.stdin is not None
        with suppress(BrokenPipeError, OSError, ValueError):
            process.stdin.write(stdin.encode("utf-8"))
        with suppress(BrokenPipeError, OSError, ValueError):
            process.stdin.close()

    threading.Thread(target=pump, daemon=True).start()
    if stdin is not None and process.stdin:
        threading.Thread(target=feed, daemon=True).start()
    cut = ""
    try:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        idle = min(_IDLE_SECONDS, timeout)
        last = time.monotonic()
        exited_at: float | None = None
        while True:
            now = time.monotonic()
            if process.poll() is None:
                if now - began > timeout:
                    cut = f"passou de {_minutes(timeout)} sem terminar"
                elif now - last > idle:
                    cut = f"ficou {_minutes(idle)} sem dar sinal"
                if cut:
                    log.warning("sessão %s: %s %s; encerrando", chat_id or "-", agent.label, cut)
                    kill_tree(process)
                    break
            try:
                raw = chunks.get(timeout=0.2)
            except queue.Empty:
                if process.poll() is not None:
                    exited_at = exited_at or time.monotonic()
                    if time.monotonic() - exited_at > _GRACE_SECONDS:
                        log.warning(
                            "sessão %s: %s saiu, mas algo que ele abriu segura a saída; "
                            "sigo sem esperar",
                            chat_id or "-",
                            agent.label,
                        )
                        break
                continue
            if raw is None:
                break
            last = time.monotonic()
            if text := decoder.decode(raw):
                yield text
        if tail := decoder.decode(b"", final=True):
            yield tail
        if cut:
            # Linha solta (não é JSON): entra no texto da resposta, e fica na conversa.
            yield (
                f"\n[{agent.label} {cut}; encerrei o processo. "
                "O que ele já tinha escrito ficou acima.]\n"
            )
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
    finally:
        if process.poll() is None:  # quem lia desistiu no meio (parada, erro)
            kill_tree(process)
        job.close()
        log.info(
            "sessão %s: %s terminou (pid %s, saída %s, %.0f s)",
            chat_id or "-",
            agent.label,
            process.pid,
            process.poll(),
            time.monotonic() - began,
        )
        if chat_id:
            with _lock:
                _running.get(chat_id, set()).discard(process)
                if not _running.get(chat_id):
                    _running.pop(chat_id, None)
