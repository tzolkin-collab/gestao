"""Instagram pela API oficial com login do Instagram (graph.instagram.com).

O app não tem endereço público, então pergunta pelos comentários em vez de receber avisos.
Regras da Meta que valem aqui: uma mensagem privada por comentário, em até 7 dias; outras só
depois que a pessoa responde, em até 24 horas; e só então dá para saber se ela segue a conta.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx

from gestao.integrations.social import (
    AUTH,
    REFUSED,
    RETRY,
    UNSURE,
    Account,
    Comment,
    Media,
    SocialError,
    ask,
    number,
    when,
)

VERSION = "v27.0"
_ROOT = "https://graph.instagram.com"
_API = f"{_ROOT}/{VERSION}"
_NAME = "Instagram"
_DAY = 86400
_MEDIA = (
    "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp,"
    "comments_count,like_count"
)
_LIMITS = {4, 17, 32, 613, 80002, 80006}  # chamadas demais: esperar resolve


class Instagram:
    def __init__(
        self, tokens: dict[str, Any], transport: httpx.BaseTransport | None = None
    ) -> None:
        self.tokens = dict(tokens)
        self._http = httpx.Client(transport=transport, timeout=30)

    def close(self) -> None:
        self._http.close()

    # -- conta -----------------------------------------------------------------

    def fresh(self, now: float | None = None) -> bool:
        """Renova o token toda semana. Ele vale 60 dias: sobram várias tentativas antes de
        vencer, e um PC desligado por um mês não perde a conexão."""
        now = now or time.time()
        if now - self.tokens.get("renewed_at", 0) < 7 * _DAY:
            return False
        fields = {"grant_type": "ig_refresh_token", "access_token": self.tokens["access_token"]}
        found = self._json("GET", f"{_ROOT}/refresh_access_token", params=fields)
        self.tokens.update(
            access_token=found["access_token"],
            renewed_at=now,
            expires_at=now + int(found.get("expires_in", 60 * _DAY)),
        )
        return True

    def account(self) -> Account:
        me = self._json(
            "GET", f"{_API}/me",
            params={"fields": "user_id,username,profile_picture_url,followers_count"},
        )  # fmt: skip
        return Account(
            id=str(me.get("user_id") or me["id"]),
            name=me.get("username", ""),
            url=f"https://www.instagram.com/{me.get('username', '')}/",
            photo=me.get("profile_picture_url", ""),
            followers=number(me.get("followers_count")),
        )

    def media(self, account: Account) -> list[Media]:
        found = self._json(
            "GET", f"{_API}/{account.id}/media", params={"fields": _MEDIA, "limit": "50"}
        )
        return [_media(item) for item in found.get("data", [])]

    def views(self, media_id: str) -> int | None:
        """As visualizações de um post. Nem todo tipo tem; sem o número, fica vazio."""
        try:
            found = self._json("GET", f"{_API}/{media_id}/insights", params={"metric": "views"})
        except SocialError as error:
            if error.kind == REFUSED:
                return None
            raise
        rows = found.get("data") or []
        values = rows[0].get("values") if rows else None
        return number(values[0].get("value")) if values else None

    def comments(self, account: Account, media_id: str, known: set[str]) -> list[Comment]:
        found: list[Comment] = []
        params = {"fields": "id,text,timestamp,username,from,parent_id", "limit": "50"}
        for _ in range(10):
            listed = self._json("GET", f"{_API}/{media_id}/comments", params=params)
            fresh = [
                _comment(item, media_id, account)
                for item in listed.get("data", [])
                if not item.get("parent_id")
            ]
            found += fresh
            after = (listed.get("paging") or {}).get("cursors", {}).get("after")
            if not listed.get("data") or not after or "next" not in listed.get("paging", {}):
                break
            params = {**params, "after": after}
        return [c for c in found if c.id not in known]

    # -- conversa ----------------------------------------------------------------

    def private_reply(self, account: Account, comment_id: str, text: str) -> str:
        """A mensagem privada a quem comentou. A Meta aceita uma por comentário, então tentar
        de novo nunca manda duas. Devolve a pessoa, para ler o que ela responder."""
        try:
            sent = self._message(account, {"comment_id": comment_id}, {"text": text})
        except SocialError as error:
            kind = RETRY if error.kind == UNSURE else error.kind
            raise SocialError(str(error), kind) from None
        return str(sent.get("recipient_id", ""))

    def message(self, account: Account, person: str, text: str, button: str = "") -> None:
        body: dict[str, Any] = {"text": text}
        if button:
            body["quick_replies"] = [
                {"content_type": "text", "title": button[:20], "payload": "SEGUI"}
            ]
        self._message(account, {"id": person}, body)

    def _message(self, account: Account, to: dict, message: dict) -> dict[str, Any]:
        url = f"{_API}/{account.id}/messages"
        return self._json("POST", url, json={"recipient": to, "message": message})

    def last_from(self, account: Account, person: str) -> tuple[str, str, datetime] | None:
        """A última mensagem que a pessoa mandou: (id, texto, quando)."""
        found = self._json(
            "GET", f"{_API}/{account.id}/conversations",
            params={
                "platform": "instagram",
                "user_id": person,
                "fields": "messages.limit(10){id,created_time,from,message}",
            },
        )  # fmt: skip
        for talk in found.get("data", []):
            for said in (talk.get("messages") or {}).get("data", []):
                if str((said.get("from") or {}).get("id", "")) == person:
                    return said["id"], said.get("message", ""), when(_zone(said["created_time"]))
        return None

    def follows(self, person: str) -> bool:
        found = self._json("GET", f"{_API}/{person}", params={"fields": "is_user_follow_business"})
        return found.get("is_user_follow_business") is True

    def reply(self, comment_id: str, text: str) -> None:
        self._json("POST", f"{_API}/{comment_id}/replies", json={"message": text})

    # -- publicar ------------------------------------------------------------------

    def prepare(self, account: Account, address: str, caption: str, options: dict) -> str:
        """Entrega a mídia à Meta. Nada aparece no perfil até `publish`."""
        body: dict[str, Any] = {"caption": caption}
        if options.get("kind") == "imagem":
            body["image_url"] = address
        else:
            body |= {"media_type": "REELS", "video_url": address}
        if options.get("synthetic"):
            body["is_ai_generated"] = True
        try:
            return str(self._json("POST", f"{_API}/{account.id}/media", json=body)["id"])
        except SocialError as error:
            raise SocialError(str(error), RETRY if error.kind == UNSURE else error.kind) from None

    def ready(self, container: str) -> bool:
        state = self._json("GET", f"{_API}/{container}", params={"fields": "status_code"})
        code = state.get("status_code", "")
        if code in ("ERROR", "EXPIRED"):
            raise SocialError(
                "O Instagram não conseguiu ler a mídia. Confira se o link abre sem login e se é "
                "JPEG ou vídeo MP4."
            )
        return code in ("FINISHED", "PUBLISHED")

    def publish(self, account: Account, container: str) -> tuple[str, str]:
        url = f"{_API}/{account.id}/media_publish"
        media = str(self._json("POST", url, json={"creation_id": container})["id"])
        try:
            link = self._json("GET", f"{_API}/{media}", params={"fields": "permalink"})
        except SocialError:  # já está publicado: o link chega na próxima leitura
            link = {}
        return media, link.get("permalink", "")

    # -- pedido ----------------------------------------------------------------------

    def _json(self, method: str, url: str, **parts: Any) -> dict[str, Any]:
        if "access_token" not in (parts.get("params") or {}):
            parts["headers"] = {"Authorization": f"Bearer {self.tokens['access_token']}"}
        answer = ask(self._http, method, url, _NAME, **parts)
        try:
            found = answer.json()
        except ValueError:
            found = {}
        if not answer.is_error and "error" not in found:
            return found
        error = found.get("error") or {}
        code = error.get("code")
        if code == 190 or answer.status_code == 401:
            raise SocialError("O token do Instagram venceu ou foi revogado. Gere outro.", AUTH)
        if code in _LIMITS or answer.status_code == 429:
            raise SocialError("O Instagram pediu para esperar um pouco.", RETRY)
        if answer.status_code >= 500 or error.get("is_transient"):
            raise SocialError("O Instagram está fora do ar.", RETRY if method == "GET" else UNSURE)
        if code in (3, 10, 200):
            raise SocialError("Falta uma permissão no app da Meta. Confira o passo 3.")
        raise SocialError(f"O Instagram recusou: {error.get('message', answer.status_code)}"[:300])


def _zone(text: str) -> str:
    """A Meta escreve +0000; o Python antigo só lia +00:00."""
    return f"{text[:-2]}:{text[-2:]}" if len(text) > 5 and text[-5] in "+-" else text


def _media(item: dict[str, Any]) -> Media:
    video = item.get("media_type") == "VIDEO"
    caption = (item.get("caption") or "").strip()
    return Media(
        id=item["id"],
        title=caption.split("\n")[0][:140] or "Sem legenda",
        url=item.get("permalink", ""),
        thumb=item.get("thumbnail_url") or ("" if video else item.get("media_url", "")),
        kind="reel" if item.get("media_product_type") == "REELS" else "post",
        privacy="public",
        published_at=when(_zone(item["timestamp"])) if item.get("timestamp") else None,
        likes=number(item.get("like_count")),
        comments=number(item.get("comments_count")),
    )


def _comment(item: dict[str, Any], media_id: str, account: Account) -> Comment:
    writer = item.get("from") or {}
    author = item.get("username") or writer.get("username", "")
    return Comment(
        id=item["id"],
        media_id=media_id,
        author=author,
        text=item.get("text", ""),
        at=when(_zone(item["timestamp"])) if item.get("timestamp") else datetime.now(UTC),
        mine=author == account.name or str(writer.get("id", "")) == account.id,
    )
