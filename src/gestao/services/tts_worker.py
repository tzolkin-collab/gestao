"""Fala as respostas do assistente com o Kokoro, uma voz neural que roda na própria máquina.

Roda no Python da voz (o mesmo do faster-whisper), aberto e lido por `desktop_voice.py`. O
modelo carrega uma vez. A resposta é falada frase a frase: a primeira sai em meio segundo e
toca enquanto a próxima é gerada. As frases curtas de sempre ("Pois não?") ficam prontas
desde o começo.

    python tts_worker.py --models data/voz [--voice pm_alex] [--warm "Pois não?|Sim?"]

Lê uma linha por vez na entrada: um texto (o que estava falando para na hora), "stop"
(calar), "voice <nome>" (trocar a voz) e "quit". Escreve uma linha JSON por acontecimento:
    {"ready": {"voice": "pm_alex", "voices": [...]}}
    {"start": 2300}      começou a tocar um trecho de 2,3 s (para o microfone não se ouvir)
    {"done": true}       terminou de falar tudo
    {"error": "..."}

As funções de texto (pieces) não dependem de nada instalado e têm teste.
"""

from __future__ import annotations

import json
import queue
import re
import sys
import tempfile
import threading
import wave
from pathlib import Path

VOICES = ("pm_alex", "pm_santa", "pf_dora")  # as vozes do Kokoro em português do Brasil
SPEED = 1.05
_SHORT = 24  # pedaço menor que isso vai junto com o seguinte
_LONG = 180  # frase maior que isso é partida nas vírgulas
_FIRST = 70  # o primeiro trecho maior que isso sai até a primeira vírgula: começa antes


def _say(event: dict) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


def pieces(text: str) -> list[str]:
    """O texto em trechos que se falam de uma vez: frases inteiras, as curtas juntas da
    seguinte e as compridas partidas nas vírgulas (o primeiro trecho curto sai mais rápido)."""
    text = " ".join(text.split())
    if not text:
        return []
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?…;])\s+", text):
        while len(sentence) > _LONG:
            cut = sentence.rfind(", ", 0, _LONG)
            if cut < _SHORT:
                cut = sentence.rfind(" ", 0, _LONG)
            if cut < _SHORT:
                break
            out.append(sentence[: cut + 1].strip())
            sentence = sentence[cut + 1 :].strip()
        if sentence:
            out.append(sentence)
    joined: list[str] = []
    for piece in out:
        if joined and len(joined[-1]) < _SHORT:
            joined[-1] = f"{joined[-1]} {piece}"
        else:
            joined.append(piece)
    # Gerar leva uns 2 s a cada 80 letras: o primeiro trecho curto faz a voz começar antes,
    # e o resto fica pronto enquanto ele toca.
    if joined and len(joined[0]) > _FIRST:
        cut = joined[0].find(", ", _SHORT, _FIRST)
        if cut > 0:
            joined[0:1] = [joined[0][: cut + 1], joined[0][cut + 2 :]]
    return joined


def main(argv: list[str]) -> None:
    import argparse
    import winsound

    import numpy as np
    from kokoro_onnx import Kokoro

    parser = argparse.ArgumentParser()
    parser.add_argument("--models", required=True)
    parser.add_argument("--voice", default=VOICES[0])
    parser.add_argument("--warm", default="")  # frases curtas para deixar prontas, com "|"
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")  # o app escreve em UTF-8 ("não", "ação")

    models = Path(args.models)
    kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    state = {"voice": args.voice if args.voice in VOICES else VOICES[0], "job": 0}
    folder = Path(tempfile.mkdtemp(prefix="tzolkin-voz-"))
    cache: dict[tuple[str, str], tuple[Path, int]] = {}
    counter = iter(range(10**9))

    def render(text: str) -> tuple[Path, int]:
        key = (state["voice"], text)
        if key in cache:
            return cache[key]
        audio, rate = kokoro.create(text, voice=state["voice"], speed=SPEED, lang="pt-br")
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        path = folder / f"{next(counter)}.wav"
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(pcm.tobytes())
        return path, int(len(pcm) * 1000 / rate)

    def warm() -> None:
        for text in filter(None, args.warm.split("|")):
            cache[(state["voice"], text)] = render(text)

    texts: queue.Queue[tuple[int, str]] = queue.Queue()
    ready: queue.Queue[tuple[int, Path, int, bool]] = queue.Queue()
    stop = threading.Event()

    def synth() -> None:
        while True:
            job, text = texts.get()
            parts = pieces(text)
            for i, part in enumerate(parts):
                if job != state["job"]:
                    break
                try:
                    path, ms = render(part)
                except Exception as error:  # noqa: BLE001 — um trecho ruim não cala o resto
                    _say({"error": f"não consegui falar: {error}"})
                    continue
                ready.put((job, path, ms, i == len(parts) - 1))

    def play() -> None:
        while True:
            job, path, ms, last = ready.get()
            if job != state["job"]:
                continue
            stop.clear()
            _say({"start": ms})
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            if stop.wait(ms / 1000):
                winsound.PlaySound(None, winsound.SND_PURGE)
                continue
            if last and job == state["job"]:
                _say({"done": True})

    warm()
    threading.Thread(target=synth, daemon=True).start()
    threading.Thread(target=play, daemon=True).start()
    _say({"ready": {"voice": state["voice"], "voices": list(VOICES)}})

    for line in sys.stdin:
        line = line.strip()
        word, _, value = line.partition(" ")
        if word == "more":  # continuação: entra na fila, sem cortar o que está falando
            if value:
                texts.put((state["job"], value))
            continue
        state["job"] += 1  # o que estava falando (ou na fila) para aqui
        stop.set()
        if line == "quit":
            break
        if line == "stop":
            continue
        if word == "voice" and value in VOICES:
            state["voice"] = value
            threading.Thread(target=warm, daemon=True).start()
            continue
        if line:
            texts.put((state["job"], line))
    winsound.PlaySound(None, winsound.SND_PURGE)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:  # noqa: BLE001 — o app mostra o motivo e volta à voz do Windows
        _say({"error": str(error)})
        sys.exit(1)
