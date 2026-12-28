"""Bancada da sessão de IA: os projetos e as pastas onde os agentes trabalham, os
arquivos dessas pastas, o que mudou (git) e um terminal para rodar comandos nelas.

Tudo aqui roda na máquina do usuário e só responde à própria janela do app: pedidos
vindos de outra origem (uma página qualquer aberta no navegador) são recusados.
"""

import codecs
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from gestao.api.ai import _store, vault_of
from gestao.api.ai_customize import _roots
from gestao.api.records import collection_from_path
from gestao.config import PROJECT_ROOT
from gestao.models import Project
from gestao.services import agents, project_kb, project_unity, pty_sessions, record_pages
from gestao.services.records import RecordError, RecordService

Payload = Annotated[dict[str, Any], Body()]

_SKIP = {
    ".git",
    ".gestao",
    ".lixeira",
    ".dados",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".next",
    "dist",
    ".turbo",
}
_SECRET_NAMES = {".credentials.json", ".claude.json", "oauth_creds.json", "google_accounts.json"}
_SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".kdbx"}
_IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".avif"}
_MAX_TEXT = 300_000
_MAX_ENTRIES = 600
_MARK = "\x1e"  # separa a saída do comando da pasta em que o terminal terminou


def same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Pedido de outra origem.")


router = APIRouter(tags=["ia"], dependencies=[Depends(same_origin)])


def _secret(path: Path) -> bool:
    name = path.name.lower()
    return (
        name.startswith(".env") or name in _SECRET_NAMES or path.suffix.lower() in _SECRET_SUFFIXES
    )


def _work_roots(request: Request) -> list[Path]:
    """Onde a bancada pode olhar: o que a IA já enxerga, mais as pastas das sessões e
    dos projetos."""
    roots = list(_roots(request))
    for chat in _store(request).list():
        if chat.get("cwd"):
            roots.append(Path(chat["cwd"]))
    with request.app.state.db.session() as session:
        for project in session.query(Project).filter(Project.deleted_at.is_(None)):
            if folder := project_kb.code_folder(project):
                roots.append(folder)
    return [r.resolve() for r in roots if r.exists()]


def _inside(request: Request, raw: str, extra: list[str] | None = None) -> Path:
    try:
        path = Path(raw).resolve(strict=True)
    except (OSError, ValueError):
        raise HTTPException(404, "Caminho não encontrado.") from None
    roots = _work_roots(request) + [Path(e).resolve() for e in extra or [] if Path(e).is_dir()]
    if not any(path == root or path.is_relative_to(root) for root in roots):
        raise HTTPException(403, "Esta pasta não faz parte de nenhuma sessão ou projeto.")
    return path


def _folder(request: Request, raw: str) -> Path:
    """Pasta de trabalho pedida pela tela: a da sessão, ou o cofre quando vazia."""
    if not raw:
        return vault_of(request).root.resolve()
    path = Path(raw)
    if not path.is_dir():
        raise HTTPException(404, "Essa pasta não existe.")
    return path.resolve()


# -- projetos ---------------------------------------------------------------------


def _project_view(vault, project: Project, index: dict) -> dict[str, Any]:
    folder = project_kb.code_folder(project)
    notes = record_pages.project_folder(vault, project.id, index)
    return {
        "id": project.id,
        "name": str(project),
        "client": project.client,
        "status": project.status,
        "tone": project.tone,
        "folder": str(folder) if folder else "",
        "folders": [str(f) for f in project_unity.folders_of(project)],
        "notes": notes or "",
    }


@router.get("/ai/projects")
def list_projects(request: Request) -> list[dict[str, Any]]:
    """Projetos da Gestão com a pasta do código e a pasta de notas de cada um."""
    vault = vault_of(request)
    index = record_pages.page_index(vault)
    with request.app.state.db.session() as session:
        rows = session.query(Project).filter(Project.deleted_at.is_(None)).all()
        items = [_project_view(vault, p, index) for p in rows]
    return sorted(items, key=lambda p: (p["status"] != "ativo", p["name"].lower()))


@router.post("/ai/projects/{project_id}/folder")
def set_project_folder(request: Request, project_id: str, data: Payload) -> dict[str, Any]:
    """Liga uma pasta da máquina ao projeto: é onde as sessões dele trabalham."""
    raw = str(data.get("path", "")).strip()
    if raw and not Path(raw).is_dir():
        raise HTTPException(422, "Essa pasta não existe.")
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        service = RecordService(session)
        collection = collection_from_path("projetos")
        value = str(Path(raw).resolve()) if raw else ""
        try:
            project = service.update(collection, project_id, {"folder": value})
        except RecordError as error:
            raise HTTPException(422, str(error)) from None
        except LookupError:
            raise HTTPException(404, "Projeto não encontrado.") from None
        session.commit()
        return _project_view(vault, project, record_pages.page_index(vault))


def project_context(request: Request, project_id: str) -> dict[str, str] | None:
    """O que o agente precisa saber do projeto da sessão: nome e onde ficam as notas."""
    if not project_id:
        return None
    vault = vault_of(request)
    with request.app.state.db.session() as session:
        project = session.get(Project, project_id)
        if project is None or project.deleted_at is not None:
            return None
        notes = record_pages.project_folder(vault, project.id, record_pages.page_index(vault))
        main = _code_folder(project.folder or "")
        folders = [str(f) for f in project_unity.folders_of(project)]
        return {
            "name": str(project),
            "notes": str(vault.root / notes) if notes else "",
            "folder": main,
            # As outras pastas do projeto (a principal fica em `folder`).
            "others": [f for f in folders if Path(f) != Path(main or ".")],
        }


def _code_folder(raw: str) -> str:
    """A pasta do código do projeto. Relativa, conta a partir da raiz da empresa (a pasta
    acima deste app que tem Projetos/ e Interno/)."""
    raw = raw.strip()
    if not raw:
        return ""
    path = Path(raw)
    if not path.is_absolute():
        root = next(
            (
                p
                for p in PROJECT_ROOT.parents
                if (p / "Projetos").is_dir() and (p / "Interno").is_dir()
            ),
            None,
        )
        if root is None:
            return ""
        path = root / path
    return str(path) if path.is_dir() else ""


def project_names(request: Request) -> dict[str, str]:
    with request.app.state.db.session() as session:
        return {p.id: str(p) for p in session.query(Project).filter(Project.deleted_at.is_(None))}


# -- arquivos ---------------------------------------------------------------------


@router.get("/ai/work/tree")
def tree(request: Request, path: str = "") -> dict[str, Any]:
    folder = _inside(request, path) if path else vault_of(request).root.resolve()
    if not folder.is_dir():
        raise HTTPException(422, "Não é uma pasta.")
    entries = []
    try:
        children = sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except OSError:
        raise HTTPException(403, "Sem acesso a essa pasta.") from None
    for child in children[:_MAX_ENTRIES]:
        if child.name in _SKIP:
            continue
        is_dir = child.is_dir()
        entries.append(
            {
                "name": child.name,
                "path": str(child),
                "dir": is_dir,
                "locked": not is_dir and _secret(child),
            }
        )
    return {"path": str(folder), "name": folder.name or str(folder), "entries": entries}


_FIND_LIMIT = 60
_FIND_SCAN = 60_000  # arquivos olhados antes de desistir (pasta gigante)
_FIND_SECONDS = 2.0


@router.get("/ai/work/find")
def find_files(request: Request, q: str, path: str = "") -> dict[str, Any]:
    """Arquivos da pasta cujo caminho tem todas as palavras de `q`, em qualquer nível.
    Quem bate pelo nome vem antes de quem só bate pela pasta, e o que está em pasta
    oculta (.claude, .archive: cópias e sobras) fica por último, na ordem e na varredura."""
    folder = _inside(request, path) if path else vault_of(request).root.resolve()
    if not folder.is_dir():
        raise HTTPException(422, "Não é uma pasta.")
    words = q.lower().split()
    if not words:
        return {"entries": [], "partial": False}
    found: list[tuple[int, str, Path]] = []
    scanned, partial, deadline = 0, False, time.monotonic() + _FIND_SECONDS
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted((d for d in dirs if d not in _SKIP), key=lambda d: (d.startswith("."), d))
        hidden = any(part.startswith(".") for part in Path(root).relative_to(folder).parts)
        for name in files:
            scanned += 1
            file = Path(root) / name
            relative = file.relative_to(folder).as_posix().lower()
            if not all(word in relative for word in words):
                continue
            low = name.lower()
            rank = 0 if low.startswith(words[0]) else 1 if all(w in low for w in words) else 2
            found.append((rank + (3 if hidden else 0), relative, file))
        if scanned > _FIND_SCAN or time.monotonic() > deadline:
            partial = True
            break
    found.sort(key=lambda item: (item[0], len(item[1]), item[1]))
    entries = [
        {
            "name": file.name,
            "path": str(file),
            "where": "" if file.parent == folder else file.parent.relative_to(folder).as_posix(),
            "dir": False,
            "locked": _secret(file),
        }
        for _, _, file in found[:_FIND_LIMIT]
    ]
    return {"entries": entries, "partial": partial, "more": len(found) > _FIND_LIMIT}


def _readable(request: Request, raw: str) -> Path:
    file = _inside(request, raw)
    if not file.is_file():
        raise HTTPException(422, "Não é um arquivo.")
    if _secret(file):
        raise HTTPException(403, "Arquivo com segredos: não é aberto aqui.")
    return file


@router.get("/ai/work/file")
def read_source(request: Request, path: str) -> dict[str, Any]:
    file = _readable(request, path)
    base = {"path": str(file), "name": file.name, "size": file.stat().st_size}
    if file.suffix.lower() in _IMAGES:
        return {**base, "kind": "image"}
    raw = file.read_bytes()[: _MAX_TEXT + 1]
    if b"\x00" in raw[:4000]:
        return {**base, "kind": "binary"}
    text = raw[:_MAX_TEXT].decode("utf-8", errors="replace")
    vault = vault_of(request).root.resolve()
    if file.suffix.lower() == ".md" and file.is_relative_to(vault):
        # Nota do cofre: a tela abre no editor das Notas, que grava pelo caminho dela.
        base["note"] = file.relative_to(vault).as_posix()
    return {
        **base,
        "kind": "text",
        "text": text,
        "lang": file.suffix.lower().lstrip("."),
        "truncated": len(raw) > _MAX_TEXT,
    }


@router.put("/ai/work/file")
def write_source(request: Request, data: Payload) -> dict[str, Any]:
    """Grava o texto editado no leitor. Só arquivo de texto que o leitor mostrou inteiro:
    imagem, binário, arquivo com segredos e arquivo grande demais (que veio cortado)
    ficam de fora, para a gravação nunca apagar o que não estava na tela."""
    file = _readable(request, str(data.get("path", "")))
    raw = file.read_bytes()
    if file.suffix.lower() in _IMAGES or b"\x00" in raw[:4000]:
        raise HTTPException(422, "Este arquivo não é de texto.")
    if len(raw) > _MAX_TEXT:
        raise HTTPException(422, "Arquivo grande demais para editar aqui.")
    text = str(data.get("text", "")).replace("\r\n", "\n")
    if b"\r\n" in raw:  # mantém o fim de linha que o arquivo já usava
        text = text.replace("\n", "\r\n")
    file.write_bytes(text.encode("utf-8"))
    return read_source(request, str(file))


@router.get("/ai/work/raw")
def raw_file(request: Request, path: str) -> FileResponse:
    file = _readable(request, path)
    if file.suffix.lower() not in _IMAGES:
        raise HTTPException(415, "Só imagens são servidas direto.")
    return FileResponse(file)


# -- alterações (git) ---------------------------------------------------------------


def _git(folder: Path, *args: str, timeout: int = 20) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), "-c", "core.quotepath=off", *args],
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


_STATUS = {"M": "modificado", "A": "novo", "D": "apagado", "R": "renomeado", "?": "novo"}


def _recent(folder: Path, hours: int = 24, limit: int = 80) -> list[dict[str, str]]:
    """Sem git: os arquivos mexidos nas últimas horas, do mais recente para o mais antigo."""
    since = time.time() - hours * 3600
    found: list[tuple[float, Path]] = []
    stack, seen = [folder], 0
    while stack and seen < 6000:
        current = stack.pop()
        try:
            children = list(current.iterdir())
        except OSError:
            continue
        for child in children:
            seen += 1
            if child.name in _SKIP or child.name.startswith(".lixeira"):
                continue
            if child.is_dir():
                stack.append(child)
            elif not _secret(child) and child.stat().st_mtime >= since:
                found.append((child.stat().st_mtime, child))
    found.sort(reverse=True)
    return [
        {"path": p.relative_to(folder).as_posix(), "status": "mexido", "full": str(p)}
        for _, p in found[:limit]
    ]


@router.get("/ai/work/changes")
def changes(request: Request, cwd: str = "") -> dict[str, Any]:
    folder = _folder(request, cwd)
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        return {"git": False, "folder": str(folder), "files": _recent(folder)}
    root = Path(top.strip())
    status = _git(folder, "status", "--porcelain=v1", "-uall") or ""
    files = []
    for row in status.splitlines()[:400]:
        code, name = row[:2], row[3:].strip().strip('"')
        name = name.split(" -> ")[-1]
        mark = code.strip()[:1] or "M"
        files.append(
            {
                "path": name,
                "status": _STATUS.get(mark, "modificado"),
                "full": str(root / name),
                "untracked": code == "??",
            }
        )
    branch = (_git(folder, "branch", "--show-current") or "").strip()
    return {"git": True, "folder": str(root), "branch": branch, "files": files}


@router.get("/ai/library/folders")
def library_folders(request: Request) -> dict[str, dict[str, int]]:
    """O que ficou por salvar ou enviar nas pastas das conversas, para a Biblioteca."""
    from gestao.api.ai import chat_list  # evita import circular
    from gestao.services import library

    paths = list(dict.fromkeys(c["cwd"] for c in chat_list(request) if c["cwd"]))
    return library.folders(paths[:24], _git)


@router.get("/ai/work/diff")
def diff(request: Request, cwd: str, file: str) -> dict[str, str]:
    folder = _folder(request, cwd)
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        raise HTTPException(422, "Esta pasta não está no git.")
    root = Path(top.strip())
    target = (root / file).resolve()
    if not target.is_relative_to(root.resolve()) or _secret(target):
        raise HTTPException(403, "Arquivo fora da pasta ou com segredos.")
    text = _git(root, "diff", "HEAD", "--", file) or _git(root, "diff", "--", file) or ""
    if not text and target.is_file():  # arquivo novo, ainda fora do git
        body = target.read_bytes()[:_MAX_TEXT]
        if b"\x00" not in body[:4000]:
            lines = body.decode("utf-8", "replace").splitlines()
            text = "\n".join([f"+++ {file} (novo)", *(f"+{line}" for line in lines)])
    return {"diff": text[:_MAX_TEXT]}


# -- terminal -----------------------------------------------------------------------

_lock = threading.Lock()
_runs: dict[str, subprocess.Popen] = {}


SHELLS = ("powershell", "cmd")


def _powershell(command: str) -> tuple[list[str], None]:
    # A última linha diz em que pasta o comando terminou, para o `cd` valer no próximo.
    # Ela sai pela mesma saída do comando (Write-Output), e não direto no console: o
    # PowerShell segura tabelas (Get-Location, Get-ChildItem) para medir as colunas, e
    # a pasta escrita por fora chegava antes da tabela, que ia parar dentro do caminho.
    # O código de saída é o do comando (o de um programa, ou 1 se um cmdlet falhou), e
    # não o da linha que escreve a pasta, que sempre dá certo.
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        f"{command}\n;$__ok=$?;$__code=$LASTEXITCODE;"
        "Write-Output ([string][char]0x1e + (Get-Location).Path);"
        "if ($__code) { exit $__code } elseif (-not $__ok) { exit 1 }"
    )
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], None


def _cmd(command: str) -> tuple[list[str], Path]:
    # O cmd roda o comando num .cmd temporário: assim %errorlevel% é lido depois do
    # comando (numa linha só, o cmd o troca antes de rodar), e `chcp 65001` deixa a saída
    # em UTF-8. No fim, o separador e a pasta atual (`cd` sem nada a escreve).
    handle, name = tempfile.mkstemp(prefix="gestao-term-", suffix=".cmd")
    os.close(handle)
    batch = Path(name)
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        command,
        'set "GESTAO_RC=%errorlevel%"',
        f'<nul set /p "={_MARK}"',
        "cd",
        "exit /b %GESTAO_RC%",
    ]
    batch.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return ["cmd.exe", "/d", "/q", "/c", str(batch)], batch


def _run(
    run_id: str, folder: Path, command: str, timeout: int, shell: str = "powershell"
) -> Iterator[bytes]:
    args, batch = _cmd(command) if shell == "cmd" else _powershell(command)
    process = subprocess.Popen(
        args,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=agents.clean_env(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with _lock:
        _runs[run_id] = process
    timer = threading.Timer(timeout, agents.kill_tree, [process])
    timer.start()
    try:
        assert process.stdout is not None
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        for raw in iter(lambda: process.stdout.read1(4096), b""):  # type: ignore[union-attr]
            if text := decoder.decode(raw):
                yield text.encode("utf-8")
        process.wait()
        yield f"{_MARK}{_MARK}{process.returncode}".encode()
    finally:
        timer.cancel()
        agents.kill_tree(process)
        with _lock:
            _runs.pop(run_id, None)
        if batch is not None:
            batch.unlink(missing_ok=True)


@router.post("/ai/work/terminal")
def terminal(request: Request, data: Payload) -> StreamingResponse:
    """Roda um comando no PowerShell ou no cmd, na pasta da sessão, e devolve a saída
    ao vivo."""
    command = str(data.get("command", "")).strip()
    run_id = str(data.get("id", ""))[:64]
    if not command or not run_id:
        raise HTTPException(422, "Escreva um comando.")
    folder = _folder(request, str(data.get("cwd", "")))
    shell = str(data.get("shell") or "powershell")
    if shell not in SHELLS:
        raise HTTPException(422, "Terminal desconhecido: use powershell ou cmd.")
    timeout = request.app.state.settings.ai_timeout_seconds
    stream = _run(run_id, folder, command, timeout, shell)
    return StreamingResponse(stream, media_type="text/plain; charset=utf-8")


@router.post("/ai/work/terminal/stop")
def stop_terminal(data: Payload) -> dict[str, bool]:
    with _lock:
        process = _runs.get(str(data.get("id", "")))
    if process is None:
        return {"ok": False}
    agents.kill_tree(process)
    return {"ok": True}


# -- o terminal de verdade -----------------------------------------------------------
# Um shell vivo por aba (services/pty_sessions.py). As rotas acima, de um comando por
# vez, continuam para quem as usa (testes, scripts); a tela usa estas.


def _pty(session_id: str) -> pty_sessions.Session:
    try:
        return pty_sessions.get(session_id)
    except pty_sessions.PtyError as error:
        raise HTTPException(404, str(error)) from error


def _size(data: dict[str, Any]) -> tuple[int, int]:
    def number(key: str, default: int, top: int) -> int:
        try:
            return min(max(int(data.get(key) or default), 2), top)
        except (TypeError, ValueError):
            return default

    return number("cols", 100, 400), number("rows", 28, 200)


@router.post("/ai/work/terminal/sessoes", status_code=201)
def open_pty(request: Request, data: Payload) -> dict[str, Any]:
    """Abre um shell (PowerShell ou cmd) na pasta da sessão e o deixa vivo."""
    folder = _folder(request, str(data.get("cwd", "")))
    cols, rows = _size(data)
    shell = str(data.get("shell") or "powershell")
    try:
        session = pty_sessions.open_session(shell, folder, agents.clean_env(), cols, rows)
    except pty_sessions.PtyError as error:
        raise HTTPException(422, str(error)) from error
    return {"id": session.id, "shell": session.shell, "cwd": session.folder}


@router.get("/ai/work/terminal/sessoes/{session_id}")
def pty_state(session_id: str) -> dict[str, Any]:
    session = _pty(session_id)
    return {"id": session.id, "shell": session.shell, "cwd": session.folder, "alive": session.alive}


@router.get("/ai/work/terminal/sessoes/{session_id}/saida")
def pty_output(session_id: str, desde: int = 0) -> StreamingResponse:
    """A tela do shell, ao vivo, a partir da posição `desde` (0 = tudo o que está guardado)."""
    stream = _pty(session_id).follow(desde)
    return StreamingResponse(stream, media_type="application/x-ndjson")


@router.post("/ai/work/terminal/sessoes/{session_id}/entrada")
def pty_input(session_id: str, data: Payload) -> dict[str, bool]:
    """O que foi digitado (teclas, colagem), como o terminal manda: texto e códigos."""
    try:
        _pty(session_id).write(str(data.get("data", ""))[:100_000])
    except pty_sessions.PtyError as error:
        raise HTTPException(409, str(error)) from error
    return {"ok": True}


@router.post("/ai/work/terminal/sessoes/{session_id}/tamanho")
def pty_resize(session_id: str, data: Payload) -> dict[str, bool]:
    _pty(session_id).resize(*_size(data))
    return {"ok": True}


@router.post("/ai/work/terminal/sessoes/{session_id}/fechar")
def pty_close(session_id: str) -> dict[str, bool]:
    return {"ok": pty_sessions.close(session_id)}
