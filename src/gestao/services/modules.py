"""Os módulos do app: o que a página Marketplace liga e desliga.

Quem abre janela e microfone é o app da área de trabalho (`desktop_shell.py`), que é outro
processo. Ele passa aqui a cada segundo, diz o que está ligado e leva o que foi pedido. O
que fica ligado é guardado por ele, no mesmo `data/desktop.json` da bandeja: aqui não há
uma segunda cópia.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from gestao.i18n import Ui

_FRESH = 5.0  # segundos sem notícia do app até a página dizer que ele está fechado


@dataclass(frozen=True)
class Module:
    key: str  # a mesma chave do desktop.json
    label: str
    icon: str
    about: str
    group: str

    def __post_init__(self) -> None:
        for name in ("label", "about", "group"):
            object.__setattr__(self, name, Ui(getattr(self, name)))


MODULES = {
    module.key: module
    for module in (
        Module(
            "wallpaper",
            "Wallpaper 3D",
            "wallpaper",
            "A cena atrás dos ícones do Windows, com o robô, suas notas e o que os agentes fazem.",
            "Área de trabalho",
        ),
        Module(
            "hoje",
            "Widget Hoje",
            "calendar-check",
            "Agenda e tarefas do dia, dentro do wallpaper ou numa janela pequena.",
            "Área de trabalho",
        ),
        Module(
            "voz",
            "Ouvir pelo nome",
            "mic",
            "O microfone fica aberto esperando o nome. Desligado, só a tecla de falar funciona.",
            "Assistente de voz",
        ),
        Module(
            "camera",
            "Modo câmera",
            "webcam",
            "A sua webcam com os quadros do assistente por cima, para chamadas e vídeos.",
            "Assistente de voz",
        ),
    )
}


# O que muda no Atom pelas Configurações: as chaves são as do desktop.json.
SPEAKERS = {"pm_alex": "Alex", "pm_santa": "Santa", "pf_dora": "Dora"}
VOICE_AGENTS = {"claude": "Claude Code", "antigravity": "Antigravity"}
_EXTRAS = ("falante", "respondente")


class Switchboard:
    """O recado entre a página (que pede) e o app (que obedece e conta como ficou)."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._asked: dict[str, Any] = {}
        self._state: dict[str, Any] = {}
        self._notices: list[dict[str, str]] = []
        self._seen = 0.0

    def running(self) -> bool:
        return self._seen > 0 and time.monotonic() - self._seen < _FRESH

    def state(self) -> dict[str, bool]:
        return {key: self._state.get(key, False) for key in MODULES}

    def extra(self, key: str) -> str:
        """A voz e quem responde ao Atom, como o app contou (vazio com ele fechado)."""
        return str(self._state.get(key, ""))

    def tell(self, title: str, text: str) -> None:
        """Um aviso para o Windows mostrar. Com o app fechado não há quem mostre: some."""
        with self._changed:
            if self.running():
                self._notices = [*self._notices, {"titulo": title, "texto": text}][-5:]

    def report(self, state: dict[str, object]) -> dict[str, Any]:
        """O app conta o que está ligado e leva os pedidos. Cada um vai uma vez só: se não
        der certo, tentar de novo é decisão de quem está na tela."""
        with self._changed:
            self._state = {key: state.get(key) is True for key in MODULES}
            self._state |= {key: str(state[key]) for key in _EXTRAS if key in state}
            self._seen = time.monotonic()
            asked, self._asked = self._asked, {}
            if self._notices:
                asked["avisos"], self._notices = self._notices, []
            self._changed.notify_all()
            return asked

    def ask(self, key: str, on: bool | str, wait: float = 6.0) -> bool:
        """Pede e espera o app contar que ficou assim."""
        with self._changed:
            self._asked[key] = on
            done = self._changed.wait_for(
                lambda: key not in self._asked and self._state.get(key) == on, wait
            )
            if not done:
                self._asked.pop(key, None)  # não vale mais: nada liga sozinho depois
            return done
