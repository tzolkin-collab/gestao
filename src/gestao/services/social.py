"""O motor dos apps YouTube e Instagram: lê, prepara, espera o sim e envia.

O que protege a conta e quem comenta:

- nada sai sem a pessoa: ou ela aprova a resposta, ou ligou “responder sozinha” na regra, com
  os textos à vista. Publicação da agenda sempre passa por aprovação;
- cada comentário vira uma linha só, e o que vai sair é marcado antes de sair. Se o app cair no
  meio, ou a rede não confirmar, a linha fica “confira”: repetir mandaria duas vezes;
- regra não responde a comentário de antes de ser ligada, nem duas vezes à mesma pessoa no
  mesmo vídeo;
- nome e texto de quem comentou somem depois de 90 dias.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from gestao.config import Settings
from gestao.integrations.instagram import Instagram
from gestao.integrations.social import AUTH, RETRY, UNSURE, Account, SocialError
from gestao.integrations.youtube import YouTube
from gestao.models import Credential, SocialComment, SocialMedia, SocialPost, SocialRule
from gestao.services import app_keys, social_store
from gestao.services.social_store import kind

log = logging.getLogger("gestao.social")

NETWORKS = {"youtube": "YouTube", "instagram": "Instagram"}
EVERY = 180  # segundos entre leituras
_NUMBERS_EVERY = 6 * 3600  # retenção e visualizações por post custam um pedido cada
_DM_DAYS, _WINDOW = timedelta(days=7), timedelta(hours=24)
_LATE = timedelta(hours=6)
_WAIT_DAYS = timedelta(days=30)
_KEEP_DAYS = timedelta(days=90)
_TRIES = 8
_HISTORY = 40

_locks: dict[str, threading.Lock] = {}  # um por conta
Notify = Callable[[str, str, str], None]  # título, texto, endereço


class SocialProblem(ValueError):
    """O pedido da tela não vale; a mensagem diz por quê."""


def _lock(network: str) -> threading.Lock:
    return _locks.setdefault(network, threading.Lock())


def title(session: Session, network: str) -> str:
    """O nome da rede e, com mais de uma conta, de qual delas se fala."""
    name = NETWORKS[kind(network)]
    if len(social_store.slots(session, kind(network))) < 2:
        return name
    account = social_store.state(session, network).get("account") or {}
    return f"{name} ({account.get('name') or social_store.number(network)})"


def _utc(when: datetime | None) -> datetime | None:
    """O SQLite devolve sem fuso o que gravamos em UTC."""
    return when.replace(tzinfo=UTC) if when and when.tzinfo is None else when


def plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in folded if not unicodedata.combining(c))


def words_of(text: str) -> list[str]:
    return [w for part in re.split(r"[,;\n]", text) if (w := plain(part).strip())]


def says(text: str, words: list[str]) -> bool:
    """A palavra inteira: “atom” não casa com “atomico”."""
    found = plain(text)
    return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", found) for word in words)


def handle(text: str) -> str:
    """O Instagram que a pessoa escreveu: “@ana.silva” ou o link do perfil."""
    found = re.search(r"instagram\.com/([A-Za-z0-9._]{1,30})", text) or re.search(
        r"(?<![\w.])@([A-Za-z0-9._]{1,30})", text
    )
    return found[1].strip(".") if found else ""


# -- conexão -----------------------------------------------------------------------------


def youtube_keys(session: Session, settings: Settings) -> tuple[str, str] | None:
    """As chaves coladas para este app ou, sem elas, as do Google que o gestão já usa."""
    own = app_keys.values(session, "youtube")
    if own.get("client_id") and own.get("client_secret"):
        return own["client_id"], own["client_secret"]
    if settings.google_client_id and settings.google_client_secret:
        return settings.google_client_id, settings.google_client_secret.get_secret_value()
    return None


def client_for(session: Session, settings: Settings, network: str) -> Any | None:
    state = social_store.state(session, network)
    if kind(network) == "youtube":
        keys = youtube_keys(session, settings)
        return YouTube(*keys, state["tokens"]) if keys and state.get("tokens") else None
    pasted = app_keys.values(session, network).get("token")
    if not pasted:
        return None
    if state.get("pasted") != pasted:  # token novo: a contagem dos 60 dias recomeça
        now = time.time()
        tokens = {"access_token": pasted, "renewed_at": now, "expires_at": now + 60 * 86400}
        state = {**state, "pasted": pasted, "tokens": tokens, "error": "", "lost": False}
        social_store.keep(session, network, state)
    return Instagram(state["tokens"])


def connected(session: Session, network: str) -> bool:
    if kind(network) == "youtube":
        return bool(social_store.state(session, network).get("tokens"))
    return bool(app_keys.values(session, network).get("token"))


def accounts(session: Session, network: str) -> list[dict[str, Any]]:
    """As contas desta rede, para escolher na tela e para a IA saber quais existem."""
    out = []
    for code in social_store.slots(session, network):
        state = social_store.state(session, code)
        account = state.get("account") or {}
        out.append(
            {
                "code": code,
                "number": social_store.number(code),
                "name": account.get("name") or f"Conta {social_store.number(code)}",
                "photo": account.get("photo") or "",
                "on": connected(session, code),
                "error": bool(state.get("error")),
                "waiting": pending(session, code),
            }
        )
    return out


def _keep_account(account: Account) -> dict[str, Any]:
    names = ("id", "name", "url", "photo", "followers", "extra")
    return {name: getattr(account, name) for name in names}


def _home(session: Session, network: str, account: Account, token: str = "") -> str | None:
    """Onde esta conta já mora: pelo id ou, antes da primeira leitura, pelo mesmo token."""
    if code := social_store.slot_of(session, network, account.id):
        return code
    for code in social_store.slots(session, network) if token else ():
        unread = not social_store.state(session, code).get("account")
        if unread and app_keys.values(session, code).get("token") == token:
            return code
    return None


def welcome(session: Session, network: str, account: Account, access: dict[str, Any]) -> str:
    """Guarda o acesso na conta certa: a que já existe com este id ou uma nova."""
    code = _home(session, network, account, access.get("pasted", ""))
    if code is None:
        code = social_store.new_slot(session, network)
    state = social_store.state(session, code)
    state |= {**access, "account": _keep_account(account), "error": "", "lost": False}
    social_store.keep(session, code, state)
    return code


def add_instagram(session: Session, token: str, transport: Any = None) -> tuple[str, str, bool]:
    """Liga uma conta pelo token colado. Devolve o código, o nome e se ela é nova."""
    token = token.strip()
    if not token or len(token) > 4000 or any(ord(c) < 33 for c in token):
        raise SocialProblem("Cole o token inteiro, sem espaços.")
    now = time.time()
    tokens = {"access_token": token, "renewed_at": now, "expires_at": now + 60 * 86400}
    client = Instagram(tokens, transport) if transport else Instagram(tokens)
    try:
        account = client.account()
    except SocialError as error:
        raise SocialProblem(str(error)) from None
    finally:
        client.close()
    new = _home(session, "instagram", account, token) is None
    code = welcome(session, "instagram", account, {"tokens": tokens, "pasted": token})
    session.merge(Credential(provider=f"app:{code}", data={"token": token}))
    session.commit()
    return code, account.name, new


def remove(session: Session, settings: Settings, network: str) -> None:
    """Tira a conta com as regras, os comentários e a agenda dela."""
    if not _lock(network).acquire(timeout=5):
        raise SocialProblem("Estou lendo esta conta agora. Tente de novo em um minuto.")
    try:
        for post in session.scalars(select(SocialPost).where(SocialPost.network == network)):
            if post.state == "sending":
                raise SocialProblem("Há uma publicação sendo enviada agora. Espere terminar.")
            if kind(network) == "youtube" and post.media:
                (media_folder(settings) / Path(post.media).name).unlink(missing_ok=True)
        social_store.wipe(session, network)
        session.commit()
    finally:
        _lock(network).release()


# -- leitura -----------------------------------------------------------------------------


def _account(state: dict[str, Any]) -> Account:
    return Account(**state["account"])


def _read(
    session: Session, client: Any, network: str, state: dict, now: datetime, notify: Notify
) -> None:
    account = client.account()
    today = now.astimezone().date().isoformat()
    before = (state.get("account") or {}).get("id")
    if before and before != account.id:  # colaram o token de outra conta no lugar
        social_store.forget_readings(session, network)
        for name in ("followers", "numbers_at", "week_told"):
            state.pop(name, None)
        state.pop("stats", None)
    state["account"] = _keep_account(account)
    if account.followers is not None:
        past = {**state.get("followers", {}), today: account.followers}
        state["followers"] = dict(sorted(past.items())[-_HISTORY:])
    media = client.media(account)
    numbers = now.timestamp() - state.get("numbers_at", 0) >= _NUMBERS_EVERY
    numbers = numbers or (kind(network) == "youtube" and "stats" not in state)
    retention: dict[str, float] = {}
    if numbers and kind(network) == "youtube":
        try:
            state["stats"] = client.numbers(now.astimezone().date())
            retention = {key: row[2] for key, row in state["stats"]["videos"].items()}
        except SocialError as error:  # a Analytics é outra API: sem ela, o resto funciona
            if error.kind == AUTH:
                raise
            state["note"] = str(error)
            state.setdefault("stats", {})
        else:
            state["note"] = ""
    rows = {
        m.id: m for m in session.scalars(select(SocialMedia).where(SocialMedia.network == network))
    }
    for item in media:
        row = rows.get(item.id)
        if row is None:
            row = SocialMedia(network=network, id=item.id, history={})
            session.add(row)
        for name in (
            "title",
            "url",
            "thumb",
            "kind",
            "privacy",
            "published_at",
            "likes",
            "comments",
        ):
            setattr(row, name, getattr(item, name))
        views = item.views
        if kind(network) == "instagram" and numbers:
            views = client.views(item.id)
        if views is not None:
            row.views = views
            row.history = dict(sorted({**row.history, today: views}.items())[-_HISTORY:])
        row.retention = retention.get(item.id, row.retention)
        row.seen_at = now
    if numbers:
        state["numbers_at"] = now.timestamp()
    social_store.keep(session, network, state)
    _read_comments(session, client, network, account, notify)


def _hear_back(session: Session, network: str, read: list, notify: Notify) -> None:
    """YouTube: guarda o que a pessoa respondeu à nossa resposta e avisa se veio o Instagram."""
    back = {item.id: item.back[:300] for item in read if item.back}
    if not back:
        return
    rows = session.scalars(
        select(SocialComment).where(
            SocialComment.network == network,
            SocialComment.external_id.in_(back),
            SocialComment.state == "done",
            SocialComment.text != "",
        )
    ).all()
    new = []
    for row in rows:
        said, had = back[row.external_id], handle(row.last_message)
        row.last_message = said
        if (name := handle(said)) and name != had:
            new.append(f"{row.author} é @{name}")
    session.commit()
    if new:
        many = "Um Instagram novo" if len(new) == 1 else f"{len(new)} Instagrams novos"
        text = "; ".join(new[:5])
        notify(f"{many} para chamar", text, _page(network, "comentarios") + "&ver=instagram")


def _faces(session: Session, network: str, read: list) -> None:
    """A foto de quem comentou antes de o app guardar fotos."""
    photos = {item.id: item.photo for item in read if item.photo}
    asked = select(SocialComment).where(
        SocialComment.network == network,
        SocialComment.external_id.in_(photos),
        func.coalesce(SocialComment.photo, "") == "",
        SocialComment.text != "",
    )
    for row in session.scalars(asked):
        row.photo = photos[row.external_id]


def _read_comments(
    session: Session, client: Any, network: str, account: Account, notify: Notify
) -> None:
    known = set(
        session.scalars(select(SocialComment.external_id).where(SocialComment.network == network))
    )
    read = []
    if kind(network) == "youtube":
        read = client.comments(account, known)
        _hear_back(session, network, read, notify)
        _faces(session, network, read)
    else:
        rows = session.scalars(select(SocialMedia).where(SocialMedia.network == network)).all()
        for row in rows:
            if row.comments == row.comments_read:
                continue
            read += client.comments(account, row.id, known)
            row.comments_read = row.comments
    for item in read:
        if item.id in known or item.mine:
            continue
        known.add(item.id)
        session.add(
            SocialComment(
                network=network,
                external_id=item.id,
                media_id=item.media_id,
                author=item.author[:120],
                photo=item.photo,
                text=item.text,
                at=item.at,
                state="ignored" if item.answered else "new",
                sent=[],
            )
        )
    session.commit()


# -- regras ------------------------------------------------------------------------------


def fill(text: str, comment: SocialComment) -> str:
    return text.replace("{nome}", comment.author).replace("{video}", comment.media_id)


def _match(session: Session, network: str, now: datetime) -> int:
    """Casa os comentários novos com as regras ligadas. Devolve quantos esperam um sim."""
    rules = session.scalars(
        select(SocialRule)
        .where(SocialRule.network == network, SocialRule.active)
        .order_by(SocialRule.id)
    ).all()
    if not rules:
        return 0
    fresh = session.scalars(
        select(SocialComment)
        .where(
            SocialComment.network == network,
            SocialComment.state == "new",
            SocialComment.rule_id.is_(None),
            SocialComment.at >= min(_utc(r.since) or now for r in rules),
        )
        .order_by(SocialComment.at)
    ).all()
    waiting = 0
    for comment in fresh:
        rule = next(
            (
                r
                for r in rules
                if _utc(comment.at) >= (_utc(r.since) or now)
                and says(comment.text, words_of(r.words))
            ),
            None,
        )
        if rule is None:
            continue
        comment.rule_id = rule.id
        again = comment.author and session.scalar(
            select(func.count())
            .select_from(SocialComment)
            .where(
                SocialComment.network == network,
                SocialComment.media_id == comment.media_id,
                SocialComment.author == comment.author,
                SocialComment.rule_id == rule.id,
                SocialComment.id != comment.id,
                SocialComment.state != "ignored",
            )
        )
        if again:
            comment.state, comment.error = "ignored", "Esta pessoa já foi atendida neste vídeo."
        else:
            comment.dm_text, comment.public_text = (
                fill(rule.dm_text, comment),
                fill(rule.public_text, comment),
            )
            comment.state = "queued" if rule.auto else "pending"
            waiting += not rule.auto
        session.flush()
    session.commit()
    return waiting


# -- envio -------------------------------------------------------------------------------


def _later(comment: SocialComment, error: SocialError, now: datetime) -> None:
    comment.tries += 1
    comment.error = str(error)
    if comment.tries >= _TRIES:
        comment.state = "failed"
        return
    comment.state = "queued"
    comment.next_try = now + timedelta(minutes=min(2**comment.tries, 360))


def _deliver(
    session: Session, client: Any, account: Account, comment: SocialComment, now: datetime
) -> None:
    """Manda o que falta deste comentário: a mensagem privada e a resposta pública."""
    rule = session.get(SocialRule, comment.rule_id) if comment.rule_id else None
    follow = bool(rule and rule.ask_follow and comment.dm_text)
    steps = [("dm", comment.dm_text)] if kind(comment.network) == "instagram" else []
    steps.append(("public", comment.public_text))
    comment.error = ""
    for step, text in steps:
        if not text or step in comment.sent:
            continue
        if step == "dm" and now - _utc(comment.at) > _DM_DAYS:
            comment.state, comment.error = "expired", "Passaram os 7 dias que o Instagram dá."
            session.commit()
            return
        comment.state = "sending"
        session.commit()
        try:
            if step == "dm":
                comment.person_id = client.private_reply(account, comment.external_id, text)
            else:
                client.reply(comment.external_id, text)
        except SocialError as error:
            if error.kind == AUTH:
                comment.state = "queued"
                session.commit()
                raise
            if error.kind == RETRY:
                _later(comment, error, now)
                session.commit()
                return
            comment.error = str(error)
            if step == "public" and "dm" in comment.sent:
                break  # a pessoa já recebeu a mensagem: a conversa segue sem a resposta pública
            comment.state = "unsure" if error.kind == UNSURE else "failed"
            session.commit()
            return
        comment.sent = [*comment.sent, step]
        comment.sent_at = now
        session.commit()
    comment.state = "waiting" if follow and comment.person_id else "done"
    comment.next_try = None
    session.commit()


def _queue(session: Session, client: Any, account: Account, network: str, now: datetime) -> None:
    due = session.scalars(
        select(SocialComment)
        .where(SocialComment.network == network, SocialComment.state == "queued")
        .order_by(SocialComment.at)
        .limit(40)
    ).all()
    for comment in due:
        if comment.next_try is None or _utc(comment.next_try) <= now:
            _deliver(session, client, account, comment, now)


def _follow_up(
    session: Session, client: Any, account: Account, network: str, now: datetime, pause: float
) -> None:
    """Quem recebeu a mensagem e respondeu: segue a conta, recebe o link; não segue, lembrete."""
    waiting = session.scalars(
        select(SocialComment)
        .where(SocialComment.network == network, SocialComment.state == "waiting")
        .order_by(SocialComment.next_try.is_not(None), SocialComment.next_try)
        .limit(20)
    ).all()
    for comment in waiting:
        rule = session.get(SocialRule, comment.rule_id) if comment.rule_id else None
        if rule is None or now - (_utc(comment.sent_at) or now) > _WAIT_DAYS:
            comment.state = "expired"
            session.commit()
            continue
        comment.next_try = now
        try:
            said = client.last_from(account, comment.person_id)
        except SocialError as error:
            if error.kind == AUTH:
                raise
            comment.error = str(error)
            session.commit()
            continue
        finally:
            time.sleep(pause)  # a Meta aceita duas leituras de conversa por segundo
        if said is None or said[0] == comment.last_message:
            session.commit()
            continue
        before, (message, text, at) = comment.last_message, said
        comment.last_message, comment.error = message, ""
        if not says(text, [*words_of(rule.reply_words), *words_of(rule.remind_button)]):
            session.commit()  # é conversa de verdade: quem responde é a pessoa
            continue
        if now - at > _WINDOW:
            comment.error = "Respondeu há mais de 24 horas: o Instagram não deixa mais mandar."
            session.commit()
            continue
        session.commit()  # marcado antes de mandar: uma queda aqui não manda duas vezes
        try:
            if client.follows(comment.person_id):
                client.message(account, comment.person_id, fill(rule.link_text, comment))
                comment.sent, comment.state = [*comment.sent, "link"], "done"
            else:
                client.message(account, comment.person_id, rule.remind_text, rule.remind_button)
        except SocialError as error:
            comment.error = str(error)
            if error.kind in (AUTH, RETRY):
                comment.last_message = before
            else:
                comment.state = "unsure" if error.kind == UNSURE else "failed"
            session.commit()
            if error.kind == AUTH:
                raise
            continue
        session.commit()


# -- agenda ------------------------------------------------------------------------------


def media_folder(settings: Settings) -> Path:
    return settings.media_dir / "redes"


def _publish(
    session: Session,
    settings: Settings,
    client: Any,
    account: Account,
    post: SocialPost,
    now: datetime,
) -> None:
    at = _utc(post.publish_at)
    if at and now - at > _LATE:
        post.state = "late"
        post.error = "O PC estava desligado na hora. Escolha outra hora e aprove de novo."
        session.commit()
        return
    if kind(post.network) == "youtube":
        file = media_folder(settings) / Path(post.media).name
        if not file.is_file():
            raise SocialError("O arquivo do vídeo não está mais no computador.")
        future = at if at and at > now + timedelta(minutes=2) else None
        options = {**post.options, **({"privacy": "public"} if at else {})}
        post.state = "sending"
        session.commit()
        post.external_id = client.upload(file, post.title, post.text, future, options)
        post.url = f"https://www.youtube.com/watch?v={post.external_id}"
        post.state = "scheduled" if future else "done"
        session.commit()
        file.unlink(missing_ok=True)
        return
    if at and at - now > timedelta(minutes=10):
        return
    container = post.options.get("container")
    if not container:
        container = client.prepare(account, post.media, post.text, post.options)
        post.options = {**post.options, "container": container}
        session.commit()
    if not client.ready(container) or (at and at > now):
        return
    post.state = "sending"
    session.commit()
    post.external_id, post.url = client.publish(account, container)
    post.state = "done"
    session.commit()


def _agenda(
    session: Session, settings: Settings, client: Any, account: Account, network: str,
    now: datetime, notify: Notify,
) -> None:  # fmt: skip
    posts = session.scalars(
        select(SocialPost)
        .where(SocialPost.network == network, SocialPost.state.in_(("approved", "scheduled")))
        .order_by(SocialPost.publish_at)
    ).all()
    for post in posts:
        if post.state == "scheduled":
            if _utc(post.publish_at) <= now:
                post.state = "done"
                session.commit()
            continue
        try:
            _publish(session, settings, client, account, post, now)
            if post.state == "late":
                notify(
                    f"{title(session, network)}: publicação atrasada",
                    _name(post),
                    _page(network, "agenda"),
                )
        except SocialError as error:
            post.error = str(error)
            if error.kind in (AUTH, RETRY):
                post.state = "approved"
            else:
                post.state = "unsure" if error.kind == UNSURE else "failed"
                post.options = {k: v for k, v in post.options.items() if k != "container"}
                notify(
                    f"{title(session, network)}: não publiquei",
                    f"{_name(post)}. {error}",
                    _page(network, "agenda"),
                )
            session.commit()
            if error.kind == AUTH:
                raise


def _name(post: SocialPost) -> str:
    return (post.title or post.text).strip().split("\n")[0][:80] or "Sem título"


def _page(network: str, tab: str = "") -> str:
    asked = [f"conta={social_store.number(network)}"] if ":" in network else []
    asked += [f"aba={tab}"] if tab else []
    return f"/pagina/{kind(network)}" + ("?" + "&".join(asked) if asked else "")


# -- a volta completa --------------------------------------------------------------------


def _nothing(_title: str, _text: str, _url: str) -> None:
    return None


def _interrupted(session: Session, network: str) -> None:
    """O que ficou “enviando” quando o app fechou: pode ter ido, então não repete sozinho."""
    why = "O app fechou durante o envio. Confira na rede antes de mandar de novo."
    for model in (SocialComment, SocialPost):
        session.execute(
            update(model)
            .where(model.network == network, model.state == "sending")
            .values(state="unsure", error=why)
            .execution_options(synchronize_session=False)
        )
    session.commit()


def _forget_people(session: Session, network: str, now: datetime) -> None:
    session.execute(
        update(SocialComment)
        .where(
            SocialComment.network == network,
            SocialComment.at < now - _KEEP_DAYS,
            SocialComment.author != "",
        )
        .values(
            author="",
            photo="",
            text="",
            person_id="",
            dm_text="",
            public_text="",
            last_message="",
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()


def sync(
    session: Session,
    settings: Settings,
    network: str,
    notify: Notify = _nothing,
    client: Any = None,
    now: datetime | None = None,
    pause: float = 0.5,
    wait: float = 0,
) -> str:
    """Uma volta inteira da rede. Devolve o que dizer à pessoa."""
    lock, name = _lock(network), title(session, network)
    if not lock.acquire(timeout=wait):
        return "Já estou lendo. Os números aparecem em seguida."
    try:
        client = client or client_for(session, settings, network)
        if client is None:
            return f"Conecte o {name} primeiro."
        now = now or datetime.now(UTC)
        state = social_store.state(session, network)
        try:
            _interrupted(session, network)
            _renew(session, client, network, state, now, notify)
            _read(session, client, network, state, now, notify)
            waiting = _match(session, network, now)
            account = _account(state)
            _queue(session, client, account, network, now)
            if kind(network) == "instagram":
                _follow_up(session, client, account, network, now, pause)
            _agenda(session, settings, client, account, network, now, notify)
        except SocialError as error:
            session.rollback()
            state = {**social_store.state(session, network), "error": str(error)}
            if error.kind == AUTH and not state.get("lost"):
                state["lost"] = True
                notify(f"{name} desconectado", str(error), _page(network))
            social_store.keep(session, network, state)
            return str(error)
        finally:
            client.close()
        state |= {"error": "", "lost": False, "synced_at": now.timestamp()}
        if waiting:
            many = "resposta espera" if waiting == 1 else "respostas esperam"
            notify(name, f"{waiting} {many} o seu sim.", _page(network, "comentarios"))
        _weekly(session, network, state, now, notify)
        social_store.keep(session, network, state)
        _forget_people(session, network, now)
        return f"{name} atualizado."
    finally:
        lock.release()


def _renew(
    session: Session, client: Any, network: str, state: dict, now: datetime, notify: Notify
) -> None:
    try:
        if client.fresh(now.timestamp()):
            state["tokens"] = client.tokens
            state["renew_error"] = ""
            social_store.keep(session, network, state)
    except SocialError as error:
        # No Instagram o token antigo segue valendo: avisa uma vez por dia e continua.
        if kind(network) != "instagram" or error.kind == AUTH:
            raise
        day = now.date().isoformat()
        if state.get("renew_told") != day:
            left = int((state["tokens"].get("expires_at", 0) - now.timestamp()) // 86400)
            notify(
                f"{title(session, network)}: não renovei o acesso",
                f"{error} Vou tentar de novo. Ele ainda vale {max(left, 0)} dias.",
                _page(network),
            )
        state |= {"renew_told": day, "renew_error": str(error)}
        social_store.keep(session, network, state)


# -- relatório ---------------------------------------------------------------------------


def _growth(history: dict[str, int], today: date, born: datetime | None = None) -> int | None:
    """Quanto cresceu em 7 dias. Sem uma semana de leituras, conta desde a primeira."""
    if not history:
        return None
    start = (today - timedelta(days=7)).isoformat()
    before = [day for day in history if day <= start]
    latest = history[max(history)]
    if before:
        return latest - history[max(before)]
    if born and born.astimezone().date().isoformat() > start:
        return latest
    return latest - history[min(history)] if len(history) > 1 else None


def report(session: Session, network: str, now: datetime | None = None) -> dict[str, Any]:
    """A semana, por vídeo e no total. Tudo do que já está guardado: abre sem internet."""
    now = now or datetime.now(UTC)
    today, week = now.astimezone().date(), now - timedelta(days=7)
    state = social_store.state(session, network)
    funnel: dict[str, dict[str, int]] = {}
    totals = {"comments": 0, "answered": 0, "links": 0}
    for comment in session.scalars(select(SocialComment).where(SocialComment.network == network)):
        line = funnel.setdefault(comment.media_id, {"asked": 0, "answered": 0, "links": 0})
        answered = bool(comment.sent)
        line["asked"] += comment.rule_id is not None
        line["answered"] += answered
        line["links"] += "link" in comment.sent
        if _utc(comment.at) >= week:
            totals["comments"] += 1
            totals["answered"] += answered
            totals["links"] += "link" in comment.sent
    rows = []
    for media in session.scalars(select(SocialMedia).where(SocialMedia.network == network)):
        born = _utc(media.published_at)
        rows.append(
            {
                "media": media,
                "at": born,
                "week": _growth(media.history or {}, today, born),
                **(funnel.get(media.id) or {"asked": 0, "answered": 0, "links": 0}),
            }
        )
    rows.sort(key=lambda r: r["at"] or datetime.min.replace(tzinfo=UTC), reverse=True)
    grown = [r["week"] for r in rows if r["week"] is not None]
    views = sum(grown) if grown else None
    followers = _growth(state.get("followers", {}), today)
    per = round(followers * 1000 / views, 1) if followers is not None and views else None
    return {"rows": rows, "views": views, "followers": followers, "per_thousand": per, **totals}


def _weekly(session: Session, network: str, state: dict, now: datetime, notify: Notify) -> None:
    """Segunda de manhã, a semana num aviso."""
    local = now.astimezone()
    week = "{}-{}".format(*local.isocalendar()[:2])
    if local.weekday() != 0 or local.hour < 9 or state.get("week_told") == week:
        return
    state["week_told"] = week
    found = report(session, network, now)
    if found["views"] is None:
        return
    text = f"{found['views']} visualizações, {found['comments']} comentários, "
    text += f"{found['answered']} respondidos."
    notify(f"{title(session, network)}: sua semana", text, _page(network))


# -- o que a tela muda -------------------------------------------------------------------


def _said(data: dict[str, Any], name: str, limit: int, label: str) -> str:
    text = str(data.get(name) or "").strip()
    if len(text) > limit:
        raise SocialProblem(f"{label} passa de {limit} letras.")
    return text


def save_rule(
    session: Session, network: str, data: dict[str, Any], rule: SocialRule | None = None
) -> SocialRule:
    given = {
        "name": _said(data, "name", 80, "O nome"),
        "words": _said(data, "words", 300, "A lista de palavras"),
        "public_text": _said(data, "public_text", 1000, "A resposta pública"),
        "auto": bool(data.get("auto")),
    }
    words = words_of(given["words"])
    if not words:
        raise SocialProblem("Diga a palavra que a pessoa comenta.")
    if kind(network) == "instagram":
        given |= {
            "dm_text": _said(data, "dm_text", 900, "A mensagem privada"),
            "ask_follow": bool(data.get("ask_follow")),
            "reply_words": _said(data, "reply_words", 200, "A palavra da resposta"),
            "link_text": _said(data, "link_text", 900, "A mensagem com o link"),
            "remind_text": _said(data, "remind_text", 900, "O lembrete"),
            "remind_button": _said(data, "remind_button", 20, "O botão"),
        }
        if given["ask_follow"]:
            for field, label in (
                ("dm_text", "a mensagem privada"),
                ("reply_words", "a palavra que a pessoa responde"),
                ("link_text", "a mensagem com o link"),
                ("remind_text", "o lembrete"),
                ("remind_button", "o botão do lembrete"),
            ):
                if not given[field]:
                    raise SocialProblem(f"Falta {label}.")
    if not given["public_text"] and not given.get("dm_text"):
        raise SocialProblem("Escreva o que responder.")
    if says(given["public_text"], words):
        raise SocialProblem(
            "A resposta pública não pode ter a palavra da regra: a conta responderia a si mesma."
        )
    if rule is None:
        rule = SocialRule(network=network, active=False)
        session.add(rule)
    given["name"] = given["name"] or f"Quem comenta “{given['words'].split(',')[0].strip()}”"
    for name, value in given.items():
        setattr(rule, name, value)
    if rule.id:  # o que ainda espera o sim sai com o texto novo, não com o de antes
        waiting = select(SocialComment).where(
            SocialComment.rule_id == rule.id, SocialComment.state == "pending"
        )
        for comment in session.scalars(waiting):
            comment.dm_text = fill(rule.dm_text, comment)
            comment.public_text = fill(rule.public_text, comment)
    session.commit()
    return rule


def switch_rule(session: Session, rule: SocialRule, on: bool, now: datetime | None = None) -> None:
    if on and not rule.active:
        rule.since = now or datetime.now(UTC)
    rule.active = on
    session.commit()


def decide(
    session: Session, settings: Settings, comment: SocialComment, data: dict[str, Any]
) -> str:
    """Aprovar (com o texto como ficou), responder à mão ou deixar para lá."""
    if data.get("ignore"):
        if comment.state in ("sending", "waiting", "done"):
            raise SocialProblem("Este comentário já foi respondido.")
        comment.state = "ignored"
        session.commit()
        return "Deixado para lá."
    if comment.state not in ("new", "pending", "failed", "unsure", "ignored", "expired"):
        raise SocialProblem("Este comentário já está sendo respondido.")
    _approve(comment, data)
    session.commit()
    return send_now(session, settings, comment)


def approve_many(session: Session, network: str, items: Any) -> int:
    """Aprova as respostas preparadas que estavam na tela, com o texto que a pessoa viu.
    Uma com problema para todas: nada sai pela metade. Quem manda é a volta seguinte."""
    asked = {
        i["id"]: i
        for i in (items if isinstance(items, list) else [])
        if isinstance(i, dict) and isinstance(i.get("id"), int)
    }
    rows = session.scalars(
        select(SocialComment).where(
            SocialComment.network == network,
            SocialComment.id.in_(asked),
            SocialComment.state == "pending",
        )
    ).all()
    if not rows:
        raise SocialProblem("Nada esperando o seu sim. Recarregue a página.")
    try:
        for row in rows:
            _approve(row, asked[row.id])
    except SocialProblem:
        session.rollback()
        raise
    session.commit()
    return len(rows)


def _approve(comment: SocialComment, data: dict[str, Any]) -> None:
    if "dm" not in comment.sent:
        comment.dm_text = (
            _said(data, "dm_text", 900, "A mensagem privada")
            if kind(comment.network) == "instagram"
            else ""
        )
    if "public" not in comment.sent:
        comment.public_text = _said(data, "public_text", 1000, "A resposta pública")
    if not comment.dm_text and not comment.public_text:
        raise SocialProblem("Escreva a resposta.")
    comment.state, comment.tries, comment.next_try, comment.error = "queued", 0, None, ""


def send_now(
    session: Session, settings: Settings, comment: SocialComment, client: Any = None
) -> str:
    """Manda na hora, se a rede não está ocupada; se está, vai na próxima volta."""
    lock = _lock(comment.network)
    if not lock.acquire(timeout=2):
        return "Aprovado. Vai sair em seguida."
    try:
        client = client or client_for(session, settings, comment.network)
        state = social_store.state(session, comment.network)
        if client is None or "account" not in state:
            return "Aprovado. Sai quando a conta estiver conectada."
        try:
            if client.fresh():
                state["tokens"] = client.tokens
                social_store.keep(session, comment.network, state)
            _deliver(session, client, _account(state), comment, datetime.now(UTC))
        except SocialError as error:
            return f"Aprovado, mas ainda não saiu: {error}"
        finally:
            client.close()
    finally:
        lock.release()
    if comment.state in ("done", "waiting"):
        return (
            "Respondido."
            if not comment.error
            else f"A mensagem foi, a resposta pública não: {comment.error}"
        )
    if comment.state == "queued":
        return f"Ainda não saiu, vou tentar de novo: {comment.error}"
    raise SocialProblem(comment.error or "Não consegui responder.")


def save_post(
    session: Session,
    settings: Settings,
    network: str,
    data: dict[str, Any],
    post: SocialPost | None = None,
) -> SocialPost:
    if post and post.state not in ("draft", "approved", "failed", "late", "unsure"):
        raise SocialProblem("Esta publicação já saiu daqui. Mude na própria rede.")
    text = _said(data, "text", 4900 if kind(network) == "youtube" else 2200, "O texto")
    media = str(data.get("media") or "").strip() or (post.media if post else "")
    options = {"synthetic": bool(data.get("synthetic"))}
    title = ""
    if kind(network) == "youtube":
        title = _said(data, "title", 100, "O título")
        if not title or re.search(r"[<>]", title + text):
            raise SocialProblem("Dê um título ao vídeo. Título e descrição não aceitam < nem >.")
        media = Path(media).name
        if not media or not (media_folder(settings) / media).is_file():
            raise SocialProblem("Escolha o arquivo do vídeo.")
        privacy = str(data.get("privacy") or "private")
        if privacy not in ("private", "unlisted", "public"):
            raise SocialProblem("Escolha quem pode ver.")
        if data.get("kids") not in ("sim", "nao"):
            raise SocialProblem("Diga se o vídeo é feito para crianças: o YouTube exige.")
        options |= {"privacy": privacy, "kids": data["kids"] == "sim"}
    else:
        if not re.fullmatch(r"https://[^\s]+", media):
            raise SocialProblem("Cole o endereço https da mídia.")
        form = str(data.get("kind") or "video")
        if form not in ("video", "imagem"):
            raise SocialProblem("Escolha vídeo ou imagem.")
        options["kind"] = form
    at = None
    if when := str(data.get("publish_at") or ""):
        try:
            at = datetime.fromisoformat(when).astimezone(UTC)  # a hora deste computador
        except ValueError:
            raise SocialProblem("A data não está certa.") from None
        if at < datetime.now(UTC) + timedelta(minutes=5):
            raise SocialProblem("Escolha uma hora pelo menos 5 minutos à frente.")
    if post is None:
        post = SocialPost(network=network)
        session.add(post)
    post.title, post.text, post.media, post.options, post.publish_at = (
        title,
        text,
        media,
        options,
        at,
    )
    post.state, post.error = "draft", ""  # mudou: precisa de outro sim
    session.commit()
    return post


def approve_post(session: Session, post: SocialPost) -> str:
    if post.state not in ("draft", "failed", "late", "unsure"):
        raise SocialProblem("Esta publicação já foi aprovada.")
    if post.publish_at and _utc(post.publish_at) < datetime.now(UTC):
        raise SocialProblem("A hora marcada já passou. Edite e escolha outra.")
    post.state, post.error = "approved", ""
    session.commit()
    if post.publish_at:
        return "Aprovado e agendado."
    return "Aprovado. Vai sair agora."


def drop_post(session: Session, settings: Settings, post: SocialPost) -> str:
    if post.state == "sending":
        raise SocialProblem("Está sendo enviada agora. Espere terminar.")
    if kind(post.network) == "youtube" and post.media:
        (media_folder(settings) / Path(post.media).name).unlink(missing_ok=True)
    session.delete(post)
    session.commit()
    return "Tirada da agenda."


def pending(session: Session, network: str) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(SocialComment)
            .where(SocialComment.network == network, SocialComment.state == "pending")
        )
        or 0
    )
