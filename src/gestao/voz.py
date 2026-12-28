"""Instala a voz e a transcrição que rodam no próprio PC: `python -m gestao.voz`.

Cria um Python só da voz em `data/voz/python`, com as bibliotecas, e baixa as vozes. Pode ser
repetido: o que já está pronto fica. Apagar a pasta `data/voz` desfaz tudo.
"""

import shutil
import subprocess
import sys
import venv
from pathlib import Path

import httpx

from gestao.config import Settings
from gestao.services import setup

_VOICES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_LIBRARIES = ["faster-whisper", "kokoro-onnx", "numpy"]


def python_of(folder: Path) -> Path:
    windows = sys.platform == "win32"
    return folder / ("Scripts/python.exe" if windows else "bin/python")


def download(url: str, target: Path) -> None:
    """Baixa ao lado e só troca o nome no fim: uma queda não deixa arquivo pela metade."""
    temp = target.with_suffix(".parte")
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as answer:
        answer.raise_for_status()
        total, done, shown = int(answer.headers.get("content-length") or 0), 0, -1
        with temp.open("wb") as out:
            for piece in answer.iter_bytes(1 << 20):
                out.write(piece)
                done += len(piece)
                if total and (percent := done * 100 // total) // 10 != shown:
                    shown = percent // 10
                    print(f"  {target.name}: {percent}%", flush=True)
    if total and done != total:
        raise OSError(f"{target.name} veio incompleto.")
    temp.replace(target)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings()
    folder = settings.voice_models
    folder.mkdir(parents=True, exist_ok=True)
    current = Path(settings.whisper_python) if settings.whisper_python else None
    if current and current.is_file() and setup.has_voice(current):
        print(f"1/2 Bibliotecas: já instaladas em {current}.")
    else:
        python = python_of(folder / "python")
        print("1/2 Bibliotecas: baixando. Leva alguns minutos.", flush=True)
        if not python.is_file():
            venv.create(folder / "python", with_pip=True)
        extra = ["comtypes"] if sys.platform == "win32" else []
        subprocess.run(
            [python, "-m", "pip", "install", "-q", "-U", *_LIBRARIES, *extra], check=True
        )
    print("2/2 Vozes", flush=True)
    for name in setup.VOICE_FILES:
        if (folder / name).is_file():
            print(f"  {name}: já está aqui.")
        else:
            download(_VOICES + name, folder / name)
    if not shutil.which("ffmpeg"):
        print("\nFalta o ffmpeg. No Windows: winget install Gyan.FFmpeg")
    print("\nPronto. Feche e abra o gestão. O modelo que ouve é baixado no primeiro uso.")


if __name__ == "__main__":
    main()
