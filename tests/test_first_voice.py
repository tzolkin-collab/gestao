"""A primeira voz: o modelo rápido responde já e repassa o trabalho ao executor."""

import json

import httpx

from gestao import desktop_voice
from gestao.desktop_voice import Assistant
from gestao.integrations import gemini
from gestao.services import first_voice


def _client(replies):
    """Um Google de mentira: cada chamada consome a próxima resposta da lista."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        status, payload = replies.pop(0)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "cheio"}})
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
        return httpx.Response(200, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_the_lite_models_come_first():
    known = [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash-tts",
    ]
    assert first_voice.pick_models([*known, "gemini-flash-lite-latest"]) == [
        "gemini-3.5-flash-lite",
        "gemini-flash-lite-latest",
        "gemini-3.8-flash",
    ]
    assert first_voice.pick_models([]) == ["gemini-flash-lite-latest"]


def test_it_answers_and_says_whether_the_executor_is_needed():
    client, seen = _client([(200, {"fala": "Vou olhar as tarefas.", "repassa": True})])
    found = first_voice.answer("chave", ["m1"], "como estão as tarefas?", "Agora: sexta", client)
    assert found["fala"] == "Vou olhar as tarefas." and found["repassa"] is True
    assert found["modelo"] == "m1"
    assert seen[0].headers["x-goog-api-key"] == "chave" and "chave" not in str(seen[0].url)
    assert "como estão as tarefas?" in seen[0].content.decode()


def test_a_busy_model_falls_to_the_next_and_silence_means_no_first_voice():
    client, _ = _client([(503, None), (200, {"fala": "Sábado.", "repassa": False})])
    found = first_voice.answer(
        "k", ["cheio", "livre", "outro"], "que dia vem depois de sexta?", "", client
    )
    assert found["modelo"] == "livre" and found["repassa"] is False
    client, seen = _client([(503, None), (503, None), (200, {"fala": "x", "repassa": False})])
    assert first_voice.answer("k", ["a", "b", "c"], "oi", "", client) is None
    assert len(seen) == first_voice.TRIES  # não fica tentando: o executor responde


def test_the_context_is_the_time_and_the_end_of_the_conversation():
    from datetime import datetime

    chat = {"messages": [{"role": "user", "text": "oi"}, {"role": "claude", "text": "Olá!"}]}
    text = first_voice.context_of(chat, "Aurora", datetime(2026, 12, 19, 21, 5))
    assert "sábado, 19/12/2026 21:05" in text and "Projeto da conversa: Aurora" in text
    assert "- Usuário: oi" in text and "- Atom: Olá!" in text


def _with_key(client, paid=True):
    with client.app.state.db.session() as session:
        gemini.save(session, "chave-de-teste", paid, ("gemini-3.5-flash-lite",))
        session.commit()


def test_talk_is_answered_and_kept_in_the_chat_without_the_executor(client, monkeypatch):
    _with_key(client)
    reply = {"fala": "Sábado.", "repassa": False, "modelo": "gemini-3.5-flash-lite", "ms": 700}
    monkeypatch.setattr(first_voice, "answer", lambda *_a, **_k: dict(reply))
    chat = client.post("/api/ai/chats").json()
    body = {"texto": "que dia vem depois de sexta?", "chat": chat["id"]}
    assert client.post("/api/atom/primeiro", json=body).json()["fala"] == "Sábado."
    messages = client.get(f"/api/ai/chats/{chat['id']}").json()["messages"]
    assert [(m["role"], m["text"]) for m in messages] == [
        ("user", "que dia vem depois de sexta?"),
        ("flash", "Sábado."),
    ]


def test_work_is_passed_on_and_nothing_is_written_yet(client, monkeypatch):
    _with_key(client)
    reply = {"fala": "Vou olhar as tarefas.", "repassa": True, "modelo": "m", "ms": 800}
    monkeypatch.setattr(first_voice, "answer", lambda *_a, **_k: dict(reply))
    chat = client.post("/api/ai/chats").json()
    body = {"texto": "como estão as tarefas?", "chat": chat["id"]}
    assert client.post("/api/atom/primeiro", json=body).json()["repassa"] is True
    assert client.get(f"/api/ai/chats/{chat['id']}").json()["messages"] == []


def test_without_a_paid_key_nothing_goes_to_google(client, monkeypatch):
    called = []
    monkeypatch.setattr(first_voice, "answer", lambda *_a, **_k: called.append(1))
    chat = client.post("/api/ai/chats").json()
    body = {"texto": "oi", "chat": chat["id"]}
    assert client.post("/api/atom/primeiro", json=body).json() == {"fala": "", "repassa": True}
    _with_key(client, paid=False)
    assert client.post("/api/atom/primeiro", json=body).json() == {"fala": "", "repassa": True}
    assert called == []


class _Shell:
    base_url = "http://localhost:8400"
    opened: list = []

    def wallpaper_event(self, _event):
        pass


def _assistant(tmp_path, monkeypatch, first):
    assistant = Assistant(_Shell(), "python", tmp_path)
    calls, said = [], []

    def api(method, path, data=None, timeout=20):
        calls.append((method, path, data))
        if path == "/api/atom/primeiro":
            return first
        if method == "POST" and path == "/api/ai/chats":
            return {"id": "abc"}
        if method == "GET":
            done = [{"role": "user", "text": "x"}, {"role": "claude", "text": "Três atrasadas."}]
            return {"running": False, "messages": done}
        return {"turn": "t1"}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", said.append)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    return assistant, calls, said


def test_the_voice_speaks_the_first_answer_then_hands_the_work_over(tmp_path, monkeypatch):
    first = {"fala": "Vou olhar as tarefas.", "repassa": True}
    assistant, calls, said = _assistant(tmp_path, monkeypatch, first)
    assistant.ask("como estão as tarefas?")
    assert said == ["Vou olhar as tarefas.", "Três atrasadas."]
    sent = next(c for c in calls if c[1].endswith("/messages"))
    assert sent[2]["first"] == "Vou olhar as tarefas." and sent[2]["voice"] is True


def test_the_voice_does_not_call_the_executor_for_plain_talk(tmp_path, monkeypatch):
    first = {"fala": "Sábado.", "repassa": False}
    assistant, calls, said = _assistant(tmp_path, monkeypatch, first)
    assert assistant.ask("que dia vem depois de sexta?") == "Sábado."
    assert said == ["Sábado."] and not [c for c in calls if c[1].endswith("/messages")]


def test_the_executor_is_told_what_was_already_said():
    from gestao.services.chat_text import transcript

    chat = {
        "messages": [
            {"role": "user", "text": "que dia é hoje?", "voice": True},
            {"role": "flash", "text": "Sábado."},
            {"role": "user", "text": "e as tarefas?", "voice": True, "first": "Vou olhar."},
        ]
    }
    text = transcript(chat)
    assert "[Atom (modelo rápido, sem ferramentas)]\nSábado." in text
    assert 'já respondeu a ele: "Vou olhar."' in text


def test_typed_talk_is_answered_by_the_fast_model_without_a_turn(client, monkeypatch):
    _with_key(client)
    reply = {"fala": "Por nada!", "repassa": False, "modelo": "m", "ms": 700}
    monkeypatch.setattr(first_voice, "answer", lambda *_a, **_k: dict(reply))
    chat = client.post("/api/ai/chats").json()
    body = {"text": "obrigado", "agents": ["claude"], "stream": False}
    sent = client.post(f"/api/ai/chats/{chat['id']}/messages", json=body).json()
    assert sent == {"turn": "", "flash": "Por nada!"}
    saved = client.get(f"/api/ai/chats/{chat['id']}").json()
    assert [(m["role"], m["text"]) for m in saved["messages"]] == [
        ("user", "obrigado"),
        ("flash", "Por nada!"),
    ]
    assert saved["title"] == "obrigado" and "voice" not in saved["messages"][0]


def test_typed_work_goes_to_the_executor_with_what_was_already_said(client, monkeypatch):
    _with_key(client)
    reply = {"fala": "Vou olhar as tarefas.", "repassa": True, "modelo": "m", "ms": 700}
    monkeypatch.setattr(first_voice, "answer", lambda *_a, **_k: dict(reply))
    started = []

    class Runner:
        def start_turn(self, chat_id, text, chosen, files, meta=None, listener=None):
            started.append((text, meta))
            return "t1"

    monkeypatch.setattr("gestao.api.sessions.runner_of", lambda _request: Runner())
    chat = client.post("/api/ai/chats").json()
    body = {"text": "como estão as tarefas?", "agents": ["claude"], "stream": False}
    sent = client.post(f"/api/ai/chats/{chat['id']}/messages", json=body).json()
    assert sent == {"turn": "t1", "first": "Vou olhar as tarefas."}
    assert started == [("como estão as tarefas?", {"first": "Vou olhar as tarefas."})]


def test_after_a_failure_the_fast_model_rests(monkeypatch):
    client, seen = _client([(503, None), (503, None)])
    monkeypatch.setattr(first_voice, "_shared", lambda: client)
    monkeypatch.setattr(first_voice, "_down_until", 0.0)
    assert first_voice.answer("k", ["a", "b"], "oi") is None
    assert first_voice.answer("k", ["a", "b"], "oi") is None  # nem tenta: segue ao executor
    assert len(seen) == 2


def test_dictation_drops_what_whisper_invents_and_keeps_what_was_said():
    from gestao.services import voice_fast

    said = "Abre a tarefa do Aurora. Legendas pela comunidade Amara.org"
    assert voice_fast.clean(said) == "Abre a tarefa do Aurora."
    assert voice_fast.clean("Inscreva-se no canal!") == ""
    assert voice_fast.clean("Me lembra de ligar para o contador amanhã.") == (
        "Me lembra de ligar para o contador amanhã."
    )
