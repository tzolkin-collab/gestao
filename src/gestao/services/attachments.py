"""Anexos do chat: imagens, documentos, vídeos e áudios mandados aos agentes.

Os CLIs (Claude Code, Antigravity) recebem texto, então o arquivo fica no cofre, em
`Anexos/AAAA-MM/`, e o pedido diz o caminho dele: os agentes abrem com a própria
ferramenta de leitura (o Claude Code vê imagens e lê PDF). Vídeo ninguém assiste: o
ffmpeg tira alguns quadros, que vão como imagens. Áudio (e o som do vídeo) é
transcrito pelo Whisper da máquina; a transcrição fica ao lado, em Markdown.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

FOLDER = "Anexos"
MAX_BYTES = 80 * 1024 * 1024
_FRAMES = 6

_KINDS = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic"},
    "pdf": {".pdf"},
    "doc": {
        ".txt",
        ".md",
        ".csv",
        ".json",
        ".html",
        ".xml",
        ".docx",
        ".doc",
        ".xlsx",
        ".xls",
        ".pptx",
        ".odt",
        ".rtf",
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".sql",
        ".yaml",
        ".yml",
        ".log",
    },
    "video": {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"},
    "audio": {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".opus", ".aac", ".flac", ".weba"},
}
LABELS = {
    "image": "imagem",
    "pdf": "PDF",
    "doc": "documento",
    "video": "vídeo",
    "audio": "áudio",
    "other": "arquivo",
}


class AttachmentError(ValueError):
    pass


def kind_of(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return next((k for k, exts in _KINDS.items() if suffix in exts), "other")


def _safe(name: str) -> str:
    stem, suffix = Path(name).stem, Path(name).suffix.lower()
    stem = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", stem).strip()[:60] or "anexo"
    return f"{stem}{suffix}"


def save(
    vault_root: Path, name: str, data: bytes, whisper: tuple[str, str] | None = None
) -> dict[str, Any]:
    if not data:
        raise AttachmentError("Arquivo vazio.")
    if len(data) > MAX_BYTES:
        raise AttachmentError("Arquivo grande demais (máximo 80 MB).")
    month = datetime.now().strftime("%Y-%m")
    rel = f"{FOLDER}/{month}/{uuid4().hex[:6]} {_safe(name or 'anexo')}"
    target = vault_root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    item = {
        "path": rel,
        "name": name or target.name,
        "kind": kind_of(target.name),
        "size": len(data),
    }
    if item["kind"] == "video":
        item["frames"] = frames(vault_root, rel)
    if item["kind"] in ("audio", "video") and whisper:
        text = transcribe(target, *whisper)
        if text:
            note = _transcript_path(target)
            note.write_text(f"# Transcrição de {item['name']}\n\n{text}\n", encoding="utf-8")
            item["transcript"] = text
    return item


def _transcript_path(target: Path) -> Path:
    return target.with_name(f"{target.stem} transcrição.md")


_WORKER = Path(__file__).with_name("whisper_worker.py")


def available(python: str) -> bool:
    return bool(python) and Path(python).exists() and bool(shutil.which("ffmpeg"))


def transcribe(source: Path, python: str, model: str) -> str:
    """Texto falado do áudio (ou do vídeo), pelo faster-whisper. Vazio se não deu."""
    if not available(python):
        return ""
    try:
        result = subprocess.run(
            [python, "-I", str(_WORKER), str(source), model],
            capture_output=True,
            timeout=900,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = result.stdout.decode("utf-8", "replace").strip()
    return text if result.returncode == 0 else ""


def frames(vault_root: Path, rel: str) -> list[str]:
    """Alguns quadros do vídeo, espalhados pela duração, como JPG ao lado dele."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    source = vault_root / rel
    out = source.with_name(f"{source.stem} quadros")
    out.mkdir(exist_ok=True)
    duration = _duration(source)
    step = max(duration / (_FRAMES + 1), 0.5) if duration else 2.0
    made = []
    for i in range(1, _FRAMES + 1):
        at = step * i
        if duration and at >= duration:
            break
        frame = out / f"quadro {i:02d} ({int(at // 60)}m{int(at % 60):02d}s).jpg"
        try:
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{at:.2f}",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale='min(1280,iw)':-2",
                    str(frame),
                ],
                timeout=60,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            break
        if frame.exists():
            made.append(frame.relative_to(vault_root).as_posix())
    return made


def _duration(source: Path) -> float:
    probe = shutil.which("ffprobe")
    if not probe:
        return 0.0
    try:
        result = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return float(result.stdout.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def resolve(vault_root: Path, rel: str) -> Path:
    """Um anexo pelo caminho, sem sair da pasta de anexos."""
    target = (vault_root / rel).resolve()
    base = (vault_root / FOLDER).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise AttachmentError("Anexo não encontrado.")
    return target


def clean(vault_root: Path, items: Any) -> list[dict[str, Any]]:
    """Os anexos que vieram do navegador, conferidos contra o disco."""
    out = []
    for item in items if isinstance(items, list) else []:
        rel = str(item.get("path", "")) if isinstance(item, dict) else str(item)
        try:
            target = resolve(vault_root, rel)
        except AttachmentError:
            continue
        entry = {
            "path": rel,
            "name": str(item.get("name") or target.name) if isinstance(item, dict) else target.name,
            "kind": kind_of(target.name),
            "size": target.stat().st_size,
        }
        note = _transcript_path(target)
        if note.exists():
            body = note.read_text(encoding="utf-8").split("\n", 2)
            entry["transcript"] = body[-1].strip()
        if entry["kind"] == "video":
            folder = target.with_name(f"{target.stem} quadros")
            entry["frames"] = (
                sorted(f.relative_to(vault_root).as_posix() for f in folder.glob("*.jpg"))
                if folder.is_dir()
                else []
            )
        out.append(entry)
    return out


_PLAIN = {
    ".txt", ".md", ".csv", ".json", ".html", ".xml", ".py", ".js", ".ts", ".tsx", ".sql",
    ".yaml", ".yml", ".log",
}  # fmt: skip
_PLAIN_MAX = 40_000  # letras de todos os arquivos juntos
MAX_PICTURES = 6


def pictures(vault_root: Path, chat: dict[str, Any]) -> list[str]:
    """As fotos da conversa (e os quadros dos vídeos), as mais novas, para quem as recebe
    junto do pedido. As antigas vão de novo porque essas IAs não guardam sessão."""
    found: list[str] = []
    for message in reversed(chat.get("messages", [])):
        here: list[str] = []
        for item in message.get("attachments") or []:
            here += [item["path"]] if item.get("kind") == "image" else item.get("frames") or []
        found = here + found
        if len(found) >= MAX_PICTURES:
            break
    paths = [(vault_root / rel).resolve() for rel in dict.fromkeys(found)]
    return [str(p) for p in paths if p.is_file()][-MAX_PICTURES:]


def carried_lines(vault_root: Path, items: list[dict[str, Any]], sees: bool | None) -> str:
    """Os anexos para uma IA que não abre arquivos: a foto vai junto do pedido, o texto vai
    escrito aqui, e do resto ela sabe que existe e que não consegue ver."""
    if not items:
        return ""
    lines = ["Anexos desta mensagem:"]
    room = _PLAIN_MAX
    blind = "você não enxerga imagens; diga isso e sugira trocar para uma IA que enxerga."
    for item in items:
        head = f"- {item['name']} ({LABELS.get(item['kind'], 'arquivo')})"
        if item["kind"] == "image":
            lines.append(f"{head}: {blind if sees is False else 'a foto vai junto.'}")
        elif item["kind"] == "video":
            seen = item.get("frames") and sees is not False
            lines.append(f"{head}: {'vão junto alguns quadros dele.' if seen else 'só o nome.'}")
        elif item["kind"] == "audio":
            lines.append(head if item.get("transcript") else f"{head}: não há transcrição dele.")
        elif Path(item["path"]).suffix.lower() in _PLAIN and room > 0:
            try:
                text = (vault_root / item["path"]).read_text(encoding="utf-8", errors="replace")
            except OSError:
                lines.append(f"{head}: não deu para ler.")
                continue
            cut = " [cortado]" if len(text) > room else ""
            lines.append(f"{head}, o conteúdo:\n<<<\n{text[:room]}{cut}\n>>>")
            room -= len(text)
        else:
            lines.append(f"{head}: você não consegue abrir este arquivo; diga isso.")
        if item.get("transcript"):
            lines.append("  Transcrição do que é falado:")
            lines.append("  " + item["transcript"][:8000].replace("\n", "\n  "))
    return "\n".join(lines)


def prompt_lines(vault_root: Path, items: list[dict[str, Any]]) -> str:
    """O que vai no pedido ao agente sobre os anexos de uma mensagem."""
    if not items:
        return ""
    lines = ["Anexos desta mensagem (abra com a sua ferramenta de ler arquivos):"]
    for item in items:
        full = (vault_root / item["path"]).resolve()
        label = LABELS.get(item["kind"], "arquivo")
        lines.append(f"- {item['name']} ({label}): {full}")
        if item["kind"] == "video":
            if item.get("frames"):
                lines.append(
                    "  Você não consegue assistir ao vídeo; estes quadros dele são imagens:"
                )
                lines += [f"  - {(vault_root / f).resolve()}" for f in item["frames"]]
            else:
                lines.append(
                    "  Não deu para tirar quadros deste vídeo; diga isso se precisar dele."
                )
        if item.get("transcript"):
            lines.append("  Transcrição do que é falado:")
            lines.append("  " + item["transcript"][:8000].replace("\n", "\n  "))
        elif item["kind"] == "audio":
            lines.append(
                "  É um áudio e não há transcrição: você não consegue ouvir. Se o conteúdo "
                "importar, peça ao usuário para escrever ou ditar (Win + H)."
            )
    return "\n".join(lines)


def markdown(items: list[dict[str, Any]]) -> list[str]:
    """Anexos na nota da conversa (abrem no Obsidian)."""
    out = []
    for item in items:
        embed = "!" if item["kind"] in ("image", "pdf") else ""
        out.append(f"{embed}[[{item['path']}]]")
    return out
