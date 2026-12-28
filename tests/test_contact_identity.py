"""Um contato por pessoa: e-mail ou telefone repetido não entra, mesmo nome vira
subcontato, em todo lugar onde um contato nasce."""

import httpx
from pydantic import SecretStr

from gestao.integrations.google import GoogleConnector
from gestao.models import Contact, Credential, Meeting
from gestao.services import contact_identity, contact_links


def _new(client, **data):
    response = client.post("/api/c/contatos", json=data)
    assert response.status_code == 201, response.text
    return response.json()


def _contacts(client):
    return {c["id"]: c for c in client.get("/api/c/contatos").json()}


def test_same_email_or_phone_is_refused_and_says_whose_it_is(client):
    carol = _new(client, name="Carol", email="Carol@Cliente.com", phone="+55 31 9200-0001")

    other = client.post("/api/c/contatos", json={"name": "Outra", "email": "carol@cliente.com "})
    assert other.status_code >= 400 and "Carol" in other.json()["detail"]

    # O mesmo número escrito de outro jeito também é o mesmo número.
    rafael = _new(client, name="Rafael")
    same = client.patch(f"/api/c/contatos/{rafael['id']}", json={"phone": "(31) 9200-0001"})
    assert same.status_code >= 400 and "telefone" in same.json()["detail"]
    assert client.patch(f"/api/c/contatos/{carol['id']}", json={"phone": "31 92000001"}).is_success


def test_same_name_becomes_a_subcontact_with_a_notice(client):
    carol = _new(client, name="Carol Dias", email="carol@cliente.com")
    second = _new(client, name="carol  dias", phone="11 98888-7777")  # outro número dela

    assert second["parent_id"] == carol["id"]
    assert "subcontato" in second["aviso"]
    third = _new(client, name="Fulano")
    renamed = client.patch(f"/api/c/contatos/{third['id']}", json={"name": "Carol Dias"})
    assert renamed.json()["parent_id"] == carol["id"]
    # O principal não vira subcontato de uma conta dele mesmo.
    again = client.patch(f"/api/c/contatos/{carol['id']}", json={"name": "Carol Dias"})
    assert again.json()["parent_id"] is None


def test_existing_duplicates_are_tidied_into_subcontacts(client):
    with client.app.state.db.session() as session:
        bare = Contact(name="Nelson Natanael", source="meet")
        rich = Contact(name="Nelson Natanael", email="nelson@x.com", icon="https://lh3/f.jpg")
        helena = Contact(name="Helena Costa", source="meet")
        nameless = Contact(name="", email="helena.costa@empresa.com.br", source="google")
        session.add_all([bare, rich, helena, nameless])
        session.flush()
        other = Contact(name="Nelson Natanael", phone="11 97777-0000")  # outro número dele
        session.add(other)
        session.flush()
        contact_identity.tidy(session)
        alive = contact_identity.alive(session)
        assert bare not in alive and helena not in alive  # só o nome: foram para a lixeira
        assert other.parent_id == rich.id  # outro número: subcontato do principal
        assert nameless.name == "Helena Costa" and nameless.parent_id is None
        assert contact_identity.tidy(session) == 0  # rodar de novo não muda nada


def _google(people):
    def handler(request: httpx.Request) -> httpx.Response:
        if "otherContacts" in request.url.path:
            return httpx.Response(200, json={"otherContacts": []})
        return httpx.Response(200, json={"connections": people})

    return GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))


def _person(resource, name, emails=(), phones=()):
    return {
        "resourceName": resource,
        "names": [{"displayName": name}],
        "emailAddresses": [{"value": e} for e in emails],
        "phoneNumbers": [{"value": p} for p in phones],
    }


def test_google_import_merges_accounts_and_nests_other_numbers(client):
    with client.app.state.db.session() as session:
        session.merge(
            Credential(
                provider="google",
                data={"access_token": "a", "refresh_token": "r", "expires_at": 9999999999},
            )
        )
        carol = Contact(name="Carol", phone="+55 31 9200-0001")
        julia = Contact(name="Julia Prado", email="julia@aurora.com")
        session.add_all([carol, julia])
        session.commit()
        people = [
            _person("people/1", "Carol Dias", phones=["31 9200-0001"]),  # mesmo número
            _person("people/2", "Julia Prado", emails=["ju@provedor.com"]),  # outra conta
            _person("people/3", "Igor", emails=["igor@a.com", "igor@b.com"], phones=["1"]),
        ]
        _google(people).import_contacts(session)
        session.commit()

        alive = contact_identity.alive(session)
        assert len([c for c in alive if c.name.startswith("Carol")]) == 1  # completou a Carol
        assert carol.external_id == "people/1"
        other = next(c for c in alive if c.email == "ju@provedor.com")
        assert other.parent_id == julia.id
        igor = next(c for c in alive if c.email == "igor@a.com")
        extra = next(c for c in alive if c.email == "igor@b.com")
        assert extra.parent_id == igor.id and extra.name == "Igor"

        _google(people).import_contacts(session)  # de novo: nada repetido
        session.commit()
        assert len(contact_identity.alive(session)) == len(alive)


def test_meeting_guest_with_another_email_becomes_a_subcontact(client):
    with client.app.state.db.session() as session:
        carol = Contact(name="Carol Dias", email="carol@cliente.com")
        session.add(carol)
        session.add(
            Meeting(
                title="Call",
                people=[{"name": "Carol Dias", "email": "carol.dias@provedor.com"}],
            )
        )
        session.commit()
        assert contact_links.link(session, "eu@tzolkin.com") == 1
        guest = next(c for c in contact_identity.alive(session) if c.email.startswith("carol.d"))
        assert guest.parent_id == carol.id
        assert contact_links.match(contact_identity.alive(session), "Carol Dias") is carol


def test_gallery_shows_the_photos_of_people(client):
    _new(client, name="Carol", icon="https://lh3.googleusercontent.com/carol=s100")
    images = client.get("/api/media").json()
    assert images[0] == {
        "url": "https://lh3.googleusercontent.com/carol=s100",
        "name": "Carol",
        "kind": "pessoa",
    }


def test_a_contact_with_only_a_name_takes_the_account_that_arrives(client):
    """A call cria "Igor Braga" só com o nome; o Google traz o Igor com e-mail: fica um."""
    with client.app.state.db.session() as session:
        session.merge(
            Credential(
                provider="google",
                data={"access_token": "a", "refresh_token": "r", "expires_at": 9999999999},
            )
        )
        igor = Contact(name="Igor Braga", source="meet")
        session.add(igor)
        session.commit()
        _google([_person("people/9", "Igor Braga", emails=["igor@aurora.com"])]).import_contacts(
            session
        )
        session.commit()
        alive = contact_identity.alive(session)
        assert [(c.id, c.email) for c in alive] == [(igor.id, "igor@aurora.com")]


def test_tidy_drops_name_only_copies_of_people_that_have_data(client):
    """Como ficou depois da sincronização antiga: o da call e o do Google, separados."""
    with client.app.state.db.session() as session:
        nelson = Contact(name="Nelson de Azevedo Lopes", source="meet")
        session.add(nelson)
        session.flush()
        kid = Contact(name="Nelson de Azevedo", source="meet", parent_id=nelson.id)
        real = Contact(name="Nelson de Azevedo Lopes", email="dev@x.com", source="google")
        helena = Contact(name="Helena Costa", source="meet")
        account = Contact(name="", email="helena.costa@empresa.com", source="google")
        session.add_all([kid, real, helena, account])
        session.flush()
        contact_identity.tidy(session)
        alive = contact_identity.alive(session)
        assert nelson not in alive and helena not in alive  # foram para a lixeira
        assert kid.parent_id == real.id
        assert account.name == "Helena Costa" and account.parent_id is None
        assert contact_identity.tidy(session) == 0


def test_merge_keeps_what_you_wrote_on_the_card_without_an_account(client):
    """O caso real: a ficha da call tem o papel e o projeto que você escreveu; a do
    Google tem o e-mail e a foto, aninhada embaixo. Viram uma só, sem perder nada."""
    with client.app.state.db.session() as session:
        card = Contact(name="Nelson de Azevedo Lopes", role="Colaborador", project_ids=["p1"])
        session.add(card)
        session.flush()
        google = Contact(
            name="Nelson de Azevedo Lopes",
            email="dev@x.com",
            icon="https://lh3/l.jpg",
            external_id="people/1",
            parent_id=card.id,
        )
        kid = Contact(name="Nelson de Azevedo", parent_id=card.id)
        session.add_all([google, kid])
        session.flush()
        contact_identity.tidy(session)
        alive = contact_identity.alive(session)
        assert card not in alive
        assert google.parent_id is None and google.role == "Colaborador"
        assert google.project_ids == ["p1"] and kid.parent_id == google.id


def test_deleted_contacts_are_not_recreated_by_the_meet_sync(client):
    daniela = _new(client, name="Daniela Barros")
    client.delete(f"/api/c/contatos/{daniela['id']}")
    with client.app.state.db.session() as session:
        session.add(Meeting(title="Call", source="meet", attendees="Daniela Barros, Igor Braga"))
        session.commit()
        assert contact_links.link(session, "eu@tzolkin.com") == 1  # só o Igor
        session.commit()
    names = {c["name"] for c in _contacts(client).values()}
    assert "Daniela Barros" not in names and "Igor Braga" in names


def test_deleting_a_contact_moves_its_subcontacts_up(client):
    empresa = _new(client, name="Aurora")
    joao = _new(client, name="João Vitor", parent_id=empresa["id"])
    marca = _new(client, name="Loja Horizonte", parent_id=joao["id"])
    client.delete(f"/api/c/contatos/{joao['id']}")
    assert _contacts(client)[marca["id"]]["parent_id"] == empresa["id"]


def test_tidy_frees_subcontacts_stuck_under_a_deleted_contact(client):
    with client.app.state.db.session() as session:
        gone = Contact(name="João Vitor", deleted_at=contact_identity.utcnow())
        session.add(gone)
        session.flush()
        stuck = Contact(name="Loja Horizonte", email="a@marca.com", parent_id=gone.id)
        session.add(stuck)
        session.commit()
        contact_identity.tidy(session)
        assert stuck.parent_id is None


def test_short_meet_name_is_the_person_with_the_full_name(client):
    with client.app.state.db.session() as session:
        nelson = Contact(
            name="Nelson de Azevedo Lopes", email="nelson@tzolkin.com", role="Colaborador"
        )
        short = Contact(name="Nelson de Azevedo", source="meet")
        session.add_all([nelson, short])
        session.commit()
        contact_identity.tidy(session)
        assert short.deleted_at is not None  # juntou no completo
        people = contact_identity.alive(session)
        assert contact_links.match(people, "Nelson de Azevedo") is nelson
        # Um nome só ("Nelson") não basta: pode ser qualquer Nelson.
        assert contact_identity.longer_name(people, "Nelson") is None


def test_empty_page_of_a_deleted_contact_goes_to_the_vault_trash(client, tmp_path):
    blank = _new(client, name="")
    written = _new(client, name="Com texto")
    folder = tmp_path / "cofre" / "Contatos"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Sem título.md").write_text(
        f"---\ngestao: contatos/{blank['id']}\n---\n\n", encoding="utf-8"
    )
    (folder / "Com texto.md").write_text(
        f"---\ngestao: contatos/{written['id']}\n---\n\nConheci no evento.\n", encoding="utf-8"
    )
    client.delete(f"/api/c/contatos/{blank['id']}")
    client.delete(f"/api/c/contatos/{written['id']}")
    assert not (folder / "Sem título.md").exists()
    assert (folder / "Com texto.md").exists()  # o que você escreveu fica


def test_page_of_a_merged_copy_follows_the_person(client, tmp_path):
    with client.app.state.db.session() as session:
        copy = Contact(name="Igor Braga", source="meet", deleted_at=contact_identity.utcnow())
        person = Contact(name="Igor Braga", email="igor@aurora.com")
        session.add_all([copy, person])
        session.commit()
        copy_id, person_id = copy.id, person.id
    page = tmp_path / "cofre" / "Contatos" / "Igor Braga.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(f"---\ngestao: contatos/{copy_id}\n---\n\n", encoding="utf-8")
    from gestao.services import record_pages
    from gestao.services.vault import Vault

    with client.app.state.db.session() as session:
        record_pages.sweep_deleted(session, Vault(tmp_path / "cofre"))
    assert f"gestao: contatos/{person_id}" in page.read_text(encoding="utf-8")
