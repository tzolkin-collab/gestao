"""Não deixa o Windows dormir por falta de uso enquanto um agente trabalha.

Cada chamada só zera o relógio de ociosidade do sistema: quando o trabalho acaba, ninguém
chama mais e o PC volta a dormir na hora dele. A tela pode apagar, e fechar a tampa do
notebook continua valendo.
"""

import sys

EVERY = 30  # segundos; a menor espera do Windows para dormir é um minuto
_SYSTEM_REQUIRED = 0x00000001


def nudge() -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(_SYSTEM_REQUIRED)
