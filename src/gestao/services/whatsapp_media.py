"""Fotos, áudios e arquivos do WhatsApp: converter para o que cada lado toca, guardar o que
saiu daqui e escrever o que foi falado num áudio."""

from __future__ import annotations

import mimetypes
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from sqlalchemy.orm import Session

from gestao.integrations.evolution import Evolution
from gestao.models.whatsapp import WaMessage
from gestao.services import attachments, whatsapp

# O que o WhatsApp mostra na conversa; o resto (HEIC, MOV, WAV...) vai como documento,
# que chega inteiro em vez de chegar quebrado.
_SHOWN = {
    "image/jpeg": "image",
    "image/png": "image",
    "video/mp4": "video",
    "video/3gpp": "video",
    "audio/mpeg": "audio",
    "audio/mp4": "audio",
    "audio/aac": "audio",
    "audio/ogg": "audio",
}
# Abrem dentro do app; qualquer outro tipo só baixa.
_INLINE = ("image/", "audio/", "video/", "application/pdf")


def mime_of(mime: str, name: str) -> str:
    clean = mime.split(";")[0].strip().lower()
    clean = {"audio/x-m4a": "audio/mp4", "audio/mp3": "audio/mpeg", "image/jpg": "image/jpeg"}.get(
        clean, clean
    )
    return clean or mimetypes.guess_type(name)[0] or "application/octet-stream"


def send_kind(mime: str) -> str:
    return _SHOWN.get(mime, "document")


def headers(mime: str, name: str) -> dict[str, str]:
    """Um arquivo vem de outra pessoa: nunca roda script no endereço do app."""
    found = {
        "Content-Security-Policy": "script-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
    }
    if not mime.startswith(_INLINE):
        safe = re.sub(r"[^\w .()-]", "_", name, flags=re.ASCII) or "arquivo"
        found["Content-Disposition"] = f'attachment; filename="{safe}"'
    return found


def _ffmpeg(source: Path, target: Path, *options: str) -> bool:
    program = shutil.which("ffmpeg")
    if not program:
        return False
    try:
        done = subprocess.run(
            [program, "-y", "-loglevel", "error", "-i", str(source), *options, str(target)],
            capture_output=True,
            timeout=60,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and target.is_file() and target.stat().st_size > 0


def voice_note(content: bytes) -> bytes | None:
    """O que o microfone gravou (WebM no PC, MP4 no iPhone) no formato do áudio de voz do
    WhatsApp. None sem ffmpeg: aí a Evolution converte."""
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "gravado", Path(folder) / "voz.ogg"
        source.write_bytes(content)
        options = "-vn -ac 1 -ar 48000 -c:a libopus -b:a 32k -application voip".split()  # noqa: SIM905
        return target.read_bytes() if _ffmpeg(source, target, *options) else None


def as_mp3(source: Path) -> Path | None:
    """Cópia em MP3 para o aparelho que não toca Opus (iPhone mais antigo)."""
    target = source.with_suffix(".mp3")
    if target.is_file() or _ffmpeg(source, target, "-vn", "-c:a", "libmp3lame", "-q:a", "5"):
        return target
    return None


def keep(session: Session, account: str, media_dir: Path, message_id: str, content: bytes) -> None:
    """O que saiu daqui já está aqui: não precisa baixar de volta para mostrar."""
    message = session.get(WaMessage, (account, message_id))
    if message is None or message.media_path:
        return
    message.media_path = whatsapp.store_media(media_dir, account, message, content)


def transcribe(
    evolution: Evolution,
    session: Session,
    media_dir: Path,
    message_id: str,
    whisper: tuple[str, str],
) -> str:
    """O que foi falado, uma vez só: o texto fica guardado com a mensagem."""
    message = session.get(WaMessage, (evolution.account, message_id))
    if message is None or message.kind not in ("audio", "video"):
        return ""
    if message.transcript:
        return message.transcript
    found = whatsapp.media_file(evolution, session, media_dir, message_id)
    if found is None:
        return ""
    session.commit()  # não segura o banco enquanto o Whisper trabalha
    message.transcript = attachments.transcribe(found[0], *whisper)[:8000]
    session.commit()
    return message.transcript
