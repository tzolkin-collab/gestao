"""As partes do app que pedem configuração, todas descritas do mesmo jeito.

Cada `Part` diz para que serve, o que precisa, os passos e os campos, e sabe conferir se está
pronta. A tela `/configurar` e o comando `python -m gestao.verificar` mostram o que está aqui.
Parte nova que dependa de chave ou programa entra nesta lista, e não numa tela própria.

Conferir é rápido e local: nada aqui chama a internet.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr

from gestao.config import Settings
from gestao.i18n import Ui, current, t, ui
from gestao.services import env_file

READY, MISSING, WAITING = "pronto", "falta", "espera"


class SetupError(ValueError):
    """O que foi digitado não serve; a mensagem diz o que corrigir."""


@dataclass(frozen=True)
class Field:
    name: str  # o campo de config.Settings
    label: str
    secret: bool = False
    example: str = ""
    address: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", Ui(self.label))


@dataclass(frozen=True)
class Part:
    key: str
    title: str
    icon: str
    about: str
    needs: str
    check: Callable[[Settings], tuple[str, str]]  # (estado, frase)
    steps: tuple[str, ...] = ()  # HTML simples, escrito aqui; nunca vem de fora
    fields: tuple[Field, ...] = ()
    command: str = ""  # para o terminal, na pasta do app
    link: tuple[str, str] = ("", "")  # (texto, endereço)

    def __post_init__(self) -> None:
        for name in ("title", "about", "needs", "steps", "link"):
            object.__setattr__(self, name, ui(getattr(self, name)))


def _value(settings: Settings, name: str) -> str:
    value = getattr(settings, name)
    return (value.get_secret_value() if isinstance(value, SecretStr) else value) or ""


def _filled(*names: str) -> Callable[[Settings], tuple[str, str]]:
    def check(settings: Settings) -> tuple[str, str]:
        if all(_value(settings, name) for name in names):
            return READY, t("Chaves guardadas neste computador.")
        return MISSING, t("Falta colar as chaves.")

    return check


def _ais(settings: Settings) -> tuple[str, str]:
    from gestao.services import agents

    found = [agent.label for agent in agents.build_agents(settings).values() if agent.available]
    if found:
        return READY, t("Encontrei: {ias}.", ias=", ".join(found))
    return MISSING, t("Nenhuma IA encontrada. Instale uma ou cadastre uma chave de API.")


def _mcp(_settings: Settings) -> tuple[str, str]:
    return READY, t("Já vem com o app. Falta só apresentar ao seu agente, uma vez.")


def _cloud(settings: Settings) -> tuple[str, str]:
    if settings.remote_url and settings.remote_token:
        return READY, t("Ligado a {endereco}.", endereco=settings.remote_url)
    if settings.remote_token:
        return WAITING, t("A chave deste PC existe. Falta subir o servidor e colar o endereço.")
    return MISSING, t("Sem servidor: tudo funciona só neste computador.")


def _phone(settings: Settings) -> tuple[str, str]:
    if settings.remote_url and settings.remote_token:
        return READY, t("O servidor está ligado. Gere um código para cada aparelho.")
    return WAITING, t("Depende do servidor, no item de cima.")


@lru_cache(maxsize=4)
def _has_modules(python: str, _changed: float, *names: str) -> bool:
    code = (
        "import importlib.util as u,sys;sys.exit(any(u.find_spec(n) is None for n in sys.argv[1:]))"
    )
    try:
        done = subprocess.run(
            [python, "-I", "-c", code, *names],
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _voice(settings: Settings) -> tuple[str, str]:
    lacks = []
    python = Path(settings.whisper_python) if settings.whisper_python else None
    if not python or not python.is_file():
        lacks.append(t("o programa da voz"))
    elif not has_voice(python):
        lacks.append(t("as bibliotecas da voz"))
    if not all((settings.voice_models / name).is_file() for name in VOICE_FILES):
        lacks.append(t("as vozes"))
    if not shutil.which("ffmpeg"):
        lacks.append(t("o ffmpeg"))
    if not lacks:
        return READY, t("Pronto para ouvir e falar, sem mandar áudio para fora.")
    return MISSING, t("Falta: {itens}.", itens=", ".join(lacks))


def has_voice(python: Path) -> bool:
    return _has_modules(str(python), python.stat().st_mtime, "faster_whisper", "kokoro_onnx")


VOICE_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")

_GOOGLE = "https://console.cloud.google.com/"

PARTS: tuple[Part, ...] = (
    Part(
        "ia",
        "Suas IAs",
        "sparkles",
        "Quem responde no chat e trabalha nos seus projetos.",
        "Uma assinatura que você já tenha, ou uma chave de API.",
        _ais,
        steps=(
            'Com assinatura do Claude: instale o <a href="https://claude.com/claude-code" '
            'target="_blank" rel="noopener">Claude Code</a> e entre na sua conta com '
            "<code>claude auth login</code>.",
            'Com conta do Google: instale o <a href="https://antigravity.google/" '
            'target="_blank" rel="noopener">Antigravity</a> e entre na sua conta.',
            "Com chave de API ou modelo no próprio PC: cadastre em Integrações, na aba "
            "Inteligência artificial. Serve OpenAI, OpenRouter, Groq, Ollama e outros.",
        ),
        link=("Cadastrar uma IA", "/integracoes?aba=ia"),
    ),
    Part(
        "mcp",
        "Seu agente usa os dados do gestão",
        "plug",
        "Deixa o Claude Code, ou outro agente com MCP, ler e gravar tarefas, projetos e notas.",
        "Um agente que aceite servidores MCP.",
        _mcp,
        steps=(
            "Rode o comando abaixo uma vez. Ele vale para todas as suas pastas.",
            "Em outro agente, cadastre um servidor MCP do tipo <em>stdio</em> com o mesmo "
            "programa e os mesmos argumentos.",
        ),
        command=f'claude mcp add --scope user gestao -- "{sys.executable}" -I -m gestao.mcp_server',
    ),
    Part(
        "nuvem",
        "Seu servidor na nuvem",
        "cloud",
        "Leva seus dados ao celular e continua funcionando com o PC desligado.",
        "Um servidor Linux com Docker (2 GB de memória) e um domínio.",
        _cloud,
    ),
    Part(
        "celular",
        "App no celular",
        "smartphone",
        "O gestão na tela de início do iPhone ou do Android, com avisos.",
        "O servidor na nuvem.",
        _phone,
        steps=(
            "Em Integrações, na aba Ambientes, toque em <strong>Conectar aparelho</strong>. "
            "Aparece um código de 8 letras.",
            "No celular, abra o endereço do seu servidor e digite o código.",
            "No iPhone, use Compartilhar e <strong>Adicionar à Tela de Início</strong>. "
            "No Android, o Chrome oferece <strong>Instalar app</strong>.",
        ),
        link=("Conectar aparelho", "/integracoes?aba=ambientes"),
    ),
    Part(
        "google",
        "Google Agenda, Drive e Contatos",
        "calendar",
        "Mostra sua agenda, seus arquivos recentes e seus contatos. Só leitura.",
        "Uma conta do Google. É grátis.",
        _filled("google_client_id", "google_client_secret"),
        steps=(
            f'No <a href="{_GOOGLE}" target="_blank" rel="noopener">Google Cloud Console</a>, '
            "crie um projeto e ative <strong>Google Calendar API</strong>, "
            "<strong>Google Drive API</strong> e <strong>People API</strong>.",
            "Na tela de consentimento OAuth, escolha <strong>Externo</strong> e ponha o seu "
            "e-mail como usuário de teste.",
            "Em Credenciais, crie um <strong>ID do cliente OAuth</strong> do tipo "
            "<strong>App para computador</strong> e cole os dois valores aqui.",
            "Depois de salvar, conecte a sua conta em Integrações.",
        ),
        fields=(
            Field("google_client_id", "ID do cliente", example="….apps.googleusercontent.com"),
            Field("google_client_secret", "Chave secreta do cliente", secret=True),
        ),
        link=("Conectar a conta", "/integracoes"),
    ),
    Part(
        "whatsapp",
        "WhatsApp",
        "message-circle",
        "Lê e responde suas conversas dentro do gestão. As IAs só preparam; quem envia é você.",
        "Uma Evolution API no ar, no seu servidor.",
        _filled("evolution_url", "evolution_api_key"),
        steps=(
            'Suba a <a href="https://doc.evolution-api.com/" target="_blank" '
            'rel="noopener">Evolution API</a> no seu servidor.',
            "Cole o endereço, a chave global e o nome da instância.",
            "Em Comunicações, leia o QR code com o celular.",
        ),
        fields=(
            Field("evolution_url", "Endereço da Evolution", example="https://…", address=True),
            Field("evolution_api_key", "Chave da API", secret=True),
            Field("evolution_instance", "Nome da instância", example="gestao"),
        ),
        link=("Abrir Comunicações", "/comunicacoes"),
    ),
    Part(
        "stripe",
        "Stripe",
        "credit-card",
        "Traz as cobranças recebidas para o financeiro. Só leitura.",
        "Uma conta no Stripe.",
        _filled("stripe_api_key"),
        steps=(
            'Em <a href="https://dashboard.stripe.com/apikeys" target="_blank" '
            'rel="noopener">Chaves de API</a>, crie uma <strong>chave restrita</strong>.',
            "Dê só a permissão de <strong>leitura de cobranças</strong> e cole a chave aqui. "
            "Ela começa com <code>rk_</code>.",
        ),
        fields=(Field("stripe_api_key", "Chave restrita", secret=True, example="rk_live_…"),),
    ),
    Part(
        "voz",
        "Voz e transcrição",
        "mic",
        "Ditado, transcrição de áudios e o assistente que ouve e fala. Tudo roda no seu PC.",
        "Cerca de 2 GB de disco. Com placa da NVIDIA fica bem mais rápido.",
        _voice,
        steps=(
            "Instale o ffmpeg. No Windows: <code>winget install Gyan.FFmpeg</code>.",
            "Rode o comando abaixo na pasta do app. Ele baixa o que falta e pode ser repetido.",
        ),
        command=f'"{sys.executable}" -m gestao.voz',
        link=("Ligar o assistente", "/marketplace?aba=partes"),
    ),
)

BY_KEY = {part.key: part for part in PARTS}


def overview(settings: Settings) -> list[dict]:
    """Cada parte com o estado dela. Os segredos nunca saem: só se diz que existem."""
    rows = []
    for part in PARTS:
        state, said = part.check(settings)
        rows.append(
            {
                "part": part,
                "state": state,
                "said": said,
                "values": {
                    field.name: "" if field.secret else _value(settings, field.name)
                    for field in part.fields
                },
                "saved": {f.name for f in part.fields if _value(settings, f.name)},
            }
        )
    return rows


def address(text: str) -> str:
    """Um endereço digitado de qualquer jeito, no formato que o app usa."""
    text = text.strip().rstrip("/")
    text = text if "://" in text else f"https://{text}"
    try:
        parts = urlsplit(text)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        host, parts, port = "", None, None
    local = host in ("localhost", "127.0.0.1")
    if not parts or not host or (not local and "." not in host) or parts.username:
        raise SetupError("Este endereço não parece certo. Use algo como gestao.seusite.com.")
    if parts.scheme != "https" and not (local and parts.scheme == "http"):
        raise SetupError("O endereço precisa começar com https://.")
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}{parts.path.rstrip('/')}"


def save(settings: Settings, key: str, sent: dict[str, object]) -> str:
    """Grava os campos de uma parte. Segredo em branco mantém o que já existe."""
    part = BY_KEY.get(key)
    if part is None or not part.fields:
        raise SetupError("Esta parte não tem chaves para guardar.")
    values: dict[str, str] = {}
    for field in part.fields:
        raw = sent.get(field.name, "")
        text = raw.strip() if isinstance(raw, str) else ""
        if not text:
            if not _value(settings, field.name):
                raise SetupError(f"Falta preencher: {field.label}.")
            continue
        if len(text) > 500 or re.search(r"[\x00-\x1f]", text):
            raise SetupError(f"O campo {field.label} não parece certo. Copie de novo.")
        values[env_file.variable(field.name)] = address(text) if field.address else text
    if not values:
        raise SetupError("Nada mudou: os campos estão vazios.")
    env_file.write(values)
    return part.title


# -- o servidor na nuvem -----------------------------------------------------------------

_DOMAIN = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def device_code(settings: Settings, create: bool = False) -> str:
    """O código público deste PC: o SHA-256 do token, que é só o que o servidor recebe."""
    token = env_file.read(env_file.variable("remote_token")) or _value(settings, "remote_token")
    if not token and create:
        token = f"tzg_{secrets.token_hex(32)}"
        env_file.write({env_file.variable("remote_token"): token})
    return hashlib.sha256(token.encode()).hexdigest() if token else ""


def server_command(settings: Settings, domain: str) -> str:
    """O que rodar no servidor. Não leva segredo: as senhas nascem lá."""
    domain = domain.strip().lower().removeprefix("https://").strip("/")
    if not _DOMAIN.fullmatch(domain):
        raise SetupError("Escreva só o domínio, como gestao.seusite.com.")
    speaks = "IDIOMA=en " if current() == "en" else ""  # o instalador fala o idioma da tela
    folder = settings.server_source_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    return (
        f"test -d {folder} || git clone {settings.server_source_url}; cd {folder} && "
        f"{speaks}./instalar.sh {domain} {device_code(settings, create=True)}"
    )


def connect(settings: Settings, text: str) -> str:
    """Só grava o endereço se o servidor responder e aceitar este PC."""
    from gestao.sync import HttpRemote, RemoteError

    url = address(text)
    token = env_file.read(env_file.variable("remote_token")) or _value(settings, "remote_token")
    if not token:
        raise SetupError("Primeiro gere o comando do servidor, no passo 1.")
    try:
        me = HttpRemote(url, token)._json("GET", "/api/v1/me")
    except RemoteError as error:
        raise SetupError(
            "O servidor não aceitou este PC. Confira se o endereço abre no navegador e se o "
            f"comando do passo 2 terminou sem erro. ({str(error)[:160]})"
        ) from error
    env_file.write({env_file.variable("remote_url"): url})
    return str(me.get("name") or "este PC")
