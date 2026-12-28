"""Sincronização com o servidor em nuvem.

Toda escrita local vira uma linha em `changes` com o retrato do registro. Com
`GESTAO_REMOTE_URL` e `GESTAO_REMOTE_TOKEN` no `.env`, o app manda essa fila
para o gestao-servidor (`sync/http.py`) sozinho, a cada poucos segundos.
Receber mudanças feitas em outros aparelhos ainda não existe.
"""

from gestao.config import Settings
from gestao.sync.engine import RemoteStore, SyncEngine, SyncStatus
from gestao.sync.http import HttpRemote, RemoteError

__all__ = ["HttpRemote", "RemoteError", "RemoteStore", "SyncEngine", "SyncStatus", "build_remote"]


def build_remote(settings: Settings) -> RemoteStore | None:
    if not settings.remote_url or settings.remote_token is None:
        return None
    return HttpRemote(settings.remote_url, settings.remote_token.get_secret_value())
