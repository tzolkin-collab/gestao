"""Comandos da sincronização.

python -m gestao.sync token [endereço]   cria o token deste aparelho no .env e
                                         mostra só o SHA-256 (vai na variável
                                         DEVICES do servidor)
python -m gestao.sync url <endereço>     troca o endereço da nuvem no .env
python -m gestao.sync push               manda agora a fila de mudanças
"""

import hashlib
import secrets
import sys

from gestao.config import Settings
from gestao.db import Database
from gestao.services import env_file
from gestao.sync import HttpRemote, RemoteError, SyncEngine, build_remote


def url(address: str) -> None:
    """Confere que o endereço novo aceita o token deste aparelho antes de gravar."""
    address = address.rstrip("/")
    settings = Settings()
    if settings.remote_token is None:
        sys.exit("Crie o token primeiro: python -m gestao.sync token <endereço>")
    try:
        me = HttpRemote(address, settings.remote_token.get_secret_value())._json(
            "GET", "/api/v1/me"
        )
    except RemoteError as error:
        sys.exit(f"Nada mudou: {error}")
    env_file.write({"GESTAO_REMOTE_URL": address})
    print(f'Endereço da nuvem gravado: {address} (este aparelho é "{me.get("name")}").')


def token(url: str | None) -> None:
    """O token nunca aparece na tela: fica no .env, e o servidor recebe só o SHA-256."""
    value = env_file.read("GESTAO_REMOTE_TOKEN")
    if value is None:
        value = f"tzg_{secrets.token_hex(32)}"
        env_file.write({"GESTAO_REMOTE_TOKEN": value})
        print("Token criado e gravado no .env.")
    else:
        print("O .env já tem um token; mantido.")
    if url and env_file.read("GESTAO_REMOTE_URL") is None:
        env_file.write({"GESTAO_REMOTE_URL": url.rstrip("/")})
        print(f"Endereço da nuvem gravado: {url.rstrip('/')}")
    print(f"SHA-256: {hashlib.sha256(value.encode()).hexdigest()}")


def push() -> None:
    settings = Settings()
    remote = build_remote(settings)
    if remote is None:
        sys.exit("Defina GESTAO_REMOTE_URL e GESTAO_REMOTE_TOKEN no .env.")
    with Database(settings.database_url).session() as session:
        engine = SyncEngine(session, remote)
        sent = engine.push_all()
        print(f"Enviadas: {sent}. Na fila: {engine.status().pending}.")


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "token":
        token(sys.argv[2] if len(sys.argv) > 2 else None)
    elif command == "url" and len(sys.argv) > 2:
        url(sys.argv[2])
    elif command == "push":
        push()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
