"""WhatsApp da central de comunicações: traz as mensagens da Evolution para o banco
do app, no formato que a tela lê, e liga cada conversa ao contato pelo telefone.

O formato das mensagens é o do Baileys (o mesmo que a Evolution guarda): o texto e a
mídia vêm embrulhados em `message`, às vezes dentro de `ephemeralMessage`,
`viewOnceMessage` ou `documentWithCaptionMessage`.
"""

from __future__ import annotations

import base64
import mimetypes
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from gestao.integrations.evolution import Evolution
from gestao.models import Contact
from gestao.models.whatsapp import WaChat, WaMessage
from gestao.services import contact_identity as identity

_WRAPPERS = (
    "ephemeralMessage",
    "viewOnceMessage",
    "viewOnceMessageV2",
    "viewOnceMessageV2Extension",
    "documentWithCaptionMessage",
    "editedMessage",
    "associatedChildMessage",  # cada foto de um álbum
    "lottieStickerMessage",
    "groupMentionedMessage",
    "botInvokeMessage",
)
_MEDIA = {
    "imageMessage": "image",
    "videoMessage": "video",
    "ptvMessage": "video",  # recado de vídeo redondo
    "audioMessage": "audio",
    "documentMessage": "document",
    "stickerMessage": "sticker",
}
# Mensagens que são texto dentro de um formato próprio: onde o texto está em cada uma.
_TEXTS = {
    "templateMessage": ("hydratedTemplate.hydratedContentText", "hydratedFourRowTemplate."
                        "hydratedContentText", "interactiveMessageTemplate.body.text"),
    "buttonsMessage": ("contentText",),
    "listMessage": ("description", "title"),
    "interactiveMessage": ("body.text", "header.title"),
    "buttonsResponseMessage": ("selectedDisplayText",),
    "listResponseMessage": ("title",),
    "templateButtonReplyMessage": ("selectedDisplayText",),
    "interactiveResponseMessage": ("body.text",),
    "groupInviteMessage": ("caption", "groupName"),
    "eventMessage": ("name",),
    "productMessage": ("product.title", "body"),
    "orderMessage": ("message", "orderTitle"),
}  # fmt: skip
_POLLS = ("pollCreationMessage", "pollCreationMessageV2", "pollCreationMessageV3")
# Avisos do próprio WhatsApp, que não são mensagem de ninguém.
_NOISE = {
    "reactionMessage",
    "encReactionMessage",
    "protocolMessage",
    "senderKeyDistributionMessage",
    "pollUpdateMessage",
    "keepInChatMessage",
    "pinInChatMessage",
    "albumMessage",  # só a capa: as fotos chegam uma a uma
    "secretEncryptedMessage",
    "messageHistoryNotice",
}
UNKNOWN = "x-wa/"  # em `mime`: o tipo que o app ainda não sabe mostrar

PAGE, MAX_PAGES = 60, 40  # até 2.400 mensagens para recuperar numa volta

_LABELS = {
    "image": "Foto",
    "video": "Vídeo",
    "audio": "Áudio",
    "document": "Documento",
    "sticker": "Figurinha",
    "contact": "Contato",
    "location": "Localização",
    "other": "Mensagem",
}

# A tela pergunta "mudou algo?" por este número; cada gravação soma um.
_lock = threading.Lock()
_version = 0


def version() -> int:
    return _version


def _bump() -> None:
    global _version
    with _lock:
        _version += 1


def digits(text: str | None) -> str:
    return re.sub(r"\D", "", text or "")


def phone_of(jid: str) -> str:
    return digits(jid.split("@")[0]) if jid.endswith("@s.whatsapp.net") else ""


def person_key(phone: str | None) -> str:
    """DDD + os 8 últimos dígitos: o mesmo número com e sem o 55 e com e sem o 9."""
    number = digits(phone)
    if number.startswith("55") and len(number) >= 12:
        number = number[2:]
    return number[:2] + number[-8:] if len(number) >= 10 else ""


def to_jid(number_or_jid: str) -> str:
    return number_or_jid if "@" in number_or_jid else f"{digits(number_or_jid)}@s.whatsapp.net"


def _unwrap(message: dict) -> dict:
    for _ in range(4):
        for wrapper in _WRAPPERS:
            inner = message.get(wrapper)
            if isinstance(inner, dict) and isinstance(inner.get("message"), dict):
                message = inner["message"]
                break
        else:
            return message
    return message


def _when(stamp: Any) -> datetime:
    if isinstance(stamp, dict):  # alguns registros trazem {low, high}
        stamp = stamp.get("low")
    try:
        return datetime.fromtimestamp(int(stamp), UTC)
    except (TypeError, ValueError, OSError):
        return datetime.now(UTC)


def _dig(part: Any, path: str) -> str:
    for step in path.split("."):
        part = part.get(step) if isinstance(part, dict) else None
    return part.strip() if isinstance(part, str) else ""


def _text_inside(message: dict) -> str:
    for field, paths in _TEXTS.items():
        for path in paths if field in message else ():
            if found := _dig(message[field], path):
                return found
    for field in _POLLS:
        if isinstance(poll := message.get(field), dict):
            options = [_dig(o, "optionName") for o in poll.get("options") or []]
            return "\n".join([f"Enquete: {_dig(poll, 'name')}", *(f"- {o}" for o in options if o)])
    if "callLogMesssage" in message or "callLogMessage" in message:
        return "Ligação"
    return ""


def _contact_text(message: dict) -> str:
    """Nome e telefone de cada contato mandado (o número vem dentro do vCard)."""
    many = (message.get("contactsArrayMessage") or {}).get("contacts") or []
    lines = []
    for card in [message.get("contactMessage"), *many]:
        if isinstance(card, dict):
            phone = re.search(r"TEL[^:\n]*:([^\r\n]+)", str(card.get("vcard") or ""))
            number = phone.group(1).strip() if phone else ""
            lines.append(" · ".join(x for x in (_dig(card, "displayName"), number) if x))
    return "\n".join(line for line in lines if line)


def normalize(record: dict) -> dict | None:
    """Um registro da Evolution no formato do app; None para o que não é conversa
    (status, reações, avisos de protocolo)."""
    key = record.get("key") or {}
    jid = str(key.get("remoteJid") or "")
    if jid.endswith("@lid"):  # identificador novo do WhatsApp: troca pelo telefone
        other = key.get("remoteJidAlt") or key.get("senderPn") or ""
        jid = to_jid(str(other)) if other else jid
    if not key.get("id") or not jid or jid == "status@broadcast" or jid.endswith("@newsletter"):
        return None
    message = _unwrap(record.get("message") or {})
    kind, text, mime, name = "", "", "", ""
    if message.get("conversation"):
        kind, text = "text", str(message["conversation"])
    elif "extendedTextMessage" in message:
        kind, text = "text", str(message["extendedTextMessage"].get("text") or "")
    else:
        for field, media in _MEDIA.items():
            part = message.get(field)
            if isinstance(part, dict):
                kind, text = media, str(part.get("caption") or "")
                mime = str(part.get("mimetype") or "").split(";")[0]
                name = str(part.get("fileName") or part.get("title") or "")
                break
    if not kind:
        if "contactMessage" in message or "contactsArrayMessage" in message:
            kind = "contact"
            text = _contact_text(message)
        elif "locationMessage" in message or "liveLocationMessage" in message:
            kind = "location"
            place = message.get("locationMessage") or message.get("liveLocationMessage") or {}
            text = " · ".join(x for x in (_dig(place, "name"), _dig(place, "address")) if x)
            spot = (place.get("degreesLatitude"), place.get("degreesLongitude"))
            if all(isinstance(n, int | float) for n in spot):
                name = f"{spot[0]},{spot[1]}"  # a tela faz o link do mapa
        elif text := _text_inside(message):
            kind = "text"
        else:
            fields = [f for f in message if f != "messageContextInfo"]
            if not fields or _NOISE.intersection(fields):
                return None
            kind, mime = "other", (UNKNOWN + fields[0])[:80]
    from_me = bool(key.get("fromMe"))
    return {
        "id": str(key["id"]),
        "jid": jid,
        "from_me": from_me,
        "kind": kind,
        "text": text,
        "mime": mime,
        "file_name": name,
        "sender": "" if from_me else str(record.get("pushName") or ""),
        "at": _when(record.get("messageTimestamp")),
    }


def preview(kind: str, text: str) -> str:
    return (text if kind == "text" or text else _LABELS.get(kind, "Mensagem"))[:200]


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)  # o SQLite devolve sem fuso


def _relearn(session: Session, old: WaMessage, item: dict | None) -> None:
    """Uma mensagem guardada quando o app não conhecia o tipo dela: refaz com o que ele
    sabe hoje, ou tira, se era só um aviso do WhatsApp."""
    if old.kind != "other" or old.mime:
        return
    if item is None:
        session.delete(old)
        return
    for field in ("kind", "text", "mime", "file_name", "sender"):
        setattr(old, field, item[field])


def ingest(session: Session, account: str, records: list[dict]) -> list[dict]:
    """Grava o que ainda não está no banco e atualiza cada conversa. Devolve as
    mensagens que eram novas, já no formato do app."""
    new: list[dict] = []
    chats: dict[str, WaChat] = {}
    for record in records:
        item = normalize(record)
        if old := session.get(WaMessage, (account, str((record.get("key") or {}).get("id")))):
            _relearn(session, old, item)
            continue
        if item is None:
            continue
        session.add(WaMessage(account=account, **item))
        chat = chats.get(item["jid"]) or session.get(WaChat, (account, item["jid"]))
        item["first"] = chat is None  # a primeira mensagem desta pessoa aqui
        new.append(item)
        if chat is None:
            chat = WaChat(account=account, jid=item["jid"], read_at=datetime.now(UTC), unread=0)
            session.add(chat)
        chats[item["jid"]] = chat
        if not item["from_me"] and item["sender"] and not item["jid"].endswith("@g.us"):
            chat.name = chat.name or item["sender"]
        if chat.last_at is None or item["at"] >= _aware(chat.last_at):
            chat.last_at = item["at"]
            chat.last_text = preview(item["kind"], item["text"])
            chat.last_from_me = item["from_me"]
        if not item["from_me"] and item["at"] > _aware(chat.read_at):
            chat.unread = (chat.unread or 0) + 1
        session.flush()
    if new:
        _bump()
    return new


def sync(evolution: Evolution, session: Session) -> list[dict]:
    """Uma volta: as mensagens mais recentes de todas as conversas. Se a página trouxe
    novidade, olha a anterior, até achar uma sem nada novo: é assim que entra o que chegou
    com o PC desligado. A primeira volta de todas traz só uma página, não o passado."""
    account = evolution.account
    empty = session.scalar(select(WaMessage.id).where(WaMessage.account == account)) is None
    new: list[dict] = []
    for page in range(1, 2 if empty else MAX_PAGES + 1):
        found = evolution.messages(page=page, size=PAGE)
        arrived = ingest(session, account, found)
        new += arrived
        if not arrived or len(found) < PAGE:
            break
    return new


def sync_names(evolution: Evolution, session: Session) -> None:
    """Nome e foto de cada conversa, como a Evolution conhece."""
    changed = False
    for item in evolution.chats():
        chat = session.get(WaChat, (evolution.account, str(item.get("remoteJid") or "")))
        if chat is None:
            continue
        name = str(item.get("name") or item.get("pushName") or "")
        picture = str(item.get("profilePicUrl") or "")
        if name and name != chat.name and (chat.jid.endswith("@g.us") or not chat.name):
            chat.name, changed = name, True
        if picture and picture != chat.picture:
            chat.picture, changed = picture, True
    # Grupo novo costuma vir sem nome nas conversas; a agenda sabe.
    nameless = [
        c
        for c in session.scalars(select(WaChat).where(WaChat.account == evolution.account))
        if c.jid.endswith("@g.us") and not c.name
    ]
    if nameless:
        known = {p["jid"]: p for p in directory(evolution)}
        for chat in nameless:
            if (person := known.get(chat.jid)) and person["name"] != "Sem nome":
                chat.name, chat.picture = person["name"], chat.picture or person["picture"]
                changed = True
    if changed:
        _bump()


def fill(evolution: Evolution, session: Session, jid: str) -> None:
    """Ao abrir uma conversa pela primeira vez: puxa o histórico dela."""
    chat = session.get(WaChat, (evolution.account, jid))
    if chat is None or chat.filled:
        return
    ingest(session, evolution.account, evolution.messages(jid=jid, size=120))
    chat.filled = True


def relearn(evolution: Evolution, session: Session, limit: int = 10) -> int:
    """Pede de novo, uma a uma, as mensagens guardadas quando o app não conhecia o tipo
    delas. Pelo código da mensagem: a conversa pode estar lá com outro identificador."""
    old = list(
        session.scalars(
            select(WaMessage)
            .where(
                WaMessage.account == evolution.account,
                WaMessage.kind == "other",
                WaMessage.mime.in_(("", UNKNOWN + "?")),
            )
            .limit(limit)
        )
    )
    for message in old:
        found = evolution.messages(message_id=message.id, size=1)
        message.mime = ""
        if found:
            _relearn(session, message, normalize(found[0]))
        if message.kind == "other" and not message.mime:
            message.mime = UNKNOWN + "-"  # não está mais lá: não pergunta de novo
    if old:
        _bump()
    return len(old)


def _contacts(session: Session) -> dict[str, Contact]:
    found: dict[str, Contact] = {}
    for contact in session.scalars(select(Contact).where(Contact.deleted_at.is_(None))):
        key = person_key(contact.phone)
        if key:
            found.setdefault(key, contact)
    return found


def _same_person(a: str, b: str) -> bool:
    """O mesmo nome, ou um deles é o começo do outro ("Valdemir Martins" na conversa
    e "Valdemir Martins Contabilidade" na call). Só com nome e sobrenome: um primeiro
    nome sozinho não identifica ninguém."""
    short, long = sorted((a, b), key=len)
    return " " in short and (short == long or long.startswith(short + " "))


def link_contacts(session: Session) -> int:
    """Dá o telefone da conversa ao contato que ainda não tem: quem entrou numa call
    do Meet só pelo nome e já conversa no WhatsApp é a mesma pessoa. Vale quando o
    nome aponta um contato só e uma conversa só, e o número não é de outro contato;
    na dúvida, não preenche. Devolve quantos contatos ganharam telefone."""
    contacts = list(session.scalars(select(Contact).where(Contact.deleted_at.is_(None))))
    taken = {person_key(c.phone) for c in contacts} - {""}
    empty = [c for c in contacts if not person_key(c.phone) and identity.name_key(c.name)]
    # Uma entrada por pessoa (a mesma conversa existe nas duas contas): nome e número.
    people: dict[str, tuple[str, str]] = {}
    for chat in session.scalars(select(WaChat)):
        phone = phone_of(chat.jid)
        key = person_key(phone)
        if key and chat.name and key not in taken:
            people.setdefault(key, (identity.name_key(chat.name), phone))
    filled = 0
    for contact in empty:
        name = identity.name_key(contact.name)
        found = [key for key, (who, _) in people.items() if _same_person(name, who)]
        if len(found) != 1:
            continue
        who, phone = people[found[0]]
        if sum(_same_person(identity.name_key(c.name), who) for c in empty) != 1:
            continue
        contact.phone = _pretty(phone)
        filled += 1
    if filled:
        session.flush()
        _bump()
    return filled


def chat_view(chat: WaChat, contacts: dict[str, Contact]) -> dict:
    phone = phone_of(chat.jid)
    contact = contacts.get(person_key(phone)) if phone else None
    return {
        "jid": chat.jid,
        "name": (str(contact) if contact else "") or chat.name or _pretty(phone) or "Sem nome",
        "phone": _pretty(phone),
        "group": chat.jid.endswith("@g.us"),
        "picture": chat.picture,
        "last_text": chat.last_text,
        "last_from_me": chat.last_from_me,
        "last_at": _aware(chat.last_at).isoformat() if chat.last_at else None,
        "unread": chat.unread or 0,
        "contact": {"id": contact.id, "name": str(contact), "company": contact.company}
        if contact
        else None,
    }


def _pretty(phone: str) -> str:
    if phone.startswith("55") and len(phone) in (12, 13):
        rest = phone[4:]
        return f"+55 {phone[2:4]} {rest[:-4]}-{rest[-4:]}"
    return f"+{phone}" if phone else ""


def chats(session: Session, account: str, query: str = "") -> list[dict]:
    contacts = _contacts(session)
    rows = session.scalars(
        select(WaChat)
        .where(WaChat.account == account, WaChat.last_at.is_not(None))
        .order_by(WaChat.last_at.desc())
        .limit(300)
    )
    views = [chat_view(chat, contacts) for chat in rows]
    needle = query.strip().lower()
    if needle:
        views = [
            v
            for v in views
            if needle in v["name"].lower()
            or needle in v["last_text"].lower()
            or (digits(needle) and digits(needle) in digits(v["phone"]))
        ]
    return views


def _full(phone: str) -> str:
    number = digits(phone)
    return "55" + number if len(number) in (10, 11) else number  # sem o país: Brasil


def people(session: Session, query: str, taken: list[dict]) -> list[dict]:
    """Com quem dá para começar uma conversa nova: contatos do app com telefone que
    batem com a busca e, se a busca é um número, o próprio número."""
    needle = query.strip().lower()
    if len(needle) < 2:
        return []
    have = {person_key(digits(chat["phone"])) for chat in taken}
    found: list[dict] = []
    for key, contact in _contacts(session).items():
        text = f"{contact} {contact.company}".lower()
        number = digits(needle)
        if key in have or not (
            needle in text or (len(number) >= 4 and number in _full(contact.phone))
        ):
            continue
        phone = _full(contact.phone)
        found.append(
            {
                "jid": to_jid(phone),
                "name": str(contact),
                "phone": _pretty(phone),
                "group": False,
                "picture": "",
                "contact": {"id": contact.id, "name": str(contact), "company": contact.company},
            }
        )
        have.add(key)
    number = _full(needle) if re.fullmatch(r"[\d\s()+.-]+", needle) else ""
    if 12 <= len(number) <= 15 and person_key(number) not in have:
        found.append(
            {
                "jid": to_jid(number),
                "name": _pretty(number),
                "phone": _pretty(number),
                "group": False,
                "picture": "",
                "contact": None,
            }
        )
    return sorted(found, key=lambda p: p["name"].lower())[:8]


# A agenda do WhatsApp (contatos e grupos que a Evolution conhece), guardada por 10 min.
_directory: dict[str, tuple[float, list[dict]]] = {}


def directory(evolution: Evolution, fresh: bool = False) -> list[dict]:
    key = f"{evolution.url}/{evolution.instance}"
    kept = _directory.get(key)
    if not fresh and kept and time.monotonic() - kept[0] < 600:
        return kept[1]
    items = []
    for item in evolution.contacts():
        jid = str(item.get("remoteJid") or "")
        if not jid.endswith(("@s.whatsapp.net", "@lid", "@g.us")):
            continue
        phone = phone_of(jid)
        items.append(
            {
                "jid": jid,
                "name": str(item.get("pushName") or "") or _pretty(phone) or "Sem nome",
                "phone": _pretty(phone),
                "group": jid.endswith("@g.us"),
                "picture": str(item.get("profilePicUrl") or ""),
                "contact": None,
            }
        )
    # Quem tem número à vista vem antes de quem o WhatsApp só mostra pelo nome.
    items.sort(key=lambda p: (p["group"], not p["phone"], p["name"].lower()))
    _directory[key] = (time.monotonic(), items)
    return items


def directory_view(
    evolution: Evolution, session: Session, query: str = "", kind: str = "", limit: int = 300
) -> dict:
    """A agenda filtrada pela busca; cada pessoa ganha o contato do app de mesmo telefone."""
    items = directory(evolution)
    needle = query.strip().lower()
    number = digits(needle)
    if kind in ("pessoas", "grupos"):
        items = [p for p in items if p["group"] == (kind == "grupos")]
    if needle:
        items = [
            p
            for p in items
            if needle in p["name"].lower() or (len(number) >= 4 and number in digits(p["phone"]))
        ]
    contacts = _contacts(session)
    found = []
    for person in items[:limit]:
        contact = contacts.get(person_key(digits(person["phone"]))) if person["phone"] else None
        found.append(
            {
                **person,
                "contact": {"id": contact.id, "name": str(contact), "company": contact.company}
                if contact
                else None,
            }
        )
    return {"people": found, "total": len(items)}


def messages(session: Session, account: str, jid: str, limit: int = 200) -> list[dict]:
    rows = list(
        session.scalars(
            select(WaMessage)
            .where(WaMessage.account == account, WaMessage.jid == jid)
            # No mesmo segundo, vale a ordem em que chegaram.
            .order_by(WaMessage.at.desc(), text("rowid DESC"))
            .limit(limit)
        )
    )
    return [
        {
            "id": m.id,
            "from_me": m.from_me,
            "kind": m.kind,
            "text": m.text,
            "mime": m.mime,
            "file_name": m.file_name,
            "transcript": m.transcript or "",
            "sender": m.sender,
            "at": _aware(m.at).isoformat(),
        }
        for m in reversed(rows)
    ]


def mark_read(session: Session, account: str, jid: str) -> None:
    chat = session.get(WaChat, (account, jid))
    if chat is None:
        return
    chat.read_at = datetime.now(UTC)
    if chat.unread:
        chat.unread = 0
        _bump()


def media_file(
    evolution: Evolution, session: Session, media_dir: Path, message_id: str
) -> tuple[Path, str] | None:
    """O arquivo de uma mensagem de mídia, baixado uma vez e guardado na pasta de mídia."""
    message = session.get(WaMessage, (evolution.account, message_id))
    if message is None or message.kind not in _MEDIA.values():
        return None
    if message.media_path and (media_dir / message.media_path).is_file():
        return media_dir / message.media_path, message.mime or "application/octet-stream"
    data = evolution.media(message_id)
    content = base64.b64decode(str(data.get("base64") or "").split(",")[-1])
    if not content:
        return None
    message.mime = (message.mime or str(data.get("mimetype") or "")).split(";")[0]
    message.media_path = store_media(media_dir, evolution.account, message, content)
    return media_dir / message.media_path, message.mime or "application/octet-stream"


def store_media(media_dir: Path, account: str, message: WaMessage, content: bytes) -> str:
    """Grava o arquivo e devolve o caminho dele dentro da pasta de mídia."""
    extension = mimetypes.guess_extension(message.mime) or Path(message.file_name).suffix or ".bin"
    folder = media_dir / "whatsapp" / account
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w-]", "_", message.id)[:100] + extension
    (folder / name).write_bytes(content)
    return f"whatsapp/{account}/{name}"
