"""Um Instagram e um YouTube de mentira, com as recusas dos de verdade. Servem aos testes e a
quem quer ver as telas sem conta (tests/test_social.py)."""

import json
from datetime import UTC, datetime, timedelta

import httpx


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _error(status: int, code: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


class FakeInstagram:
    """Aceita uma mensagem privada por comentário e só diz quem segue depois que a pessoa fala."""

    def __init__(self, now: datetime | None = None, who: str = "eu", name: str = "loja") -> None:
        self.now = now or datetime.now(UTC)
        self.who, self.name = who, name
        self.media: list[dict] = []
        self.comments: dict[str, list[dict]] = {}
        self.messages: dict[str, list[dict]] = {}
        self.followers: set[str] = set()
        self.sent: list[tuple[str, dict]] = []
        self.replies: list[tuple[str, str]] = []
        self.published: list[str] = []
        self.containers: dict[str, dict] = {}
        self.fail: dict[str, object] = {}  # "POST /messages": Response ou exceção, uma vez
        self.refreshed = 0
        self.token = "token-de-teste" if who == "eu" else f"token-de-{who}"
        self.transport = httpx.MockTransport(self._answer)

    def post(self, key: str, caption: str, views: int = 0, age: int = 2) -> None:
        self.comments[key] = []
        self.media.append(
            {
                "id": key,
                "caption": caption,
                "media_type": "VIDEO",
                "media_product_type": "REELS",
                "permalink": f"https://www.instagram.com/reel/{key}/",
                "timestamp": stamp(self.now - timedelta(days=age)),
                "views": views,
            }
        )

    def comment(
        self, key: str, media: str, who: str, text: str, at: datetime | None = None
    ) -> None:
        said = {
            "id": key,
            "text": text,
            "username": who,
            "from": {"id": f"p-{who}", "username": who},
        }
        self.comments[media].insert(0, {**said, "timestamp": stamp(at or self.now)})

    def says(self, who: str, text: str, at: datetime | None = None) -> None:
        talk = self.messages.setdefault(f"p-{who}", [])
        said = {"id": f"m-{who}-{len(talk)}", "message": text, "from": {"id": f"p-{who}"}}
        talk.insert(0, {**said, "created_time": stamp(at or self.now)})

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v27.0")
        params = request.url.params
        key = f"{request.method} /{path.rsplit('/', 1)[-1]}"
        if fault := self.fail.pop(key, None):
            if isinstance(fault, Exception):
                raise fault
            return fault
        given = params.get("access_token") or request.headers.get("authorization", "")[7:]
        if given != self.token:
            return _error(400, 190, "Invalid OAuth access token")
        if path == "/refresh_access_token":
            self.refreshed += 1
            self.token = f"token-novo-{self.refreshed}"
            return httpx.Response(200, json={"access_token": self.token, "expires_in": 5184000})
        body = json.loads(request.content) if request.content else {}
        if path == "/me":
            me = {"user_id": self.who, "username": self.name, "followers_count": 1200}
            return httpx.Response(200, json=me)
        if path == f"/{self.who}/media" and request.method == "GET":
            shown = [{**m, "comments_count": len(self.comments[m["id"]])} for m in self.media]
            return httpx.Response(200, json={"data": shown})
        if path == f"/{self.who}/media":
            key = f"c-{len(self.containers)}"
            self.containers[key] = body
            return httpx.Response(200, json={"id": key})
        if path == f"/{self.who}/media_publish":
            self.published.append(body["creation_id"])
            return httpx.Response(200, json={"id": f"novo-{len(self.published)}"})
        if path == f"/{self.who}/conversations":
            talk = self.messages.get(params["user_id"], [])
            return httpx.Response(
                200, json={"data": [{"messages": {"data": talk}}] if talk else []}
            )
        if path == f"/{self.who}/messages":
            return self._message(body)
        first, _, rest = path.strip("/").partition("/")
        if rest == "comments":
            return httpx.Response(200, json={"data": self.comments[first]})
        if rest == "insights":
            views = next(m["views"] for m in self.media if m["id"] == first)
            data = [{"name": "views", "values": [{"value": views}]}]
            return httpx.Response(200, json={"data": data})
        if rest == "replies":
            self.replies.append((first, body["message"]))
            return httpx.Response(200, json={"id": "r"})
        if first in self.containers:
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if first.startswith("p-"):
            if first not in self.messages:
                return _error(400, 230, "User consent is required to access user profile")
            return httpx.Response(200, json={"is_user_follow_business": first in self.followers})
        return httpx.Response(200, json={"permalink": f"https://www.instagram.com/p/{first}/"})

    def _message(self, body: dict) -> httpx.Response:
        to = body["recipient"]
        if comment := to.get("comment_id"):
            if any(a == comment for a, _ in self.sent):
                return _error(400, 10900, "Activity already replied to")
            who = next(
                c["from"]["id"] for cs in self.comments.values() for c in cs if c["id"] == comment
            )
            self.sent.append((comment, body["message"]))
            return httpx.Response(200, json={"recipient_id": who, "message_id": "x"})
        self.sent.append((to["id"], body["message"]))
        return httpx.Response(200, json={"recipient_id": to["id"], "message_id": "x"})


class FakeYouTube:
    def __init__(
        self, now: datetime | None = None, who: str = "UC-eu", name: str = "Meu canal"
    ) -> None:
        self.now = now or datetime.now(UTC)
        self.who, self.name = who, name
        self.videos: list[dict] = []
        self.daily: list[int] = [10] * 56
        self.threads: list[dict] = []
        self.replies: list[tuple[str, str]] = []
        self.uploads: list[tuple[dict, bytes]] = []
        self.updates: list[dict] = []
        self.covers: list[tuple[str, str, bytes]] = []
        self.fail: dict[str, object] = {}
        self.transport = httpx.MockTransport(self._answer)

    def video(self, key: str, title: str, views: int, age: int = 3, **status: str) -> None:
        self.videos.append(
            {
                "id": key,
                "snippet": {
                    "title": title,
                    "description": "Descrição",
                    "tags": ["a", "b"],
                    "categoryId": "28",
                    "publishedAt": (self.now - timedelta(days=age)).isoformat(),
                },
                "statistics": {"viewCount": str(views), "likeCount": "9", "commentCount": "3"},
                "status": {
                    "privacyStatus": "public",
                    "embeddable": True,
                    "license": "youtube",
                    **status,
                },
            }
        )

    def comment(self, key: str, video: str, who: str, text: str, answered: bool = False) -> None:
        def said(channel: str) -> dict:
            return {
                "authorDisplayName": f"@{who}",
                "authorChannelId": {"value": channel},
                "authorProfileImageUrl": f"https://yt3.ggpht.com/{who}",
                "textOriginal": text,
                "publishedAt": self.now.isoformat(),
            }

        thread = {
            "snippet": {
                "videoId": video,
                "topLevelComment": {"id": key, "snippet": said(f"UC-{who}")},
            }
        }
        if answered:
            thread["replies"] = {"comments": [{"snippet": said(self.who)}]}
        self.threads.insert(0, thread)

    def back(self, key: str, who: str, text: str, ours: str = "obrigado") -> None:
        """A nossa resposta e, depois dela, a da pessoa."""
        thread = next(t for t in self.threads if t["snippet"]["topLevelComment"]["id"] == key)
        thread["replies"] = {
            "comments": [
                {
                    "snippet": {
                        "authorDisplayName": f"@{name}",
                        "authorChannelId": {"value": channel},
                        "textOriginal": said,
                        "publishedAt": (self.now + timedelta(minutes=late)).isoformat(),
                    }
                }
                for name, channel, said, late in (
                    (who, f"UC-{who}", text, 2),
                    ("MeuCanal", self.who, ours, 1),
                    ("outro", "UC-outro", "@intruso", 3),
                )
            ]
        }

    def _report(self, asked: httpx.QueryParams) -> list[list]:
        """O relatório, com os 3 dias de atraso do de verdade. `daily` diz as visualizações."""
        if not self.daily:
            return []
        shape = asked.get("dimensions")
        if shape == "video":
            return [[v["id"], 10, 14, 41.6, 3, 1, 2] for v in self.videos]
        if shape == "insightTrafficSourceType":
            return [["SHORTS", 60], ["YT_SEARCH", 30], ["NOVO_NO_YOUTUBE", 10]]
        if shape == "day":
            last = (self.now - timedelta(days=3)).date()
            size = len(self.daily)
            return [
                [(last - timedelta(days=size - 1 - i)).isoformat(), n, n * 2, 1, 0, 0, 0, 0]
                for i, n in enumerate(self.daily)
            ]
        return [[14, 41.6]]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if fault := self.fail.pop(f"{request.method} {path.rsplit('/', 1)[-1]}", None):
            if isinstance(fault, Exception):
                raise fault
            return fault
        if host == "oauth2.googleapis.com":
            scope = (
                "https://www.googleapis.com/auth/youtube.readonly "
                "https://www.googleapis.com/auth/youtube.force-ssl "
                "https://www.googleapis.com/auth/yt-analytics.readonly"
            )
            tokens = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": scope}
            return httpx.Response(200, json=tokens)
        if host == "youtubeanalytics.googleapis.com":
            return httpx.Response(200, json={"rows": self._report(request.url.params)})
        if path == "/envio":
            self.uploads[-1] = (self.uploads[-1][0], request.read())
            return httpx.Response(200, json={"id": "enviado"})
        if path.startswith("/upload/") and not path.endswith("/thumbnails/set"):
            self.uploads.append((json.loads(request.content), b""))
            place = {"location": "https://www.googleapis.com/envio?upload_id=1"}
            return httpx.Response(200, headers=place)
        name = path.rsplit("/", 1)[-1]
        if name == "channels":
            item = {
                "id": self.who,
                "snippet": {"title": self.name},
                "statistics": {"subscriberCount": "4310"},
                "contentDetails": {"relatedPlaylists": {"uploads": "UU"}},
            }
            return httpx.Response(200, json={"items": [item]})
        if name == "playlistItems":
            items = [{"contentDetails": {"videoId": v["id"]}} for v in self.videos]
            return httpx.Response(200, json={"items": items})
        if request.url.path.endswith("/thumbnails/set"):
            kind = request.headers["content-type"]
            self.covers.append((request.url.params["videoId"], kind, request.content))
            return httpx.Response(200, json={})
        if name == "videos" and request.method == "PUT":
            self.updates.append(json.loads(request.content))
            return httpx.Response(200, json={})
        if name == "videos":
            wanted = request.url.params["id"].split(",")
            return httpx.Response(
                200, json={"items": [v for v in self.videos if v["id"] in wanted]}
            )
        if name == "commentThreads":
            return httpx.Response(200, json={"items": self.threads})
        if name == "comments":
            body = json.loads(request.content)["snippet"]
            self.replies.append((body["parentId"], body["textOriginal"]))
            return httpx.Response(200, json={"id": "r"})
        return httpx.Response(404, json={})
