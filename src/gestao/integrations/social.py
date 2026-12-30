"""O que YouTube e Instagram têm em comum: o erro e o pedido HTTP."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

RETRY = "retry"  # não foi feito: pode tentar de novo
UNSURE = "unsure"  # pode ter sido feito: repetir mandaria duas vezes
REFUSED = "refused"  # a rede disse não, e dirá de novo
AUTH = "auth"  # a conexão caiu: só a pessoa resolve


class SocialError(RuntimeError):
    def __init__(self, message: str, kind: str = REFUSED) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(slots=True)
class Media:
    id: str
    title: str
    url: str
    thumb: str = ""
    kind: str = ""
    privacy: str = ""
    published_at: datetime | None = None
    views: int | None = None
    likes: int | None = None
    comments: int | None = None


@dataclass(slots=True)
class Comment:
    id: str
    media_id: str
    author: str
    text: str
    at: datetime
    mine: bool = False
    answered: bool = False
    # O que a pessoa escreveu depois da nossa resposta, no mesmo comentário (YouTube).
    back: str = ""
    photo: str = ""


@dataclass(slots=True)
class Account:
    id: str
    name: str
    url: str
    photo: str = ""
    followers: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def when(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def number(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def ask(http: httpx.Client, method: str, url: str, network: str, **parts: Any) -> httpx.Response:
    """O pedido com o erro já classificado. O texto do erro nunca leva o endereço: no
    Instagram o token pode ir nele."""
    try:
        return http.request(method, url, **parts)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        raise SocialError(f"Sem conexão com o {network}.", RETRY) from None
    except httpx.HTTPError:
        kind = RETRY if method == "GET" else UNSURE
        raise SocialError(f"O {network} não respondeu a tempo.", kind) from None
