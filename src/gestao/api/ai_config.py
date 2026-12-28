"""IA: o ambiente da sessão, pastas, configurações, modelos, cota e uso do contexto."""

import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.api.ai import _chat, _store, vault_of, workspace_of
from gestao.api.ai_customize import _cached, _with_logo, logo_index
from gestao.api.workbench import same_origin
from gestao.db import get_session
from gestao.i18n import Ui, marked
from gestao.integrations import gemini
from gestao.services import (
    agent_defaults,
    agents,
    claude_settings,
    customize,
    plugins,
    quota,
    usage,
)

router = APIRouter(tags=["ia"])
SessionDep = Annotated[Session, Depends(get_session)]
Payload = Annotated[dict[str, Any], Body()]


@router.get("/ai/env")
def session_env(request: Request, cwd: str = "") -> dict[str, Any]:
    """Painel Ambiente de uma sessão: instruções, memória e conectores que valem na pasta."""
    home = Path.home()
    vault = vault_of(request).root.resolve()
    folder = Path(cwd) if cwd and Path(cwd).is_dir() else vault
    memory = usage.memory_file(home, folder)
    plugin_list = _cached("plugins", lambda: customize.plugins(home))
    claude = agents.build_agents(request.app.state.settings)["claude"]
    if claude.available:  # o estado de verdade vem do `claude mcp list`, em segundo plano
        customize.refresh_health(claude.program, workspace_of(request), agents.clean_env())
    index = logo_index(request)
    here = str(folder).replace("\\", "/").lower()
    connectors = [
        _with_logo(index, c)
        for c in customize.connectors(home, plugin_list)
        if c["agent"] == "claude"
        and (
            c["scope"] in ("usuário", "plugin", "claude.ai")
            or c["folder"].replace("\\", "/").lower() == here
        )
    ]
    return {
        "folder": str(folder),
        "instructions": [
            i for i in customize.instructions(home, [folder]) if "Antigravity" not in i["scope"]
        ],
        "memory": {"path": str(memory), "exists": memory.is_file()},
        "connectors": connectors,
        "health": customize.health_status(),
    }


# -- pastas ----------------------------------------------------------------------


@router.get("/ai/folders")
def list_folders(request: Request) -> dict[str, Any]:
    vault = vault_of(request).root
    return {
        "vault": str(vault.resolve()),
        "workspace": str(workspace_of(request)),
        "recent": customize.recent_folders(Path.home()),
    }


# Roda num processo à parte: a janela do tkinter não pode abrir na thread do servidor.
_PICK_SCRIPT = (
    "import sys,tkinter as t;from tkinter import filedialog as f;r=t.Tk();r.withdraw();"
    "r.attributes('-topmost',1);print(f.askdirectory(initialdir=sys.argv[1],"
    "title='Escolha a pasta de trabalho') or '')"
)


@router.post("/ai/folders/pick")
def pick_folder(data: Annotated[dict[str, Any] | None, Body()] = None) -> dict[str, str]:
    """Abre o seletor de pasta do sistema (no navegador, a janela nativa do app não existe)."""
    start = str((data or {}).get("start", "")) or str(Path.home())
    try:
        done = subprocess.run(
            # Sem -X utf8 o Windows responde na codificação da máquina e "Códigos" chega quebrado.
            [sys.executable, "-I", "-X", "utf8", "-c", _PICK_SCRIPT, start],
            capture_output=True,
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # sem console preto
        )
    except (OSError, subprocess.TimeoutExpired):
        raise HTTPException(500, "Não consegui abrir o seletor de pasta.") from None
    chosen = done.stdout.decode("utf-8", "replace").strip()
    return {"path": str(Path(chosen)) if chosen else ""}


# -- configurações (settings.json, instruções e memória) ------------------------


@router.get("/ai/config")
def get_config(request: Request) -> dict[str, Any]:
    home = Path.home()
    try:
        current = claude_settings.read(home)
        error = ""
    except claude_settings.SettingsError as problem:
        current, error = {}, str(problem)
    folders = [workspace_of(request), *(Path(f["path"]) for f in customize.recent_folders(home, 8))]
    return {
        "settings": claude_settings.view(current),
        "choices": {
            key: [[value, label] for value, label in options.items()]
            for key, options in claude_settings.ALLOWED.items()
        },
        "error": error,
        "output_styles": marked(claude_settings.output_styles(home)),
        "personal": str(home / ".claude" / "CLAUDE.md"),
        "personal_gemini": str(home / ".gemini" / "GEMINI.md"),
        "settings_path": str(claude_settings.path_of(home)),
        "instructions": customize.instructions(home, folders),
        "memory": customize.memory(home),
    }


@router.patch("/ai/config")
def patch_config(data: Payload) -> dict[str, Any]:
    try:
        claude_settings.patch(Path.home(), data)
    except claude_settings.SettingsError as error:
        raise HTTPException(422, str(error)) from None
    return {"ok": True, "message": "Salvo. Vale a partir da próxima sessão."}


@router.get("/ai/permissoes")
def get_permissions(request: Request) -> dict[str, Any]:
    """O modo global dos agentes (as Configurações) e as opções dele."""
    return {
        **agent_defaults.load(Path(request.app.state.settings.vault_dir)),
        "modes": marked(agent_defaults.MODES),
    }


@router.put("/ai/permissoes", dependencies=[Depends(same_origin)])
def put_permissions(request: Request, data: Payload) -> dict[str, Any]:
    # Só a tela muda: o navegador manda a origem num PUT, um agente pelo terminal não.
    if not request.headers.get("origin"):
        raise HTTPException(403, "As permissões dos agentes só mudam pela tela da Gestão.")
    try:
        saved = agent_defaults.save(
            Path(request.app.state.settings.vault_dir), str(data.get("mode", ""))
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {**saved, "modes": marked(agent_defaults.MODES)}


@router.get("/ai/config/settings-json")
def get_settings_json() -> dict[str, str]:
    file = claude_settings.path_of(Path.home())
    return {
        "path": str(file),
        "text": file.read_text(encoding="utf-8") if file.exists() else "{}\n",
    }


@router.put("/ai/config/settings-json")
def put_settings_json(data: Payload) -> dict[str, Any]:
    try:
        claude_settings.write_raw(Path.home(), str(data.get("text", "")))
    except claude_settings.SettingsError as error:
        raise HTTPException(422, str(error)) from None
    return {"ok": True, "message": "settings.json salvo (cópia anterior em ~/.claude/backups)."}


@router.post("/ai/personal", status_code=201)
def ensure_personal(data: Payload) -> dict[str, str]:
    """Cria o arquivo de instruções pessoais se ainda não existir, para poder editar."""
    agent = str(data.get("agent", "claude"))
    home = Path.home()
    file = home / (".gemini/GEMINI.md" if agent == "antigravity" else ".claude/CLAUDE.md")
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("# Instruções pessoais\n\n", encoding="utf-8")
    return {"path": str(file)}


# -- opções, uso do contexto e plugins ----------------------------------------


@router.get("/ai/models")
def list_models(request: Request) -> dict[str, Any]:
    available = agents.build_agents(request.app.state.settings)
    found: dict[str, Any] = {"claude": agents.CLAUDE_MODELS, "antigravity": {"": Ui("Padrão")}}
    found["checking"] = False  # a tela pergunta de novo enquanto o CLI responde
    if available["antigravity"].available:
        found["antigravity"], found["checking"] = plugins.peek_models(available["antigravity"])
    return found


@router.get("/ai/quota")
def agents_quota(session: SessionDep, fresh: bool = False) -> dict[str, Any]:
    """Quanto resta do limite de cada agente, como o próprio CLI informa."""
    return {**quota.snapshot(fresh, wait=False), "gemini": gemini.quota(session)}


@router.get("/ai/usage")
def context_usage(request: Request, chat: str = "", cwd: str = "") -> dict[str, Any]:
    """Quanto da janela do Claude Code a conversa ocupa: medido, ou estimado se é nova."""
    vault = vault_of(request)
    settings = request.app.state.settings
    conversation = ""
    real = None
    folder = Path(cwd) if cwd and Path(cwd).is_dir() else vault.root
    if chat:
        data = _chat(_store(request), chat)
        conversation = agents.transcript(data)
        if not cwd:
            folder = agents.workdir_of(data, vault.root)
        run = (data.get("sessions") or {}).get("claude") or {}
        # Trocar a pasta começa outra sessão do Claude Code: a medida antiga não vale.
        if run.get("id") and run.get("cwd") == str(folder):
            real = usage.measured(Path.home(), run["cwd"], str(run["id"]))
    claude = agents.build_agents(settings)["claude"]
    if claude.available:
        plugins.peek(claude)  # dispara, por trás, a medição dos plugins ligados
    return usage.estimate(
        Path.home(),
        folder,
        conversation,
        plugins.known_costs(),
        settings.ai_context_window,
        measuring=plugins.measuring(),
        real=real,
    )
