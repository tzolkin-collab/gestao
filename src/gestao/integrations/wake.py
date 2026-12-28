"""Ligar o PC pelo celular: a ligação da nuvem com a Alexa.

O sinal que acorda o PC (Wake-on-LAN) só vale dentro da rede de casa. Com o PC
desligado, quem manda é a Echo: a nuvem dispara um gatilho do Voice Monkey, que
inicia uma rotina da Alexa, que liga o PC cadastrado na skill RemoteRelay.

Quem cria a própria skill da Alexa (docs/alexa.md) não precisa de nenhuma das duas: a
Echo fala com a nuvem da pessoa (crates/server/src/alexa.rs).

O token do Voice Monkey não fica neste computador: vai direto para a nuvem, que o
guarda cifrado (crates/server/src/wake.rs). Aqui fica só o passo a passo.
"""

import subprocess

from gestao import i18n

MONKEY_URL = "https://app.voicemonkey.io/routines"
MONKEY_TOKENS_URL = "https://app.voicemonkey.io/tokens"
_GUIDE = "https://github.com/tzolkin-collab/gestao/blob/main/docs/{}{}.md"
RELAY_URL = "https://getremoterelay.com/?locale=pt"

_ASK = (
    "Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.MediaType -eq '802.3' }"
    " | Select-Object -First 1 -ExpandProperty MacAddress"
)


def guide_url(name: str = "alexa") -> str:
    """Um guia da pasta docs, no idioma da tela."""
    return _GUIDE.format(name, "" if i18n.current() == "pt" else ".en")


def mac_address() -> str:
    """O endereço da placa de rede com cabo, que a Echo chama para ligar o PC. Vazio se
    o PC está só no Wi-Fi, que quase nunca acorda pela rede."""
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _ASK],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip().replace("-", ":")
