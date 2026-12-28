from pathlib import Path

from gestao.services import desktop_tools, screen_video


def test_each_mark_becomes_a_clip_that_fits_its_narration():
    marks = [(2.0, "Abra a página de materiais."), (20.0, "Clique em enviar.")]
    clips = screen_video.plan(marks, 23.0, [2.4, 1.6])
    first, second = clips
    # 18 s de tela para 3 s de fala: acelera 6 vezes (o máximo), sem pausa no fim.
    assert first.speed == 6.0 and first.hold == 0.0 and first.length == 3.0
    # 3 s de tela para 2,2 s de fala: velocidade normal... na verdade acelera um pouco.
    assert second.at == 3.0 and second.length >= 1.6 + screen_video.BREATH - 1e-9
    # Pouca tela para muita fala: o último quadro segura.
    held = screen_video.plan([(0.0, "Uma frase longa.")], 1.0, [4.0])[0]
    assert held.speed == 1.0 and abs(held.hold - 3.6) < 1e-9


def test_subtitles_follow_the_speech():
    clips = screen_video.plan([(0.0, "Primeiro."), (5.0, "Segundo.")], 10.0, [1.5, 1.0])
    text = screen_video.srt(clips)
    assert "00:00:00,000 --> 00:00:01,500\nPrimeiro." in text
    assert "Segundo." in text and text.startswith("1\n")


def test_compose_command_cuts_joins_narrates_and_subtitles(tmp_path):
    clips = screen_video.plan([(1.0, "Um."), (4.0, "Dois.")], 8.0, [1.0, 1.0])
    command = screen_video.compose_command(tmp_path / "raw.mp4", clips, tmp_path / "out.mp4")
    graph = command[command.index("-filter_complex") + 1]
    assert "concat=n=2" in graph and "subtitles=legendas.srt" in graph
    assert "adelay=delays=0:all=1" in graph and "amix=inputs=2" in graph
    assert command.count("-i") == 3 and command[-1] == str(tmp_path / "out.mp4")


def test_the_long_recording_tool_and_its_answer():
    assert "computador_gravacao" in desktop_tools.NAMES
    text = desktop_tools._text(
        {
            "video": "C:/v.mp4",
            "mosaico": "C:/m.png",
            "segundos": 40,
            "quadros": 9,
            "narrado": "C:/n.mp4",
            "passos": 4,
            "narrado_segundos": 22.5,
        }
    )
    assert "Vídeo narrado (4 passos, 22.5 s) em: C:/n.mp4" in text


def test_narration_worker_is_next_to_the_module():
    assert screen_video.NARRATE_WORKER.is_file()
    assert Path(screen_video.NARRATE_WORKER).name == "narrate_worker.py"


def test_voice_requests_carry_the_onboarding_video_recipe():
    from gestao.services import chat_text

    assert "computador_gravacao" in chat_text.VIDEO_NOTE
    assert "nunca digita senha" in chat_text.VIDEO_NOTE
    assert "onboarding" in chat_text.CAN_DO_NOTE


def test_no_screen_lasts_more_than_15_seconds():
    clip = screen_video.plan([(0.0, "Abra a lista.")], 200.0, [2.0])[0]
    assert clip.length <= screen_video.CLIP_MAX + 1e-9
