"""A voz ("Ultron"): achar o nome no que o whisper escreveu, o que é falado da resposta e
o que cada coisa ouvida faz. O microfone, o whisper e a voz do Windows não entram aqui."""

import pytest

from gestao import desktop_voice
from gestao.desktop_voice import Assistant, for_speech, hints, said, spoken
from gestao.services.voice_worker import wake_split


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("Ultron, abre o mapa dos projetos.", (True, "abre o mapa dos projetos.")),
        ("Ultrão.", (True, "")),
        ("Ei, Altron, o que tem para hoje?", (True, "o que tem para hoje?")),
        ("ultron", (True, "")),
        ("Ul tron, me lembra do Aurora", (True, "me lembra do Aurora")),
        (
            "Vamos ver o orçamento do Ultron depois",
            (False, ""),
        ),  # o nome no meio da frase não chama
        ("Ultra rápido esse site", (False, "")),
        ("Oi tudo bem", (False, "")),
        ("", (False, "")),
    ],
)
def test_wake_word_is_found_at_the_start(heard, expected):
    assert wake_split(heard, "ultron") == expected


def test_spoken_answer_is_short_and_plain():
    answer = (
        "**Pronto.** Fechei a tarefa [Finalizar CRM](file:///D:/x.md) e abri o site em "
        "https://aurora.com.br.\n\n- item um\n- item dois\n\n```bash\nnpm test\n```\n"
        + "Mais. "
        * 80
    )
    said = spoken(answer)
    assert said.startswith("Pronto. Fechei a tarefa Finalizar CRM e abri o site em")
    assert "http" not in said and "```" not in said and "*" not in said and "npm" not in said
    assert len(said) <= 320 and said.endswith(".")


def test_hints_are_the_project_names(tmp_path):
    for folder in (
        "Aurora - Site + CRM/features",
        "Tzolkin 2027/Tzolkin 2027 - Rafael",
        "Reuniões",
    ):
        (tmp_path / "Projetos" / folder).mkdir(parents=True)
    assert hints(tmp_path) == "Aurora, Tzolkin 2027"
    assert hints(tmp_path / "não existe") == ""


class _Shell:
    base_url = "http://localhost:8400"

    def __init__(self):
        self.events, self.opened = [], []

    def wallpaper_event(self, event):
        self.events.append(event)

    def show_main(self, path):
        self.opened.append(path)


def test_what_each_thing_heard_does(tmp_path, monkeypatch):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    said, asked = [], []
    monkeypatch.setattr(assistant, "say", said.append)
    monkeypatch.setattr(assistant, "ask", asked.append)
    monkeypatch.setattr(
        desktop_voice.threading,
        "Thread",
        lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})(),
    )

    assistant.handle({"wake": True, "text": ""})
    assert said and said[0] in desktop_voice.GREETINGS and shell.events == [{"wake": True}]
    assert shell.opened == []  # o mapa fica só no wallpaper: a janela do gestão não muda

    assistant.handle({"wake": True, "text": "abre o mapa"})  # já veio com o pedido: não pergunta
    assert len(said) == 1 and shell.opened == []

    assistant.handle({"partial": "abre o"})
    assistant.handle({"command": "abre o mapa do Aurora"})
    assert shell.events[-2:] == [{"partial": "abre o"}, {"command": "abre o mapa do Aurora"}]
    assert asked == ["abre o mapa do Aurora"]

    assistant.handle({"timeout": True})
    assert shell.events[-1] == {"done": True}
    assistant.handle({"error": "nenhum microfone encontrado"})
    assert assistant.last_error == "nenhum microfone encontrado"


def test_a_request_becomes_a_session_and_the_answer_is_spoken(tmp_path, monkeypatch):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    calls, said = [], []

    def api(method, path, data=None):
        calls.append((method, path, data))
        if method == "POST" and path == "/api/ai/chats":
            return {"id": "abc"}
        if method == "GET":
            return {
                "running": False,
                "messages": [
                    {"role": "user", "text": "x"},
                    {"role": "claude", "text": "**Feito.** Duas tarefas atrasadas."},
                ],
            }
        return {"turn": "t1"}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", said.append)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    assert assistant.ask("o que está atrasado?") == "Feito. Duas tarefas atrasadas."
    sent = [c for c in calls if c[1].endswith("/messages")]
    assert sent[0] == (
        "POST",
        "/api/ai/chats/abc/messages",
        {"text": "o que está atrasado?", "stream": False, "agents": ["claude"], "voice": True},
    )
    assert shell.opened == [] and said == ["Feito. Duas tarefas atrasadas."]  # sem abrir a janela


def test_speech_spells_acronyms_and_turns_symbols_into_words():
    assert said("O CRM da Aurora custa R$ 1.200 & sobe 15%.") == (
        "O C R M da Aurora custa 1.200 reais e sobe 15 por cento."
    )
    assert said("Tudo OK com a API 🚀") == "Tudo OK com a A P I"
    assert said("Site/CRM → pronto") == "Site ou C R M, pronto"


def test_the_spoken_line_is_what_the_voice_says():
    answer = (
        "Fechei **3 tarefas** do CRM e abri `src/x.py`.\n\n"
        "Para falar: Fechei três tarefas do C R M."
    )
    assert for_speech(answer) == "Fechei três tarefas do C R M."
    assert for_speech("**Feito.** Duas tarefas atrasadas.") == "Feito. Duas tarefas atrasadas."


def test_a_spoken_request_asks_for_a_line_written_for_speech():
    from gestao.services import chat_text

    chat = {"messages": [{"role": "user", "text": "o que está atrasado?", "voice": True}]}
    assert '"Para falar:"' in chat_text.transcript(chat)
    chat["messages"][0].pop("voice")
    assert "Para falar" not in chat_text.transcript(chat)


def test_soft_speech_is_raised_and_silence_is_not_blown_up():
    np = pytest.importorskip("numpy")
    from gestao.services.voice_worker import GAIN_MAX, _Gain, loud

    gain = _Gain()
    room = np.full(512, 5e-4, dtype=np.float32)  # a sala em silêncio
    for _ in range(1000):
        out = gain(room)
    assert float(np.max(np.abs(out))) <= 5e-4 * GAIN_MAX + 1e-9  # o chiado tem teto
    tone = (0.006 * np.sin(np.arange(512) * 0.2)).astype(np.float32)  # fala baixinha
    out = gain(tone)
    assert np.sqrt(np.mean(out**2)) > 6 * np.sqrt(np.mean(tone**2))  # já na primeira palavra
    shout = (0.5 * np.sin(np.arange(512) * 0.2)).astype(np.float32)
    for _ in range(5):
        out = gain(shout)
    assert float(np.max(np.abs(out))) <= 1.0  # quem grita não estoura
    assert float(np.max(np.abs(loud(tone)))) > 15 * float(np.max(np.abs(tone)))


def test_speech_goes_out_in_pieces_that_start_fast():
    from gestao.services.tts_worker import pieces

    assert pieces("Pois não?") == ["Pois não?"]
    said = pieces(
        "Sim. Você tem cinco tarefas para hoje e quatro atrasadas. A mais urgente é subir a "
        "A P I da Aurora, que vence amanhã às dez horas, e depois mandar os materiais ao "
        "César, ao Igor e à Carol, com o subdomínio novo, o gate de capa transparente e o "
        "pacote do dia quinze."
    )
    assert said[0] == "Sim. Você tem cinco tarefas para hoje e quatro atrasadas."
    assert all(len(p) <= 180 for p in said) and " ".join(said).endswith("dia quinze.")


def test_the_neural_voice_falls_back_to_windows_without_the_model(tmp_path):
    shell = _Shell()
    assert isinstance(Assistant(shell, "python", tmp_path).speaker, desktop_voice.Speaker)
    assert isinstance(
        Assistant(shell, "python", tmp_path, models=tmp_path).speaker, desktop_voice.Speaker
    )
    (tmp_path / "kokoro-v1.0.onnx").write_bytes(b"x")
    (tmp_path / "voices-v1.0.bin").write_bytes(b"x")
    assistant = Assistant(shell, "python", tmp_path, models=tmp_path, voice="pf_dora")
    assert isinstance(assistant.speaker, desktop_voice.NeuralSpeaker)
    assert assistant.speaker.voice == "pf_dora"

    sent = []
    assistant.listener.send = sent.append
    assistant._speaking(1200)  # trecho começou: o microfone fica surdo só por ele
    assert sent == ["mute 1450"]

    speaker = assistant.speaker
    speaker.failed = "a voz neural parou"
    windows = []
    speaker.fallback.say = lambda text: windows.append(text) or 500
    assert speaker.say("Feito.") == 500 and windows == ["Feito."]


def test_a_reply_soon_after_continues_the_same_conversation(tmp_path, monkeypatch):
    assistant = Assistant(_Shell(), "python", tmp_path)
    created, posted = [], []
    clock = [1000.0]

    def api(method, path, data=None):
        if method == "POST" and path == "/api/ai/chats":
            created.append(data)
            return {"id": f"c{len(created)}"}
        if method == "POST" and path.endswith("/messages"):
            posted.append(path)
            return {"turn": "t"}
        return {"running": False, "messages": [{"role": "claude", "text": "Envio o e-mail?"}]}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", lambda text: None)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    monkeypatch.setattr(desktop_voice.time, "monotonic", lambda: clock[0])
    assistant.ask("manda o resumo para a Carol")
    clock[0] += 60
    assistant.ask("sim")  # a resposta à pergunta dele vai para a mesma conversa
    clock[0] += 3600
    assistant.ask("como está o tempo?")  # muito depois: conversa nova
    assert len(created) == 2
    assert posted == [
        "/api/ai/chats/c1/messages",
        "/api/ai/chats/c1/messages",
        "/api/ai/chats/c2/messages",
    ]


def test_a_spoken_request_says_what_the_pc_may_do_alone():
    from gestao.services import chat_text

    chat = {"messages": [{"role": "user", "text": "abre o meu e-mail", "voice": True}]}
    text = chat_text.transcript(chat)
    assert "abrir sites, abas e programas" in text and "pare e pergunte" in text
    chat["messages"][0].pop("voice")
    assert "pare e pergunte" not in chat_text.transcript(chat)


def test_listening_stops_when_the_room_is_quieter_than_him_or_the_text_settles():
    from gestao.services import voice_worker as w

    assert w.is_quiet(0.1, 0.05, 0.05)  # sem voz
    assert w.is_quiet(0.9, 0.005, 0.05)  # a TV ao fundo, bem mais baixa que ele
    assert not w.is_quiet(0.9, 0.04, 0.05)  # ele falando
    quiet = 20
    assert w.next_quiet(quiet, False) == 17  # um estalo desconta, não zera
    assert w.next_quiet(0, False) == 0 and w.next_quiet(4, True) == 5
    assert w.settled(["abre o meu", "abre o meu e-mail", "Abre o meu e-mail."])
    assert not w.settled(["abre o", "abre o meu"]) and not w.settled(["", ""])


def test_a_spoken_conversation_starts_on_the_fast_model(tmp_path, monkeypatch):
    assistant = Assistant(_Shell(), "python", tmp_path)
    created = []

    def api(method, path, data=None):
        if path == "/api/ai/chats" and method == "POST":
            created.append(data)
            return {"id": "c1"}
        if method == "POST":
            return {"turn": "t"}
        return {"running": False, "messages": [{"role": "claude", "text": "Feito."}]}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", lambda text: None)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    assistant.ask("o que tenho hoje?")
    assert created[0]["options"] == {"models": {"claude": "sonnet"}, "effort": "low"}


def test_in_a_conversation_noise_is_ignored_and_goodbye_ends_it(tmp_path):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    asked, said = [], []
    assistant.ask = lambda text, wait=1800: asked.append(text)
    assistant.say = said.append
    assistant.handle({"command": "hum", "free": True})  # palavra solta: barulho
    assistant.handle({"command": "sim", "free": True})  # resposta curta: vale
    assistant.handle({"command": "e o projeto da Aurora?", "free": True})
    assistant.handle({"command": "valeu, pode parar", "free": True})
    import time as real_time

    real_time.sleep(0.05)  # as perguntas saem em threads
    assert sorted(asked) == ["e o projeto da Aurora?", "sim"]
    assert said == ["Tá bom, até mais."]
    assert {"done": True} in shell.events


def test_what_he_says_while_it_works_goes_right_after(tmp_path, monkeypatch):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path, agent="antigravity")  # sem mesa: fila
    posted = []

    def api(method, path, data=None):
        if path == "/api/ai/chats":
            return {"id": "c1"}
        if method == "POST":
            posted.append(data["text"])
            if data["text"] == "primeiro":
                assistant.ask("e mais isso")  # falou enquanto o agente trabalhava
                assistant.ask("e aquilo")
            return {"turn": "t"}
        return {"running": False, "messages": [{"role": "claude", "text": "Feito."}]}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", lambda text: None)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    assistant.ask("primeiro")
    assert posted == ["primeiro", "e mais isso e aquilo"]
    assert shell.events[-1] == {"converse": 180.0}  # a conversa segue aberta até ele fechar


def test_mid_turn_speech_reaches_claude_and_cancel_stops_the_turn(tmp_path, monkeypatch):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    calls, said = [], []

    def api(method, path, data=None):
        calls.append((method, path, (data or {}).get("text")))
        if path == "/api/ai/chats":
            return {"id": "c1"}
        if path.endswith("/messages"):
            assistant.ask("usa o modelo novo")  # no meio: vai pela mesa
            assistant.handle({"command": "cancela"})
            return {"turn": "t"}
        if method == "POST":
            return {"ok": True}
        return {"running": False, "messages": [{"role": "claude", "text": "Para falar: meio"}]}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", said.append)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    assistant.ask("refaz o relatório")
    assert ("POST", "/api/ai/chats/c1/mesa", "usa o modelo novo") in calls
    assert ("POST", "/api/ai/chats/c1/stop", None) in calls
    assert said == ["Anotei, já passei para ele.", "Cancelei."]  # o pedaço parado não é falado


def test_a_long_sentence_with_cancel_is_a_request_not_a_command(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    assert not assistant.control("cancela a reunião de amanhã com a Carol")
    assert not assistant.control("continua")  # nada pausado


def test_a_chat_with_a_spoken_request_is_marked_as_atom():
    from gestao.services.chat_store import is_atom

    assert is_atom({"messages": [{"role": "user", "text": "oi", "voice": True}]})
    assert not is_atom({"messages": [{"role": "user", "text": "oi"}]})


def test_a_spoken_request_asks_by_voice_and_knows_what_it_can_do():
    from gestao.services.chat_text import CAN_DO_NOTE, PC_NOTE

    assert "Para falar" in PC_NOTE and "sem pedir que ele abra o gestão" in PC_NOTE
    assert "diagrama" in CAN_DO_NOTE and "cancela, pausa ou continua" in CAN_DO_NOTE


def test_screen_recording_tool_and_its_ffmpeg_commands(tmp_path):
    from gestao.services import desktop, desktop_tools

    assert "computador_gravar" in desktop_tools.NAMES
    text = desktop_tools._text(
        {"video": "C:/v.mp4", "mosaico": "C:/m.png", "segundos": 8, "quadros": 9}
    )
    assert "C:/v.mp4" in text and "C:/m.png" in text and "9 quadros" in text
    record = desktop.record_command((100, 0, 1920, 1080, 1.0), 8, tmp_path / "t.mp4")
    assert record[record.index("-offset_x") + 1] == "100" and "1920x1080" in record
    grid = desktop.mosaic_command(tmp_path / "t.mp4", 8, tmp_path / "m.png")
    assert any("fps=9/8" in part and "tile=3x3" in part for part in grid)


def test_stop_alone_cancels_but_para_in_a_request_does_not(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    said = []
    assistant.say = said.append
    assert assistant.control("para")
    assert assistant.control("Atom, para!")
    assert assistant.control("chega")
    assert not assistant.control("manda para o Igor")
    assert said == ["Não tem nada rodando agora."] * 3


def test_while_it_works_only_the_name_or_a_command_reaches_it(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    asked, cancelled = [], []
    assistant.ask = lambda text, wait=1800: asked.append(text)
    assistant.say = lambda text: None
    assistant.cancel = lambda: cancelled.append(True)
    assistant._busy.acquire()
    assistant.handle({"command": "tá bom", "free": True})  # a sala, uma chamada, um vídeo
    assistant.handle({"command": "usa a capa azul nele", "free": True})  # sem o nome: não entra
    assistant.handle({"command": "usa a capa azul nele"})  # com o nome: entra no turno
    import time as real_time

    real_time.sleep(0.05)
    assert asked == ["usa a capa azul nele"]


def test_the_name_heard_mid_sentence_does_not_cut_him_off(tmp_path):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    said = []
    assistant.say = said.append
    assistant.handle({"wake": True, "text": "", "early": True})  # ainda falando o pedido
    assert said == [] and shell.events == [{"wake": True}]
    assistant.handle({"wake": True, "text": ""})  # só chamou e parou: cumprimenta
    assert len(said) == 1


def test_another_app_with_the_microphone_is_a_call():
    from gestao.services.voice_worker import CallWatch, mic_users

    idle = [("WhatsAppDesktop_cv1g1gvanyjgm", 134), ("C:#ffmpeg#bin#ffmpeg.exe", 0)]
    assert mic_users(idle) == []  # o ffmpeg é o próprio Ultron ouvindo
    busy = [*idle, ("C:#Program Files#Google#Chrome#Application#chrome.exe", 0)]
    assert mic_users(busy) == ["C:#Program Files#Google#Chrome#Application#chrome.exe"]
    state = [idle]
    watch = CallWatch(read=lambda: state[0], every=2.0)
    assert not watch(0.0)
    state[0] = busy
    assert not watch(1.0)  # só olha de 2 em 2 segundos
    assert watch(2.5)


def test_with_the_pc_playing_quieter_sound_is_not_him():
    from gestao.services.voice_worker import QUIET_RATIO_PLAYING, is_quiet

    assert not is_quiet(0.9, 0.03, 0.1)  # 30% do pico dele: sem som do PC, ainda é fala
    assert is_quiet(0.9, 0.03, 0.1, QUIET_RATIO_PLAYING)  # com a chamada tocando, é a caixa
    assert not is_quiet(0.9, 0.08, 0.1, QUIET_RATIO_PLAYING)  # a voz dele, de perto


def test_progress_lines_are_finished_short_portuguese_paragraphs():
    from gestao.desktop_voice import progress_lines

    text = (
        "Abri a tela de materiais.\n\nGood, still on the list.\n\n"
        "Agora clico em Novo material.\n\nPreenchendo o tít"
    )
    lines, upto = progress_lines(text, 0)
    assert lines == ["Abri a tela de materiais.", "Agora clico em Novo material."]
    assert progress_lines(text, upto) == ([], upto)  # nada novo
    final = text + "ulo.\n\nPara falar: Pronto, gravei."
    lines, _ = progress_lines(final, upto)
    assert lines == ["Preenchendo o título."]  # a resposta final é falada no fim


PROJECTS = [
    {"id": "k", "name": "Aurora - Site + CRM", "client": "Carol"},
    {"id": "mj", "name": "Mentoria Bruno", "client": ""},
    {"id": "ms", "name": "Mentoria (pessoal Rui)", "client": ""},
]


def test_the_request_names_its_project():
    from gestao.desktop_voice import match_project

    assert match_project("faz o vídeo de onboarding da Aurora", PROJECTS) == "k"
    assert match_project("manda o resumo para a Carol", PROJECTS) == "k"
    assert match_project("como está a mentoria do Bruno?", PROJECTS) == ""  # fala solta
    assert match_project("abre a Mentoria Bruno", PROJECTS) == "mj"
    assert match_project("o que tenho hoje?", PROJECTS) == ""


def test_one_ongoing_conversation_until_another_project_or_new_chat(tmp_path, monkeypatch):
    assistant = Assistant(_Shell(), "python", tmp_path)
    created, clock = [], [1000.0]

    def api(method, path, data=None):
        if path == "/api/ai/projects":
            return PROJECTS
        if path == "/api/ai/chats" and method == "GET":
            return []
        if path == "/api/ai/chats":
            created.append(data["options"].get("project", ""))
            return {"id": f"c{len(created)}"}
        if method == "POST":
            return {"turn": "t"}
        return {"running": False, "messages": [{"role": "claude", "text": "Feito."}]}

    monkeypatch.setattr(assistant, "_api", api)
    monkeypatch.setattr(assistant, "say", lambda text: None)
    monkeypatch.setattr(desktop_voice.time, "sleep", lambda s: None)
    monkeypatch.setattr(desktop_voice.time, "monotonic", lambda: clock[0])
    assistant.ask("faz o vídeo de onboarding da Aurora")
    clock[0] += 900  # 15 minutos depois: a mesma conversa
    assistant.ask("agora mostra como editar um material")
    assistant.ask("e a Mentoria Bruno, como está?")  # outro projeto: outra conversa
    assistant.ask("nova conversa: o que tenho hoje?")
    assert created == ["k", "mj", ""]


def test_pc_sound_counts_for_a_moment_after_its_last_peak():
    from gestao.services.voice_worker import PLAYBACK_HOLD, Playback

    meter = Playback.__new__(Playback)  # sem o fio que lê o Windows
    meter.last_loud = 10.0
    assert meter.playing(10.2)
    assert not meter.playing(10.0 + PLAYBACK_HOLD + 0.01)


def test_whisper_echoing_the_name_hints_is_dropped():
    from gestao.services.voice_worker import echoes_hints

    hints = "Loja Horizonte, Oficina, Aurora, Mentoria Bruno, Tzolkin"
    assert echoes_hints("Loja Horizonte, Oficina, Aurora, Mentoria, Mentoria", hints)
    assert not echoes_hints("faz o vídeo de onboarding da Aurora", hints)
    assert not echoes_hints("Aurora", hints)  # curto demais para decidir


def test_a_spoken_request_lists_the_recent_spoken_chats():
    from datetime import datetime

    from gestao.services.chat_text import recent_voice_chats, transcript

    now = datetime.now().isoformat(timespec="seconds")
    chats = [
        {"id": "a", "title": "Faz o onboarding da Aurora", "updated": now, "atom": True},
        {"id": "b", "title": "Chat escrito", "updated": now},
        {"id": "c", "title": "Esta", "updated": now, "atom": True},
    ]
    recent = recent_voice_chats(chats, "c")
    assert recent == [f"a · Faz o onboarding da Aurora · {now[11:16]}"]
    chat = {
        "messages": [{"role": "user", "text": "cadê o vídeo?", "voice": True, "recent": recent}]
    }
    text = transcript(chat)
    assert "Chats/" in text and "a · Faz o onboarding" in text and "Anexos/computador" in text


def test_the_spoken_answer_starts_while_it_is_still_being_written(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    calls = []
    assistant.say = lambda t: calls.append(("say", t))
    assistant.say_more = lambda t: calls.append(("more", t))
    head = "Criei a tarefa.\n\nPara falar: Pronto, criei a tarefa. Ela vence amanhã"
    assistant.speak_final(head, finished=False)
    assert calls == [("say", "Pronto, criei a tarefa.")]  # a primeira frase já sai
    assistant.speak_final(head + " às dez.", finished=False)  # sem espaço depois: espera
    assistant.speak_final(head + " às dez.", finished=True)
    assert calls[-1] == ("more", "Ela vence amanhã às dez.")  # entra na fila, sem cortar
    assistant.speak_final(head + " às dez.", finished=True)
    assert len(calls) == 2  # nada repetido


def test_the_first_long_piece_is_cut_at_a_comma_so_the_voice_starts_sooner():
    from gestao.services.tts_worker import pieces

    said = pieces(
        "Achei três reuniões nesta semana, a de quarta com a Carol, a de quinta com o João "
        "e a de sexta com o time da Aurora."
    )
    assert said[0] == "Achei três reuniões nesta semana,"
    assert " ".join(said).endswith("time da Aurora.")


def test_the_name_repeated_in_a_loop_is_not_a_call():
    from gestao.services.voice_worker import name_loop

    assert name_loop("Ultron Ultron Ultron", "ultron")  # o whisper em laço no barulho
    assert name_loop("ultron, ultron.", "ultron")
    assert not name_loop("", "ultron")  # só o nome: é um chamado
    assert not name_loop("que horas são?", "ultron")
    assert not name_loop("Ultron, abre o mapa", "ultron")
    assert wake_split("Eis Ultron", "ultron")[0]  # "Ei, Ultron" como o whisper costuma escrever


def test_the_talk_key_combination_is_read_from_text():
    from gestao.desktop_hotkey import MOD_CONTROL, MOD_SHIFT, HoldKey, parse

    assert parse("ctrl+space") == (MOD_CONTROL, 0x20)
    assert parse("Ctrl + Shift + Space") == (MOD_CONTROL | MOD_SHIFT, 0x20)
    assert parse("f9") == (0, 0x78)
    assert parse("ctrl+j") == (MOD_CONTROL, ord("J"))
    assert parse("ctrl+banana") == (0, 0)
    key = HoldKey(lambda: None, lambda: None, ("ctrl+banana", "f9"))
    assert key.combos == ("f9",)  # combinação que não existe fica de fora


def test_holding_the_talk_key_records_and_keeps_it_quiet(tmp_path):
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    sent, spoken = [], []
    assistant.listener.send = sent.append
    assistant.speaker.say = lambda text: spoken.append(text) or 500
    assistant.hush = lambda: sent.append("hush")
    assistant.key_down()
    assert sent == ["hush", "talk 1"] and shell.events == [{"wake": True}]
    assistant.say("ainda falando a resposta")  # com a tecla presa, não fala por cima dele
    assert spoken == []
    assistant.key_up()
    assert sent[-1] == "talk 0"
    assistant.say("agora sim")
    assert spoken == ["agora sim"]


def test_a_tap_on_the_talk_key_opens_the_listening(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    sent = []
    assistant.listener.send = sent.append
    assistant.speaker.say = lambda text: 500
    assistant.handle({"tap": True})
    assert sent[-1] == "listen"


def test_a_name_put_there_by_the_keyword_is_not_a_call():
    from functools import partial

    from gestao.services import voice_worker

    name_inserted = partial(voice_worker.name_inserted, wake="ultron")

    # Chamou de verdade: sem a palavra-chave o nome sai torto, mas está lá na frente.
    assert not name_inserted("que horas são?", "Utrung, que horas são?", 1.8)
    assert not name_inserted("abre o mapa da Aurora", "Altron abre o mapa da Aurora", 2.4)
    assert not name_inserted("", "Tutrão!", 0.9)
    assert not name_inserted("", "", 1.0)  # só o nome, curto: é um chamado
    # Fala de outra pessoa: as duas transcrições começam igual, o nome não estava no som.
    assert name_inserted(
        "por que o cliente pediu a proposta", "Porque o cliente pediu a proposta", 3.0
    )
    assert name_inserted("", "Criador de entregas do mês que vem", 3.3)  # só o nome em 3 s
    # Frase diferente e nada que soe como o nome no começo: não é chamado.
    assert name_inserted("vai deixar o orçamento", "A gente precisa fechar o orçamento", 1.4)
    assert name_inserted(
        "vai deixar o orçamento", "A gente precisa fechar o orçamento", 1.4, strict=True
    )
    assert not name_inserted("que horas são?", "Utrung, que horas são?", 1.4, strict=True)


def test_a_call_much_quieter_than_his_voice_is_someone_else():
    from gestao.services.voice_worker import his_level, too_far

    assert not too_far(0.01, 0.0)  # sem referência ainda, não barra ninguém
    level = his_level(0.0, 0.10)  # falou com a tecla presa: é ele
    assert level == 0.10
    assert too_far(0.03, level)  # a chamada na caixa de som, bem mais baixa
    assert not too_far(0.05, level)  # ele, um pouco mais longe
    assert 0.10 < his_level(level, 0.20) < 0.20  # acompanha devagar


def test_with_listening_off_only_what_is_said_with_the_key_is_heard(monkeypatch):
    import struct

    pytest.importorskip("numpy")  # a escuta roda no Python do whisper, que tem o numpy
    from gestao.services import voice_worker

    said, heard = [], []
    monkeypatch.setattr(voice_worker, "_say", said.append)
    clock = [0.0]
    monkeypatch.setattr(voice_worker.time, "monotonic", lambda: clock[0])
    control = {"talk": False, "pressed": False, "quit": False}
    loud = struct.pack("<512f", *([0.2, -0.2] * 256))

    class Mic:
        """100 quadros de som: a tecla desce no 30 e sobe no 80 (1,6 s)."""

        def __init__(self):
            self.count = 0

        def read(self, size):
            self.count += 1
            clock[0] = self.count * 0.032
            control["talk"] = 30 <= self.count < 80
            return loud if self.count <= 100 else b""

    class Capture:
        stdout = Mic()

    def transcribe(audio):
        heard.append(len(audio) / voice_worker.RATE)
        return "Ultron, que horas são?"

    voice_worker.key_loop(Capture, control, transcribe)
    assert said[0] == {"speech": True, "key": True}
    assert said[1]["command"] == "que horas são?" and said[1]["closed"] == "tecla"
    assert 1.6 < heard[0] < 2.4  # só o trecho da tecla, não os 3,2 s que o microfone deu


def test_a_tap_or_a_silence_with_the_key_is_not_a_request(monkeypatch):
    import struct

    pytest.importorskip("numpy")
    from gestao.services import voice_worker

    said = []
    monkeypatch.setattr(voice_worker, "_say", said.append)
    clock = [0.0]
    monkeypatch.setattr(voice_worker.time, "monotonic", lambda: clock[0])
    control = {"talk": False, "pressed": False, "quit": False}
    loud = struct.pack("<512f", *([0.2, -0.2] * 256))

    class Mic:
        count = 0

        def read(self, size):
            self.count += 1
            clock[0] = self.count * 0.032
            # um toque de 0,2 s; depois 2 s presos em que o whisper só repete as dicas
            control["talk"] = 20 <= self.count < 26 or 60 <= self.count < 120
            return loud if self.count <= 140 else b""

    class Capture:
        stdout = Mic()

    voice_worker.key_loop(
        Capture,
        control,
        lambda audio: "Aurora, Oficina, Vida pessoal",
        hint="Aurora, Oficina, Vida pessoal",
    )
    kinds = [next(iter(event)) for event in said]
    assert kinds == ["speech", "tap", "speech", "timeout", "error"]


def test_a_common_word_that_sounds_like_the_name_is_not_a_call():
    from functools import partial

    from gestao.services import voice_worker

    name_inserted = partial(voice_worker.name_inserted, wake="ultron")
    name_like = partial(voice_worker.name_like, wake="ultron")

    assert name_like(["utrung"]) and name_like(["altron"]) and name_like(["o", "tronco"])
    assert not name_like(["outro"]) and not name_like(["a", "gente"])
    # 19/12, 19:06: "Outro dois em Michigan" virou "Ultron, 2 em Michigan" e abriu um pedido.
    assert name_inserted("2 em Michigan", "Outro 2 em Michigan", 2.0)
    assert not name_inserted("que horas são?", "Utrung, que horas são?", 2.0)
    assert not name_inserted("abre o mapa", "Um trono abre o mapa", 2.0)


@pytest.mark.parametrize(
    ("heard", "plain", "seconds", "called"),
    [  # medido em 28/12/2026 com três vozes sintéticas e o modelo medium
        ("Atom, que horas são?", "Atam que horas são!", 1.9, True),
        ("Atom abre o mapa da aurora.", "A Tom abre o mapa da aurora.", 2.2, True),
        ("Atom aumenta o volume.", "A ton aumenta o volume.", 2.0, True),
        ("Atom", "Atum!", 1.0, True),
        ("O tom da música ficou alto.", "O tom da música ficou alto.", 2.2, False),
        ("Atomo é a menor parte da matéria.", "Atomo é a menor parte da matéria.", 2.6, False),
        ("Até amanhã a gente se fala.", "Até amanhã a gente se fala.", 2.0, False),
    ],
)
def test_atom_is_called_by_name_and_not_by_words_near_it(heard, plain, seconds, called):
    from gestao.services.voice_worker import name_inserted

    found, rest = wake_split(heard, "atom")
    assert (found and not name_inserted(rest, plain, seconds, wake="atom")) is called


def test_the_name_that_calls_comes_from_the_brand_file(tmp_path):
    from gestao.services import brand
    from gestao.services.voice_fast import camera

    before = brand.folder()
    try:
        brand.configure(tmp_path)
        assert brand.current().assistant == "Atom" and brand.call_word() == "atom"
        (tmp_path / "marca.json").write_text('{"assistente": "Júpiter"}', encoding="utf-8")
        assert Assistant(_Shell(), "python", tmp_path).listener.wake == "jupiter"
        assert camera("Júpiter, abre a câmera") == "abrir"
    finally:
        brand._state["dir"] = before


def test_turning_listening_off_keeps_the_talk_key(tmp_path):
    assistant = Assistant(_Shell(), "python", tmp_path)
    started = []
    assistant.listener.start = lambda: started.append(assistant.listener.key_only)
    assistant.hotkey.start = lambda: "ctrl+space"
    assistant.speaker = type("S", (), {"stop": lambda self: None})()
    assistant.start(listening=False)
    assert started == [True] and assistant.talk_key == "ctrl+space"
    assert not assistant.on  # "Ouvir Ultron" aparece desligado
    assistant.start(listening=True)
    assert started == [True, False]


def test_the_voice_calls_the_server_by_number_not_by_localhost(monkeypatch):
    """`localhost` custa 2 s por chamada no Windows (tenta IPv6 antes); o número, 7 ms."""
    from types import SimpleNamespace

    from gestao import desktop_voice

    seen = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    monkeypatch.setattr(
        desktop_voice.urllib.request,
        "urlopen",
        lambda request, timeout=0: seen.append(request.full_url) or Reply(),
    )
    fake = SimpleNamespace(shell=SimpleNamespace(base_url="http://localhost:8400"))
    desktop_voice.Assistant._api(fake, "GET", "/api/version")
    assert seen == ["http://127.0.0.1:8400/api/version"]


def test_the_scene_follows_the_voice(tmp_path):
    """O volume do microfone e o que o Ultron fala chegam à cena (onda, legenda, robô)."""
    shell = _Shell()
    assistant = Assistant(shell, "python", tmp_path)
    assistant.speaker = type("S", (), {"say": lambda self, text: 1200, "stop": lambda self: None})()
    assistant.listener = type("L", (), {"send": lambda self, line: None})()

    assistant.handle({"level": 0.42})
    assistant.say("Bom dia.")
    assistant.say_more("Tudo certo.")
    assistant._speaking(900)
    assistant.hush()

    assert shell.events == [
        {"level": 0.42},
        {"say": "Bom dia.", "ms": 1200},
        {"say": "Tudo certo.", "ms": 1200, "more": True},
        {"speaking": 900},
        {"quiet": True},
    ]
