"""Os motores do chat: o que é de cada CLI (Claude Code e Antigravity).

Nomes, modelos, modos e esforço; como montar o comando de cada um; o ambiente em que
rodam. Quem quiser acrescentar um motor mexe aqui.
"""

import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gestao.i18n import ui

AGENTS = {"claude": "Claude Code", "antigravity": "Antigravity"}
# As IAs cadastradas em Integrações (my_ais.py), pela chave delas, e o nome das que já
# foram apagadas (as conversas antigas ainda citam). Trocadas inteiras, nunca editadas.
EXTRAS: dict[str, "Agent"] = {}
GONE: dict[str, str] = {}


def set_extras(ready: dict[str, "Agent"], gone: dict[str, str]) -> None:
    global EXTRAS, GONE
    EXTRAS, GONE = ready, gone


def agent_label(key: str) -> str:
    """O nome de quem respondeu, para telas e transcrições."""
    if key in EXTRAS:
        return EXTRAS[key].label
    return AGENTS.get(key) or GONE.get(key) or key


MODES = ui({"": "Padrão", "plan": "Planejar", "edit": "Aceitar edições", "auto": "Automático"})
EFFORTS = ui(
    {
        "": "Padrão",
        "low": "Baixo",
        "medium": "Médio",
        "high": "Alto",
        "xhigh": "Muito alto",
        "max": "Máximo",
    }
)
CLAUDE_MODELS = ui(
    {
        "": "Padrão",
        "opus": "Opus",
        "sonnet": "Sonnet",
        "haiku": "Haiku",
        "fable": "Fable",
    }
)
# Como cada CLI chama as mesmas opções.
_MODE_FLAG = {"claude": "--permission-mode", "antigravity": "--mode"}
_MODE_VALUE = {
    "claude": {"plan": "plan", "edit": "acceptEdits", "auto": "auto"},
    # No automático o Antigravity vai sem --mode: com "auto" (e com "accept-edits") ele
    # ignora a lista de comandos liberados e nega todos; sem modo, edita arquivos e roda
    # os comandos da lista (testado no agy de dezembro/2026).
    "antigravity": {"plan": "plan", "edit": "accept-edits"},
}
_MODEL = re.compile(r"[\w.\-:]{1,80}")
# Variáveis que fariam o CLI achar que já está dentro de outra sessão.
_STRIP_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")
# Quando o próprio app foi aberto de dentro de uma sessão do Claude (um agente subiu o
# servidor), o ambiente traz dezenas de variáveis daquela sessão: a que diz que "quem
# renova o login é o hospedeiro" faz o CLI filho desistir de renovar e responder "OAuth
# session expired". Nesse caso sai tudo o que é da sessão; fica só o que a pessoa configura.
_HOST_PREFIXES = ("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_", "CLAUDE_PREVIEW_")
_HOST_NAMES = ("CLAUDE_PID", "CLAUDE_EFFORT")
# O que escolhe a conta e o endereço do Claude Code.
_CREDENTIAL_ENV = ("ANTHROPIC_", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_")
_KEEP_ENV = ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH", "CLAUDE_CODE_USE_")


# Comandos que o Antigravity roda sozinho no modo Automático (prefixos: "git log" libera
# "git log --oneline"). Só leitura; nada que grave, apague ou rode código.
READ_COMMANDS = (
    "ls",
    "dir",
    "pwd",
    "cat",
    "type",
    "head",
    "tail",
    "wc",
    "du",
    "tree",
    "rg",
    "grep",
    "git status",
    "git log",
    "git diff",
    "git show",
    "git branch",
    "git ls-files",
    "git remote -v",
    "Get-ChildItem",
    "Get-Content",
    "Get-Item",
    "Select-String",
    "Test-Path",
)

_MAX_ROUNDS = 4
_MAX_DIRS = 8
# O que cada CLI precisa para falar em eventos e para retomar a própria sessão.
_STREAM_FLAGS = {
    "claude": ["--output-format=stream-json", "--verbose", "--include-partial-messages"],
    "agy": ["--output-format=stream-json"],
}
_RESUME_FLAG = {"claude": "--resume", "agy": "--conversation"}


_LEVELS = ("low", "medium", "high", "xhigh", "max")
_LEVEL_SUFFIX = re.compile(r"^(.+)-(low|medium|high|xhigh|max)$")


def fit_effort(model: str, effort: str, known: list[str] | None = None) -> tuple[str, str]:
    """Casa o esforço da conversa com o modelo do Antigravity. Lá o nível faz parte do
    nome do modelo (`gemini-4-carbon-medium`) e nem toda família tem todos os níveis;
    pedir `--effort xhigh` a um modelo que só vai até `high` derruba o turno. Com modelo
    de nível no nome, o esforço escolhido troca o sufixo pelo nível mais próximo que a
    família tem e a flag não vai. Modelo sem nível no nome (orquestradores) também vai
    sem a flag; só o modelo padrão do CLI a recebe."""
    match = _LEVEL_SUFFIX.match(model)
    if not match:
        return model, ("" if model else effort)
    if effort not in _LEVELS:
        return model, ""
    family = match.group(1)
    have = [
        m.group(2) for k in (known or []) if (m := _LEVEL_SUFFIX.match(k)) and m.group(1) == family
    ]
    if not have:  # sem a lista do CLI, não dá para saber: fica o modelo como foi escolhido
        return model, ""
    want = _LEVELS.index(effort)
    nearest = min(have, key=lambda lv: (abs(_LEVELS.index(lv) - want), _LEVELS.index(lv)))
    return f"{family}-{nearest}", ""


def _known_models(key: str) -> list[str]:
    """Modelos que o CLI listou da última vez (sem chamar o CLI de novo)."""
    from gestao.services import plugins

    cached = plugins._lists.get(f"models:{key}")
    return list(cached[1][0]) if cached else []


def default_options() -> dict[str, Any]:
    return {
        "cwd": "",
        "mode": "",
        "effort": "",  # a tela começa a conversa nova no médio; "" deixa o CLI decidir
        "models": {},
        "project": "",
        "dirs": [],
        "rounds": 0,
    }


def clean_options(data: Any) -> dict[str, Any]:
    """Opções de uma conversa, só com valores conhecidos (o resto cai no padrão)."""
    data = data if isinstance(data, dict) else {}
    options = default_options()
    cwd = str(data.get("cwd") or "").strip()
    if cwd:
        if not Path(cwd).is_dir():
            raise ValueError("Essa pasta não existe.")
        options["cwd"] = str(Path(cwd).resolve())
    if data.get("mode") in MODES:
        options["mode"] = data["mode"]
    if data.get("effort") in EFFORTS:
        options["effort"] = data["effort"]
    project = str(data.get("project") or "").strip()
    if re.fullmatch(r"[0-9a-fA-F\-]{1,36}", project):
        options["project"] = project
    for raw in data.get("dirs") if isinstance(data.get("dirs"), list) else []:
        folder = Path(str(raw).strip())
        if str(raw).strip() and folder.is_dir() and len(options["dirs"]) < _MAX_DIRS:
            resolved = str(folder.resolve())
            if resolved not in options["dirs"] and resolved != options["cwd"]:
                options["dirs"].append(resolved)
    with suppress(TypeError, ValueError):
        options["rounds"] = max(0, min(_MAX_ROUNDS, int(data.get("rounds") or 0)))
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    options["models"] = {
        k: v
        for k, v in models.items()
        if k in AGENTS and isinstance(v, str) and _MODEL.fullmatch(v)
    }
    return options


@dataclass(frozen=True, slots=True)
class Agent:
    key: str
    label: str
    command: str
    hook: str = ""  # comando do hook da mesa (só o Claude Code tem hooks)
    # Só nas IAs cadastradas em Integrações:
    motor: str = ""  # qual CLI conhecido ela usa ("claude", "porta", "programa")
    model: str = ""  # o modelo fixo dela
    brand: str = ""  # nome para achar o logo
    env: tuple[tuple[str, str], ...] = field(default=(), repr=False)  # tem segredo dentro
    # O que o serviço contou do modelo dela (services/ai_sheet.py).
    facts: dict[str, Any] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if not self.motor:
            object.__setattr__(self, "motor", self.key)

    def environment(self) -> dict[str, str]:
        """O ambiente do processo. Com credencial própria, sai toda outra do Claude: a
        chave que estiver no ambiente ganharia do token desta conta."""
        env = clean_env()
        if self.env:
            env = {k: v for k, v in env.items() if not k.startswith(_CREDENTIAL_ENV)}
        return {**env, **dict(self.env)}

    def test_flags(self) -> list[str]:
        """As opções do teste de conexão: o mínimo para responder uma palavra."""
        if self.motor == "porta":
            return ["--teste"]
        out = list(_STREAM_FLAGS.get(self.cli, []))
        if self.motor == "claude" and self.cli:
            out += ["--model", self.model or "haiku"]
        return out

    def _parts(self) -> list[str]:
        return [p.strip('"') for p in shlex.split(self.command, posix=os.name != "nt")]

    @property
    def program(self) -> str:
        first = self._parts()[0]
        return shutil.which(first) or first

    @property
    def cli(self) -> str:
        """Qual CLI conhecido o comando chama ("claude", "agy") ou "" para outro."""
        stem = Path(self._parts()[0]).stem.lower()
        return stem if stem in _STREAM_FLAGS else ""

    def flags(self, options: dict[str, Any], extra_dirs: list[Path], resume: str = "") -> list[str]:
        """Opções da conversa na língua deste CLI. Comandos desconhecidos não recebem nada."""
        if self.motor == "porta":
            from gestao.services import ai_sheet

            sheet = ai_sheet.sheet_of(self)
            out = ["--so-leitura"] if options.get("mode") == "plan" else []
            if sheet["tools"] is False:
                out.append("--sem-ferramentas")
            if effort := ai_sheet.fit(options.get("effort") or "", sheet["efforts"]):
                out += ["--effort", effort]
            for picture in options.get("pictures") or []:
                out += ["--imagem", picture]
            return out
        if self.motor not in _MODE_FLAG:
            return []
        out: list[str] = list(_STREAM_FLAGS.get(self.cli, []))
        if resume and self.cli:
            out += [_RESUME_FLAG[self.cli], resume]
        if self.motor == "claude" and Path(self._parts()[0]).stem.lower() == "claude":
            # As ferramentas da Gestão vão liberadas sem pedir permissão a cada chamada: as
            # que gravam ficam no log de mudanças, com autor, e têm desfazer.
            # Com "=", a lista variádica não engole o prompt que vem depois.
            out.append("--allowedTools=mcp__gestao")
            if self.hook:
                # A mesa do turno: recados chegam depois de cada ação e antes de terminar.
                def run(event: str) -> list[dict[str, Any]]:
                    command = f"{self.hook} {event}"
                    return [
                        {
                            "matcher": "*",
                            "hooks": [{"type": "command", "command": command, "timeout": 10}],
                        }
                    ]

                hooks = {"PostToolUse": run("post"), "Stop": [{"hooks": run("stop")[0]["hooks"]}]}
                out.append("--settings=" + json.dumps({"hooks": hooks}))
        if self.motor == "antigravity" and Path(self._parts()[0]).stem.lower() == "agy":
            # Sem tela (-p) o Antigravity nega toda ferramenta MCP que não esteja liberada.
            # As da Gestão vão liberadas só nesta execução (nada é salvo), como no Claude:
            # as de navegador e computador têm a aprovação própria (por site, por programa).
            from gestao.mcp_server import all_tools

            allow = [f"mcp(gestao/{tool['name']})" for tool in all_tools()]
            if options.get("mode") == "auto":
                # No automático, os conectores dele também, e comandos que só leem. O
                # Antigravity sem tela não tem checagem própria: o que apaga, instala, roda
                # script ou faz push continua bloqueado. `find` fica de fora (-delete, -exec).
                allow = ["mcp(*)", *(f"command({c})" for c in READ_COMMANDS)]
            out.append("--settings=" + json.dumps({"permissions": {"allow": allow}}))
        model = self.model or options.get("models", {}).get(self.motor) or ""
        effort = options.get("effort") or ""
        if self.motor == "antigravity":
            model, effort = fit_effort(model, effort, _known_models(self.motor))
        chosen = options.get("mode", "")
        if self.model and not self.model.startswith("claude"):
            # Modelo de outra empresa: esforço e modo automático são recursos do Claude.
            effort, chosen = "", "edit" if chosen == "auto" else chosen
        if model:
            out += ["--model", model]
        if mode := _MODE_VALUE[self.motor].get(chosen):
            out += [_MODE_FLAG[self.motor], mode]
        if effort:
            out += ["--effort", effort]
        for folder in extra_dirs:
            out += ["--add-dir", str(folder)]
        return out

    def argv(self, prompt: str, flags: list[str] | None = None) -> tuple[list[str], str | None]:
        """Argumentos do processo e o texto da entrada padrão (se o prompt vai por ela).
        As opções entram logo depois do programa, antes do prompt."""
        parts = self._parts()
        if self.cli and "--output-format" in parts:  # o formato quem escolhe são as flags
            at = parts.index("--output-format")
            del parts[at : at + 2]
        if self.motor == "porta":  # python -m módulo: as opções são do módulo, no fim
            return [self.program, *parts[1:], *(flags or [])], prompt
        head = [self.program, *(flags or [])]
        if any("{prompt}" in p for p in parts):
            if len(prompt) > _ARGV_LIMIT:
                # O Windows recusa linha de comando acima de ~32 mil caracteres (WinError
                # 206) e este CLI não lê o pedido pela entrada padrão: o pedido vai num
                # arquivo, e a linha de comando só aponta para ele.
                file = _spill(prompt)
                if self.motor != "programa":  # de outra empresa: não tem essa opção
                    head += ["--add-dir", str(file.parent)]
                prompt = _SPILL_NOTE.format(file=file)
            return [*head, *(p.replace("{prompt}", prompt) for p in parts[1:])], None
        return [*head, *parts[1:]], prompt

    @property
    def available(self) -> bool:
        first = self._parts()[0]
        return bool(shutil.which(first)) or Path(first).exists()


_ARGV_LIMIT = 20_000  # folga para as opções, os caminhos e as aspas que o Windows acrescenta
_SPILL_DAYS = 2
_SPILL_NOTE = (
    "O pedido completo desta vez está no arquivo {file} (era longo demais para a linha "
    "de comando). Leia o arquivo inteiro antes de qualquer outra coisa e siga o que ele "
    "pede, como se fosse esta mensagem. Não comente sobre o arquivo na resposta."
)


def _spill(prompt: str) -> Path:
    """Guarda um pedido longo num arquivo temporário e devolve o caminho. Os de dias
    anteriores saem a cada gravação."""
    folder = Path(tempfile.gettempdir()) / "gestao-pedidos"
    folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - _SPILL_DAYS * 86400
    for stale in folder.glob("pedido-*.md"):
        with suppress(OSError):
            if stale.stat().st_mtime < old:
                stale.unlink()
    file = folder / f"pedido-{uuid.uuid4().hex[:12]}.md"
    file.write_text(prompt, encoding="utf-8")
    return file


def mesa_hook(settings) -> str:
    """O comando do hook da mesa: o Python do app roda o arquivo solto, com a porta e a
    pasta do segredo da ponte. Barras normais servem tanto no cmd quanto no bash."""
    script = (Path(__file__).resolve().parent.parent / "mesa_hook.py").as_posix()
    state = (Path(settings.vault_dir) / ".gestao").resolve().as_posix()
    return f'"{Path(sys.executable).as_posix()}" "{script}" {settings.port} "{state}"'


def build_agents(settings) -> dict[str, Agent]:
    return {
        "claude": Agent(
            "claude", AGENTS["claude"], settings.ai_claude_command, mesa_hook(settings)
        ),
        "antigravity": Agent("antigravity", AGENTS["antigravity"], settings.ai_antigravity_command),
    }


def pick_agents(available: dict[str, Agent], keys: list[str]) -> list[Agent]:
    """Quem responde, na ordem pedida. A dupla é de quem mexe em arquivos (a ficha diz);
    uma IA cadastrada que não mexe responde sozinha."""
    from gestao.services import ai_sheet

    everyone = {**available, **EXTRAS}
    wanted = [everyone[k] for k in dict.fromkeys(keys) if k in everyone]
    if alone := next((a for a in wanted if not ai_sheet.roles(a)["dupla"]), None):
        return [alone]
    return wanted[:2]


def clean_env(source: dict[str, str] | None = None) -> dict[str, str]:
    """O ambiente dos processos que o app abre, sem o que pertence a outra sessão do Claude."""
    env = dict(os.environ if source is None else source)
    inside = any(name in env for name in _STRIP_ENV)

    def foreign(name: str) -> bool:
        if name in _STRIP_ENV:
            return True
        if not inside or name.startswith(_KEEP_ENV):
            return False
        return name in _HOST_NAMES or name.startswith(_HOST_PREFIXES)

    return {k: v for k, v in env.items() if not foreign(k)}
