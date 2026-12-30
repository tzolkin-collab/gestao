"""Os apps YouTube e Instagram: aprovar, responder sem repetir, seguir, agenda e números."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from fake_social import FakeInstagram, FakeYouTube
from gestao.integrations.instagram import Instagram
from gestao.integrations.youtube import YouTube
from gestao.models import SocialComment, SocialPost, SocialRule
from gestao.services import (
    agent_actions,
    app_keys,
    packages,
    social,
    social_numbers,
    social_rules,
    social_store,
)

SCREEN = {"origin": "http://testserver"}
NOW = datetime.now(UTC)
RULE = {
    "words": "guia",
    "dm_text": "Me segue e responde QUERO.",
    "public_text": "Te mandei, {nome}.",
    "ask_follow": True,
    "reply_words": "quero",
    "link_text": "https://site.com/?utm_content={video}",
    "remind_text": "Falta seguir.",
    "remind_button": "Já segui",
}


@pytest.fixture
def world(client):
    """O app com os dois instalados, e os avisos guardados."""
    for key in ("youtube", "instagram"):
        assert client.post(f"/api/packages/{key}/install", headers=SCREEN).status_code == 200

    class World:
        settings = client.app.state.settings
        session = client.app.state.db.session()
        told: list[tuple[str, str, str]] = []

        def rule(self, network="instagram", on=True, **change):
            rule = social.save_rule(self.session, network, {**RULE, **change})
            social.switch_rule(self.session, rule, on, NOW - timedelta(hours=1))
            return rule

        def run(self, fake, now=NOW):
            network = "youtube" if isinstance(fake, FakeYouTube) else "instagram"
            if network == "youtube":
                tokens = {"access_token": "a", "refresh_token": "r", "expires_at": 9e18}
                made = YouTube("id", "s", tokens, fake.transport)
            else:
                state = social_store.state(self.session, network)
                first = {
                    "access_token": fake.token,
                    "renewed_at": now.timestamp(),
                    "expires_at": 9e18,
                }
                made = Instagram(state.get("tokens") or first, fake.transport)
                social_store.keep(self.session, network, {"tokens": made.tokens, **state})
            tell = lambda *said: self.told.append(said)  # noqa: E731
            return social.sync(self.session, self.settings, network, tell, made, now, pause=0)

        def one(self):
            self.session.expire_all()
            return self.session.scalars(select(SocialComment).order_by(SocialComment.id)).first()

    made = World()
    made.told = []
    yield made
    made.session.close()


def _instagram() -> FakeInstagram:
    fake = FakeInstagram(NOW)
    fake.post("v1", "Meu vídeo", views=500)
    return fake


def test_a_comment_waits_for_the_person_before_anything_goes_out(world, client, monkeypatch):
    fake = _instagram()
    world.rule()
    fake.comment("c1", "v1", "ana", "Quero o GUIA!")
    world.run(fake)
    assert world.one().state == "pending" and not fake.sent and not fake.replies
    assert (
        "Instagram",
        "1 resposta espera o seu sim.",
        "/pagina/instagram?aba=comentarios",
    ) in world.told
    page = client.get("/pagina/instagram?aba=comentarios")
    assert page.status_code == 200
    # Um agente que chama a API não aprova: falta a prova de que foi a tela.
    app_keys.save(world.session, packages.page_of("instagram"), {"token": fake.token})
    world.session.commit()
    address = f"/api/redes/instagram/comentarios/{world.one().id}"
    assert client.post(address, json={"dm_text": "Oi"}).status_code == 403
    state = social_store.state(world.session, "instagram")
    social_store.keep(world.session, "instagram", {**state, "pasted": fake.token})
    monkeypatch.setattr(social, "Instagram", lambda tokens: Instagram(tokens, fake.transport))
    said = client.post(address, json={"dm_text": "Oi, ana", "public_text": ""}, headers=SCREEN)
    assert said.json() == {"message": "Respondido."}
    assert fake.sent == [("c1", {"text": "Oi, ana"})] and not fake.replies
    assert client.post(address, json={"dm_text": "De novo"}, headers=SCREEN).status_code == 422


def test_the_link_only_goes_to_who_follows(world):
    fake = _instagram()
    world.rule(auto=True)
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    assert fake.sent == [("c1", {"text": "Me segue e responde QUERO."})]
    assert fake.replies == [("c1", "Te mandei, ana.")]
    world.run(fake)
    assert len(fake.sent) == 1  # sem resposta, silêncio
    fake.says("ana", "oi, tudo bem?")
    world.run(fake)
    assert len(fake.sent) == 1  # conversa de verdade fica para a pessoa
    fake.says("ana", "Quero")
    world.run(fake)
    world.run(fake)
    assert fake.sent[1] == (
        "p-ana",
        {
            "text": "Falta seguir.",
            "quick_replies": [{"content_type": "text", "title": "Já segui", "payload": "SEGUI"}],
        },
    )
    assert len(fake.sent) == 2  # a mesma mensagem não rende dois lembretes
    fake.followers.add("p-ana")
    fake.says("ana", "Já segui")
    world.run(fake)
    world.run(fake)
    assert fake.sent[2:] == [("p-ana", {"text": "https://site.com/?utm_content=v1"})]
    assert world.one().state == "done"
    found = social.report(world.session, "instagram", NOW)
    assert (found["comments"], found["answered"], found["links"]) == (1, 1, 1)


def test_the_same_notice_twice_and_the_same_person_twice_send_once(world):
    fake = _instagram()
    world.rule(auto=True)
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    fake.comment("c2", "v1", "ana", "guia por favor")
    fake.comment("c3", "v1", "bia", "guiado")  # não é a palavra
    fake.comment("c4", "v1", "loja", "guia")  # a própria conta
    world.run(fake)
    world.run(fake)
    assert [to for to, _ in fake.sent] == ["c1"]


def test_history_is_never_answered(world):
    fake = _instagram()
    fake.comment("c1", "v1", "ana", "guia", at=NOW - timedelta(hours=3))
    world.rule(auto=True)
    world.run(fake)
    assert world.one().state == "new" and not fake.sent


def test_a_temporary_failure_retries_and_a_doubt_never_repeats(world):
    fake = _instagram()
    world.rule(auto=True, ask_follow=False)
    fake.comment("c1", "v1", "ana", "guia")
    fake.fail["POST /messages"] = httpx.ReadTimeout("sem resposta")
    world.run(fake)
    assert world.one().state == "queued" and not fake.sent
    world.run(fake)
    assert not fake.sent  # ainda não deu a hora de tentar
    fake.fail["POST /replies"] = httpx.ReadTimeout("sem resposta")
    world.run(fake, NOW + timedelta(minutes=5))
    assert len(fake.sent) == 1 and world.one().state == "done"
    assert "não respondeu" in world.one().error
    world.run(fake, NOW + timedelta(hours=1))
    assert len(fake.sent) == 1 and not fake.replies


def test_an_app_closed_in_the_middle_asks_the_person(world):
    fake = _instagram()
    fake.comment("c1", "v1", "ana", "oi")
    world.run(fake)
    comment = world.one()
    comment.state, comment.public_text = "sending", "Oi"
    world.session.commit()
    world.run(fake)
    assert world.one().state == "unsure" and not fake.replies


def test_the_platform_deadlines(world):
    fake = _instagram()
    world.rule(auto=True)
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    fake.followers.add("p-ana")
    fake.says("ana", "quero", at=NOW + timedelta(hours=1))
    world.run(fake, NOW + timedelta(hours=26))
    assert len(fake.sent) == 1 and "24 horas" in world.one().error
    fake.comment("c2", "v1", "bia", "guia", at=NOW)
    world.run(fake, NOW + timedelta(days=8))
    late = world.session.scalar(select(SocialComment).where(SocialComment.external_id == "c2"))
    assert late.state == "expired" and len(fake.sent) == 1


def test_the_token_renews_itself_and_warns_when_it_cannot(world):
    fake = _instagram()
    world.run(fake)
    fake.fail["GET /refresh_access_token"] = httpx.Response(500, json={})
    later = NOW + timedelta(days=8)
    assert world.run(fake, later) == "Instagram atualizado."  # o antigo ainda vale
    assert [t for t, *_ in world.told] == ["Instagram: não renovei o acesso"]
    world.run(fake, later)
    assert fake.refreshed == 1
    assert (
        social_store.state(world.session, "instagram")["tokens"]["access_token"] == "token-novo-1"
    )
    fake.token = "revogado"
    said = world.run(fake, later)
    assert "venceu" in said
    world.run(fake, later)
    assert [t for t, *_ in world.told].count("Instagram desconectado") == 1


def test_people_are_forgotten_after_ninety_days(world):
    fake = _instagram()
    world.rule(auto=True)
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    world.run(fake, NOW + timedelta(days=91))
    comment = world.one()
    assert (comment.author, comment.text, comment.person_id) == ("", "", "")
    assert comment.external_id == "c1"  # o número fica: é o que impede responder de novo


def test_a_rule_that_would_answer_itself_is_refused(world, client):
    def said(**change):
        address = "/api/redes/instagram/regras"
        return client.post(address, json={**RULE, **change}, headers=SCREEN)

    assert "responderia a si mesma" in said(public_text="Olha o Guia!").json()["detail"]
    assert "Falta a mensagem com o link" in said(link_text="").json()["detail"]
    assert said(words=" , ").status_code == 422
    made = said()
    assert "desligada" in made.json()["message"]
    rule = world.session.get(SocialRule, made.json()["id"])
    assert not rule.active and not rule.auto
    switch = f"/api/redes/instagram/regras/{rule.id}/ligar"
    assert client.post(switch, json={"on": True}).status_code == 403
    assert client.post(switch, json={"on": True}, headers=SCREEN).json()["on"] is True


def test_instagram_posts_only_after_the_yes_and_at_the_hour(world):
    fake = _instagram()
    at = NOW + timedelta(hours=2)
    data = {"media": "https://site.com/v.mp4", "text": "Legenda", "publish_at": at.isoformat()}
    post = social.save_post(world.session, world.settings, "instagram", data)
    world.run(fake, at)
    assert not fake.containers  # rascunho não sai
    social.approve_post(world.session, post)
    world.run(fake, at - timedelta(minutes=5))
    assert fake.containers["c-0"]["media_type"] == "REELS" and not fake.published
    world.run(fake, at)
    world.run(fake, at)
    assert fake.published == ["c-0"] and post.state == "done"
    late = social.save_post(world.session, world.settings, "instagram", data)
    social.approve_post(world.session, late)
    world.run(fake, at + timedelta(hours=7))
    assert late.state == "late" and len(fake.published) == 1


def test_youtube_answers_in_the_comment_and_skips_what_was_answered(world):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    world.rule("youtube", auto=True, public_text="O link está no perfil, {nome}.")
    fake.comment("c1", "v1", "ana", "quero o guia")
    fake.comment("c2", "v1", "bia", "guia", answered=True)
    assert world.run(fake) == "YouTube atualizado."
    world.run(fake)
    assert fake.replies == [("c1", "O link está no perfil, @ana.")]


def _linked(world):
    state = social_store.state(world.session, "youtube")
    social_store.keep(world.session, "youtube", {**state, "tokens": {"access_token": "a"}})


def test_the_report_compares_the_period_with_the_one_before(world, client):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    fake.videos[0]["player"] = {"embedWidth": "225", "embedHeight": "400"}
    fake.daily = [5] * 28 + [10] * 21 + [20] * 7
    world.run(fake)
    stats = social_store.state(world.session, "youtube")["stats"]
    found = social_numbers.period(stats, 28)
    cards = {c["key"]: c for c in found["cards"]}
    assert cards["views"]["value"] == 21 * 10 + 7 * 20 and cards["views"]["change"] == 150
    assert cards["minutes"]["value"] == "11 h 40 min" and cards["followers"]["value"] == "+28"
    assert cards["likes"]["value"] == 0 and cards["likes"]["change"] == 0
    assert len(found["chart"]) == 28 and found["chart"][-1]["high"] == 100
    assert [s["label"] for s in found["sources"]] == [
        "Feed de Shorts",
        "Busca do YouTube",
        "Outros",
    ]
    week = social_numbers.period(stats, 7)
    assert week["cards"][0]["value"] == 140 and week["cards"][0]["change"] == 100
    _linked(world)
    said = agent_actions.social_text(world.session, "youtube", "resumo")
    assert "relatório de 28 dias" in said and "Feed de Shorts 60%" in said
    page = client.get("/pagina/youtube?dias=7&ordem=vistos").text
    assert "Últimos 7 dias" in page and "Feed de Shorts" in page and "is-short" in page
    assert "42%" in page and "0:14" in page


def test_a_new_channel_shows_the_live_numbers_instead_of_zeros(world, client):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 87)
    fake.daily = [0] * 56
    world.run(fake)
    _linked(world)
    page = client.get("/pagina/youtube").text
    assert "Agora no canal" in page and ">87<" in page
    assert "uns 3 dias depois" in page and "De onde vem o público</h3>" not in page


def test_the_photo_of_who_commented_is_kept_and_forgotten(world):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1)
    fake.comment("c1", "v1", "ana", "oi")
    world.run(fake)
    row = world.one()
    assert row.photo == "https://yt3.ggpht.com/ana"
    row.photo = ""  # lido antes de o app guardar fotos
    world.session.commit()
    world.run(fake)
    assert world.one().photo == "https://yt3.ggpht.com/ana"
    world.run(fake, NOW + timedelta(days=91))
    assert world.one().photo == ""


def test_a_database_from_before_the_photos_opens_and_gets_them(world, client):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1)
    fake.comment("c1", "v1", "ana", "oi")
    world.run(fake)
    world.session.commit()
    db = client.app.state.db
    with db.engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE social_comments DROP COLUMN photo")
    db.create_schema()
    world.session.expire_all()
    _linked(world)
    assert client.get("/pagina/youtube?aba=comentarios&ver=todos").status_code == 200
    world.run(fake)
    assert world.one().photo == "https://yt3.ggpht.com/ana"


def test_approving_all_sends_what_was_on_the_screen(world, client, monkeypatch):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    fake.video("v2", "Segundo", 5)
    world.rule("youtube", public_text="Oi, {nome}.")
    for key, video, who in (("c1", "v1", "ana"), ("c2", "v2", "bia"), ("c3", "v2", "caio")):
        fake.comment(key, video, who, "guia")
    world.run(fake)
    state = social_store.state(world.session, "youtube")
    tokens = {"access_token": "a", "refresh_token": "r", "expires_at": 9e18}
    social_store.keep(world.session, "youtube", {**state, "tokens": tokens})
    page = client.get("/pagina/youtube?aba=comentarios").text
    assert "Aprovar as 3 respostas" in page
    page = client.get("/pagina/youtube?aba=comentarios&video=v2").text
    assert "Aprovar as 2 respostas" in page and "@ana" not in page and "Segundo" in page
    ids = {c.author: c.id for c in world.session.scalars(select(SocialComment))}
    monkeypatch.setattr(social, "client_for", lambda *_: YouTube("id", "s", tokens, fake.transport))
    address = "/api/redes/youtube/comentarios/aprovar"
    bad = [{"id": ids["@ana"], "public_text": "Oi"}, {"id": ids["@bia"], "public_text": ""}]
    assert client.post(address, json={"items": bad}, headers=SCREEN).status_code == 422
    assert client.post(address, json={"items": bad}).status_code == 403
    assert not fake.replies
    good = [{"id": ids["@ana"], "public_text": "Mudei, ana"}]
    good.append({"id": ids["@bia"], "public_text": "Oi, @bia."})
    said = client.post(address, json={"items": good}, headers=SCREEN).json()["message"]
    assert said == "2 respostas aprovadas. Saem em seguida."
    assert sorted(fake.replies) == [("c1", "Mudei, ana"), ("c2", "Oi, @bia.")]
    assert client.post(address, json={"items": good}, headers=SCREEN).status_code == 422


def test_changing_the_rule_changes_what_still_waits_for_the_yes(world):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    rule = world.rule("youtube", public_text="Texto antigo, {nome}.")
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    assert world.one().public_text == "Texto antigo, @ana."
    social.save_rule(world.session, "youtube", {**RULE, "public_text": "Novo, {nome}."}, rule)
    assert world.one().public_text == "Novo, @ana." and not fake.replies
    world.one().state = "done"
    social.save_rule(world.session, "youtube", {**RULE, "public_text": "Outro."}, rule)
    assert world.one().public_text == "Novo, @ana."


def test_who_answers_with_the_instagram_is_kept_to_be_called(world, client):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    world.rule("youtube", auto=True, public_text="Oi, {nome}! Me diz o seu Instagram?")
    fake.comment("c1", "v1", "ana", "guia")
    world.run(fake)
    assert world.one().state == "done" and world.one().last_message == ""
    fake.back("c1", "ana", "@MeuCanal é @ana.silva_.")
    world.told.clear()
    world.run(fake)
    world.run(fake)
    assert [said[1] for said in world.told] == ["@ana é @ana.silva_"]
    assert world.one().last_message == "é @ana.silva_."
    state = social_store.state(world.session, "youtube")
    social_store.keep(world.session, "youtube", {**state, "tokens": {"access_token": "a"}})
    page = client.get("/pagina/youtube?aba=comentarios&ver=instagram").text
    assert "https://www.instagram.com/ana.silva_/" in page and "intruso" not in page
    assert "mandou o Instagram" in client.get("/pagina/youtube?aba=automacao").text
    assert len(fake.replies) == 1


def test_the_instagram_is_only_what_looks_like_one():
    assert social.handle("https://instagram.com/loja_x?igsh=1") == "loja_x"
    assert social.handle("já segui, sou @bia") == "bia"
    assert social.handle("ana@email.com") == social.handle("pronto") == ""


def test_a_reply_without_an_answer_from_youtube_is_not_repeated(world):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Primeiro", 1000)
    world.rule("youtube", auto=True)
    fake.comment("c1", "v1", "ana", "guia")
    fake.fail["POST comments"] = httpx.ReadTimeout("sem resposta")
    world.run(fake)
    world.run(fake, NOW + timedelta(hours=1))
    assert world.one().state == "unsure" and not fake.replies


def test_youtube_schedules_the_video_itself(world, client):
    fake = FakeYouTube(NOW)
    sent = client.put(
        "/api/redes/youtube/arquivo?nome=../../Meu vídeo.mp4", content=b"filme", headers=SCREEN
    )
    name = sent.json()["media"]
    assert "/" not in name and (social.media_folder(world.settings) / name).read_bytes() == b"filme"
    bad = client.put("/api/redes/youtube/arquivo?nome=virus.exe", content=b"x", headers=SCREEN)
    assert bad.status_code == 422
    at = NOW + timedelta(days=1)
    data = {"media": name, "title": "Novo", "text": "", "kids": "nao", "publish_at": at.isoformat()}
    assert (
        client.post(
            "/api/redes/youtube/agenda", json={**data, "kids": ""}, headers=SCREEN
        ).status_code
        == 422
    )
    post = social.save_post(world.session, world.settings, "youtube", data)
    social.approve_post(world.session, post)
    world.run(fake)
    (body, film) = fake.uploads[0]
    assert film == b"filme"
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == at.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert post.state == "scheduled"
    world.run(fake, at + timedelta(minutes=1))
    assert post.state == "done" and len(fake.uploads) == 1


def test_editing_a_video_keeps_what_the_screen_does_not_show():
    fake = FakeYouTube(NOW)
    fake.video("v1", "Velho", 10)
    client = YouTube("id", "s", {"access_token": "a", "expires_at": 9e18}, fake.transport)
    client.edit("v1", "Novo", "Texto", "unlisted")
    sent = fake.updates[0]
    assert sent["snippet"]["tags"] == ["a", "b"] and sent["snippet"]["categoryId"] == "28"
    assert sent["status"] == {"embeddable": True, "license": "youtube", "privacyStatus": "unlisted"}


def test_the_week_comes_from_the_daily_readings(world):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Antigo", 1000, age=60)
    world.run(fake)
    fake.videos[0]["statistics"]["viewCount"] = "1500"
    world.run(fake, NOW + timedelta(days=7))
    found = social.report(world.session, "youtube", NOW + timedelta(days=7))
    assert found["views"] == 500 and found["followers"] == 0
    assert found["rows"][0]["media"].retention == 41.6


def test_every_tab_opens_and_removing_the_app_erases_it(world, client):
    fake = _instagram()
    rule = world.rule()
    fake.comment("c1", "v1", "ana", "<b>guia</b>")
    app_keys.save(world.session, packages.page_of("instagram"), {"token": fake.token})
    world.session.commit()
    world.run(fake)
    data = {"media": "https://site.com/v.mp4", "text": "Legenda"}
    social.save_post(world.session, world.settings, "instagram", data)
    for tab in (
        "",
        "?aba=comentarios",
        "?aba=comentarios&ver=todos",
        "?aba=automacao",
        "?aba=agenda",
    ):
        page = client.get(f"/pagina/instagram{tab}")
        assert page.status_code == 200 and fake.token not in page.text
        assert "<b>guia</b>" not in page.text
    assert rule.name in client.get("/pagina/instagram?aba=automacao").text
    assert client.post("/api/packages/instagram/remove", headers=SCREEN).status_code == 200
    world.session.expire_all()
    assert not world.session.scalars(select(SocialComment)).all()
    assert not world.session.scalars(select(SocialPost)).all()
    assert not app_keys.values(world.session, "instagram")
    assert client.post("/api/redes/instagram/sincronizar", headers=SCREEN).status_code == 404


def test_connecting_the_channel_uses_the_state_and_pkce(world, client, monkeypatch):
    opened = []
    fake = FakeYouTube(NOW)
    monkeypatch.setattr("gestao.api.social.webbrowser.open", opened.append)
    real = YouTube
    monkeypatch.setattr("gestao.api.social.YouTube", lambda a, b: real(a, b, None, fake.transport))
    assert client.post("/api/redes/youtube/conectar", headers=SCREEN).status_code == 422
    keys = {"client_id": "meu-id", "client_secret": "meu-segredo"}
    assert client.post("/api/chaves/youtube", json=keys, headers=SCREEN).status_code == 200
    assert client.post("/api/redes/youtube/conectar", headers=SCREEN).status_code == 200
    asked = httpx.URL(opened[0]).params
    assert asked["code_challenge_method"] == "S256" and "meu-segredo" not in opened[0]
    wrong = client.get("/api/google/callback?code=x&state=errado").text
    assert "Não foi possível conectar" in wrong
    assert "Meu canal" in client.get(f"/api/google/callback?code=x&state={asked['state']}").text
    assert social.connected(world.session, "youtube")


def test_the_edit_form_opens_without_an_origin(world, client, monkeypatch):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Meu vídeo", 10)
    world.run(fake)
    tokens = {"access_token": "a", "expires_at": 9e18}
    made = lambda *_: YouTube("id", "s", tokens, fake.transport)  # noqa: E731
    monkeypatch.setattr(social, "client_for", made)
    # O navegador não manda Origin num GET.
    assert client.get("/api/redes/youtube/videos/v1").json()["title"] == "Meu vídeo"
    change = {"title": "Outro", "text": "", "privacy": "public"}
    assert client.post("/api/redes/youtube/videos/v1", json=change).status_code == 403
    done = client.post("/api/redes/youtube/videos/v1", json=change, headers=SCREEN)
    assert done.status_code == 200 and fake.updates[0]["snippet"]["title"] == "Outro"


def test_the_cover_goes_to_youtube_and_the_refusal_says_what_to_do(world, client, monkeypatch):
    fake = FakeYouTube(NOW)
    fake.video("v1", "Meu vídeo", 10)
    world.run(fake)
    tokens = {"access_token": "a", "expires_at": 9e18}
    place, photo = "/api/redes/youtube/videos/v1/capa", b"\xff\xd8\xff" + b"0" * 50
    monkeypatch.setattr(social, "client_for", lambda *_: YouTube("id", "s", tokens, fake.transport))
    assert client.put(place, content=photo).status_code == 403  # só pela tela
    assert client.put(place, content=b"<svg/>", headers=SCREEN).status_code == 422
    assert client.put(place, content=photo * 50000, headers=SCREEN).status_code == 413
    assert not fake.covers
    assert client.put(place, content=photo, headers=SCREEN).status_code == 200
    assert fake.covers == [("v1", "image/jpeg", photo)]
    why = (
        "The authenticated user doesn't have permissions to upload and set custom video thumbnails."
    )
    refuse = httpx.MockTransport(
        lambda _: httpx.Response(403, json={"error": {"message": why, "errors": []}})
    )
    monkeypatch.setattr(social, "client_for", lambda *_: YouTube("id", "s", tokens, refuse))
    told = client.put(place, content=photo, headers=SCREEN)
    assert told.status_code == 422 and "youtube.com/verify" in told.json()["detail"]


@pytest.fixture
def two(world, monkeypatch):
    """Duas contas do Instagram, ligadas pelo token como na tela."""
    fakes = [FakeInstagram(NOW), FakeInstagram(NOW, "outra", "ateliê")]
    real = Instagram

    def made(tokens, transport=None):
        mine = next((f for f in fakes if f.token == tokens["access_token"]), fakes[0])
        return real(tokens, transport or mine.transport)

    monkeypatch.setattr(social, "Instagram", made)
    for fake in fakes:
        fake.post("v1", f"Vídeo de {fake.name}")
        social.add_instagram(world.session, fake.token)
    return fakes


def _read(world, code):
    said = lambda *what: world.told.append(what)  # noqa: E731
    return social.sync(world.session, world.settings, code, said, now=NOW, pause=0)


def test_two_accounts_never_mix(world, client, two):
    assert [a["code"] for a in social.accounts(world.session, "instagram")] == [
        "instagram",
        "instagram:2",
    ]
    world.rule(auto=True)
    # O mesmo código de comentário nas duas: cada uma guarda o seu.
    two[0].comment("c1", "v1", "ana", "guia")
    two[1].comment("c1", "v1", "bia", "guia")
    for code in ("instagram", "instagram:2"):
        _read(world, code)
    assert len(two[0].sent) == 1 and not two[1].sent  # a regra é só da primeira
    states = {c.network: c.state for c in world.session.scalars(select(SocialComment))}
    assert states == {"instagram": "waiting", "instagram:2": "new"}
    first, second = (
        client.get(f"/pagina/instagram?conta={n}&aba=comentarios&ver=todos").text for n in (1, 2)
    )
    assert "ana" in first and "bia" not in first
    assert "bia" in second and "ana" not in second
    for fake in two:
        assert fake.token not in first + second


def test_a_broken_account_does_not_stop_the_other_and_reconnects_in_place(world, two):
    old = two[0].token
    two[0].token = "trocado"
    _read(world, "instagram")
    assert social_store.state(world.session, "instagram")["error"]
    _read(world, "instagram:2")
    assert not social_store.state(world.session, "instagram:2").get("error")
    assert old != two[0].token
    # O token novo da mesma conta volta para o lugar dela, sem criar outra.
    code, _, new = social.add_instagram(world.session, "trocado")
    assert (code, new) == ("instagram", False)
    assert len(social_store.slots(world.session, "instagram")) == 2


def test_removing_one_account_keeps_the_other(world, client, two):
    world.rule()
    social.save_rule(world.session, "instagram:2", RULE)
    asked = client.post("/api/redes/instagram:2/remover", headers=SCREEN)
    assert asked.status_code == 200, asked.text
    world.session.expire_all()
    assert [r.network for r in world.session.scalars(select(SocialRule))] == ["instagram"]
    assert not app_keys.values(world.session, "instagram:2")
    assert app_keys.values(world.session, "instagram")
    assert client.post("/api/redes/instagram:2/sincronizar", headers=SCREEN).status_code == 404
    # Desconectar guarda as regras, e a conta volta para elas.
    assert client.post("/api/redes/instagram/desconectar", headers=SCREEN).status_code == 200
    world.session.expire_all()
    assert not social.connected(world.session, "instagram")
    assert social.add_instagram(world.session, two[0].token)[0] == "instagram"
    assert world.session.scalars(select(SocialRule)).one().network == "instagram"


def test_the_board_counts_each_step_and_the_rehearsal_sends_nothing(world, client, two):
    rule = world.rule(auto=True)
    for n, who in enumerate(("ana", "bia", "caio")):
        two[0].comment(f"c{n}", "v1", who, "guia")
    _read(world, "instagram")
    two[0].says("ana", "quero")
    two[0].followers.add("p-ana")
    _read(world, "instagram")
    world.session.expire_all()
    board = social_rules.board(world.session, "instagram", NOW)[0]
    assert {s["key"]: s["count"] for s in board["steps"]} == {
        "asked": 3,
        "dm": 3,
        "answer": 1,
        "link": 1,
    }
    before = len(two[0].sent)
    said = client.post(
        "/api/redes/instagram/regras/testar", json={"text": "manda o guia"}, headers=SCREEN
    ).json()
    assert said["rule"] == rule.id and "sozinha" in said["message"]
    none = client.post(
        "/api/redes/instagram/regras/testar", json={"text": "bonito"}, headers=SCREEN
    ).json()
    assert "Nenhuma regra" in none["message"] and len(two[0].sent) == before
    page = client.get("/pagina/instagram?aba=automacao").text
    assert "respondeu no direct" in page and "comentaram a palavra" in page
    # A cópia nasce desligada e pedindo aprovação, na outra conta.
    copied = client.post(
        f"/api/redes/instagram/regras/{rule.id}/copiar/instagram:2", headers=SCREEN
    )
    assert copied.status_code == 200, copied.text
    world.session.expire_all()
    made = world.session.get(SocialRule, copied.json()["id"])
    assert (made.network, made.active, made.auto) == ("instagram:2", False, False)


def test_a_second_channel_does_not_replace_the_first(world, client):
    first = FakeYouTube(NOW)
    access = {"tokens": {"access_token": "a", "refresh_token": "r", "expires_at": 9e18}}
    for fake in (first, FakeYouTube(NOW, "UC-dois", "Canal dois"), first):
        channel = YouTube("i", "s", access["tokens"], fake.transport).account()
        social.welcome(world.session, "youtube", channel, access)
    names = [a["name"] for a in social.accounts(world.session, "youtube")]
    assert names == ["Meu canal", "Canal dois"]


def test_a_token_pasted_before_the_first_reading_is_the_same_account(world, monkeypatch):
    fake, real = FakeInstagram(NOW), Instagram
    monkeypatch.setattr(social, "Instagram", lambda t, _=None: real(t, fake.transport))
    app_keys.save(world.session, packages.page_of("instagram"), {"token": fake.token})
    world.session.commit()
    assert social.add_instagram(world.session, fake.token)[0] == "instagram"
    assert social_store.slots(world.session, "instagram") == ["instagram"]


def test_without_rules_the_tab_shows_an_example(world, client, two):
    page = client.get("/pagina/instagram?aba=automacao").text
    assert "data-social-sample" in page and "Este é um exemplo" in page
    assert "Criar a primeira automação" in client.get("/pagina/instagram").text
    rule = world.rule()
    first = client.get("/pagina/instagram").text  # a primeira tela já mostra a regra
    assert rule.name in first and "Criar a primeira automação" not in first
    assert "data-social-sample" not in client.get("/pagina/instagram?aba=automacao").text
