"""As IAs que a pessoa cadastra em Integrações, além do Claude Code e do Antigravity.

São três tipos, e nenhum traz um motor de chat novo:

- `conta`: outra assinatura do Claude. Roda pelo mesmo Claude Code instalado, com o token
  que a própria pessoa gera (`claude setup-token`), só naquele turno.
- `api`: um modelo por chave, de um serviço conhecido ou de qualquer endereço. No formato
  da Anthropic roda pelo Claude Code; no da OpenAI, por `gestao.chat_port`, que conversa e
  usa as ferramentas da gestão.
- `programa`: a assinatura de outra empresa pelo programa oficial dela (Codex, Gemini
  CLI…): o comando que a pessoa escreveu. O pedido vai pela entrada do programa ou no
  lugar de `{prompt}`.

Chaves e tokens ficam só neste computador, na tabela de credenciais, e chegam ao programa
pelo ambiente do processo, nunca pela linha de comando. A tela só vê o final deles.
"""

import ipaddress
import logging
import shlex
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from gestao.i18n import Ui
from gestao.models import Credential
from gestao.services import agent_engines as engines
from gestao.services import ai_sheet

log = logging.getLogger("gestao.agents")
PROVIDER = "ias"
_MAX = 12  # cada uma é um botão na caixa do chat


class AiError(ValueError):
    """Cadastro recusado, com a explicação para a tela."""


@dataclass(frozen=True, slots=True)
class Service:
    label: str
    url: str
    brand: str  # nome no catálogo de logos
    form: str = "openai"  # openai | anthropic
    keys: str = ""  # página onde se cria a chave
    example: str = ""  # nome de modelo, só como exemplo no campo

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", Ui(self.label))


SERVICES = {
    "openai": Service(
        "OpenAI",
        "https://api.openai.com/v1",
        "OpenAI",
        keys="https://platform.openai.com/api-keys",
    ),
    "anthropic": Service(
        "Claude (API da Anthropic)",
        "https://api.anthropic.com",
        "claude",
        "anthropic",
        "https://platform.claude.com/settings/keys",
        "claude-sonnet-5-6",
    ),
    "openrouter": Service(
        "OpenRouter (vários modelos)",
        "https://openrouter.ai/api/v1",
        "OpenRouter",
        keys="https://openrouter.ai/settings/keys",
    ),
    "deepseek": Service(
        "DeepSeek",
        "https://api.deepseek.com/v1",
        "DeepSeek",
        keys="https://platform.deepseek.com/api_keys",
    ),
    "groq": Service(
        "Groq", "https://api.groq.com/openai/v1", "Groq", keys="https://console.groq.com/keys"
    ),
    "mistral": Service(
        "Mistral",
        "https://api.mistral.ai/v1",
        "Mistral AI",
        keys="https://console.mistral.ai/api-keys",
    ),
    "xai": Service("Grok (xAI)", "https://api.x.ai/v1", "Grok", keys="https://console.x.ai"),
    "ollama": Service("Ollama (modelo no PC)", "http://127.0.0.1:11434/v1", "Ollama"),
    "lmstudio": Service("LM Studio (modelo no PC)", "http://127.0.0.1:1234/v1", "LM Studio"),
    "outro": Service("Outro endereço", "", ""),
}


# -- o cadastro -------------------------------------------------------------------------


def _items(session: Session) -> list[dict[str, Any]]:
    row = session.get(Credential, PROVIDER)
    return [dict(i) for i in (row.data.get("items", []) if row else [])]


def _write(session: Session, items: list[dict[str, Any]]) -> None:
    session.merge(Credential(provider=PROVIDER, data={"items": items}))


def _text(data: dict[str, Any], name: str, limit: int = 300) -> str:
    return str(data.get(name) or "").strip()[:limit]


def _address(raw: str) -> str:
    """O endereço, conferido: `http` só vale para uma máquina da rede de casa, porque a
    chave e a conversa iriam abertas pela internet."""
    url = raw.rstrip("/")
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AiError("O endereço começa com https:// (ou http:// para um modelo neste PC).")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise AiError("Deixe só o endereço, sem senha nem parâmetros. A chave tem campo próprio.")
    if parts.scheme == "http" and not _at_home(parts.hostname):
        raise AiError("Fora da sua rede, o endereço precisa começar com https://.")
    for tail in ("/chat/completions", "/v1/messages"):  # colaram o endereço da chamada
        url = url.removesuffix(tail)
    return url


def _at_home(host: str) -> bool:
    if host == "localhost" or host.endswith((".local", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def draft(data: dict[str, Any]) -> dict[str, Any]:
    """O cadastro conferido, ainda sem gravar."""
    kind = _text(data, "kind")
    item: dict[str, Any] = {"id": f"ia-{uuid.uuid4().hex[:8]}", "kind": kind}
    label = _text(data, "label", 40)
    secret = _text(data, "key", 2000)
    if secret and (not secret.isascii() or any(c.isspace() for c in secret)):
        raise AiError("A chave veio com espaço ou letra estranha. Copie de novo, inteira.")
    if kind == "conta":
        if not secret.startswith("sk-ant-oat"):
            raise AiError("Cole o token que o `claude setup-token` mostrou (sk-ant-oat…).")
        return {**item, "label": label or "Claude (outra conta)", "key": secret}
    if kind == "api":
        service = _text(data, "service") or "outro"
        known = SERVICES.get(service)
        if known is None:
            raise AiError("Escolha o serviço.")
        model = _text(data, "model", 120)
        if not model or any(c.isspace() for c in model):
            raise AiError("Escreva o nome do modelo como o serviço chama, sem espaços.")
        url = _address(_text(data, "url") or known.url)
        form = _text(data, "form") if service == "outro" else known.form
        if form not in ("openai", "anthropic"):
            raise AiError("Escolha o formato do endereço.")
        if not secret and not _at_home(urlparse(url).hostname or ""):
            raise AiError("Cole a chave da API.")
        return {
            **item,
            "label": label or model.rsplit("/", 1)[-1][:40],
            "service": service,
            "url": url,
            "form": form,
            "model": model,
            "key": secret,
        }
    if kind == "programa":
        command = _text(data, "command", 500)
        try:
            parts = shlex.split(command, posix=False)
        except ValueError:
            raise AiError("O comando tem aspas abertas sem fechar.") from None
        if not parts:
            raise AiError("Escreva o comando do programa.")
        first = parts[0].strip('"')
        found = shutil.which(first) or first
        if "{prompt}" in command and found.lower().endswith((".cmd", ".bat")):
            # O cmd do Windows interpretaria aspas e & do texto da conversa.
            raise AiError(
                "Esse programa abre por um arquivo .cmd: tire o {prompt} e use a forma que lê "
                "o pedido pela entrada (no Codex, termine o comando com um traço)."
            )
        name = Path(first).stem
        return {**item, "label": label or name.capitalize(), "command": command}
    raise AiError("Escolha o tipo de IA.")


def add(session: Session, item: dict[str, Any]) -> None:
    items = _items(session)
    alive = [i for i in items if not i.get("removed")]
    if len(alive) >= _MAX:
        raise AiError(f"São no máximo {_MAX} IAs cadastradas. Apague uma antes.")
    if any(i["label"].lower() == item["label"].lower() for i in alive):
        raise AiError(f"Já existe uma IA chamada “{item['label']}”. Dê outro nome.")
    _write(session, [*items, item])


def learn(session: Session, key: str) -> None:
    """Pergunta de novo o que o modelo faz e guarda. O que o serviço não contou desta vez
    fica como estava."""
    item = next((i for i in _items(session) if i["id"] == key and not i.get("removed")), None)
    if item is None:
        return
    told = {k: v for k, v in ai_sheet.look_up(item).items() if v is not None}
    items = _items(session)  # a pergunta demora: grava sobre o que há agora
    for one in items:
        if one["id"] == key and not one.get("removed"):
            one["facts"] = {**(one.get("facts") or {}), **told}
    _write(session, items)


def forget(session: Session, key: str) -> str:
    """Apaga o cadastro com a chave. Fica só o nome, para as conversas antigas dizerem
    quem respondeu."""
    items = _items(session)
    found = next((i for i in items if i["id"] == key and not i.get("removed")), None)
    if found is None:
        raise AiError("Essa IA não está mais cadastrada.")
    gone = {"id": key, "label": found["label"], "removed": True}
    _write(session, [gone if i["id"] == key else i for i in items])
    return found["label"]


# -- do cadastro para o chat ------------------------------------------------------------


def brand_of(item: dict[str, Any]) -> str:
    """O nome para achar o logo: o do serviço, ou o do programa."""
    if item["kind"] == "conta":
        return "claude"
    if item["kind"] == "api":
        return SERVICES[item["service"]].brand
    words = f"{item['label']} {item['command']}".lower()
    return "OpenAI" if "codex" in words or "chatgpt" in words else item["label"]


def agent_of(item: dict[str, Any], settings) -> engines.Agent:
    claude = settings.ai_claude_command
    base = {"key": item["id"], "label": item["label"], "brand": brand_of(item)}
    base["facts"] = item.get("facts") or {}
    if item["kind"] == "conta":
        env = (("CLAUDE_CODE_OAUTH_TOKEN", item["key"]),)
        hook = engines.mesa_hook(settings)
        return engines.Agent(command=claude, hook=hook, motor="claude", env=env, **base)
    if item["kind"] == "programa":
        return engines.Agent(command=item["command"], motor="programa", **base)
    if item["form"] == "anthropic":
        official = item["service"] == "anthropic"
        name = "ANTHROPIC_API_KEY" if official else "ANTHROPIC_AUTH_TOKEN"
        model = item["model"]
        env = (
            ("ANTHROPIC_BASE_URL", item["url"]),
            (name, item["key"] or "sem-chave"),
            # Os apelidos e o trabalho de fundo também usam o modelo escolhido.
            ("ANTHROPIC_MODEL", model),
            ("ANTHROPIC_DEFAULT_HAIKU_MODEL", model),
            ("ANTHROPIC_DEFAULT_SONNET_MODEL", model),
            ("ANTHROPIC_DEFAULT_OPUS_MODEL", model),
        )
        return engines.Agent(
            command=claude,
            hook=engines.mesa_hook(settings),
            motor="claude",
            model=model,
            env=env,
            **base,
        )
    env = (
        ("GESTAO_PORTA_URL", item["url"]),
        ("GESTAO_PORTA_CHAVE", item["key"]),
        ("GESTAO_PORTA_MODELO", item["model"]),
        ("GESTAO_AUTOR", item["label"]),
        # O mesmo banco e o mesmo cofre deste app, mesmo que venham de outro lugar.
        ("GESTAO_DATABASE_URL", settings.database_url),
        ("GESTAO_VAULT_DIR", str(settings.vault_dir)),
        ("GESTAO_MEDIA_DIR", str(settings.media_dir)),
        ("GESTAO_PORT", str(settings.port)),
        ("PYTHONIOENCODING", "utf-8"),
    )
    python = Path(sys.executable).as_posix()
    command = f'"{python}" -m gestao.chat_port'
    return engines.Agent(command=command, motor="porta", model=item["model"], env=env, **base)


def load(session: Session, settings) -> None:
    """Põe as IAs cadastradas à disposição do chat. Roda ao abrir o app e a cada mudança."""
    items = _items(session)
    ready: dict[str, engines.Agent] = {}
    for item in items:
        if item.get("removed"):
            continue
        try:
            ready[item["id"]] = agent_of(item, settings)
        except (KeyError, ValueError):  # um cadastro estragado não derruba os outros
            log.exception("a IA %s não carregou", item.get("id"))
    engines.set_extras(ready, {i["id"]: i["label"] for i in items if i.get("removed")})


def public(session: Session) -> list[dict[str, Any]]:
    """O que a tela mostra: nunca a chave, só o final dela."""
    shown = []
    for item in _items(session):
        agent = engines.EXTRAS.get(item["id"])
        if item.get("removed") or agent is None:
            continue
        shown.append(
            {
                "id": item["id"],
                "kind": item["kind"],
                "label": item["label"],
                "brand": agent.brand,
                "service": SERVICES[item["service"]].label if item["kind"] == "api" else "",
                "host": urlparse(item.get("url", "")).netloc,
                "model": item.get("model", ""),
                "command": item.get("command", ""),
                "ending": item.get("key", "")[-4:],
                "sheet": ai_sheet.public(agent),
                "available": agent.available,
            }
        )
    return shown


# -- teste ------------------------------------------------------------------------------

_ASK = "Isto é um teste de conexão. Responda só com a palavra ok, sem usar ferramentas."
_TEST_SECONDS = 90


def try_out(agent: engines.Agent) -> tuple[bool, str]:
    """Faz uma pergunta curta pelo caminho de verdade do chat e mostra o que voltou."""
    from gestao.services.agent_failures import cli_failure
    from gestao.services.agent_process import _stream
    from gestao.services.agent_stream import Reader

    if not agent.available:
        return False, "Não achei esse programa neste PC. Instale e tente de novo."
    flags = agent.test_flags()
    reader = Reader(own=False)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for piece in _stream(agent, _ASK, flags, Path(folder), _TEST_SECONDS):
                reader.feed(piece)
        reader.close()
    except OSError as error:
        return False, f"O programa não abriu: {error}"
    said = " ".join(reader.answer.split())
    if not said:
        return False, "Não veio resposta. Confira a chave, o modelo e o endereço."
    failure = cli_failure(said)
    if failure and failure["kind"] == "login":
        return False, "A conta não entrou: gere outro token e cole de novo."
    if reader.failed or failure or "ok" not in said.lower()[:200]:
        return False, said[:280]
    return True, f"{agent.label} respondeu. Já aparece na caixa do chat."
