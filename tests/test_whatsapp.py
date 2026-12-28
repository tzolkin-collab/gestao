"""Central de comunicações: WhatsApp pela Evolution, com a Evolution de mentira."""

import base64
import json
from datetime import UTC, datetime, timedelta

import httpx

from gestao.api import whatsapp as api
from gestao.integrations.evolution import Evolution
from gestao.models import Contact
from gestao.models.whatsapp import WaChat
from gestao.services import owner_gate, whatsapp

OWNER = dict(owner_gate.mark_headers())  # enviar é só do usuário
ANA = "5511988887777@s.whatsapp.net"


def _record(id_, text="", jid=ANA, mine=False, at=None, name="Ana", message=None):
    stamp = at or datetime.now(UTC) + timedelta(seconds=5)
    return {
        "key": {"id": id_, "remoteJid": jid, "fromMe": mine},
        "pushName": name,
        "message": message or {"conversation": text},
        "messageTimestamp": int(stamp.timestamp()),
    }


def test_normalize_reads_text_media_wrappers_and_skips_noise():
    assert whatsapp.normalize(_record("a", "oi"))["text"] == "oi"
    photo = whatsapp.normalize(
        _record(
            "b",
            message={
                "ephemeralMessage": {
                    "message": {"imageMessage": {"caption": "olha", "mimetype": "image/jpeg"}}
                }
            },
        )
    )
    assert (photo["kind"], photo["text"], photo["mime"]) == ("image", "olha", "image/jpeg")
    doc = whatsapp.normalize(
        _record(
            "c",
            message={
                "documentWithCaptionMessage": {
                    "message": {
                        "documentMessage": {"fileName": "a.pdf", "mimetype": "application/pdf"}
                    }
                }
            },
        )
    )
    assert (doc["kind"], doc["file_name"]) == ("document", "a.pdf")
    assert whatsapp.normalize(_record("d", message={"reactionMessage": {"text": "👍"}})) is None
    assert whatsapp.normalize(_record("e", "x", jid="status@broadcast")) is None
    # O identificador novo (@lid) vira o telefone quando a Evolution manda o par.
    lid = _record("f", "oi", jid="123@lid")
    lid["key"]["remoteJidAlt"] = ANA
    assert whatsapp.normalize(lid)["jid"] == ANA


def test_person_key_matches_the_same_number_written_differently():
    keys = {
        whatsapp.person_key(n)
        for n in ("5511988887777", "+55 (11) 98888-7777", "11 8888-7777", "551188887777")
    }
    assert keys == {"1188887777"}


def test_ingest_stores_once_counts_unread_and_links_the_contact(client):
    session = client.app.state.db.session()
    session.add(Contact(name="Ana Souza", phone="(11) 98888-7777", company="Aurora"))
    old = datetime.now(UTC) - timedelta(days=2)
    assert len(whatsapp.ingest(session, "pessoal", [_record("old", "antiga", at=old)])) == 1
    assert whatsapp.ingest(session, "pessoal", [_record("old", "antiga", at=old)]) == []
    whatsapp.ingest(session, "pessoal", [_record("n1", "nova"), _record("n2", "minha", mine=True)])
    session.commit()

    chat = whatsapp.chats(session, "pessoal")[0]
    assert chat["name"] == "Ana Souza" and chat["contact"]["company"] == "Aurora"
    assert chat["unread"] == 1  # a antiga chegou antes de a conversa existir aqui
    assert chat["phone"] == "+55 11 98888-7777"
    assert [m["text"] for m in whatsapp.messages(session, "pessoal", ANA)] == [
        "antiga",
        "nova",
        "minha",
    ]
    assert whatsapp.chats(session, "pessoal", "kali") == []
    assert whatsapp.chats(session, "pessoal", "8888")
    assert whatsapp.chats(session, "oficial") == []  # cada conta tem as suas conversas
    whatsapp.mark_read(session, "pessoal", ANA)
    assert session.get(WaChat, ("pessoal", ANA)).unread == 0

    # Conversa nova: contato do app que ainda não tem conversa, ou um número digitado.
    session.add(Contact(name="Bruno Lima", phone="21 97777-6666"))
    session.flush()
    taken = whatsapp.chats(session, "pessoal")
    assert [p["jid"] for p in whatsapp.people(session, "bruno", taken)] == [
        "5521977776666@s.whatsapp.net"
    ]
    assert whatsapp.people(session, "ana", taken) == []  # já tem conversa
    typed = whatsapp.people(session, "(31) 96666-5555", taken)
    assert typed[0]["jid"] == "5531966665555@s.whatsapp.net" and typed[0]["contact"] is None


def _evolution(handler):
    return Evolution(
        "https://evo.example", "chave", "Sales", transport=httpx.MockTransport(handler)
    )


def test_api_connects_by_qr_lists_fills_sends_and_serves_media(client, monkeypatch):
    seen = []

    def handler(request):
        path = request.url.path
        body = json.loads(request.content or b"{}")
        seen.append((path, body))
        assert request.headers["apikey"] == "chave"
        if path == "/instance/connectionState/Sales":
            return httpx.Response(200, json={"instance": {"state": "close"}})
        if path == "/instance/connect/Sales":
            return httpx.Response(200, json={"base64": "data:image/png;base64,QQ==", "code": "2@x"})
        if path == "/chat/findMessages/Sales":
            photo = _record("m2", message={"imageMessage": {"mimetype": "image/png"}})
            return httpx.Response(
                200, json={"messages": {"records": [_record("m1", "histórico"), photo]}}
            )
        if path == "/chat/findContacts/Sales":
            return httpx.Response(
                200,
                json=[
                    {"remoteJid": "120363@g.us", "pushName": "Time Aurora"},
                    {"remoteJid": "999@lid", "pushName": "Carla"},
                    {"remoteJid": ANA, "pushName": "Ana zap", "profilePicUrl": "https://x/a.jpg"},
                    {"remoteJid": "1@bot", "pushName": "Robô"},
                ],
            )
        if path == "/message/sendText/Sales":
            return httpx.Response(201, json=_record("s1", body["text"], mine=True))
        if path == "/chat/getBase64FromMediaMessage/Sales":
            return httpx.Response(201, json={"base64": base64.b64encode(b"PNG").decode()})
        return httpx.Response(404)

    monkeypatch.setattr(api, "build_evolution", lambda settings, account: _evolution(handler))
    assert client.get("/comunicacoes").status_code == 200
    assert client.get("/api/whatsapp/pessoal/status").json()["state"] == "close"
    qr = client.post("/api/whatsapp/pessoal/connect").json()
    assert qr["state"] == "connecting" and qr["image"].startswith("data:image/png")

    session = client.app.state.db.session()
    whatsapp.ingest(session, "pessoal", [_record("m0", "primeira")])
    session.commit()
    before = client.get("/api/whatsapp/changes").json()["version"]
    chats = client.get("/api/whatsapp/pessoal/chats").json()["chats"]
    assert chats[0]["jid"] == ANA and chats[0]["unread"] == 1

    # Abrir a conversa puxa o histórico dela uma vez e zera as não lidas.
    opened = client.get(f"/api/whatsapp/pessoal/chats/{ANA}/messages").json()
    assert {m["id"] for m in opened["messages"]} == {"m0", "m1", "m2"}
    client.get(f"/api/whatsapp/pessoal/chats/{ANA}/messages")
    assert [p for p, _ in seen].count("/chat/findMessages/Sales") == 1
    assert client.get("/api/whatsapp/pessoal/chats").json()["chats"][0]["unread"] == 0
    assert client.get("/api/whatsapp/changes").json()["version"] > before

    sent = client.post(
        f"/api/whatsapp/pessoal/chats/{ANA}/send", json={"text": " olá "}, headers=OWNER
    ).json()
    assert sent["ok"] and sent["messages"][-1]["text"] == "olá"
    assert ("/message/sendText/Sales", {"number": "5511988887777", "text": "olá"}) in seen
    assert (
        client.post(
            f"/api/whatsapp/pessoal/chats/{ANA}/send", json={"text": " "}, headers=OWNER
        ).status_code
        == 422
    )

    # A agenda do WhatsApp: quem tem número vem antes, e casa com o contato do app.
    session.add(Contact(name="Ana Souza", phone="11 98888-7777"))
    session.commit()
    book = client.get("/api/whatsapp/pessoal/contacts").json()
    assert [p["name"] for p in book["people"]] == ["Ana zap", "Carla", "Time Aurora"]
    assert book["people"][0]["contact"]["name"] == "Ana Souza" and book["total"] == 3
    groups = client.get("/api/whatsapp/pessoal/contacts?tipo=grupos").json()["people"]
    assert [p["jid"] for p in groups] == ["120363@g.us"]
    assert client.get("/api/whatsapp/pessoal/contacts?q=carl").json()["total"] == 1
    client.post("/api/whatsapp/pessoal/chats/999@lid/send", json={"text": "oi"}, headers=OWNER)
    assert ("/message/sendText/Sales", {"number": "999@lid", "text": "oi"}) in seen

    media = client.get("/api/whatsapp/pessoal/media/m2")
    assert media.content == b"PNG" and media.headers["content-type"] == "image/png"
    client.get("/api/whatsapp/pessoal/media/m2")  # da segunda vez, do disco
    assert [p for p, _ in seen].count("/chat/getBase64FromMediaMessage/Sales") == 1
    assert client.get("/api/whatsapp/pessoal/media/m1").status_code == 404  # texto não é arquivo


def test_without_evolution_the_page_says_what_is_missing(client):
    assert client.get("/api/whatsapp/pessoal/status").json() == {
        "configured": False,
        "state": "config",
        "mode": "baileys",
        "instance": "Sales",
    }
    assert client.get("/api/whatsapp/outra/status").status_code == 404
    answer = client.post("/api/whatsapp/pessoal/connect")
    assert answer.status_code == 409 and answer.json()["kind"] == "config"


# -- conta oficial e automações -------------------------------------------------------

BIA = "5521977776666@s.whatsapp.net"


def _official(handler):
    return Evolution(
        "https://evo.example",
        "chave",
        "Oficial",
        "oficial",
        transport=httpx.MockTransport(handler),
        meta={"token": "t", "number": "111", "businessId": "222"},
    )


def test_official_account_is_created_in_evolution_with_the_meta_data(client, monkeypatch):
    created = []

    def handler(request):
        if request.url.path == "/instance/connectionState/Oficial":
            return (
                httpx.Response(200, json={"instance": {"state": "open"}})
                if created
                else httpx.Response(404)
            )
        if request.url.path == "/instance/create":
            created.append(json.loads(request.content))
            return httpx.Response(201, json={"instance": {"instanceName": "Oficial"}})
        return httpx.Response(404)

    monkeypatch.setattr(api, "build_evolution", lambda settings, account: _official(handler))
    assert client.get("/api/whatsapp/oficial/status").json()["state"] == "missing"
    assert client.post("/api/whatsapp/oficial/connect").json() == {"ok": True, "state": "open"}
    assert created == [
        {
            "instanceName": "Oficial",
            "integration": "WHATSAPP-BUSINESS",
            "qrcode": False,
            "token": "t",
            "number": "111",
            "businessId": "222",
        }
    ]
    # Sem os dados da Meta, a tela diz quais variáveis faltam e nada é criado.
    bare = Evolution("https://evo.example", "chave", "Oficial", "oficial", meta={})
    assert bare.missing_meta == [
        "GESTAO_WHATSAPP_OFFICIAL_TOKEN",
        "GESTAO_WHATSAPP_OFFICIAL_NUMBER_ID",
        "GESTAO_WHATSAPP_OFFICIAL_BUSINESS_ID",
    ]
    page = client.get("/comunicacoes?conta=oficial").text
    assert 'data-account="oficial"' in page and 'data-wa-tab="auto"' in page
    assert 'data-wa-tab="auto"' not in client.get("/comunicacoes?conta=pessoal").text


def test_automations_are_registered_rehearsed_and_only_live_on_the_official_account(client):
    base = "/api/whatsapp/oficial/automations"
    assert client.get("/api/whatsapp/pessoal/automations").status_code == 422
    assert client.post(base, json={"name": "", "reply": "x"}).status_code == 422
    assert client.post(base, json={"name": "Sem palavra", "reply": "x"}).status_code == 422
    assert client.get(base).json()["automations"] == []  # a que falhou não ficou gravada

    price = client.post(
        base,
        json={
            "name": "Orçamento",
            "trigger": "keyword",
            "words": "orçamento, preço",
            "reply": "Oi {nome}! Já te mando os valores.",
            "active": True,
        },
    ).json()
    hello = client.post(
        base,
        json={"name": "Boas-vindas", "trigger": "first", "reply": "Bem-vindo!", "active": True},
    ).json()
    off = client.post(base, json={"name": "Tudo", "trigger": "any", "reply": "ok"}).json()
    assert price["active"] and not off["active"]  # nasce desligada se ninguém ligar

    tried = client.post(f"{base}/try", json={"text": "Qual o PRECO do site?", "name": "Ana Souza"})
    assert tried.json()["automation"]["id"] == price["id"]
    assert tried.json()["reply"] == "Oi Ana! Já te mando os valores."
    assert client.post(f"{base}/try", json={"text": "oi"}).json()["automation"] is None
    first = client.post(f"{base}/try", json={"text": "oi", "first": True}).json()
    assert first["automation"]["id"] == hello["id"]

    changed = client.put(f"{base}/{off['id']}", json={**off, "name": "Tudo mesmo", "active": True})
    assert changed.json()["name"] == "Tudo mesmo"
    assert client.post(f"{base}/try", json={"text": "oi"}).json()["automation"]["id"] == off["id"]
    assert client.delete(f"{base}/{off['id']}").json() == {"ok": True}
    assert len(client.get(base).json()["automations"]) == 2


def test_automation_engine_answers_fresh_messages_once_and_never_groups_or_history(client):
    from gestao.models.whatsapp import WaAutomation
    from gestao.services import whatsapp_automations as automations

    sent = []

    def handler(request):
        body = json.loads(request.content or b"{}")
        if request.url.path == "/message/sendText/Oficial":
            sent.append((body["number"], body["text"]))
            return httpx.Response(201, json=_record(f"r{len(sent)}", body["text"], mine=True))
        return httpx.Response(404)

    evolution = _official(handler)
    session = client.app.state.db.session()
    session.add(
        WaAutomation(
            account="oficial",
            name="Orçamento",
            trigger="keyword",
            words="orçamento",
            reply="Oi {nome}!",
            active=True,
            cooldown_minutes=60,
        )
    )
    session.flush()

    old = datetime.now(UTC) - timedelta(hours=2)
    now = datetime.now(UTC)
    arrived = whatsapp.ingest(
        session,
        "oficial",
        [
            _record("a1", "quero um orcamento", jid=BIA, name="Bia Lima", at=now),
            _record("a2", "orçamento", jid="120@g.us", at=now),  # grupo
            _record("a3", "orçamento antigo", jid=ANA, at=old),  # histórico
            _record("a4", "orçamento", jid=ANA, mine=True, at=now),  # eu mesmo
        ],
    )
    assert automations.run(evolution, session, arrived) == 1
    assert sent == [("5521977776666", "Oi Bia!")]
    # A resposta entra na conversa, e a mesma pessoa não recebe de novo dentro do intervalo.
    assert whatsapp.messages(session, "oficial", BIA)[-1]["text"] == "Oi Bia!"
    again = whatsapp.ingest(session, "oficial", [_record("a5", "orçamento?", jid=BIA, at=now)])
    assert automations.run(evolution, session, again) == 0 and len(sent) == 1
    automation = automations.listing(session, "oficial")[0]
    assert automation.runs == 1 and automations.history(session, automation.id)[0]["ok"]

    # Fora do expediente: antes das 9h, depois das 18h e no fim de semana.
    automation.start, automation.end = "09:00", "18:00"
    monday = datetime(2026, 12, 21, 12, 0).astimezone()
    assert not automations.outside_hours(automation, monday)
    assert automations.outside_hours(automation, monday.replace(hour=20))
    assert automations.outside_hours(automation, monday.replace(day=20))  # domingo


def test_contact_without_phone_gets_the_number_of_the_chat_with_the_same_name(client):
    session = client.app.state.db.session()
    # Entrou numa call do Meet só pelo nome, mais longo que o nome no WhatsApp.
    session.add(Contact(name="Valdemir Martins Contabilidade", source="meet"))
    session.add(Contact(name="Carol", source="meet"))  # só o primeiro nome: não identifica
    session.add(Contact(name="Bruno Lima", phone="21 97777-6666"))
    session.add(Contact(name="Bruno Lima Filho", source="meet"))  # o número já é do Bruno
    session.add(Contact(name="Davi Reis", source="meet"))  # duas conversas com esse nome
    session.flush()
    chats = [
        ("h", "553170000001@s.whatsapp.net", "Valdemir Martins"),
        ("c", "5531911112222@s.whatsapp.net", "Carol"),
        ("b", "5521977776666@s.whatsapp.net", "Bruno Lima"),
        ("d1", "5531933334444@s.whatsapp.net", "Davi Reis"),
        ("d2", "5531955556666@s.whatsapp.net", "Davi Reis"),
        ("g", "12345@g.us", "Valdemir Martins"),
    ]
    whatsapp.ingest(session, "pessoal", [_record(i, "oi", jid=j, name=n) for i, j, n in chats])
    whatsapp.ingest(session, "oficial", [_record("h2", "oi", jid=chats[0][1], name=chats[0][2])])
    assert whatsapp.link_contacts(session) == 1
    phones = {c.name: c.phone for c in session.query(Contact)}
    assert phones["Valdemir Martins Contabilidade"] == "+55 31 7000-0001"
    assert not phones["Carol"] and not phones["Bruno Lima Filho"] and not phones["Davi Reis"]
    assert whatsapp.link_contacts(session) == 0  # rodar de novo não muda nada
    assert whatsapp.chats(session, "pessoal", "valdemir")[0]["contact"] is not None


# -- grupos e mensagens que chegaram com o PC desligado ---------------------------------

TEAM = "120363@g.us"


def test_groups_are_switched_on_without_touching_the_other_options(client, monkeypatch):
    now = {"groupsIgnore": True, "readMessages": True, "msgCall": "ocupado", "id": "x"}
    sent = []

    def handler(request):
        path = request.url.path
        if path == "/settings/find/Sales":
            return httpx.Response(200, json=now)
        if path == "/settings/set/Sales":
            sent.append(json.loads(request.content))
            now.update(sent[-1])
            return httpx.Response(201, json={})
        if path == "/webhook/find/Sales":
            return httpx.Response(200, json={"enabled": True, "url": "https://bot.example"})
        if path == "/n8n/find/Sales":
            return httpx.Response(200, json=[{"enabled": False}])
        if path == "/typebot/find/Sales":
            return httpx.Response(400, json={"message": "Typebot is disabled"})
        if path == "/dify/find/Sales":
            return httpx.Response(500, text="erro")
        return httpx.Response(404)

    monkeypatch.setattr(api, "build_evolution", lambda settings, account: _evolution(handler))
    url = "/api/whatsapp/pessoal/groups"
    assert client.get(url).json() == {"on": False, "listeners": ["um webhook", "Dify?"]}
    assert client.post(url, json={"on": True}).json() == {"ok": True, "on": True}
    assert sent == [
        {
            "rejectCall": False,
            "groupsIgnore": False,
            "alwaysOnline": False,
            "readMessages": True,
            "readStatus": False,
            "syncFullHistory": False,
            "msgCall": "ocupado",
        }
    ]


def test_sync_goes_back_until_what_it_already_has(client, monkeypatch):
    monkeypatch.setattr(whatsapp, "PAGE", 3)
    start = datetime.now(UTC)
    box = [_record(f"m{i}", str(i), at=start + timedelta(seconds=i)) for i in range(1, 5)]
    pages = []

    def handler(request):
        body = json.loads(request.content)
        pages.append(body["page"])
        first = (body["page"] - 1) * body["offset"]
        newest = sorted(box, key=lambda r: -r["messageTimestamp"])
        return httpx.Response(200, json=newest[first : first + body["offset"]])

    session = client.app.state.db.session()
    evolution = _evolution(handler)
    assert len(whatsapp.sync(evolution, session)) == 3 and pages == [1]  # não puxa o passado
    pages.clear()
    assert whatsapp.sync(evolution, session) == [] and pages == [1]
    # O PC ficou desligado e chegaram oito: três páginas, sem perder nenhuma.
    box += [_record(f"n{i}", str(i), at=start + timedelta(seconds=10 + i)) for i in range(8)]
    pages.clear()
    ids = {m["id"] for m in whatsapp.sync(evolution, session)}
    assert {f"n{i}" for i in range(8)} <= ids and pages[:3] == [1, 2, 3]


def test_a_new_group_gets_its_name_from_the_address_book(client):
    def handler(request):
        if request.url.path == "/chat/findContacts/Sales":
            return httpx.Response(200, json=[{"remoteJid": TEAM, "pushName": "Time Aurora"}])
        return httpx.Response(200, json=[{"remoteJid": TEAM}])

    whatsapp._directory.clear()
    session = client.app.state.db.session()
    whatsapp.ingest(session, "pessoal", [_record("g1", "bom dia", jid=TEAM, name="Bia")])
    whatsapp.sync_names(_evolution(handler), session)
    chat = whatsapp.chats(session, "pessoal")[0]
    assert chat["name"] == "Time Aurora" and chat["group"]
    assert whatsapp.messages(session, "pessoal", TEAM)[0]["sender"] == "Bia"
    whatsapp._directory.clear()
