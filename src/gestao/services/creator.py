"""O cadastro de parceiro do Marketplace: o perfil de quem cria apps e o aceite dos termos.

O programa (taxas, níveis, análise e termos) é um arquivo só, `partner/programa.json`. O
cadastro fica em `.gestao/criador.json`, no cofre, com a versão e a hora do aceite: se a
versão muda, a tela pede de novo. Nada disso sai deste computador: não há servidor de vendas.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from contextlib import suppress
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

FILE, PHOTO = "criador.json", "criador-foto.jpg"
EMPTY: dict[str, Any] = {"nome": "", "usuario": "", "bio": "", "links": [], "aceite": None}
_USER = re.compile(r"[a-z0-9][a-z0-9-]{1,28}[a-z0-9]")
_PHOTO_MAX = 300_000


class CreatorError(ValueError):
    """O cadastro tem um erro; a mensagem diz onde."""


@cache
def program() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / "partner" / "programa.json"
    return json.loads(path.read_text(encoding="utf-8"))


def visible() -> bool:
    """O programa de parceiros aparece nas telas. Guardado até as vendas abrirem."""
    return program().get("visivel") is True


def split(price: float, fee: float) -> dict[str, float]:
    """Como uma venda se divide: o custo do Stripe, a taxa da Tzolkin e o que fica com quem fez."""
    cost = program()["stripe"]
    stripe = round(price * cost["percentual"] / 100 + cost["fixo"], 2)
    ours = round((price - stripe) * fee / 100, 2)
    return {"preco": price, "stripe": stripe, "taxa": ours, "seu": round(price - stripe - ours, 2)}


def _path(vault: Path, name: str = FILE) -> Path:
    return Path(vault) / ".gestao" / name


def check(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CreatorError("O perfil não veio como se esperava.")
    texts = {}
    for key, label, limit in (
        ("nome", "nome", 60),
        ("usuario", "usuário", 31),
        ("bio", "bio", 280),
    ):
        value = data.get(key) or ""
        if not isinstance(value, str) or len(value.strip()) > limit:
            raise CreatorError(f"O campo {label} aceita até {limit} letras.")
        texts[key] = value.strip()
    texts["usuario"] = texts["usuario"].lstrip("@").lower()
    if not _USER.fullmatch(texts["usuario"]):
        raise CreatorError(
            "O nome de usuário precisa ter de 3 a 30 letras sem acento, números ou hífens."
        )
    raw = data.get("links") or []
    if not isinstance(raw, list) or len(raw) > 5:
        raise CreatorError("São no máximo 5 links.")
    links = []
    for item in raw:
        url = item.strip() if isinstance(item, str) else ""
        if not url:
            continue
        url = url if "://" in url else f"https://{url}"
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or "." not in host or parts.username or len(url) > 200:
            raise CreatorError(f"“{item}” não é um endereço válido, como https://site.com.")
        links.append(url)
    return {**texts, "links": links}


def load(vault: Path) -> dict[str, Any]:
    """O cadastro salvo, ou o vazio. Um arquivo mexido à mão e quebrado conta como vazio."""
    found = dict(EMPTY)
    with suppress(OSError, ValueError):
        raw = json.loads(_path(vault).read_text(encoding="utf-8"))
        accepted = raw.get("aceite")
        found = {**check(raw), "aceite": accepted if isinstance(accepted, dict) else None}
    with suppress(OSError):
        found["foto"] = _path(vault, PHOTO).stat().st_mtime_ns
    return found


def accepted(profile: dict[str, Any]) -> bool:
    """Aceitou os termos que valem hoje."""
    return (profile["aceite"] or {}).get("versao") == program()["versao"]


def save(vault: Path, data: Any) -> dict[str, Any]:
    """Cria ou muda o cadastro. Sem o aceite da versão de hoje, nada é gravado."""
    if not visible():
        raise CreatorError("O cadastro de parceiro ainda não está aberto.")
    before = load(vault)
    profile = check(data)
    if before["usuario"] and profile["usuario"] != before["usuario"]:
        raise CreatorError("O nome de usuário não muda depois de criado: ele assina os seus apps.")
    profile["aceite"] = before["aceite"]
    if not accepted(profile):
        if data.get("aceito") != program()["versao"]:
            raise CreatorError("Para continuar, leia e aceite os termos de parceiro.")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        profile["aceite"] = {"versao": program()["versao"], "em": now}
    photo = _photo(data["foto"]) if data.get("foto") else None
    path = _path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    if photo:
        _write(_path(vault, PHOTO), photo)
    _write(path, json.dumps(profile, ensure_ascii=False, indent=2).encode("utf-8"))
    return load(vault)


def _write(path: Path, data: bytes) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def _photo(value: Any) -> bytes:
    """A foto chega já cortada e em JPEG pela tela (js/creator.js)."""
    head = "data:image/jpeg;base64,"
    if not isinstance(value, str) or not value.startswith(head) or len(value) > _PHOTO_MAX * 2:
        raise CreatorError("A foto precisa ser uma imagem. Tente outra.")
    try:
        data = base64.b64decode(value[len(head) :], validate=True)
    except binascii.Error:
        raise CreatorError("A foto não abriu. Tente outra.") from None
    if not data.startswith(b"\xff\xd8\xff") or len(data) > _PHOTO_MAX:
        raise CreatorError("A foto precisa ser uma imagem. Tente outra.")
    return data


def photo_file(vault: Path) -> Path | None:
    path = _path(vault, PHOTO)
    return path if path.is_file() else None


def signature(profile: dict[str, Any]) -> str:
    """Como a pessoa assina um pacote. Vazio enquanto não há cadastro."""
    return f"@{profile['usuario']}" if profile["usuario"] else ""
