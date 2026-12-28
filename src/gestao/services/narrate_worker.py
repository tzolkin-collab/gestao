"""Gera a narração de um vídeo com o Kokoro, a mesma voz local do Atom: um WAV por trecho.

Roda no Python da voz (o mesmo do faster-whisper e do tts_worker), aberto por
`screen_video.narrate`:

    python -I narrate_worker.py --models data/voz --voice pm_alex --job trabalho.json

O trabalho é um JSON {"texts": ["frase 1", ...], "out": "pasta"}. Grava out/0.wav, 1.wav…
e escreve na saída uma linha JSON {"ms": [duração de cada um]} ou {"error": "..."}.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

SPEED = 1.0  # narração de vídeo: um pouco mais calma que a resposta falada


def main(argv: list[str]) -> None:
    import argparse

    import numpy as np
    from kokoro_onnx import Kokoro

    parser = argparse.ArgumentParser()
    parser.add_argument("--models", required=True)
    parser.add_argument("--voice", default="pm_alex")
    parser.add_argument("--job", required=True)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    out = Path(job["out"])
    models = Path(args.models)
    kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    durations = []
    for i, text in enumerate(job["texts"]):
        audio, rate = kokoro.create(text, voice=args.voice, speed=SPEED, lang="pt-br")
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(str(out / f"{i}.wav"), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(pcm.tobytes())
        durations.append(int(len(pcm) * 1000 / rate))
    print(json.dumps({"ms": durations}), flush=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:  # noqa: BLE001 — quem chamou mostra o motivo
        print(json.dumps({"error": str(error)}, ensure_ascii=False), flush=True)
        sys.exit(1)
