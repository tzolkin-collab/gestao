"""Transcreve um áudio com o faster-whisper e imprime o texto.

Roda no Python onde o faster-whisper está instalado (não no do app), chamado por
`attachments.transcribe`. Não importa nada do app.

    python whisper_worker.py <arquivo> <modelo>
"""

import sys


def _decode(path: str):
    """Áudio (ou vídeo) em 16 kHz mono pelo ffmpeg: não depende do PyAV instalado."""
    import shutil
    import subprocess

    import numpy as np

    raw = subprocess.run(
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            path,
            "-f",
            "f32le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-",
        ],
        capture_output=True,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _cuda_libs() -> None:
    """As DLLs do CUDA (cuBLAS, cuDNN) vêm dos pacotes nvidia-* do pip, que não as põem
    no PATH: sem isto o faster-whisper não acha a placa e cai para o processador."""
    import os
    from pathlib import Path

    try:
        import nvidia
    except ImportError:
        return
    for root in nvidia.__path__:
        for folder in Path(root).glob("*/bin"):
            os.add_dll_directory(str(folder))
            os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"


def run(path: str, model_name: str) -> str:
    _cuda_libs()
    from faster_whisper import WhisperModel

    audio = _decode(path)
    if not len(audio):
        return ""
    last: Exception | None = None
    # Placa de vídeo se der; sem as bibliotecas da NVIDIA, cai para o processador.
    for device, compute, name in (
        ("cuda", "float16", model_name),
        ("cpu", "int8", "small" if model_name in ("medium", "large-v3") else model_name),
    ):
        try:
            model = WhisperModel(name, device=device, compute_type=compute)
            segments, _ = model.transcribe(audio, language="pt", vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
        except Exception as error:  # noqa: BLE001
            last = error
    raise SystemExit(f"falhou: {last}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "medium"))
