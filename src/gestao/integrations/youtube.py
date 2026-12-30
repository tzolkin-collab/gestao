"""YouTube pelas APIs oficiais (Data v3 e Analytics v2), com a conta da própria pessoa.

Cada método é um pedido; quem decide o que mandar e quando é `services/social.py`.
"""

from __future__ import annotations

import base64
import hashlib
import mimetypes
import re
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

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

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_API = "https://www.googleapis.com/youtube/v3"
_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
_COVER = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
_ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
_SCOPES = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",  # comentar, subir e editar
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
_NAME = "YouTube"
# As colunas de um dia do relatório, na ordem em que o YouTube devolve.
DAY = ("day", "views", "minutes", "gained", "lost", "likes", "comments", "shares")
_DAY_METRICS = (
    "views,estimatedMinutesWatched,subscribersGained,subscribersLost,likes,comments,shares"
)
_VIDEO_METRICS = (
    "views,averageViewDuration,averageViewPercentage,subscribersGained,subscribersLost,shares"
)
_NO_COVER = (
    "Este canal ainda não pode usar capa própria. Confirme o telefone dele em "
    "youtube.com/verify e tente de novo."
)
_QUOTA = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}
_WHY = {
    "commentsDisabled": "Os comentários deste vídeo estão desligados.",
    "commentNotFound": "O comentário não existe mais.",
    "parentCommentNotFound": "O comentário não existe mais.",
    "videoNotFound": "O vídeo não existe mais.",
    "uploadLimitExceeded": "O canal chegou ao limite de vídeos por dia.",
    "accessNotConfigured": "Falta ativar a YouTube Data API v3 e a YouTube Analytics API no seu "
    "projeto do Google Cloud.",
}


def verifier_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class YouTube:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        tokens: dict[str, Any] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._id, self._secret = client_id, client_secret
        self.tokens = dict(tokens or {})
        self._http = httpx.Client(transport=transport, timeout=30)

    def close(self) -> None:
        self._http.close()

    # -- conta -------------------------------------------------------------

    def authorize_url(self, redirect_uri: str, state: str, verifier: str) -> str:
        return f"{_AUTH_URL}?" + urlencode(
            {
                "client_id": self._id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(_SCOPES),
                "access_type": "offline",
                "prompt": "consent select_account",
                "state": state,
                "code_challenge": verifier_challenge(verifier),
                "code_challenge_method": "S256",
            }
        )

    def connect(self, code: str, redirect_uri: str, verifier: str) -> None:
        fields = {
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
        }
        self._keep(self._token(fields))
        granted = set(self.tokens.get("scope", "").split())
        if not set(_SCOPES) <= granted:
            raise SocialError(
                "Faltou marcar todas as permissões na tela do Google. Conecte de novo."
            )

    def fresh(self, now: float | None = None) -> bool:
        """Renova o acesso se está para vencer. Devolve se mudou (para guardar)."""
        if self.tokens.get("expires_at", 0) - 60 > (now or time.time()):
            return False
        if not self.tokens.get("refresh_token"):
            raise SocialError("Conecte o canal de novo.", AUTH)
        fields = {"refresh_token": self.tokens["refresh_token"], "grant_type": "refresh_token"}
        self._keep(self._token(fields))
        return True

    def _token(self, fields: dict[str, str]) -> dict[str, Any]:
        data = {"client_id": self._id, "client_secret": self._secret, **fields}
        # Pedir um acesso duas vezes não estraga nada: sem resposta, vale tentar de novo.
        try:
            answer = ask(self._http, "POST", _TOKEN_URL, "Google", data=data)
        except SocialError as error:
            raise SocialError(str(error), RETRY) from None
        if answer.status_code >= 500:
            raise SocialError("O Google está fora do ar.", RETRY)
        if answer.is_error:
            code = _body(answer).get("error", "")
            if code == "invalid_client":
                raise SocialError("O Google não reconheceu o Client ID ou o segredo.", AUTH)
            raise SocialError("A conexão com o YouTube venceu. Conecte de novo.", AUTH)
        return answer.json()

    def _keep(self, tokens: dict[str, Any]) -> None:
        self.tokens.update(
            {k: tokens[k] for k in ("access_token", "refresh_token", "scope") if tokens.get(k)}
        )
        self.tokens["expires_at"] = time.time() + int(tokens.get("expires_in", 3600))

    # -- leitura -------------------------------------------------------------

    def account(self) -> Account:
        found = self._call(
            "GET", "/channels", part="snippet,statistics,contentDetails", mine="true"
        )
        if not found.get("items"):
            raise SocialError("Esta conta do Google não tem um canal no YouTube.")
        item = found["items"][0]
        stats, snippet = item.get("statistics", {}), item["snippet"]
        return Account(
            id=item["id"],
            name=snippet.get("title", ""),
            url=f"https://www.youtube.com/channel/{item['id']}",
            photo=snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
            followers=None
            if stats.get("hiddenSubscriberCount")
            else number(stats.get("subscriberCount")),
            extra={
                "uploads": item["contentDetails"]["relatedPlaylists"]["uploads"],
                "handle": snippet.get("customUrl", ""),
                "views": number(stats.get("viewCount")),
                "videos": number(stats.get("videoCount")),
            },
        )

    def media(self, account: Account) -> list[Media]:
        """Os 50 vídeos mais recentes, inclusive os privados e agendados."""
        listed = self._call(
            "GET", "/playlistItems",
            part="contentDetails", playlistId=account.extra["uploads"], maxResults="50",
        )  # fmt: skip
        ids = [item["contentDetails"]["videoId"] for item in listed.get("items", [])]
        if not ids:
            return []
        found = self._call(
            "GET", "/videos", part="snippet,statistics,status,player",
            id=",".join(ids), maxResults="50", maxHeight="400",
        )  # fmt: skip
        return [_media(item) for item in found.get("items", [])]

    def comments(self, account: Account, known: set[str]) -> list[Comment]:
        """Os comentários do canal, do mais novo ao mais antigo, até um que já lemos."""
        found: list[Comment] = []
        page = None
        for _ in range(5):
            parts = {
                "part": "snippet,replies",
                "allThreadsRelatedToChannelId": account.id,
                "order": "time",
                "maxResults": "100",
                "textFormat": "plainText",
            }
            listed = self._call(
                "GET", "/commentThreads", **parts, **({"pageToken": page} if page else {})
            )
            fresh = [_comment(item, account.id) for item in listed.get("items", [])]
            found += fresh
            page = listed.get("nextPageToken")
            if not page or any(c.id in known for c in fresh):
                break
        return found

    def numbers(self, today: date) -> dict[str, Any]:
        """O relatório do canal: por dia, por vídeo desde que saiu e de onde vem o público.

        Ele termina no último dia que o YouTube já fechou, uns 3 dias atrás."""
        days = self._report(
            today - timedelta(days=70), today, _DAY_METRICS, dimensions="day", sort="day"
        )
        found: dict[str, Any] = {"days": days, "periods": {}, "videos": {}}
        if not days:
            return found
        per_video = self._report(
            date(2006, 1, 1), today, _VIDEO_METRICS,
            dimensions="video", sort="-views", maxResults="200",
        )  # fmt: skip
        found["videos"] = {row[0]: row[1:] for row in per_video}
        last = date.fromisoformat(days[-1][0])
        for size in (7, 28):
            start = last - timedelta(days=size - 1)
            whole = self._report(start, last, "averageViewDuration,averageViewPercentage")
            seconds, percent = whole[0] if whole else (None, None)
            sources = self._report(
                start, last, "views", dimensions="insightTrafficSourceType", sort="-views"
            )
            found["periods"][str(size)] = {
                "seconds": seconds,
                "percent": percent,
                "sources": sources,
            }
        return found

    def _report(self, start: date, end: date, metrics: str, **more: str) -> list[list[Any]]:
        period = {"startDate": start.isoformat(), "endDate": end.isoformat()}
        params = {"ids": "channel==MINE", **period, "metrics": metrics, **more}
        return self._json("GET", _ANALYTICS, params=params).get("rows") or []

    # -- ações ---------------------------------------------------------------

    def reply(self, comment_id: str, text: str) -> None:
        body = {"snippet": {"parentId": comment_id, "textOriginal": text}}
        self._json("POST", f"{_API}/comments", params={"part": "snippet"}, json=body)

    def details(self, video_id: str) -> dict[str, str]:
        found = self._call("GET", "/videos", part="snippet,status", id=video_id)
        if not found.get("items"):
            raise SocialError(_WHY["videoNotFound"])
        item = found["items"][0]
        return {
            "title": item["snippet"].get("title", ""),
            "text": item["snippet"].get("description", ""),
            "privacy": item["status"].get("privacyStatus", ""),
        }

    def edit(self, video_id: str, title: str, text: str, privacy: str) -> None:
        """Muda título, descrição e quem vê. O resto do vídeo é lido antes e devolvido igual:
        o que não vai no pedido, o YouTube apaga."""
        found = self._call("GET", "/videos", part="snippet,status", id=video_id)
        if not found.get("items"):
            raise SocialError(_WHY["videoNotFound"])
        old, status = found["items"][0]["snippet"], found["items"][0]["status"]
        keep = ("categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")
        body: dict[str, Any] = {
            "id": video_id,
            "snippet": {
                **{k: old[k] for k in keep if k in old},
                "title": title,
                "description": text,
            },
        }
        if privacy and privacy != status.get("privacyStatus"):
            hold = (
                "embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids",
                "containsSyntheticMedia",
            )  # fmt: skip
            body["status"] = {
                **{k: status[k] for k in hold if k in status},
                "privacyStatus": privacy,
            }
        part = "snippet,status" if "status" in body else "snippet"
        self._json("PUT", f"{_API}/videos", params={"part": part}, json=body)

    def cover(self, video_id: str, data: bytes, kind: str) -> None:
        """Troca a capa do vídeo. O YouTube aceita JPG ou PNG de até 2 MB."""
        try:
            self._json(
                "POST", _COVER,
                params={"videoId": video_id, "uploadType": "media"},
                content=data,
                headers={"Content-Type": kind},
                timeout=httpx.Timeout(60),
            )  # fmt: skip
        except SocialError as error:
            if "custom video thumbnails" in str(error):  # o canal sem telefone confirmado
                raise SocialError(_NO_COVER, REFUSED) from None
            raise

    def upload(
        self, file: Path, title: str, text: str, at: datetime | None, options: dict[str, Any]
    ) -> str:
        """Sobe o vídeo. Com hora marcada ele vai privado e o próprio YouTube publica."""
        status: dict[str, Any] = {
            "privacyStatus": "private" if at else options.get("privacy", "private"),
            "selfDeclaredMadeForKids": bool(options.get("kids")),
            "containsSyntheticMedia": bool(options.get("synthetic")),
        }
        if at:
            status["publishAt"] = at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        size = file.stat().st_size
        kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        try:
            opened = self._send(
                "POST", _UPLOAD,
                params={"uploadType": "resumable", "part": "snippet,status"},
                headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": kind},
                json={"snippet": {"title": title, "description": text}, "status": status},
            )  # fmt: skip
        except SocialError as error:  # só abriu o envio: nenhum vídeo nasceu ainda
            kind_ = RETRY if error.kind == UNSURE else error.kind
            raise SocialError(str(error), kind_) from None
        # O endereço do envio leva o acesso: só vale se for mesmo do Google.
        place = httpx.URL(opened.headers.get("location", ""))
        if place.scheme != "https" or not place.host.endswith(".googleapis.com"):
            raise SocialError("O YouTube não abriu o envio do vídeo.", RETRY)

        def parts():
            with file.open("rb") as source:
                while piece := source.read(1024 * 1024):
                    yield piece

        done = self._json(
            "PUT", str(place), content=parts(), timeout=httpx.Timeout(60, write=600, read=600),
            headers={"Content-Length": str(size), "Content-Type": kind},
        )  # fmt: skip
        return done["id"]

    # -- pedido ----------------------------------------------------------------

    def _call(self, method: str, path: str, **params: str) -> dict[str, Any]:
        return self._json(method, f"{_API}{path}", params=params)

    def _json(self, method: str, url: str, **parts: Any) -> dict[str, Any]:
        return _body(self._send(method, url, **parts))

    def _send(self, method: str, url: str, **parts: Any) -> httpx.Response:
        parts["headers"] = {
            "Authorization": f"Bearer {self.tokens.get('access_token', '')}",
            **(parts.get("headers") or {}),
        }
        answer = ask(self._http, method, url, _NAME, **parts)
        if not answer.is_error:
            return answer
        if answer.status_code >= 500:
            raise SocialError("O YouTube está fora do ar.", RETRY if method == "GET" else UNSURE)
        detail = _body(answer).get("error", {})
        detail = detail if isinstance(detail, dict) else {}
        reason = next((e.get("reason", "") for e in detail.get("errors", [])), "")
        if answer.status_code == 401:
            raise SocialError("A conexão com o YouTube venceu. Conecte de novo.", AUTH)
        if answer.status_code == 429 or reason in _QUOTA:
            raise SocialError(
                "A cota diária do YouTube acabou. Ela volta à meia-noite do Pacífico.", RETRY
            )
        told = _WHY.get(reason) or f"O YouTube recusou: {detail.get('message', answer.status_code)}"
        raise SocialError(told[:300], REFUSED)


def _body(answer: httpx.Response) -> dict[str, Any]:
    try:
        found = answer.json()
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _media(item: dict[str, Any]) -> Media:
    snippet, stats, status = item["snippet"], item.get("statistics", {}), item.get("status", {})
    thumbs = snippet.get("thumbnails", {})
    player = item.get("player", {})
    # Só com a altura pedida o YouTube diz a forma do vídeo: em pé é Short.
    tall = int(player.get("embedHeight") or 0) > int(player.get("embedWidth") or 0)
    thumb = thumbs.get("maxres") or thumbs.get("medium") or thumbs.get("default") or {}
    planned = when(status.get("publishAt"))
    return Media(
        id=item["id"],
        title=snippet.get("title", ""),
        url=f"https://www.youtube.com/watch?v={item['id']}",
        thumb=thumb.get("url", ""),
        kind="short" if tall else "video",
        privacy="agendado" if planned else status.get("privacyStatus", ""),
        published_at=planned or when(snippet.get("publishedAt")),
        views=number(stats.get("viewCount")),
        likes=number(stats.get("likeCount")),
        comments=number(stats.get("commentCount")),
    )


def _back(replies: list[dict], ours: list[dict], who: str | None) -> str:
    """O que a pessoa respondeu depois de nós, sem o nosso @ que o YouTube põe na frente."""
    if not ours or not who:
        return ""
    since = min(when(r["publishedAt"]) for r in ours)
    later = sorted(
        (when(r["publishedAt"]), r.get("textOriginal") or r.get("textDisplay", ""))
        for r in replies
        if r.get("authorChannelId", {}).get("value") == who and when(r["publishedAt"]) >= since
    )
    text = " ".join(" ".join(said for _, said in later).split())
    for name in {r.get("authorDisplayName", "") for r in ours} - {""}:
        text = re.sub(rf"@?{re.escape(name.lstrip('@'))}(?![\w.])", "", text, flags=re.I)
    return text.strip()


def _comment(item: dict[str, Any], channel: str) -> Comment:
    thread = item["snippet"]
    top = thread["topLevelComment"]
    said = top["snippet"]
    replies = [r["snippet"] for r in (item.get("replies") or {}).get("comments", [])]
    who = said.get("authorChannelId", {}).get("value")
    ours = [r for r in replies if r.get("authorChannelId", {}).get("value") == channel]
    return Comment(
        id=top["id"],
        media_id=thread.get("videoId", ""),
        author=said.get("authorDisplayName", ""),
        text=said.get("textOriginal") or said.get("textDisplay", ""),
        at=when(said["publishedAt"]),
        mine=who == channel,
        answered=bool(ours),
        back=_back(replies, ours, who),
        photo=said.get("authorProfileImageUrl", ""),
    )
