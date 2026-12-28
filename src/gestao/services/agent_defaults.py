"""O que os agentes podem fazer, escolhido uma vez para todas as conversas.

O modo de permissão (padrão, aceitar edições, automático) era escolhido conversa por
conversa. Aqui fica o valor global, nas Configurações: quando ele está escolhido, toda
conversa, nova ou já aberta, roda nele. A única exceção é "Planejar" escolhido numa
conversa, que é um pedido explícito de não mexer em nada.

Quem muda é só a tela da Gestão (a rota exige a origem do navegador); o agente não liga
o próprio automático. O controle do computador continua na chave dele (computador.json).
"""

import json
from contextlib import suppress
from pathlib import Path
from typing import Any

from gestao.i18n import ui

FILE = "agentes.json"
MODES = ui({"": "Cada conversa escolhe", "edit": "Aceitar edições", "auto": "Automático"})

# No automático o agente não para a cada ferramenta; o que não tem volta continua com ele.
AUTO_NOTE = (
    "Permissões no automático (escolha do usuário nas Configurações): use as ferramentas, "
    "os conectores e o navegador sem pedir licença a cada passo. Antes de enviar uma "
    "mensagem ou e-mail, publicar, comprar, pagar ou apagar algo, pare e peça o sim dele, "
    "dizendo em uma frase o que vai fazer."
)


def _path(vault: Path) -> Path:
    return Path(vault) / ".gestao" / FILE


def load(vault: Path) -> dict[str, Any]:
    data: dict[str, Any] = {}
    with suppress(OSError, ValueError):
        data = json.loads(_path(vault).read_text(encoding="utf-8"))
    mode = data.get("mode") if isinstance(data, dict) else ""
    return {"mode": mode if mode in MODES else ""}


def save(vault: Path, mode: str) -> dict[str, Any]:
    if mode not in MODES:
        raise ValueError("Modo desconhecido.")
    path = _path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mode": mode}), encoding="utf-8")
    return load(vault)


def effective(options: dict[str, Any], vault: Path) -> dict[str, Any]:
    """As opções da conversa com o modo global por cima (menos o "Planejar" dela)."""
    mode = load(vault)["mode"]
    if not mode or options.get("mode") == "plan":
        return options
    return {**options, "mode": mode}
