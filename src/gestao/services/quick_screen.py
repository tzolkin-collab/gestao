"""Pedidos falados sobre a tela que não precisam de IA: "desce a página", "próxima aba",
"aumenta o volume", "abre a calculadora".

Um pedido desses, passado a um agente, leva dezenas de segundos (mediana de 36 s em 79
pedidos falados até 27/12/2026). Aqui ele vira uma ação fixa, na hora.

O casamento é da frase inteira, de propósito: "desce a página do contrato e me diz o valor"
é um pedido para o agente. E só entra o que se desfaz com outro comando: fechar janela,
apagar, enviar e salvar continuam com o agente, que confirma.
"""

from __future__ import annotations

import re
from typing import Any

from gestao.services import brand
from gestao.services.voice_fast import plain

Quick = tuple[str, dict[str, Any]]  # a ação do Desktop e os parâmetros dela

BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe")
APPS = {
    "calculadora": "calc.exe",
    "bloco de notas": "notepad.exe",
    "notepad": "notepad.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "navegador": "chrome.exe",
    "explorador de arquivos": "explorer.exe",
    "explorador": "explorer.exe",
    "excel": "excel.exe",
    "word": "winword.exe",
    "powerpoint": "powerpnt.exe",
    "paint": "mspaint.exe",
}

_EXTRA = {"por", "favor", "ai", "agora", "pra", "para", "mim", "me", "ta", "pode"}
_PAGE = r"( (a|na|da|essa|nessa) (pagina|tela))?"
_MEDIA = r"(musica|video|som|faixa|episodio)"
_DOWN, _UP = r"(desce|desca|descer|rola|role|rolar)", r"(sobe|suba|subir)"


def _keys(*keys: str, browser: bool = False) -> Quick:
    return "shortcut", {"keys": list(keys), "browser": browser}


_RULES: list[tuple[str, Quick]] = [
    (rf"{_DOWN}{_PAGE}( para baixo| baixo)?( mais)?", ("glide", {"amount": -6})),
    (rf"{_UP}{_PAGE}( mais)?|(rola|role|rolar){_PAGE} (para )?cima", ("glide", {"amount": 6})),
    (rf"{_DOWN}{_PAGE}( so)? (mais )?um pouco( mais)?", ("glide", {"amount": -2})),
    (rf"{_UP}{_PAGE}( so)? (mais )?um pouco( mais)?", ("glide", {"amount": 2})),
    (
        rf"{_DOWN}{_PAGE} (tudo|ate o (fim|final))|vai (o|ate o|pro) (fim|final)( da pagina)?",
        _keys("ctrl", "end"),
    ),
    (
        rf"{_UP}{_PAGE} (tudo|ate o (topo|inicio|comeco))|(vai|volta) (ao|pro|o|ate o) topo"
        r"( da pagina)?",
        _keys("ctrl", "home"),
    ),
    (r"(volta|voltar) (a|uma) pagina|pagina anterior", _keys("alt", "esquerda", browser=True)),
    (r"(avanca|avancar) (a|uma) pagina", _keys("alt", "direita", browser=True)),
    (r"(atualiza|atualizar|recarrega|recarregar) (a )?pagina", _keys("f5", browser=True)),
    (r"(abre |abrir )?(uma )?(nova aba|aba nova)", _keys("ctrl", "t", browser=True)),
    (r"(vai )?(a )?proxima aba", _keys("ctrl", "tab", browser=True)),
    (r"(volta )?(a )?aba anterior", _keys("ctrl", "shift", "tab", browser=True)),
    (r"(fecha|fechar) (a|essa|esta) aba", _keys("ctrl", "w", browser=True)),
    (r"(reabre|reabrir) (a )?(ultima )?aba", _keys("ctrl", "shift", "t", browser=True)),
    (
        r"(aumenta|aumentar|sobe|subir) o (volume|som)( um pouco)?( mais)?",
        ("media", {"key": "mais", "times": 5}),
    ),
    (
        r"(abaixa|abaixar|baixa|baixar|diminui|diminuir) o (volume|som)( um pouco)?( mais)?",
        ("media", {"key": "menos", "times": 5}),
    ),
    (r"(muta|mutar|tira o som|corta o som|ativa o som|volta o som)", ("media", {"key": "mudo"})),
    (
        rf"(pausa|pausar|pause|continua|toca|da play|despausa) (a|o|na|no) {_MEDIA}",
        ("media", {"key": "tocar"}),
    ),
    (rf"(toca )?(a |o )?(proxima|proximo) {_MEDIA}", ("media", {"key": "proxima"})),
    (rf"(volta )?(a |o )?{_MEDIA} anterior", ("media", {"key": "anterior"})),
    (r"(minimiza|minimizar) (a |essa |esta )?(janela|tela)", ("window", {"how": "minimizar"})),
    (r"(maximiza|maximizar) (a |essa |esta )?(janela|tela)", ("window", {"how": "maximizar"})),
    (r"(mostra|mostrar|vai) (a )?area de trabalho", _keys("win", "d")),
]


def find(text: str) -> Quick | None:
    """A ação de um pedido curto e direto, ou nada (é do agente)."""
    said = " ".join(w for w in plain(text).split() if w not in _EXTRA and w != brand.call_word())
    # "para baixo" e "para cima" perderam o "para" acima; o resto da frase vale igual.
    if not said or len(said.split()) > 8:
        return None
    for pattern, quick in _RULES:
        if re.fullmatch(pattern, said):
            return quick
    app = re.fullmatch(r"(abre|abrir|abra) (o |a )?(.+)", said)
    if app and (program := APPS.get(app.group(3))):
        return "launch", {"app": program}
    return None
