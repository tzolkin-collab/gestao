"""Google: espelha a agenda no calendário, traz as reuniões com Meet para
Reuniões, importa contatos (com foto) e lista arquivos do Drive.

Só leitura no Google. A conta é autorizada uma vez pelo navegador (OAuth com
retorno para o próprio app); os tokens ficam no banco local.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from gestao.i18n import Ui
from gestao.integrations.base import RunResult
from gestao.models import Contact, Credential, Event, Meeting

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_API = "https://www.googleapis.com"
MAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
_SCOPES = (
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
    "https://www.googleapis.com/auth/drive.readonly",  # tocar as gravações do Meet no app
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/contacts.readonly",
    # "Outros contatos" (quem o Gmail guardou sozinho): só completa os do app.
    "https://www.googleapis.com/auth/contacts.other.readonly",
    "https://www.googleapis.com/auth/meetings.space.readonly",  # chamadas do Meet
    # Ler o Gmail: achar o e-mail de um contato que está sem (services/contact_mail).
    MAIL_SCOPE,
)
_PEOPLE = "https://people.googleapis.com/v1"
_PERSON_FIELDS = "names,emailAddresses,phoneNumbers,photos,organizations"
_PAST_DAYS, _FUTURE_DAYS = 60, 365
_EXPIRY_MARGIN = 60  # renova o token um minuto antes de vencer
_FOLDER = "application/vnd.google-apps.folder"
_FILE_FIELDS = "files(id,name,mimeType,modifiedTime,webViewLink,hasThumbnail,owners(displayName))"
# O que cada filtro de tipo do Drive pede ao Google.
DRIVE_KINDS = {
    "imagens": "mimeType contains 'image/'",
    "videos": "mimeType contains 'video/'",
    "pastas": f"mimeType = '{_FOLDER}'",
    "documentos": (
        "not mimeType contains 'image/' and not mimeType contains 'video/' "
        f"and mimeType != '{_FOLDER}'"
    ),
}
_KINDS = {
    "document": "Documento",
    "spreadsheet": "Planilha",
    "presentation": "Apresentação",
    "folder": "Pasta",
    "form": "Formulário",
    "pdf": "PDF",
}


# Desde quando o Google recusa renovar o acesso; vazio enquanto a conexão funciona. A tela
# lê isto para avisar: sem o aviso, a agenda ficava dias sem sincronizar em silêncio.
_expired_since: float | None = None


def expired_since() -> float | None:
    return _expired_since


def _mark_expired(value: bool) -> None:
    global _expired_since
    if value and _expired_since is None:
        _expired_since = time.time()
    elif not value:
        _expired_since = None


class MailNotAllowed(Exception):
    """A conta foi conectada antes de o app pedir a leitura do Gmail."""


class NotConnected(Exception):
    """Ainda não há conta Google autorizada."""


class Expired(RuntimeError):
    """O Google recusou renovar o acesso (`invalid_grant`): a autorização foi revogada ou
    venceu. Com o app do Google Cloud em modo de teste ela vence a cada 7 dias. Só
    conectar a conta de novo resolve; tentar de novo não."""

    def __init__(self) -> None:
        super().__init__("a conexão com o Google expirou. Conecte a conta de novo.")


@dataclass(frozen=True, slots=True)
class DriveFile:
    name: str
    kind: str
    url: str
    owner: str
    modified_on: date | None
    is_folder: bool
    id: str = ""
    mime: str = ""
    has_thumbnail: bool = False

    @property
    def is_image(self) -> bool:
        return self.mime.startswith("image/")

    @property
    def is_video(self) -> bool:
        return self.mime.startswith("video/")


class GoogleConnector:
    name = "google"
    label = Ui("Google Agenda, Meet, Contatos e Drive")
    description = Ui(
        "Traz a agenda para o calendário, as reuniões com Meet para Reuniões, os contatos "
        "com foto e lista os arquivos do Drive. Só leitura."
    )
    env_var = "GESTAO_GOOGLE_CLIENT_ID e GESTAO_GOOGLE_CLIENT_SECRET"
    needs_account = True

    def __init__(
        self,
        client_id: str | None,
        client_secret: SecretStr | None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._client_secret)

    # -- conta -------------------------------------------------------------

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        return f"{_AUTH_URL}?" + urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(_SCOPES),
                "access_type": "offline",  # devolve refresh_token: a conexão não expira
                "prompt": "consent",
                "state": state,
            }
        )

    def connect(self, session: Session, code: str, redirect_uri: str) -> str:
        """Troca o código de autorização por tokens e guarda a conta. Devolve o e-mail."""
        tokens = self._post_token(
            {
                "code": code,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        )
        data = _stamped(tokens)
        data["refresh_token"] = tokens["refresh_token"]
        with self._http(data["access_token"]) as http:
            data["email"] = _json(http.get(f"{_API}/oauth2/v2/userinfo")).get("email", "")
        session.merge(Credential(provider=self.name, data=data))
        return data["email"]

    def account(self, session: Session) -> str | None:
        """E-mail da conta conectada, ou None."""
        credential = session.get(Credential, self.name)
        return (credential.data.get("email") or "Conta Google") if credential else None

    def disconnect(self, session: Session) -> None:
        session.execute(delete(Credential).where(Credential.provider == self.name))
        session.execute(delete(Event).where(Event.source == self.name))

    # -- agenda ------------------------------------------------------------

    def run(self, session: Session) -> RunResult:
        """Refaz o espelho da agenda: apaga os eventos locais do Google e grava os atuais."""
        try:
            token = self._token(session)
        except NotConnected:
            return RunResult(False, "Conecte a conta Google para sincronizar.")

        today = date.today()
        window = {
            "timeMin": f"{today - timedelta(days=_PAST_DAYS)}T00:00:00Z",
            "timeMax": f"{today + timedelta(days=_FUTURE_DAYS)}T00:00:00Z",
            "singleEvents": "true",
            "maxResults": "2500",
        }
        events: list[Event] = []
        rooms: list[dict[str, Any]] = []
        with self._http(token) as http:
            calendars = [
                c
                for c in _pages(http, f"{_API}/calendar/v3/users/me/calendarList", {})
                if c.get("selected") or c.get("primary")
            ]
            for calendar in calendars:
                url = f"{_API}/calendar/v3/calendars/{_quote(calendar['id'])}/events"
                for item in _pages(http, url, window):
                    event = _to_event(item, calendar.get("summary", ""))
                    if event:
                        events.append(event)
                        if _meet_link(item):
                            rooms.append(item)

        session.execute(delete(Event).where(Event.source == self.name))
        session.add_all(events)
        created = sync_meetings(session, rooms, today)
        plural = "agenda" if len(calendars) == 1 else "agendas"
        message = f"{len(events)} evento(s) de {len(calendars)} {plural}"
        if rooms:
            message += f"; {len(rooms)} reunião(ões) com Meet, {created} nova(s)"
        return RunResult(True, message + ".")

    # -- contatos ----------------------------------------------------------

    def import_contacts(self, session: Session) -> RunResult:
        """Traz a lista de contatos do Google. Quem já veio antes é atualizado
        (nome, e-mail, telefone, foto); o que foi escrito no app fica."""
        try:
            token = self._token(session)
        except NotConnected:
            return RunResult(False, "Conecte a conta Google para importar contatos.")
        people: list[dict[str, Any]] = []
        with self._http(token) as http:
            page = None
            while True:
                params = {"personFields": _PERSON_FIELDS, "pageSize": "1000"}
                if page:
                    params["pageToken"] = page
                payload = _json(http.get(f"{_PEOPLE}/people/me/connections", params=params))
                people += payload.get("connections", [])
                page = payload.get("nextPageToken")
                if not page:
                    break
        from gestao.services import contact_identity as identity  # evita import circular

        created = updated = 0
        contacts = identity.alive(session)
        removed = identity.Removed(session)  # quem você apagou no app não volta
        for person in people:
            data = _to_contact(person)
            external_id = data.pop("external_id")
            if not data["name"] and not data["email"]:
                continue
            contact = next((c for c in contacts if c.external_id == external_id), None)
            if contact is None and removed.has(
                data["name"], data["email"], data["phone"], external_id
            ):
                continue
            # Mesmo e-mail ou telefone: é a mesma conta, já cadastrada por outro lado.
            contact = contact or identity.same_account(contacts, data["email"], data["phone"])
            # Contato só com o nome (veio de uma call): é esta pessoa, ganha a conta.
            contact = contact or identity.placeholder_for(contacts, data["name"])
            if contact is None:
                contact = Contact(
                    source=self.name, external_id=external_id, google_seen=data, **data
                )
                # Mesmo nome, outra conta: subcontato da pessoa que já existe.
                parent = identity.principal(contacts, data["name"])
                session.add(contact)
                if parent is not None:
                    session.flush()
                    identity.attach(contacts, contact, parent)
                contacts.append(contact)
                created += 1
                created += self._extra_accounts(session, contacts, contact, person)
                continue
            created += self._extra_accounts(session, contacts, contact, person)
            updated += _merge_contact(contact, data)
            contact.external_id = contact.external_id or external_id
            if contact.google_seen != data:
                contact.google_seen = data
        identity.tidy(session)  # o que chegou repetido por outro lado vira um só
        filled, other_note = self._fill_from_other_contacts(session, token)
        parts = []
        if not people:
            parts.append("sua lista de contatos do Google está vazia")
        elif created or updated:
            parts.append(f"{created} contato(s) novo(s), {updated} atualizado(s)")
        if filled:
            parts.append(f"{filled} completado(s) pelos Outros contatos do Gmail")
        if other_note:
            parts.append(other_note)
        text = "; ".join(parts) or "contatos em dia"
        return RunResult(True, text[0].upper() + text[1:] + ".")

    def _extra_accounts(self, session, contacts, contact, person) -> int:
        """Um contato do Google com vários e-mails ou telefones: cada um a mais vira
        um subcontato da pessoa (outra conta, outro número). Devolve quantos nasceram."""
        from gestao.services import contact_identity as identity

        def values(key: str) -> list[str]:
            return [(v.get("value") or "").strip() for v in person.get(key) or [] if v.get("value")]

        emails = [e for e in values("emailAddresses") if identity.email_key(e)]
        phones = [p for p in values("phoneNumbers") if identity.phone_key(p)]
        made = 0
        for index in range(1, max(len(emails), len(phones))):
            email = emails[index] if index < len(emails) else ""
            phone = phones[index] if index < len(phones) else ""
            email = "" if identity.same_account(contacts, email=email) else email
            phone = "" if identity.same_account(contacts, phone=phone) else phone
            if not email and not phone:
                continue
            extra = Contact(
                name=contact.name,
                email=email,
                phone=phone,
                source=self.name,
                external_id=f"{contact.external_id or person.get('resourceName', '')}#{index}",
            )
            session.add(extra)
            session.flush()
            identity.attach(contacts, extra, contact)
            contacts.append(extra)
            made += 1
        return made

    def _fill_from_other_contacts(self, session: Session, token: str) -> tuple[int, str]:
        """Completa e-mail e telefone dos contatos do app com os "Outros contatos" do
        Gmail (quem você já trocou e-mails), achando a pessoa pelo nome. Não cria
        ninguém: essa lista tem todo mundo que já te escreveu."""
        from gestao.services.contact_links import match  # evita import circular

        found: list[dict[str, Any]] = []
        with self._http(token) as http:
            page = None
            while True:
                params = {"readMask": "names,emailAddresses,phoneNumbers", "pageSize": "1000"}
                if page:
                    params["pageToken"] = page
                response = http.get(f"{_PEOPLE}/otherContacts", params=params)
                if response.status_code == 403:
                    return 0, (
                        "reconecte o Google para o app completar e-mails com os Outros "
                        "contatos do Gmail"
                    )
                payload = _json(response)
                found += payload.get("otherContacts", [])
                page = payload.get("nextPageToken")
                if not page:
                    break
        contacts = list(session.scalars(select(Contact).where(Contact.deleted_at.is_(None))))
        filled = 0
        for person in found:
            data = _to_contact(person)
            if not data["name"]:
                continue
            contact = match(contacts, data["name"])
            if contact is None:
                continue
            changed = False
            for key in ("email", "phone"):
                if data[key] and not getattr(contact, key):
                    setattr(contact, key, data[key])
                    changed = True
            filled += changed
        return filled, ""

    # -- gmail -------------------------------------------------------------

    def mail_search(self, session: Session, query: str, limit: int = 15) -> list[dict[str, Any]]:
        """As mensagens do Gmail que casam com `query`: de cada uma, o remetente, os
        destinatários e o começo do texto. Sem a permissão de leitura, MailNotAllowed."""
        granted = self.granted(session)
        if granted is not None and MAIL_SCOPE not in granted:
            raise MailNotAllowed
        found: list[dict[str, Any]] = []
        with self._http(self._token(session)) as http:
            base = f"{_API}/gmail/v1/users/me/messages"
            listing = http.get(base, params={"q": query, "maxResults": str(limit)})
            if listing.status_code == 403:
                raise MailNotAllowed
            for item in _json(listing).get("messages", []):
                message = _json(
                    http.get(
                        f"{base}/{item['id']}",
                        params={
                            "format": "metadata",
                            "metadataHeaders": ["From", "To", "Cc", "Reply-To"],
                        },
                    )
                )
                headers = (message.get("payload") or {}).get("headers") or []
                found.append(
                    {
                        "headers": [h.get("value", "") for h in headers],
                        "snippet": message.get("snippet", ""),
                    }
                )
        return found

    # -- drive -------------------------------------------------------------

    def files(
        self,
        session: Session,
        query: str = "",
        limit: int = 40,
        folder: str = "",
        kind: str = "",
    ) -> list[DriveFile]:
        """Arquivos do Drive, do mais recente para o mais antigo; `query` busca no nome,
        `folder` fica só dentro de uma pasta e `kind` filtra o tipo (`DRIVE_KINDS`)."""
        conditions = ["trashed = false"]
        if folder:
            safe = folder.replace("\\", "").replace("'", "")
            conditions.append(f"'{safe}' in parents")
        if kind in DRIVE_KINDS:
            conditions.append(DRIVE_KINDS[kind])
        if query.strip():
            escaped = query.strip().replace("\\", "\\\\").replace("'", "\\'")
            conditions.append(f"name contains '{escaped}'")
        with self._http(self._token(session)) as http:
            payload = _json(
                http.get(
                    f"{_API}/drive/v3/files",
                    params={
                        "q": " and ".join(conditions),
                        "orderBy": "modifiedTime desc",
                        "pageSize": str(limit),
                        "fields": _FILE_FIELDS,
                    },
                )
            )
        return [_to_file(item) for item in payload.get("files", [])]

    def folder(self, session: Session, folder_id: str) -> dict[str, Any]:
        """Nome e pasta de cima de uma pasta, para o caminho na tela."""
        with self._http(self._token(session)) as http:
            data = _json(
                http.get(f"{_API}/drive/v3/files/{folder_id}", params={"fields": "id,name,parents"})
            )
        return {
            "id": data.get("id", folder_id),
            "name": data.get("name", "Pasta"),
            "parent": (data.get("parents") or [""])[0],
        }

    def thumbnail(self, session: Session, file_id: str, size: int = 400) -> tuple[bytes, str]:
        """A miniatura de um arquivo (foto, vídeo, capa do documento), já baixada.
        O endereço dela no Google pede a conexão, então o app busca e repassa."""
        with self._http(self._token(session)) as http:
            data = _json(
                http.get(f"{_API}/drive/v3/files/{file_id}", params={"fields": "thumbnailLink"})
            )
            link = data.get("thumbnailLink")
            if not link:
                raise LookupError("Arquivo sem miniatura.")
            link = re.sub(r"=s\d+$", f"=s{size}", link)
            response = http.get(link, follow_redirects=True)
            response.raise_for_status()
        return response.content, response.headers.get("content-type", "image/jpeg")

    # -- tokens ------------------------------------------------------------

    def granted(self, session: Session) -> str | None:
        """As permissões aceitas, separadas por espaço; None se não se sabe (conexão
        de antes de o app guardar isso)."""
        credential = session.get(Credential, self.name)
        return credential.data.get("scope") if credential else None

    def _token(self, session: Session) -> str:
        credential = session.get(Credential, self.name)
        if credential is None:
            raise NotConnected
        data = dict(credential.data)
        if data.get("expires_at", 0) - _EXPIRY_MARGIN < time.time():
            try:
                renewed = self._post_token(
                    {"refresh_token": data["refresh_token"], "grant_type": "refresh_token"}
                )
            except RuntimeError as failure:
                if "invalid_grant" in str(failure):
                    _mark_expired(True)
                    raise Expired from failure
                raise
            data.update(_stamped(renewed))
            credential.data = data
        _mark_expired(False)
        return data["access_token"]

    def _post_token(self, fields: dict[str, str]) -> dict[str, Any]:
        secret = self._client_secret.get_secret_value() if self._client_secret else ""
        with httpx.Client(transport=self._transport, timeout=20) as http:
            return _json(
                http.post(
                    _TOKEN_URL,
                    data={
                        "client_id": self._client_id,
                        "client_secret": secret,
                        **fields,
                    },
                )
            )

    def _http(self, token: str) -> httpx.Client | _Authed:
        if self._transport is not None:  # testes: um cliente por chamada, como sempre
            return httpx.Client(
                transport=self._transport, timeout=20, headers={"Authorization": f"Bearer {token}"}
            )
        # Uma conexão só, mantida aberta: cada chamada não paga de novo o aperto de mão
        # seguro com o Google (centenas de milissegundos).
        return _Authed(_shared_client(), token)


_SHARED: httpx.Client | None = None
_SHARED_LOCK = threading.Lock()


def _shared_client() -> httpx.Client:
    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None or _SHARED.is_closed:
            _SHARED = httpx.Client(timeout=20, limits=httpx.Limits(max_keepalive_connections=8))
        return _SHARED


class _Authed:
    """O cliente compartilhado com o token desta conta em cada pedido. Usado como o
    httpx.Client de antes (`with ... as http: http.get(...)`), mas não fecha a conexão."""

    def __init__(self, client: httpx.Client, token: str) -> None:
        self._client = client
        self._auth = {"Authorization": f"Bearer {token}"}

    def __enter__(self) -> _Authed:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def _headers(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        kwargs["headers"] = {**self._auth, **(kwargs.get("headers") or {})}
        return kwargs

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        return self._client.request(method, url, **self._headers(kwargs))

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", url, **kwargs)

    def stream(self, method: str, url: str, **kwargs: Any):
        return self._client.stream(method, url, **self._headers(kwargs))

    # Resposta aberta, lida aos pedaços por quem chamou (a gravação tocando no app).
    def build_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        return self._client.build_request(method, url, **self._headers(kwargs))

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        return self._client.send(request, **kwargs)

    def close(self) -> None:
        return None  # o cliente é compartilhado: quem fecha é o app, ao sair


def _json(response: httpx.Response) -> dict[str, Any]:
    if response.is_error:
        detail = (
            response.json().get("error", response.text)
            if response.content
            else response.status_code
        )
        if isinstance(detail, dict):
            detail = detail.get("message", detail)
        raise RuntimeError(f"o Google respondeu {response.status_code}: {detail}")
    return response.json()


def _pages(http: httpx.Client, url: str, params: dict[str, str]):
    """Percorre todas as páginas de uma listagem da API."""
    token = None
    while True:
        payload = _json(http.get(url, params={**params, **({"pageToken": token} if token else {})}))
        yield from payload.get("items", [])
        token = payload.get("nextPageToken")
        if not token:
            return


def _quote(value: str) -> str:
    return quote(value, safe="")


def _stamped(tokens: dict[str, Any]) -> dict[str, Any]:
    stamped = {
        "access_token": tokens["access_token"],
        "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
    }
    if tokens.get("scope"):  # as permissões que a pessoa aceitou (vem a cada renovação)
        stamped["scope"] = tokens["scope"]
    return stamped


def _to_event(item: dict[str, Any], calendar: str) -> Event | None:
    if item.get("status") == "cancelled" or "start" not in item:
        return None
    start, end = item["start"], item.get("end", item["start"])
    if "date" in start:  # dia inteiro: o fim vem como o dia seguinte ao último
        day = date.fromisoformat(start["date"])
        end_day = max(day, date.fromisoformat(end.get("date", start["date"])) - timedelta(days=1))
        clock = ends = ""
    else:  # com hora: converte para o fuso desta máquina
        begins = datetime.fromisoformat(start["dateTime"]).astimezone()
        finishes = datetime.fromisoformat(end.get("dateTime", start["dateTime"])).astimezone()
        day, end_day, clock = begins.date(), max(begins.date(), finishes.date()), f"{begins:%H:%M}"
        ends = f"{finishes:%H:%M}" if finishes.date() == day else "23:59"
        if finishes.date() > day and finishes.time() == datetime.min.time():
            end_day = max(day, end_day - timedelta(days=1))  # terminou à meia-noite
    return Event(
        source=GoogleConnector.name,
        external_id=item.get("id", ""),
        calendar=calendar,
        title=item.get("summary", ""),
        day=day,
        end_day=end_day,
        time=clock,
        end_time=ends,
        location=item.get("location", ""),
        url=item.get("htmlLink", ""),
    )


def _to_file(item: dict[str, Any]) -> DriveFile:
    mime = item.get("mimeType", "")
    suffix = mime.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
    modified = item.get("modifiedTime")
    owners = item.get("owners") or [{}]
    return DriveFile(
        name=item.get("name", "Sem nome"),
        kind=_KINDS.get(suffix)
        or (
            "Imagem"
            if mime.startswith("image/")
            else "Vídeo"
            if mime.startswith("video/")
            else "Arquivo"
        ),
        url=item.get("webViewLink", ""),
        owner=owners[0].get("displayName", ""),
        modified_on=datetime.fromisoformat(modified).astimezone().date() if modified else None,
        is_folder=mime == _FOLDER,
        id=item.get("id", ""),
        mime=mime,
        has_thumbnail=bool(item.get("hasThumbnail")),
    )


def _meet_link(item: dict[str, Any]) -> str:
    if item.get("hangoutLink"):
        return item["hangoutLink"]
    for point in (item.get("conferenceData") or {}).get("entryPoints", []):
        if point.get("entryPointType") == "video":
            return point.get("uri", "")
    return ""


def sync_meetings(session: Session, items: list[dict[str, Any]], today: date) -> int:
    """Cria ou atualiza uma reunião por evento com Meet. Título, data, hora, sala,
    participantes e anotações vêm da agenda; status, projeto e ata são do app."""
    created = 0
    for item in items:
        event = _to_event(item, "")
        if event is None:
            continue
        guests = [
            a for a in item.get("attendees", []) if not a.get("self") and not a.get("resource")
        ]
        attendees = ", ".join(a.get("displayName") or a.get("email", "") for a in guests)
        people = [
            {"name": a.get("displayName", ""), "email": a["email"].strip().lower()}
            for a in guests
            if a.get("email")
        ]
        notes = next(
            (
                f.get("fileUrl", "")
                for f in item.get("attachments", [])
                if "google-apps.document" in f.get("mimeType", "")
            ),
            "",
        )
        meeting = session.scalar(select(Meeting).where(Meeting.external_id == event.external_id))
        if meeting is None:
            meeting = Meeting(
                source=GoogleConnector.name,
                external_id=event.external_id,
                status="realizada" if event.day < today else "agendada",
            )
            session.add(meeting)
            created += 1
        elif meeting.status == "agendada" and event.day < today:
            meeting.status = "realizada"
        meeting.title = event.title or meeting.title
        meeting.day, meeting.time = event.day, event.time
        meeting.link = _meet_link(item)
        meeting.attendees = attendees or meeting.attendees
        meeting.people = people or meeting.people
        meeting.notes_url = notes or meeting.notes_url
    return created


def _merge_contact(contact: Contact, data: dict[str, Any]) -> bool:
    """Traz do Google o que ainda é do Google: o campo vazio ou igual ao que o Google
    mandou da última vez. O que foi escrito ou trocado no app fica como está."""
    seen = contact.google_seen or {}
    changed = False
    for key, value in data.items():
        current = getattr(contact, key) or ""
        if not value or value == current:
            continue
        if not current or (key in seen and current == (seen[key] or "")):
            setattr(contact, key, value)
            changed = True
    return changed


def _to_contact(person: dict[str, Any]) -> dict[str, Any]:
    def first(key: str, field: str) -> str:
        values = person.get(key) or []
        primary = next((v for v in values if v.get("metadata", {}).get("primary")), None)
        return ((primary or (values[0] if values else {})).get(field) or "").strip()

    photo = first("photos", "url")
    is_default = any(p.get("default") for p in person.get("photos", []) if p.get("url") == photo)
    return {
        "external_id": person.get("resourceName", ""),
        "name": first("names", "displayName"),
        "email": first("emailAddresses", "value"),
        "phone": first("phoneNumbers", "value"),
        "company": first("organizations", "name"),
        "role": first("organizations", "title"),
        "icon": "" if is_default or not photo else photo,
    }
