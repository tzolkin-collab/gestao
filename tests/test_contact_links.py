"""Contatos automáticos sem pisar no que foi editado, e pessoas ligadas às reuniões."""

from datetime import date

import httpx
from pydantic import SecretStr

from gestao.integrations.google import GoogleConnector, sync_meetings
from gestao.models import Contact, Credential, Meeting
from gestao.services import contact_links, meet_sync, record_pages
from gestao.services.vault import Vault


def _person(name="Carol Dias", email="carol@cliente.com", phone="11 9999-0000"):
    return {
        "resourceName": "people/c1",
        "names": [{"displayName": name, "metadata": {"primary": True}}],
        "emailAddresses": [{"value": email}],
        "phoneNumbers": [{"value": phone}],
    }


def _google(people):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"connections": people})

    return GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))


def _connect(session):
    session.merge(
        Credential(
            provider="google",
            data={
                "access_token": "a1",
                "refresh_token": "r1",
                "expires_at": 9999999999,
                "email": "eu@tzolkin.com",
            },
        )
    )
    session.commit()


def test_google_updates_contacts_but_never_what_was_edited_in_the_app(client):
    session = client.app.state.db.session()
    _connect(session)
    assert _google([_person()]).import_contacts(session).ok
    session.commit()
    carol = session.query(Contact).one()
    assert (carol.name, carol.phone, carol.source) == ("Carol Dias", "11 9999-0000", "google")

    # No app, você troca o nome.
    client.patch(f"/api/c/contatos/{carol.id}", json={"name": "Carol (cliente)"})
    session.expire_all()

    # No Google, ela muda o telefone e o nome.
    result = _google([_person(name="Carol N.", phone="11 8888-0000")]).import_contacts(session)
    session.commit()
    session.refresh(carol)
    assert carol.phone == "11 8888-0000"  # ainda era do Google: acompanha
    assert carol.name == "Carol (cliente)"  # editado no app: fica o seu
    assert "1 atualizado" in result.message

    # Nada novo no Google: nada muda.
    assert _google([_person(name="Carol N.", phone="11 8888-0000")]).import_contacts(
        session
    ).message == ("Contatos em dia.")


def test_calendar_guests_become_contacts_and_meetings_show_up_for_each_person(client):
    session = client.app.state.db.session()
    _connect(session)
    session.add(Contact(name="Rafael Lima", email="rafael@cliente.com"))  # cadastrado à mão
    kickoff = Meeting(
        title="Kickoff",
        day=date(2026, 12, 8),
        attendees="Rafael Lima, Ana Souza",
        people=[
            {"name": "Rafael Lima", "email": "rafael@cliente.com"},
            {"name": "Ana Souza", "email": "ana@cliente.com"},
            {"name": "Eu", "email": "eu@tzolkin.com"},
            {"name": "", "email": "sala-1@resource.calendar.google.com"},
        ],
        recording_url="https://drive.google.com/x",
    )
    # Call do Meet fora da agenda: só o nome de quem entrou.
    call = Meeting(title="Meet com Rafael", day=date(2026, 12, 9), attendees="rafael lima")
    session.add_all([kickoff, call])
    session.commit()

    assert contact_links.link(session, "eu@tzolkin.com") == 1  # só a Ana é nova
    session.commit()
    ana = session.query(Contact).filter_by(email="ana@cliente.com").one()
    assert ana.name == "Ana Souza" and ana.source == "agenda"
    assert session.query(Contact).count() == 2  # nem o dono da conta nem a sala

    rafael = session.query(Contact).filter_by(email="rafael@cliente.com").one()
    assert [m.title for m in contact_links.meetings_of(session, rafael)] == [
        "Meet com Rafael",
        "Kickoff",
    ]

    # A página do Rafael no cofre lista as reuniões, com link para cada uma.
    vault = Vault(client.app.state.settings.vault_dir)
    assert contact_links.refresh_pages(session, vault) == 2
    assert contact_links.refresh_pages(session, vault) == 0  # só grava o que mudou
    path = record_pages.page_index(vault)[("contatos", rafael.id)]
    text = vault.read(path)
    assert "## Reuniões e chamadas" in text and "[[Kickoff]]" in text
    assert "gravada" in text and "<!-- reunioes:fim -->" in text

    # O que você escreve depois da seção continua lá quando ela é refeita.
    vault.write(path, text + "\nLigar de novo em janeiro.\n")
    kickoff.transcript_url = "https://docs.google.com/y"
    session.commit()
    assert contact_links.refresh_pages(session, vault) == 2
    text = vault.read(path)
    assert "com transcrição" in text and "Ligar de novo em janeiro." in text

    # A ficha do contato mostra as reuniões.
    peek = client.get(f"/c/contatos/{rafael.id}/peek").text
    assert "Reuniões e chamadas" in peek and "Kickoff" in peek


def test_call_participants_link_to_contact_pages(client):
    session = client.app.state.db.session()
    session.add(Contact(name="Rafael", email="rafael@cliente.com"))
    session.commit()
    vault = Vault(client.app.state.settings.vault_dir)
    links = contact_links.stems(session, vault, ["Usuário", "Rafael"])
    assert list(links) == ["Rafael"]
    item = {
        "start": "2026-12-08T13:00:00Z",
        "end": None,
        "participants": [{"display": "Usuário"}, {"display": "Rafael", "minutes": 40}],
        "recordings": [],
        "transcripts": [],
    }
    text = meet_sync.section(item, links)
    assert "Usuário, [[Rafael]] (40 min)" in text


def test_calendar_sync_keeps_guest_emails(client):
    session = client.app.state.db.session()
    item = {
        "id": "e1",
        "summary": "Kickoff",
        "start": {"dateTime": "2026-12-08T10:00:00-03:00"},
        "hangoutLink": "https://meet.google.com/abc",
        "attendees": [
            {"email": "eu@tzolkin.com", "self": True},
            {"email": "Rafael@Cliente.com", "displayName": "Rafael Lima"},
            {"displayName": "Sem e-mail"},
        ],
    }
    assert sync_meetings(session, [item], date(2026, 12, 9)) == 1
    meeting = session.query(Meeting).one()
    assert meeting.attendees == "Rafael Lima, Sem e-mail"
    assert meeting.people == [{"name": "Rafael Lima", "email": "rafael@cliente.com"}]


def test_meet_participants_without_email_link_by_name(client):
    session = client.app.state.db.session()
    carol = Contact(name="Carol")  # cadastrada à mão, só com o primeiro nome
    session.add_all(
        [
            carol,
            Meeting(
                title="Meet com Carol Dias",
                day=date(2026, 12, 4),
                source="meet",
                attendees="Carol Dias, tzolkin, Nelson Natanael, Sem nome",
            ),
            Meeting(title="Outra", day=date(2026, 12, 5), source="meet", attendees="Carolina"),
        ]
    )
    session.commit()
    # Nelson e Carolina viram contatos; a Carol já existe; "tzolkin" é o dono da conta.
    assert contact_links.link(session, "suatzolkin@provedor.com") == 2
    session.commit()
    assert sorted(c.name for c in session.query(Contact)) == [
        "Carol",
        "Carolina",
        "Nelson Natanael",
    ]
    assert [m.title for m in contact_links.meetings_of(session, carol)] == ["Meet com Carol Dias"]
    assert contact_links.link(session, "suatzolkin@provedor.com") == 0

    # Com duas Carols só no primeiro nome, não dá para saber qual é: nenhuma.
    session.add(Contact(name="carol"))
    session.commit()
    assert contact_links.match(session.query(Contact).all(), "Carol Dias") is None


def test_record_page_in_peek_carries_its_path_for_links_and_blocks(client):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()["id"]
    client.post("/api/vault/page", json={"collection": "projetos", "id": project})
    session = client.app.state.db.session()
    vault = Vault(client.app.state.settings.vault_dir)
    path = record_pages.page_index(vault)[("projetos", project)]
    vault.write(path, vault.read(path) + "\nVer [[Carol]].\n")
    peek = client.get(f"/c/projetos/{project}/peek").text
    assert f'data-page-path="{path}"' in peek and "data-note=" in peek
    session.close()


def test_other_contacts_only_fill_contacts_that_already_exist(client):
    session = client.app.state.db.session()
    _connect(session)
    session.add(Contact(name="Carol"))  # cadastrada à mão, sem e-mail
    session.commit()
    other = [
        {"names": [{"displayName": "Carol Dias"}], "emailAddresses": [{"value": "carol@k.com"}]},
        {"names": [{"displayName": "Loja Qualquer"}], "emailAddresses": [{"value": "x@loja.com"}]},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/otherContacts"):
            return httpx.Response(200, json={"otherContacts": other})
        return httpx.Response(200, json={})  # "Contatos" vazio, como na conta real

    google = GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))
    result = google.import_contacts(session)
    session.commit()
    assert session.query(Contact).one().email == "carol@k.com"  # completou, não criou a loja
    assert "lista de contatos do Google está vazia" in result.message
    assert "1 completado" in result.message

    def no_scope(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/otherContacts"):
            return httpx.Response(403, json={"error": {"message": "insufficient scopes"}})
        return httpx.Response(200, json={})

    google = GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(no_scope))
    assert "reconecte o Google" in google.import_contacts(session).message
