"""Configuração lida de variáveis de ambiente (prefixo GESTAO_) e do .env."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _voice_python() -> str:
    """O Python da voz: o que `python -m gestao.voz` instala ou o que já havia no Windows."""
    own = PROJECT_ROOT / "data" / "voz" / "python"
    places = (
        own / "Scripts" / "python.exe",
        own / "bin" / "python",
        Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python312" / "python.exe",
    )
    return next((str(place) for place in places if place.is_file()), "")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GESTAO_", env_file=PROJECT_ROOT / ".env", extra="ignore"
    )

    # Nome, logo e tema próprios ficam em data/marca.json e data/tema.css (services/brand.py).
    workspace_name: str = "Tzolkin"
    # Onde está o código desta versão. Quem publica uma versão modificada aponta para a sua:
    # a AGPL pede que quem usa pela rede consiga chegar ao código.
    source_url: str = "https://github.com/tzolkin-collab/gestao"
    # O repositório do servidor na nuvem: entra no comando que a tela Configurar mostra.
    server_source_url: str = "https://github.com/tzolkin-collab/gestao-servidor.git"
    host: str = "127.0.0.1"
    port: int = 8400
    # Nomes próprios pelos quais o app também atende, separados por vírgula (ex.: um proxy da
    # rede). `localhost` e números de IP já valem; o resto é recusado (services/known_host.py).
    allowed_hosts: str = ""
    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'data' / 'gestao.db').as_posix()}"

    # Aplicativo de desktop: reinicia o servidor e recarrega a janela quando o código muda.
    # Desligado: reiniciar mata os turnos dos agentes que estão rodando. Para mexer no
    # código com recarga, rode com GESTAO_DEV_RELOAD=true.
    dev_reload: bool = False

    stripe_api_key: SecretStr | None = None

    # Google Agenda e Drive (cliente OAuth do tipo "App para computador").
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_sync_minutes: int = 5
    # WhatsApp da central de comunicações, pela Evolution API. A instância é a que já
    # existe na Evolution; o modo é "baileys" (QR code) ou "oficial" (API da Meta).
    evolution_url: str | None = None
    evolution_api_key: SecretStr | None = None
    evolution_instance: str = "Sales"
    # A conta oficial: a instância que o app cria na Evolution com os dados da Meta
    # (token permanente, id do número e id da conta do WhatsApp Business).
    evolution_official_instance: str = "Tzolkin-Oficial"
    whatsapp_official_token: SecretStr | None = None
    whatsapp_official_number_id: str | None = None
    whatsapp_official_business_id: str | None = None
    whatsapp_sync_seconds: int = 5
    # Servidor em nuvem (gestao-servidor): endereço e o token deste aparelho.
    # `python -m gestao.sync token <endereço>` cria os dois.
    remote_url: str | None = None
    remote_token: SecretStr | None = None
    remote_sync_seconds: int = 30
    # As notas do cofre também vão para a nuvem e voltam de lá (`sync/notes.py`).
    remote_vault: bool = True
    # Resposta demorada da IA pronta vira aviso no celular (`services/phone_notice.py`).
    remote_notify_ai: bool = True
    # O celular pode conversar com as IAs e editar notas deste PC pelo relé da nuvem.
    remote_control: bool = True
    # Conector remoto (Claude Duet, claude.ai): a gravação só vale com esta chave ligada
    # e com o escopo de gravação dado pela nuvem. Desligada, o conector só lê.
    connector_write: bool = False

    # Logos, fotos e ícones enviados.
    media_dir: Path = PROJECT_ROOT / "data" / "media"
    # Notas em Markdown (o cofre, no estilo do Obsidian) e onde as IAs trabalham.
    vault_dir: Path = PROJECT_ROOT / "data" / "cofre"
    # Comandos das IAs da máquina. Com `{prompt}`, o texto vai como argumento;
    # sem, vai pela entrada padrão.
    ai_claude_command: str = "claude -p --output-format text"
    ai_antigravity_command: str = str(Path.home() / ".gemini" / "bin" / "agy.exe") + " -p {prompt}"
    ai_timeout_seconds: int = 3600
    # Transcrição de áudio (anexos e ditado): Python com o faster-whisper e o modelo.
    whisper_python: str = Field(default_factory=_voice_python)
    whisper_model: str = "medium"
    # Voz do assistente (Kokoro, services/tts_worker.py): o modelo e as vozes baixados.
    voice_models: Path = PROJECT_ROOT / "data" / "voz"
    # Janela de contexto no cálculo de uso, em tokens (0 = a do modelo), e a pasta dos projetos.
    ai_context_window: int = 0
    ai_workspace: Path | None = None
