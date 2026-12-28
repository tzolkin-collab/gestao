"""O e-mail de um contato, procurado no Gmail quando o cadastro não tem."""

import httpx
from pydantic import SecretStr

from gestao.integrations.google import MAIL_SCOPE, GoogleConnector
from gestao.models import Contact, Credential
from gestao.services import contact_mail

SHARE = {
    "headers": [
        '"Valdemir Martins Cont... (via Google Docs)" <drive-shares-dm-noreply@google.com>',
        "tzolkin@example.com",
    ],
    "snippet": "Compartilhar um documento? Valdemir Martins Contabilidade "
    "(valdemirmartinscontabilidade@example.com) está solicitando acesso",
}


def test_picks_the_address_that_carries_the_name():
    name = "Valdemir Martins Contabilidade"
    assert contact_mail.pick(name, [SHARE], "tzolkin@example.com") == (
        "valdemirmartinscontabilidade@example.com",
        ["valdemirmartinscontabilidade@example.com"],
    )
    # O remetente com o nome da pessoa vale, mesmo com o endereço sem relação.
    wrote = {"headers": ["Daniela Barros <dani.b@empresa.com>"], "snippet": ""}
    assert contact_mail.pick("Daniela Barros", [wrote])[0] == "dani.b@empresa.com"
    # Dois endereços possíveis: o app não escolhe.
    other = {"headers": ["Daniela Barros <daniela@outra.com>"], "snippet": ""}
    address, options = contact_mail.pick("Daniela Barros", [wrote, other])
    assert address == "" and len(options) == 2
    # Quem só aparece na mesma mensagem não é a pessoa.
    crowd = {"headers": ["Carol Dias <carol@aurora.com>"], "snippet": "Daniela Barros vai"}
    assert contact_mail.pick("Daniela Barros", [crowd]) == ("", [])
    assert not contact_mail.searchable("Rafael") and contact_mail.searchable("Rafael Lima")


def _google(messages, scope=MAIL_SCOPE, asked=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            if asked is not None:
                asked.append(request.url.params["q"])
            hit = "Valdemir" in request.url.params["q"]
            return httpx.Response(200, json={"messages": [{"id": "m1"}] if hit else []})
        message = messages[0]
        headers = [{"name": "From", "value": v} for v in message["headers"]]
        return httpx.Response(
            200, json={"payload": {"headers": headers}, "snippet": message["snippet"]}
        )

    return GoogleConnector("id", SecretStr("segredo"), httpx.MockTransport(handler))


def _connect(session, scope):
    data = {"access_token": "a", "refresh_token": "r", "expires_at": 9999999999}
    data.update({"scope": scope, "email": "tzolkin@example.com"})
    session.merge(Credential(provider="google", data=data))


def test_fills_the_missing_email_measures_and_tells(client):
    contact_mail.forget()
    asked: list[str] = []
    with client.app.state.db.session() as session:
        _connect(session, MAIL_SCOPE)
        hay = Contact(name="Valdemir Martins Contabilidade", phone="+55 31 7000-0001")
        session.add_all([hay, Contact(name="Daniela Barros"), Contact(name="Rafael")])
        session.add(Contact(name="Carol Dias", email="carol@aurora.com"))
        session.commit()
        google = _google([SHARE], asked=asked)
        text = contact_mail.run(google, session)
        session.commit()
        assert hay.email == "valdemirmartinscontabilidade@example.com"
        assert text == (
            "E-mails no Gmail: 3 contato(s) sem e-mail; 1 achado(s), 1 sem resultado "
            "(Daniela Barros), 1 só com o primeiro nome (Rafael)."
        )
        assert asked == ['"Valdemir Martins Contabilidade"', '"Daniela Barros"']
        # Quem não foi achado não é procurado de novo no mesmo dia.
        again = contact_mail.run(google, session)
        assert len(asked) == 2 and "1 já procurado(s) hoje" in again
    (notice,) = [n for n in client.get("/api/avisos").json() if n["level"] == "info"]
    assert notice["text"] == (
        "E-mail de Valdemir Martins Contabilidade identificado no seu Gmail: "
        "valdemirmartinscontabilidade@example.com."
    )


def test_asks_to_reconnect_when_gmail_was_not_allowed(client):
    contact_mail.forget()
    with client.app.state.db.session() as session:
        _connect(session, "https://www.googleapis.com/auth/calendar.readonly")
        session.add(Contact(name="Daniela Barros"))
        session.commit()
        text = contact_mail.run(_google([]), session)
        assert text.startswith("E-mails no Gmail: reconecte o Google em Integrações")
    warn = [n for n in client.get("/api/avisos").json() if n["key"] == "gmail:permissao"]
    assert warn and warn[0]["text"].startswith("1 contato(s) sem e-mail: reconecte o Google")
