"""Gravação longa da tela e o vídeo narrado que sai dela (para onboarding e passo a passo).

O agente começa a gravar, marca cada passo com a frase que o narrador vai dizer ali e faz
o passo (no navegador ou no computador); no fim, para. Cada marca vira um trecho do vídeo:
do instante da marca até a próxima. A espera do agente pensando é acelerada para caber na
fala (até 6 vezes); se a fala for maior que o trecho, o último quadro segura. A narração é
a voz local (Kokoro, narrate_worker.py) e a legenda vai gravada na imagem.

As contas (plan, srt, compose_command) não dependem de nada instalado e têm teste.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FPS = 15
MAX_SECONDS = 900  # 15 minutos: gravação esquecida aberta não enche o disco
MAX_SPEED = 6.0  # acelerar mais que isso vira borrão
BREATH = 0.6  # segundos de folga depois de cada fala
CLIP_MAX = 15.0  # nenhuma tela passa disso no vídeo (pedido dele): acelera o que sobrar
NARRATE_WORKER = Path(__file__).parent / "narrate_worker.py"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


@dataclass
class Clip:
    start: float  # onde começa na gravação (s)
    end: float  # onde termina na gravação (s)
    speed: float  # quantas vezes mais rápido
    hold: float  # quanto o último quadro segura no fim (s)
    text: str
    speech: float  # duração da fala (s)
    at: float = 0.0  # onde começa no vídeo final (s)

    @property
    def length(self) -> float:
        return (self.end - self.start) / self.speed + self.hold


def plan(marks: list[tuple[float, str]], duration: float, speech: list[float]) -> list[Clip]:
    """Os trechos do vídeo final: um por marca, com a velocidade e a pausa que fazem a fala
    caber. O que vem antes da primeira marca (o agente se preparando) fica de fora."""
    clips: list[Clip] = []
    at = 0.0
    for i, (start, text) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else duration
        end = max(end, start + 0.1)
        need = speech[i] + BREATH
        span = end - start
        speed = min(MAX_SPEED, span / need) if span > need else 1.0
        speed = max(speed, span / max(CLIP_MAX, need))  # espera longa: cabe em 15 s
        hold = max(0.0, need - span / speed)
        clip = Clip(start, end, speed, hold, text, speech[i], at)
        clips.append(clip)
        at += clip.length
    return clips


def _stamp(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(clips: list[Clip]) -> str:
    """A legenda: cada fala aparece enquanto é dita."""
    blocks = []
    for i, clip in enumerate(clips, 1):
        span = f"{_stamp(clip.at)} --> {_stamp(clip.at + clip.speech)}"
        blocks.append(f"{i}\n{span}\n{clip.text}\n")
    return "\n".join(blocks)


SUB_STYLE = (
    "FontName=Segoe UI,FontSize=18,PrimaryColour=&H00FFFFFF,BackColour=&H99000000,"
    "BorderStyle=3,Outline=6,Shadow=0,MarginV=40"
)


def compose_command(video: Path, clips: list[Clip], out: Path) -> list[str]:
    """O ffmpeg que monta o vídeo final: os trechos acelerados ou com pausa, em sequência,
    cada fala no seu lugar e a legenda (legendas.srt, na pasta onde o comando roda)."""
    command = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", str(video)]
    for i in range(len(clips)):
        command += ["-i", f"{i}.wav"]
    parts = []
    for i, clip in enumerate(clips):
        parts.append(
            f"[0:v]trim=start={clip.start:.3f}:end={clip.end:.3f},"
            f"setpts=(PTS-STARTPTS)/{clip.speed:.4f},"
            f"tpad=stop_mode=clone:stop_duration={clip.hold:.3f},"
            f"fps={FPS},scale=1600:-2,setsar=1[v{i}]"
        )
    joined = "".join(f"[v{i}]" for i in range(len(clips)))
    parts.append(f"{joined}concat=n={len(clips)}:v=1:a=0[cat]")
    parts.append(f"[cat]subtitles=legendas.srt:force_style='{SUB_STYLE}'[vout]")
    for i, clip in enumerate(clips):
        parts.append(f"[{i + 1}:a]adelay=delays={int(clip.at * 1000)}:all=1[a{i}]")
    voices = "".join(f"[a{i}]" for i in range(len(clips)))
    parts.append(f"{voices}amix=inputs={len(clips)}:duration=longest:normalize=0[aout]")
    total = sum(clip.length for clip in clips)
    return command + [
        "-filter_complex",
        ";".join(parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-t",
        f"{total:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        "-y",
        str(out),
    ]


def narrate(texts: list[str], folder: Path, python: str, models: Path, voice: str) -> list[float]:
    """Gera 0.wav, 1.wav… na pasta, com a voz local, e devolve a duração de cada um (s)."""
    job = folder / "narracao.json"
    job.write_text(json.dumps({"texts": texts, "out": str(folder)}), encoding="utf-8")
    command = [python, "-I", str(NARRATE_WORKER), "--models", str(models), "--voice", voice]
    done = subprocess.run(
        [*command, "--job", str(job)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60 + 15 * len(texts),
        creationflags=_NO_WINDOW,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    answer = json.loads(lines[-1]) if lines else {"error": done.stderr.strip()[-300:]}
    if "error" in answer:
        raise RuntimeError(f"a narração falhou: {answer['error']}")
    return [ms / 1000 for ms in answer["ms"]]


def compose(
    video: Path,
    marks: list[tuple[float, str]],
    duration: float,
    out: Path,
    python: str,
    models: Path,
    voice: str = "pm_alex",
) -> dict[str, Any]:
    """O vídeo narrado, com legenda, a partir da gravação e das marcas."""
    with tempfile.TemporaryDirectory(prefix="tzolkin-video-") as name:
        folder = Path(name)
        speech = narrate([text for _, text in marks], folder, python, models, voice)
        clips = plan(marks, duration, speech)
        (folder / "legendas.srt").write_text(srt(clips), encoding="utf-8")
        done = subprocess.run(
            compose_command(video, clips, out),
            cwd=folder,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120 + int(duration),
            creationflags=_NO_WINDOW,
        )
        if done.returncode != 0:
            raise RuntimeError(f"a montagem falhou: {done.stderr.strip()[-400:]}")
    return {"segundos": round(sum(c.length for c in clips), 1), "passos": len(clips)}


@dataclass
class Recording:
    """Uma gravação em andamento: o ffmpeg gravando e as marcas dos passos."""

    process: subprocess.Popen
    path: Path
    started: float = field(default_factory=time.monotonic)
    marks: list[tuple[float, str]] = field(default_factory=list)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def mark(self, text: str) -> float:
        at = round(self.elapsed, 2)
        self.marks.append((at, " ".join(text.split())))
        return at

    def stop(self) -> float:
        """Termina o arquivo direito (o "q" do ffmpeg) e devolve quanto gravou."""
        duration = self.elapsed
        try:
            if self.process.stdin:
                self.process.stdin.write(b"q")
                self.process.stdin.flush()
            self.process.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait(timeout=10)
        return duration


def start(command: list[str], path: Path) -> Recording:
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )
    time.sleep(0.4)  # o gdigrab leva um instante para pegar o primeiro quadro
    if process.poll() is not None:
        raise RuntimeError("o ffmpeg não conseguiu gravar a tela")
    return Recording(process, path)
