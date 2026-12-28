"""Quem manda no mouse é o usuário.

Enquanto um agente usa o computador, um vigia compara o ponteiro com o lugar onde o agente
o deixou. Se saiu dali, foi o usuário: a conversa que estava no controle fica pausada até
ele clicar em Continuar ou escrever de novo nela. Esc duas vezes encerra o turno.

É de propósito que não há gancho no mouse nem no teclado do sistema: um gancho em Python
atrasaria o ponteiro em tudo. O vigia só olha a posição e a tecla Esc, só enquanto há agente
no controle, e não guarda nada.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

MOVED = 24  # pixels: menos que isso é a mesa tremendo
ESC_GAP = 0.6  # entre um Esc e outro
IDLE = 60.0  # sem ação do agente por este tempo, ele não está mais no controle
OUTSIDE = 600.0  # quem usa as ferramentas fora do app não tem conversa para retomar
GRACE = 2.0  # depois de devolver o controle, o tempo de a mão largar o mouse
TICK = 0.03

PAUSED, ENDED = "paused", "ended"
MESSAGES = {
    PAUSED: (
        "O usuário mexeu no mouse e assumiu o computador: você está pausado e nada mais foi "
        "feito. Para esperar por ele, tire uma captura: ela só volta quando ele continuar. "
        "Se ela também falhar, encerre dizendo em uma frase onde parou."
    ),
    ENDED: (
        "O usuário apertou Esc duas vezes e encerrou o uso do computador. Não tente de novo: "
        "diga em uma frase onde parou. Só volta quando ele pedir."
    ),
}


class Held(Exception):
    """O usuário assumiu; a mensagem vai para o agente."""


class Takeover:
    def __init__(
        self,
        cursor: Callable[[], tuple[int, int]],
        esc: Callable[[], bool],
        on_pause: Callable[[], None] = lambda: None,
        on_free: Callable[[], None] = lambda: None,
        on_end: Callable[[list[str]], None] = lambda chats: None,
        clock: Callable[[], float] = time.monotonic,
        thread: bool = True,
    ) -> None:
        self._cursor, self._esc, self._clock = cursor, esc, clock
        self._on_pause, self._on_free, self.on_end = on_pause, on_free, on_end
        self._thread = thread
        self._lock = threading.RLock()
        self._change = threading.Condition(self._lock)
        self._active: dict[str, float] = {}  # conversa → última ação dela
        self._held: dict[str, tuple[str, float]] = {}  # conversa → (estado, desde)
        self._spot = (0, 0)
        self._grace = float("-inf")
        self._quiet = 0  # ações nossas ou caixa de aprovação aberta: não olhar
        self._esc_down = False
        self._esc_at = -ESC_GAP * 2
        self._watching = False

    # -- o que o agente chama ------------------------------------------------------------

    def state(self, chat: str) -> str:
        with self._lock:
            state, since = self._held.get(chat, ("", 0.0))
            if state and not chat and self._clock() - since > OUTSIDE:
                del self._held[chat]
                return ""
            return state

    def check(self, chat: str) -> None:
        if state := self.state(chat):
            raise Held(MESSAGES[state])

    def wait(self, chat: str, seconds: float) -> bool:
        """Espera o usuário devolver o controle. Devolve se a conversa esteve pausada."""
        until = time.monotonic() + seconds
        with self._change:
            was = self.state(chat) == PAUSED
            while self.state(chat) == PAUSED and (left := until - time.monotonic()) > 0:
                self._change.wait(min(left, 1.0))
        self.check(chat)
        return was

    def begin(self, chat: str) -> None:
        """Uma ação vai começar: daqui em diante o ponteiro é do agente."""
        with self._lock:
            self.check(chat)
            self._active[chat] = self._clock()
            if self._watching:
                return
            self._watching = True
            self._spot = self._cursor()
            self._esc_down = self._esc()
        if self._thread:
            threading.Thread(target=self._watch, daemon=True).start()

    def place(self, move: Callable[[], object]) -> None:
        """Move o ponteiro e guarda onde ele parou, sem o vigia olhar no meio."""
        with self._lock:
            move()
            self._spot = self._cursor()

    @contextmanager
    def quiet(self, grace: float = 0.0) -> Iterator[None]:
        """O que acontece aqui não é o usuário assumindo: um Esc do próprio agente, ou ele
        indo até a caixa de aprovação (`grace`: o tempo de a mão largar o mouse depois)."""
        with self._lock:
            self._quiet += 1
        try:
            yield
        finally:
            with self._lock:
                self._quiet -= 1
                self._grace = max(self._grace, self._clock() + grace)
                self._spot = self._cursor()
                self._esc_down = self._esc()

    # -- o que o usuário faz ---------------------------------------------------------------

    def resume(self, chat: str | None = None) -> None:
        """Ele devolveu o controle: escreveu na conversa, ou clicou em Continuar (todas as
        pausadas; as encerradas só voltam com um pedido novo)."""
        with self._change:
            chats = [c for c, (s, _) in self._held.items() if s == PAUSED and chat is None]
            for each in chats if chat is None else [chat]:
                self._held.pop(each, None)
            self._spot, self._grace = self._cursor(), self._clock() + GRACE
            free = not any(s == PAUSED for s, _ in self._held.values())
            self._change.notify_all()
        if free:
            self._on_free()

    def pause(self) -> None:
        with self._change:
            chats = [c for c in self._active if c not in self._held]
            now = self._clock()
            self._held.update({c: (PAUSED, now) for c in chats})
            self._change.notify_all()
        if chats:
            self._on_pause()

    def end(self) -> None:
        with self._change:
            paused = {c for c, (s, _) in self._held.items() if s == PAUSED}
            chats = sorted(set(self._active) | paused)
            now = self._clock()
            self._held.update({c: (ENDED, now) for c in chats})
            self._active.clear()
            self._change.notify_all()
        if chats:
            self._on_free()
            self.on_end([c for c in chats if c])

    # -- o vigia -----------------------------------------------------------------------------

    def look(self) -> bool:
        """Uma olhada. Devolve se ainda há o que vigiar."""
        with self._lock:
            now = self._clock()
            paused = {c for c, (s, _) in self._held.items() if s == PAUSED}
            self._active = {
                c: at for c, at in self._active.items() if now - at < IDLE or c in paused
            }
            if not self._active:
                self._watching = False
                return False
            if self._quiet:
                return True
            down = self._esc()
            pressed, self._esc_down = down and not self._esc_down, down
            twice = pressed and now - self._esc_at <= ESC_GAP
            if pressed:
                self._esc_at = now
            if now < self._grace:
                self._spot = self._cursor()
            (x, y), (sx, sy) = self._cursor(), self._spot
            moved = max(abs(x - sx), abs(y - sy)) > MOVED
            free = [c for c in self._active if c not in self._held]
        if twice:
            self.end()
        elif moved and free:
            self.pause()
        return True

    def _watch(self) -> None:
        while self.look():
            time.sleep(TICK)
