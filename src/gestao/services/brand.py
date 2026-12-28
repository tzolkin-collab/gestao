"""A marca de quem usa o app: nome, logo, dono e tema, num arquivo que se edita à mão ou
pedindo a uma IA, sem tocar no código.

- `data/marca.json`: `{"nome": "Minha Empresa", "dono": "Ana", "logo": "logo.svg",
  "assistente": "Atom"}`. `assistente` é o nome que chama a voz (uma palavra).
  O logo é um arquivo dentro de `data/marca/` (svg, png, jpg ou webp). Tudo é opcional.
- `data/tema.css`: regras lidas depois de todas as folhas do app. Trocar uma cor é
  redefinir um token de `css/tokens.css`: `:root { --accent: #7a3cff; }`.

A mudança vale na próxima tela aberta. O crédito (logo e nome Tzolkin) e a página `/sobre`
ficam: são o aviso de autoria que a licença pede que se preserve.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path

DEFAULT = "Tzolkin"
ASSISTANT = "Atom"  # o nome que chama a voz, quando marca.json não diz outro
LOGO_TYPES = {".svg", ".png", ".jpg", ".jpeg", ".webp"}
_state: dict[str, object] = {"dir": None, "name": DEFAULT}


@dataclass(frozen=True, slots=True)
class Brand:
    name: str = DEFAULT
    owner: str = ""
    assistant: str = ASSISTANT
    logo: str = ""  # endereço do logo próprio; vazio usa o do app
    theme: str = ""  # endereço do tema próprio, com a data do arquivo

    @property
    def custom(self) -> bool:
        return bool(self.logo) or self.name != DEFAULT

    @property
    def intro(self) -> str:
        """Como os agentes ouvem de quem é o app: "da Acme com Ana"."""
        return f"de {self.name} com {self.owner or 'o usuário'}"


def configure(data_dir: Path, name: str = DEFAULT) -> None:
    _state.update(dir=Path(data_dir), name=name or DEFAULT)


def folder() -> Path | None:
    found = _state["dir"]
    return found if isinstance(found, Path) else None


def _text(data: dict[str, object], key: str) -> str:
    return " ".join(str(data.get(key) or "").split())[:60]


def current() -> Brand:
    """A marca como está no disco agora. Arquivo ausente ou com erro vale o padrão."""
    default = str(_state["name"])
    root = folder()
    if root is None:
        return Brand(name=default)
    try:
        data = json.loads((root / "marca.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    logo = logo_file(str(data.get("logo") or ""))
    theme = root / "tema.css"
    return Brand(
        name=_text(data, "nome") or default,
        owner=_text(data, "dono"),
        assistant="".join(_text(data, "assistente").split())[:20] or ASSISTANT,
        logo=f"/marca/logo?v={logo.stat().st_mtime_ns}" if logo else "",
        theme=f"/marca/tema.css?v={theme.stat().st_mtime_ns}" if theme.is_file() else "",
    )


def call_word() -> str:
    """O nome do assistente como a voz compara: minúsculo e sem acento."""
    bare = unicodedata.normalize("NFKD", current().assistant.lower())
    return "".join(c for c in bare if c.isalnum() and not unicodedata.combining(c))


def logo_file(name: str = "") -> Path | None:
    """O arquivo do logo, só de dentro de `data/marca/` e de um tipo de imagem."""
    root = folder()
    if root is None:
        return None
    if not name:
        try:
            data = json.loads((root / "marca.json").read_text(encoding="utf-8-sig"))
            name = str(data.get("logo") or "") if isinstance(data, dict) else ""
        except (OSError, ValueError):
            return None
    if not name or Path(name).name != name or Path(name).suffix.lower() not in LOGO_TYPES:
        return None
    file = root / "marca" / name
    return file if file.is_file() else None
