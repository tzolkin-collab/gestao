"""As portas de webhook: a gestão avisa outros sistemas e recebe dados deles.

Saída: cada mudança do histórico (`changes`) que combina com a porta vira um POST assinado.
A porta lembra até onde já mandou; sem resposta, espera cada vez mais e, depois de vinte
falhas seguidas, pausa e mostra o motivo.

Entrada: o que chega vira um registro na base escolhida. O que não couber em nenhum campo
vai para as anotações, para nada se perder. De fora, quem recebe é a nuvem (`/w/<token>`),
que guarda até este PC buscar; ela só conhece o resumo do token.
"""

import hashlib
import hmac
import json
import logging
import secrets
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.i18n import ui
from gestao.models import Change, Credential, SyncState
from gestao.services import knowledge, writes
from gestao.services.my_ais import _at_home

log = logging.getLogger("gestao.webhooks")
PROVIDER = "webhooks"
OPS = ui({"create": "criado", "update": "alterado", "delete": "apagado"})
_MAX = 20
_BATCH = 50
_GIVE_UP = 20  # perto de onze horas tentando
_MAX_NOTES = 4000
MAX_BODY = 256 * 1024
_lock = threading.Lock()  # uma volta por vez: a mesma mudança não sai duas vezes
_in_lock = threading.Lock()  # nem o mesmo evento entra duas vezes
cloud_ready = False  # a nuvem já aceitou as portas de entrada deste PC


class HookError(ValueError):
    """Cadastro recusado, com a explicação para a tela."""


# -- cadastro ---------------------------------------------------------------------------


def items(session: Session, way: str = "") -> list[dict[str, Any]]:
    row = session.get(Credential, PROVIDER)
    found = [dict(i) for i in (row.data.get("items", []) if row else [])]
    return [i for i in found if not way or i["way"] == way]


def _write(session: Session, every: list[dict[str, Any]]) -> None:
    session.merge(Credential(provider=PROVIDER, data={"items": every}))


def _get(session: Session, key: str) -> dict[str, Any]:
    found = next((i for i in items(session) if i["id"] == key), None)
    if found is None:
        raise HookError("Esse webhook não existe mais.")
    return found


def _state(session: Session, key: str) -> dict[str, Any]:
    row = session.get(SyncState, f"webhook:{key}")
    return json.loads(row.value) if row and row.value else {}


def _remember(session: Session, key: str, state: dict[str, Any]) -> None:
    session.merge(SyncState(key=f"webhook:{key}", value=json.dumps(state, ensure_ascii=False)))


def add(session: Session, data: dict[str, Any], own_hosts: tuple[str, ...] = ()) -> dict[str, Any]:
    every = items(session)
    if len(every) >= _MAX:
        raise HookError(f"São no máximo {_MAX} webhooks. Apague um antes.")
    way = data.get("way")
    item: dict[str, Any] = {
        "id": secrets.token_hex(4),
        "way": way,
        "label": " ".join(str(data.get("label") or "").split())[:40],
    }
    if way == "saida":
        url = str(data.get("url") or "").strip()[:1000]
        parts = urlparse(url)
        host = parts.hostname or ""
        if parts.scheme not in ("http", "https") or not host:
            raise HookError("Cole o endereço inteiro, começando com https://.")
        if parts.scheme == "http" and not _at_home(host):
            raise HookError("Fora da sua rede, o endereço precisa começar com https://.")
        if parts.netloc in own_hosts:
            raise HookError("Esse endereço é do próprio gestão: ele avisaria a si mesmo sem parar.")
        chosen = [c for c in data.get("collections") or [] if c in COLLECTIONS]
        item |= {
            "url": url,
            "label": item["label"] or host[:40],
            "collections": chosen,
            "ops": [o for o in data.get("ops") or [] if o in OPS],
            "secret": secrets.token_urlsafe(24),
        }
        # Começa do agora: o histórico antigo não é despejado no outro sistema.
        _remember(session, item["id"], {"cursor": _last(session)})
    elif way == "entrada":
        collection = COLLECTIONS.get(str(data.get("collection") or ""))
        if collection is None:
            raise HookError("Escolha onde os dados entram.")
        item |= {
            "collection": collection.slug,
            "label": item["label"] or f"Entrada de {collection.label.lower()}",
            "map": _map(collection, str(data.get("map") or "")),
            "token": secrets.token_urlsafe(24),
        }
    else:
        raise HookError("Escolha se é de entrada ou de saída.")
    _write(session, [*every, item])
    return item


def forget(session: Session, key: str) -> str:
    found = _get(session, key)
    _write(session, [i for i in items(session) if i["id"] != key])
    for name in (f"webhook:{key}", f"webhook-corpo:{key}"):
        if row := session.get(SyncState, name):
            session.delete(row)
    return found["label"]


def resume(session: Session, key: str) -> str:
    """Religa uma porta pausada, do ponto em que ela parou."""
    found = _get(session, key)
    _remember(session, key, {"cursor": _state(session, key).get("cursor", _last(session))})
    return found["label"]


def public(session: Session, cloud: str, here: str) -> list[dict[str, Any]]:
    """Para a tela. O endereço de entrada e o segredo da assinatura são para a pessoa
    copiar, então vão inteiros."""
    shown = []
    for item in items(session):
        state = _state(session, item["id"])
        at = state.get("at")
        info = {**item, "state": state, "at": datetime.fromisoformat(at) if at else None}
        if item["way"] == "saida":
            info["host"] = urlparse(item["url"]).netloc
            names = [COLLECTIONS[c].label for c in item["collections"] if c in COLLECTIONS]
            info["what"] = ", ".join(names) or "Todas as bases"
            info["when"] = ", ".join(OPS[o] for o in item["ops"]) or "criado, alterado ou apagado"
        else:
            base = f"{cloud}/w" if cloud and cloud_ready else f"{here}/api/webhooks"
            info["address"] = f"{base}/{item['token']}"
            info["outside"] = bool(cloud and cloud_ready)
            base = COLLECTIONS.get(item["collection"])
            info["what"] = base.label if base else "uma lista que não está mais aqui"
            body = session.get(SyncState, f"webhook-corpo:{item['id']}")
            info["sample"] = body.value if body else ""
        shown.append(info)
    return shown


# -- saída ------------------------------------------------------------------------------


def _last(session: Session) -> int:
    return session.scalar(select(func.max(Change.seq))) or 0


def event_of(change: Change) -> dict[str, Any]:
    op = change.op if change.op in OPS else "update"
    at = change.created_at if change.created_at.tzinfo else change.created_at.replace(tzinfo=UTC)
    return {
        "evento": f"{change.entity}.{OPS[op]}",
        "base": change.entity,
        "id": change.entity_id,
        "quando": at.isoformat(),
        "autor": change.author or "pessoa",
        "numero": change.seq,
        "registro": change.payload,
    }


def _send(hook: dict[str, Any], event: dict[str, Any], client: httpx.Client) -> tuple[bool, str]:
    body = json.dumps(event, ensure_ascii=False, default=str).encode()
    sign = hmac.new(hook["secret"].encode(), body, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "gestao-webhook/1",
        "X-Gestao-Evento": event["evento"].encode("ascii", "ignore").decode(),
        "X-Gestao-Entrega": f"{hook['id']}-{event['numero']}",
        "X-Gestao-Assinatura": f"sha256={sign}",
    }
    try:
        response = client.post(hook["url"], content=body, headers=headers)
    except httpx.HTTPError as error:
        return False, f"sem resposta ({type(error).__name__})"
    ok = response.is_success
    return ok, f"respondeu {response.status_code}"


def _client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=False, transport=transport)


def _wants(hook: dict[str, Any], change: Change) -> bool:
    if change.entity not in COLLECTIONS:
        return False
    op = change.op if change.op in OPS else "update"
    return (not hook["collections"] or change.entity in hook["collections"]) and (
        not hook["ops"] or op in hook["ops"]
    )


def deliver(session: Session, client: httpx.Client | None = None) -> int:
    """Uma volta: manda o que cada porta ainda não mandou. Devolve quantos avisos saíram."""
    hooks = items(session, "saida")
    if not hooks:
        return 0
    sent, now = 0, datetime.now(UTC)
    with _lock, client or _client() as http:
        for hook in hooks:
            state = _state(session, hook["id"])
            if state.get("paused") or state.get("next", "") > now.isoformat():
                continue
            query = select(Change).where(Change.seq > state.get("cursor", 0))
            rows = list(session.scalars(query.order_by(Change.seq).limit(_BATCH)))
            if not rows:
                continue
            for change in rows:
                if _wants(hook, change):
                    ok, said = _send(hook, event_of(change), http)
                    state |= {"at": datetime.now(UTC).isoformat(), "ok": ok, "said": said}
                    if not ok:
                        fails = state.get("fails", 0) + 1
                        wait = timedelta(seconds=min(5 * 2**fails, 3600))
                        state |= {"fails": fails, "next": (now + wait).isoformat()}
                        state["paused"] = fails >= _GIVE_UP
                        log.warning("webhook %s: %s (falha %s)", hook["label"], said, fails)
                        break
                    sent += 1
                    state["count"] = state.get("count", 0) + 1
                    state.pop("next", None)
                    state["fails"] = 0
                state["cursor"] = change.seq
            # Apagada pela tela enquanto o aviso saía: o estado não volta sozinho.
            session.expire_all()
            if any(i["id"] == hook["id"] for i in items(session)):
                _remember(session, hook["id"], state)
            session.commit()
    return sent


def ping(session: Session, key: str, client: httpx.Client | None = None) -> tuple[bool, str]:
    """O botão Testar: um aviso de mentira, marcado como teste."""
    hook = _get(session, key)
    if hook["way"] != "saida":
        raise HookError("O teste daqui é só dos webhooks de saída.")
    event = {
        "evento": "teste",
        "base": "tarefas",
        "id": "teste",
        "quando": datetime.now(UTC).isoformat(),
        "autor": "teste",
        "numero": 0,
        "registro": {"title": "Teste do webhook"},
    }
    with client or _client() as http:
        ok, said = _send(hook, event, http)
    return ok, f"{hook['label']} {said}."


# -- entrada ----------------------------------------------------------------------------

# Como outros sistemas chamam os campos daqui (além do nome e do rótulo de cada um).
_ALIASES = {
    "subject": "title", "assunto": "title", "summary": "title",
    "nome": "title", "name": "title", "titulo": "title", "title": "title",
    "description": "notes", "descricao": "notes", "message": "notes", "mensagem": "notes",
    "body": "notes", "telefone": "phone", "celular": "phone", "whatsapp": "phone",
    "mail": "email", "valor": "amount_cents", "total": "amount_cents",
    "prazo": "due_on", "vencimento": "due_on", "due_date": "due_on",
}  # fmt: skip


def _known(collection: Collection, name: str) -> str | None:
    """O campo da base com esse nome, rótulo ou apelido."""
    plain = writes._plain(name)
    for prop in collection.properties:
        if prop.editable and plain in (prop.name, writes._plain(prop.label)):
            return prop.name
    alias = _ALIASES.get(plain)
    if alias == "title":
        return collection.title.name
    return alias if any(p.name == alias and p.editable for p in collection.properties) else None


def _map(collection: Collection, text: str) -> dict[str, str]:
    """As linhas "Campo = caminho.no.json" do cadastro."""
    out: dict[str, str] = {}
    for line in text.splitlines()[:40]:
        if not line.strip():
            continue
        field, found, path = line.partition("=")
        name = _known(collection, field)
        if not found or not path.strip():
            raise HookError(f"Escreva “{line.strip()[:60]}” como: Campo = caminho.no.json")
        if name is None:
            fields = writes.field_names(collection)
            raise HookError(f"Não há o campo “{field.strip()[:40]}”. Campos: {fields}.")
        out[name] = path.strip()[:200]
    return out


def flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    """{"cliente": {"nome": "Ana"}} vira {"cliente.nome": "Ana"}."""
    if isinstance(data, dict) and data:
        pairs = [(str(k), v) for k, v in data.items()]
    elif isinstance(data, list) and any(isinstance(v, dict | list) for v in data):
        pairs = [(str(n), v) for n, v in enumerate(data)]
    else:
        return {prefix or "valor": data}
    out: dict[str, Any] = {}
    for key, value in pairs:
        if len(out) > 300:
            break
        out |= flatten(value, f"{prefix}.{key}" if prefix else key)
    return out


def parse(body: str, content_type: str = "") -> dict[str, Any]:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        if "form" in content_type:
            return dict(parse_qsl(body, max_num_fields=300))
        return {"mensagem": body.strip()} if body.strip() else {}
    return data if isinstance(data, dict) else {"itens": data}


def _fields(
    session: Session, collection: Collection, hook: dict[str, Any], flat: dict[str, Any]
) -> dict[str, Any]:
    """Os campos do registro, conferidos um a um: valor que a base recusa fica de fora."""
    pairs = {name: path for name, path in hook.get("map", {}).items() if path in flat}
    for path in flat:
        name = _known(collection, path)
        if name and name not in pairs:
            pairs[name] = path
    fields: dict[str, Any] = {}
    used: set[str] = set()
    for name, path in pairs.items():
        value = flat[path]
        if name in ("notes", collection.title.name) and value is not None:
            value = str(value)
        try:
            writes.resolve(session, collection, {name: value})
        except (writes.WriteError, knowledge.KnowledgeError):
            continue
        fields[name] = value
        used.add(path)
    rest = [f"{k}: {v}" for k, v in flat.items() if k not in used and v not in (None, "", [], {})]
    if rest and any(p.name == "notes" for p in collection.properties):
        given = [str(fields["notes"])] if fields.get("notes") else []
        fields["notes"] = "\n".join([*given, *rest])[:_MAX_NOTES]
    return fields


def receive(
    session: Session, vault, hook: dict[str, Any], body: str, content_type: str = ""
) -> tuple[bool, str]:
    """Transforma o que chegou num registro. Devolve se deu e a frase para a tela."""
    collection = COLLECTIONS.get(hook["collection"])
    if collection is None:
        return False, "a lista deste webhook é de um pacote desligado ou removido"
    state = _state(session, hook["id"])
    author = f"webhook {hook['label']}"[:40]
    flat = flatten(parse(body, content_type))
    title = collection.title.name
    now = datetime.now()

    def attempt(fields: dict[str, Any]) -> str:
        record, _, _ = writes.create(session, vault, collection, fields, author)
        return f"criou “{getattr(record, title)}”"

    fields = _fields(session, collection, hook, flat)
    fields[title] = (
        str(fields.get(title) or "").strip()[:200] or f"{hook['label']} {now:%d/%m %H:%M}"
    )
    try:
        ok, said = True, attempt(fields)
    except writes.WriteError as error:
        session.rollback()
        if "Já existe" in str(error) and collection.slug == "contatos":
            ok, said = True, f"“{fields[title]}” já existia; não criei outro"
        else:
            # Título repetido ganha a hora; valor recusado na gravação vai para as notas.
            stamped = {title: f"{fields[title]} ({now:%d/%m %H:%M:%S})"}
            again = {**fields, **stamped}
            if "Já existe" not in str(error):
                lines = "\n".join(f"{k}: {v}" for k, v in flat.items())
                again = {title: fields[title], "notes": lines[:_MAX_NOTES]}
            try:
                ok, said = True, attempt(again)
            except writes.WriteError as final:
                session.rollback()
                ok, said = False, f"não deu para gravar: {str(final)[:200]}"
    count = state.get("count", 0) + int(ok)
    stamp = datetime.now(UTC).isoformat()
    _remember(session, hook["id"], {"count": count, "at": stamp, "ok": ok, "said": said})
    session.merge(SyncState(key=f"webhook-corpo:{hook['id']}", value=body[:1500]))
    session.commit()
    return ok, said


def by_token(session: Session, token: str) -> dict[str, Any] | None:
    wanted = token.encode()
    hooks = items(session, "entrada")
    return next((h for h in hooks if hmac.compare_digest(h["token"].encode(), wanted)), None)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_SEEN = "webhooks-vistos"
_TOLD = "webhooks-na-nuvem"


def cloud_matters(session: Session) -> bool:
    """Há porta de entrada, ou uma apagada que a nuvem ainda não soube."""
    told = session.get(SyncState, _TOLD)
    return bool(items(session, "entrada")) or bool(told and told.value)


def collect(session: Session, vault, remote) -> int:
    with _in_lock:
        return _collect(session, vault, remote)


def _collect(session: Session, vault, remote) -> int:
    """Busca na nuvem o que chegou de fora. O mesmo pedido leva a lista de portas que
    valem e confirma o que já virou registro (a nuvem só apaga depois disso)."""
    global cloud_ready
    hooks = {_digest(h["token"]): h for h in items(session, "entrada")}
    row = session.get(SyncState, _SEEN)
    seen: list[str] = json.loads(row.value) if row and row.value else []
    done = 0
    while True:
        page = remote.hooks_pull(sorted(hooks), seen)
        cloud_ready = True
        told = session.get(SyncState, _TOLD)
        if (told.value if told else "") != ",".join(sorted(hooks)):
            session.merge(SyncState(key=_TOLD, value=",".join(sorted(hooks))))
            session.commit()
        fresh = [e for e in page.get("events", []) if e["id"] not in seen]
        for event in fresh:
            if hook := hooks.get(event.get("key", "")):
                try:
                    receive(session, vault, hook, event["body"], event.get("content_type", ""))
                except Exception:  # um evento estranho não prende os que vêm atrás
                    log.exception("webhook %s: evento %s não entrou", hook["label"], event["id"])
                    session.rollback()
                done += 1
            seen = [*seen, event["id"]][-200:]
            session.merge(SyncState(key=_SEEN, value=json.dumps(seen)))
            session.commit()
        if not fresh:
            return done
