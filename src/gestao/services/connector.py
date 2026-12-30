"""O conector remoto: o Claude Duet, o claude.ai e o app do Claude usam a Gestão.

Esses clientes rodam na nuvem da Anthropic e falam com a nossa nuvem, que repassa cada
pedido ao PC pelo túnel (`remote_control`). Aqui fica o lado do PC:

- a lista fixa do que um conector pode chamar: registros, notas, WhatsApp liberado, redes e
  as ações com permissão, nunca as que mexem no PC (navegador, computador, sessões,
  previews). Uma ação pedida de fora sempre pergunta, a não ser que o dono mude;
- a gravação, que só vale com a chave `connector_write` ligada no PC e com o escopo de
  gravação dado pela nuvem;
- a marca que separa um pedido de conector de qualquer outro pedido ao app.

A marca é um segredo que só existe na memória deste processo. O túnel a põe no pedido
quando a nuvem disse que ele veio de um conector, e a rota `/api/mcp` recusa o que chega
sem ela. Nenhum aparelho, página ou outro programa do PC conhece o segredo.
"""

from __future__ import annotations

import hmac
import re
import secrets
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

from gestao import __version__
from gestao.config import Settings
from gestao.db import Database

PATH = "/api/mcp"

READ_TOOLS = frozenset(
    {
        "briefing",
        "panorama",
        "contexto",
        "buscar",
        "listar",
        "ver",
        "ver_nota",
        "linha_do_tempo",
        "notas_ligacoes",
        "projetos_conferir",
        "reunioes_sem_ata",
        "acoes",
        "redes_ler",
    }
)
# As conversas de WhatsApp são de terceiros: um acesso só de leitura não chega nelas.
WRITE_TOOLS = frozenset(
    {
        "criar",
        "editar",
        "concluir",
        "reuniao_ata",
        "desfazer",
        "agir",
        "whatsapp_conversas",
        "whatsapp_ler",
    }
)

# Cabeçalhos que só o túnel põe. Qualquer um com este começo que venha de fora é apagado.
MARK = "x-gestao-conector"
CLIENT = "x-gestao-conector-cliente"
SCOPE = "x-gestao-conector-escopo"
WRITE_SCOPE = "gravacao"
_SECRET = secrets.token_urlsafe(32)

# O Claude aceita até ~150 mil caracteres por resultado; acima disso, corta aqui.
_MAX_TEXT = 100_000

_BASE_INSTRUCTIONS = (
    "Sistema de gestão da empresa: tarefas, projetos, lançamentos (financeiro), metas, "
    "contatos, reuniões e as notas do cofre. Antes de perguntar algo sobre a empresa, um "
    "cliente ou um projeto, procure aqui: `panorama` para o estado geral, `contexto` para "
    "um projeto ou pessoa, `buscar` para o resto. "
)
_READ_ONLY = "Este acesso é só de leitura: não há ferramentas para criar ou mudar registros."
_WRITE = (
    "Para mudar o sistema, use `criar`, `editar` e `concluir`. Cada gravação fica no "
    "histórico com o seu nome e devolve o número da mudança, que `desfazer` reverte. O "
    "resto (excluir, enviar, publicar): `acoes` lista e `agir` faz, com o sim do usuário."
)


def mark_headers(info: Any) -> list[tuple[str, str]]:
    """Os cabeçalhos que o túnel põe num pedido que a nuvem marcou como de conector."""
    info = info if isinstance(info, dict) else {}
    scope = WRITE_SCOPE if info.get("escopo") == WRITE_SCOPE else "leitura"
    return [(MARK, _SECRET), (CLIENT, client_name(info.get("cliente"))), (SCOPE, scope)]


def is_marked(value: str | None) -> bool:
    return bool(value) and hmac.compare_digest(value.encode(), _SECRET.encode())


def is_mark_header(name: str) -> bool:
    return name.lower().startswith(MARK)


def client_name(raw: Any) -> str:
    """Só letras, números, hífen e sublinhado, em minúsculas: o nome vai para o log."""
    name = re.sub(r"[^a-z0-9_-]", "", str(raw or "").lower())[:40]
    return name or "desconhecido"


def author(client: str | None) -> str:
    """O autor das gravações. O prefixo separa o Duet do Claude Code deste PC."""
    return f"conector-{client_name(client)}"


def tools(write: bool) -> list[dict[str, Any]]:
    from gestao.mcp_server import all_tools

    allowed = READ_TOOLS | (WRITE_TOOLS if write else frozenset())
    return [tool for tool in all_tools() if tool["name"] in allowed]


class Server:
    """As ferramentas do MCP local, atrás da lista fixa.

    Uma Gestão só, com uma chamada por vez: ela guarda a sessão do banco e o autor no
    próprio objeto. As chamadas são curtas, então a fila não pesa."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self._gestao = None
        self._lock = threading.Lock()

    def _server(self):
        from gestao.mcp_server import Gestao

        if self._gestao is None:
            index = Path(self.settings.vault_dir).parent / "indice.db"  # o mesmo do app
            self._gestao = Gestao(self.settings, index_path=index, db=self.db)
        return self._gestao

    def handle(self, message: dict[str, Any], client: str, write: bool) -> dict[str, Any] | None:
        method, msg_id = message.get("method"), message.get("id")
        if msg_id is None:  # notificação: não tem resposta
            return None

        def ok(result: dict[str, Any]) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        if method == "initialize":
            from gestao.mcp_server import PROTOCOL

            params = message.get("params") or {}
            return ok(
                {
                    "protocolVersion": params.get("protocolVersion") or PROTOCOL,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "gestao",
                        "title": "Tzolkin Gestão",
                        "version": __version__,
                    },
                    "instructions": _BASE_INSTRUCTIONS + (_WRITE if write else _READ_ONLY),
                }
            )
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": tools(write)})
        if method == "tools/call":
            params = message.get("params") or {}
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            text, error = self._call(name, args, client, write)
            return ok({"content": [{"type": "text", "text": text}], "isError": error})
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Método não suportado: {method}"},
        }

    def _call(self, name: str, args: Any, client: str, write: bool) -> tuple[str, bool]:
        from gestao.services import knowledge

        if name in WRITE_TOOLS and not write:
            return "Este acesso é só de leitura: a gravação está desligada.", True
        if name not in READ_TOOLS | WRITE_TOOLS:
            return f"A ferramenta “{name}” não está disponível pelo conector.", True
        if not isinstance(args, dict):
            return "Os argumentos precisam ser um objeto.", True
        with self._lock:
            gestao = self._server()
            gestao.author, gestao.connector = author(client), True
            try:
                # Direto em `_call`: sem a carona da mesa, que é conversa interna dos
                # agentes do PC e não sai daqui.
                text = gestao._call(name, args)
            except (knowledge.KnowledgeError, TypeError, ValueError) as exc:
                return str(exc), True
            except Exception:  # noqa: BLE001 — o cliente recebe o erro em vez de travar
                traceback.print_exc(file=sys.stderr)
                return "Erro interno da Gestão; detalhes no log do app.", True
        if len(text) > _MAX_TEXT:
            text = text[:_MAX_TEXT] + "\n\n[Resposta cortada: peça um recorte menor.]"
        return text, False
