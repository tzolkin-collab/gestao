"""O que a voz resolve sem agente: ruído que some e perguntas de resposta na hora."""

import json
from datetime import datetime

import pytest

from gestao import desktop_voice
from gestao.desktop_voice import Assistant
from gestao.services import voice_fast
from gestao.services.voice_fast import instant, kind, noise

NOW = datetime(2026, 12, 19, 15, 7)  # um sábado
TASKS = [
    {"title": "Enviar a nota fiscal.", "status": "a_fazer", "due_on": "2026-12-10"},
    {"title": "Responder o Highlander", "status": "em_andamento", "due_on": "2026-12-15"},
    {"title": "Gravar o onboarding", "status": "a_fazer", "due_on": "2026-12-19"},
    {"title": "Já feita", "status": "concluida", "due_on": "2026-12-01"},
    {"title": "Apagada", "status": "a_fazer", "due_on": "2026-12-01", "deleted_at": "2026-12-02"},
    {"title": "Sem prazo", "status": "a_fazer", "due_on": None},
]


@pytest.mark.parametrize(
    "heard",
    [
        "Transcrição e Legendas pela comunidade Amara.org",
        "Legendas pela comunidade Amara.org",
        "Obrigado por assistir!",
        "Inscreva-se no canal.",
        "não não não não não",
        "...",
        "",
    ],
)
def test_what_whisper_makes_up_in_silence_is_noise(heard):
    assert noise(heard)


@pytest.mark.parametrize(
    "heard",
    [
        "Abaixem-se!",  # fala de verdade, mesmo que não seja para ele: quem decide é a escuta
        "quantas tarefas minhas estão atrasadas?",
        "não, não é isso, é a outra",
        "Faz um resumo do que aconteceu ontem na Aurora.",
    ],
)
def test_real_speech_is_not_noise(heard):
    assert not noise(heard)


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("Que horas são?", "hora"),
        ("Atom, que horas são agora?", "hora"),
        ("que dia é hoje", "data"),
        ("Qual é a data de hoje?", "data"),
        ("quantas tarefas minhas estão atrasadas?", "atrasadas"),
        ("tem alguma tarefa atrasada?", "atrasadas"),
        ("O que a gente tem pra fazer hoje?", "hoje"),
        ("quais as tarefas de hoje", "hoje"),
        # O resto é do agente: pedidos, perguntas abertas, frases longas.
        ("Faz um resumo do que aconteceu ontem na Aurora.", ""),
        ("Marca as tarefas atrasadas da Aurora como concluídas", ""),
        ("que horas é a reunião com a Carol?", ""),
        ("o que a gente fez hoje?", ""),
        (
            "Quais que são as nossas tarefas hoje e quais tarefas que a gente realizou ontem?",
            "",
        ),
        ("manda para o Igor a lista de hoje", ""),
    ],
)
def test_only_closed_questions_are_answered_on_the_spot(heard, expected):
    assert kind(heard) == expected


def test_instant_answers_are_ready_to_be_spoken():
    assert instant("que horas são?", NOW) == "São 15 e 7."
    assert instant("que horas são?", datetime(2026, 12, 19, 9, 0)) == "São 9 horas."
    assert instant("que dia é hoje?", NOW) == "Hoje é sábado, 19 de dezembro."
    assert instant("quantas tarefas estão atrasadas?", NOW, TASKS) == (
        "2 tarefas atrasadas. A mais antiga é Enviar a nota fiscal, de 10 de dezembro."
    )
    assert instant("o que tem pra hoje?", NOW, TASKS) == (
        "Uma tarefa para hoje: Gravar o onboarding. Tem também 2 atrasadas."
    )
    assert instant("quantas tarefas estão atrasadas?", NOW, []) == "Nenhuma tarefa atrasada."
    assert instant("o que tem pra hoje?", NOW, []) == "Nada com prazo para hoje."
    # Sem as tarefas na mão (servidor fora), quem responde é o agente.
    assert instant("quantas tarefas estão atrasadas?", NOW) == ""
    assert instant("abre o mapa da Aurora", NOW, TASKS) == ""


class _Shell:
    base_url = "http://localhost:8400"

    def __init__(self):
        self.events = []

    def wallpaper_event(self, event):
        self.events.append(event)


def _assistant(tmp_path, monkeypatch, timings=None):
    assistant = Assistant(_Shell(), "python", tmp_path, timings=timings)
    said, asked, sent = [], [], []
    monkeypatch.setattr(assistant.speaker, "say", lambda text: said.append(text) or 900)
    monkeypatch.setattr(assistant.listener, "send", sent.append)
    monkeypatch.setattr(assistant, "ask", asked.append)
    monkeypatch.setattr(
        desktop_voice.threading,
        "Thread",
        lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})(),
    )
    return assistant, said, asked, sent


def test_noise_never_becomes_a_request(tmp_path, monkeypatch):
    assistant, said, asked, _ = _assistant(tmp_path, monkeypatch)
    assistant.handle({"command": "Transcrição e Legendas pela comunidade Amara.org", "free": True})
    assert asked == [] and said == [] and assistant.shell.events == []
    assistant.handle({"command": "Obrigado por assistir!"})  # depois do nome: fecha a escuta
    assert asked == [] and assistant.shell.events == [{"done": True}]


def test_a_closed_question_is_answered_without_an_agent_turn(tmp_path, monkeypatch):
    log = tmp_path / "voz-tempos.jsonl"
    assistant, said, asked, sent = _assistant(tmp_path, monkeypatch, timings=log)
    calls = []

    def api(method, path, data=None):
        calls.append((method, path))
        return TASKS

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(
        voice_fast, "instant", lambda text, now, tasks=None: instant(text, NOW, tasks)
    )

    assistant.handle({"command": "quantas tarefas estão atrasadas?", "stt_ms": 280, "audio_s": 2.1})
    assert asked == []  # nenhum turno de agente
    assert calls == [("GET", "/api/c/tarefas")]
    assert said == ["2 tarefas atrasadas. A mais antiga é Enviar a nota fiscal, de 10 de dezembro."]
    assert "converse 180000" in sent  # a conversa segue aberta até "perfeito, Atom"
    line = json.loads(log.read_text(encoding="utf-8"))
    assert line["kind"] == "instante" and line["stt_ms"] == 280 and "first_ms" in line

    assistant.handle({"command": "Faz um resumo da Aurora"})  # o resto vai para o agente
    assert asked == ["Faz um resumo da Aurora"]


def test_the_tasks_question_goes_to_the_agent_when_the_server_is_out(tmp_path, monkeypatch):
    assistant, said, asked, _ = _assistant(tmp_path, monkeypatch)

    def down(*_args, **_kwargs):
        raise OSError("fora")

    monkeypatch.setattr(assistant, "_api", down)
    assistant.handle({"command": "quantas tarefas estão atrasadas?"})
    assert asked == ["quantas tarefas estão atrasadas?"] and said == []


def test_the_conversation_stays_open_until_he_closes_it(tmp_path, monkeypatch):
    assistant = Assistant(_Shell(), "python", tmp_path)
    sent = []
    monkeypatch.setattr(assistant.listener, "send", sent.append)
    monkeypatch.setattr(assistant, "stop_recording", lambda: None)
    monkeypatch.setattr(assistant, "_ask", lambda text, wait: "Feito, está na pasta.")
    assistant.ask("grava a tela")
    assert sent[-1] == "converse 180000"
    asked = []
    monkeypatch.setattr(assistant, "ask", lambda text, wait=1800: asked.append(text))
    assistant.handle({"command": "perfeito, agora manda o relatório", "free": True})
    assert sent[-1] == "converse 180000"  # frase com pedido não fecha
    assistant.handle({"command": "Perfeito, Atom."})
    assert sent[-1] == "converse 0"  # fechou: só o nome ou a tecla
    assistant.listener.key_only = True  # só a tecla: não existe conversa aberta
    assistant.converse(180_000)
    assert sent[-1] == "converse 0"


CHATS = [  # a mais recente primeiro, como a voz recebe
    {"id": "c3", "title": "Caramba, o Atom, porra.", "atom": True},
    {"id": "c2", "title": "Faz um boarding para a equipe da Aurora", "atom": True},
    {"id": "c1", "title": "Eu quero descobrir a melhor build de Necromante", "atom": True},
]


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("volta naquela conversa do Necromante", "c1"),
        ("Atom, retoma a conversa da Aurora", "c2"),
        ("continua aquele assunto do boarding", "c2"),
        ("volta na conversa anterior", "c2"),  # a atual é a c3
        ("volta na última conversa", "c2"),
        ("volta naquela conversa do financeiro", ""),  # não existe: não chuta
        ("abre o mapa da Aurora", ""),  # não fala de conversa
        ("continua", ""),
        ("faz um resumo da Aurora", ""),
    ],
)
def test_going_back_to_a_spoken_conversation(heard, expected):
    assert voice_fast.resume_target(heard, CHATS, current="c3") == expected


def test_the_voice_goes_back_to_an_old_conversation_instead_of_opening_another(
    tmp_path, monkeypatch
):
    assistant = Assistant(_Shell(), "python", tmp_path)
    assistant.chat_id, assistant.answered_at = "c3", 1.0
    calls = []

    def api(method, path, data=None):
        calls.append((method, path))
        if (method, path) == ("GET", "/api/ai/chats"):
            return [
                {**chat, "updated": f"2026-12-1{n}T10:00:00", "project_id": "p9" if n == 7 else ""}
                for n, chat in zip((8, 7, 6), CHATS, strict=True)
            ] + [{"id": "x", "title": "Necromante digitado", "updated": "2026-12-19T09:00:00"}]
        if method == "GET":
            return []
        return {"id": "novo"}

    monkeypatch.setattr(assistant, "_api", api)
    assert assistant._session("retoma a conversa da Aurora") == {"id": "c2"}
    assert assistant.chat_id == "c2" and assistant.chat_project == "p9"
    assert ("POST", "/api/ai/chats") not in calls  # nenhuma conversa nova
    # Conversa digitada não é do Atom: ele não entra nela pela voz.
    assert assistant._session("volta naquela conversa do Necromante") == {"id": "c1"}


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("modo câmera", "abrir"),
        ("Atom, abre a câmera", "abrir"),
        ("entra no modo câmera por favor", "abrir"),
        ("fecha a câmera", "fechar"),
        ("sai do modo câmera", "fechar"),
        ("câmera", ""),
        ("a câmera do notebook está ruim", ""),
        ("abre a câmera do celular e tira uma foto", ""),
    ],
)
def test_the_camera_mode_is_a_short_direct_order(said, want):
    """Só a frase curta abre ou fecha o modo câmera na hora; o resto é pedido do agente."""
    assert voice_fast.camera(said) == want


@pytest.mark.parametrize(
    ("said", "want"),
    [
        ("traz o quadro do foguete", "foguete"),
        ("Atom, mostra aquele desenho do SQL de novo", "sql"),
        ("reabre o foguete", "foguete"),
        ("abre o Chrome", ""),
        ("mostra o quadro", ""),
        ("me explica como funciona um foguete", ""),
    ],
)
def test_asking_for_a_board_back_gives_its_name(said, want):
    """Trazer um quadro que já existe é na hora; pedir uma explicação nova é do agente."""
    assert voice_fast.bring(said) == want
