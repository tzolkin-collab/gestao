"""Aviso no celular quando a IA termina uma resposta demorada."""

from gestao.config import Settings
from gestao.services import phone_notice


def _chat(**extra):
    return {
        "id": "abc123",
        "title": "Proposta Aurora",
        "messages": [
            {"role": "user", "text": "Monte a proposta"},
            {
                "role": "claude",
                "text": "## Pronto\n\nA **proposta** está em `Clientes/Aurora`.\n```py\nx = 1\n```",
            },
        ],
        **extra,
    }


def test_slow_answer_becomes_a_notice_that_opens_the_chat():
    notice = phone_notice.notice_for(_chat(), "done", 95)
    assert notice == {
        "kind": "ia",
        "title": "A IA terminou",
        "body": "Proposta Aurora\nPronto A proposta está em Clientes/Aurora.",
        "url": "/ia#abc123",
        "tag": "ia-abc123",
    }


def test_failure_says_so_without_the_answer():
    notice = phone_notice.notice_for(_chat(), "failed", 300)
    assert notice["title"] == "A IA parou com erro"
    assert notice["body"] == "Proposta Aurora"


def test_no_notice_when_fast_stopped_or_a_child_of_another_ai():
    assert phone_notice.notice_for(_chat(), "done", 20) is None
    assert phone_notice.notice_for(_chat(), "stopped", 300) is None
    assert phone_notice.notice_for(_chat(), "interrupted", 300) is None
    assert phone_notice.notice_for(_chat(parent="mae"), "done", 300) is None
    # Sub-sessão que o usuário abriu à mão é conversa dele: avisa.
    assert phone_notice.notice_for(_chat(parent="mae", manual=True), "done", 300) is not None


def test_sends_off_the_turn_and_a_broken_cloud_does_not_raise():
    sent = []
    thread = phone_notice.ai_finished(Settings(), _chat(), "done", 120, send=sent.append)
    thread.join(5)
    assert [n["title"] for n in sent] == ["A IA terminou"]

    def broken(_notice):
        raise RuntimeError("nuvem fora do ar")

    phone_notice.ai_finished(Settings(), _chat(), "done", 120, send=broken).join(5)


def test_switch_off_and_no_cloud_send_nothing():
    sent = []
    off = Settings(remote_notify_ai=False)
    assert phone_notice.ai_finished(off, _chat(), "done", 120, send=sent.append) is None
    no_cloud = Settings(remote_url=None, remote_token=None)
    assert phone_notice.ai_finished(no_cloud, _chat(), "done", 120) is None
    assert sent == []
