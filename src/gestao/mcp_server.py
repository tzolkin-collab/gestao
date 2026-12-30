"""Servidor MCP da Gestão: o Claude Code e o Antigravity enxergam a empresa.

Roda pela entrada e saída padrão (sem porta de rede), chamado pelo próprio CLI:

    claude mcp add --scope user gestao -- <python do .venv> -m gestao.mcp_server

Lê e escreve no mesmo banco e no mesmo cofre do app, mesmo com o app fechado. A escrita
(`criar`, `editar`, `concluir`, `desfazer`) passa pelo `RecordService`, como a tela, e
fica no log com o nome do agente. Excluir, enviar e publicar passam por `agir`, com a
permissão que o dono escolheu (services/agent_actions.py). O protocolo é JSON-RPC 2.0, uma
mensagem por linha.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import threading
import traceback
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from gestao import __version__
from gestao.config import PROJECT_ROOT, Settings
from gestao.db import Database
from gestao.domain.collections import COLLECTIONS
from gestao.services import (
    action_tools,
    brand,
    browser_tools,
    catalog,
    desktop_tools,
    knowledge,
    logos,
    packages,
    panel_tools,
    preview_tools,
    project_kb,
    project_tools,
    record_pages,
    session_tools,
    whatsapp_tools,
    writes,
)
from gestao.services.vault import Vault, VaultError

PROTOCOL = "2025-06-18"
INSTRUCTIONS = (
    "Sistema de gestão da empresa: tarefas, projetos, lançamentos (financeiro), metas, "
    "contatos, reuniões e as notas do cofre. Antes de perguntar algo sobre a empresa, "
    "um cliente ou um projeto ao usuário, procure aqui: `panorama` para o estado geral, "
    "`contexto` para um projeto ou pessoa, `buscar` para o resto. Para mudar o sistema, use "
    "`criar`, `editar` e `concluir`: quando o usuário pedir uma tarefa, um lançamento ou uma "
    "ata, grave em vez de listar o que ele deve clicar. Cada gravação fica no "
    "histórico com o seu nome e devolve o número da mudança, que `desfazer` reverte. "
    "Todo o resto (excluir, enviar, publicar, YouTube, Instagram, apps): `acoes` lista e `agir` "
    "faz; o usuário escolhe quais esperam o sim dele. "
    "Reunião com transcrição e sem ata (`reunioes_sem_ata`): leia a página dela e grave "
    "com `reuniao_ata`, que liga ao projeto e cria as tarefas combinadas. "
    "As ferramentas `navegador_*` usam o navegador "
    "do usuário pela extensão Tzolkin Agentes: comece por `navegador_abas` ou "
    "`navegador_abrir`; ele aprova cada site e senhas ficam com ele. As `computador_*` "
    "veem a tela e usam mouse e teclado dele, quando ele liga essa chave; use só se arquivo, "
    "terminal e navegador não resolvem. `whatsapp_*` lê as conversas que ele "
    "liberou. `avisar_celular` é para o que precisa dele agora."
)

_COLLECTION_ARG = {
    "type": "string",
    "enum": list(COLLECTIONS),
    "description": "Coleção: " + ", ".join(f"{c.slug} ({c.label})" for c in COLLECTIONS.values()),
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "briefing",
        "description": "O que pede atenção hoje, por gravidade (crítico, atenção, aviso): "
        "dinheiro vencido, tarefas atrasadas, reuniões gravadas sem ata, projetos ativos sem "
        "próximo passo; mais o que tem hoje e o que mudou desde ontem, por autor. Use no "
        "começo do dia ou quando o usuário perguntar o que fazer primeiro.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "panorama",
        "description": "Estado da empresa hoje: tarefas atrasadas, de hoje e da semana, "
        "caixa e pendências do financeiro, alertas, projetos ativos e próximas reuniões. "
        "Bom ponto de partida de qualquer sessão.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "contexto",
        "description": "Resumo completo de um projeto ou de um contato: campos, financeiro, "
        "tarefas abertas, últimas reuniões, contatos, mudanças da semana e notas que o "
        "citam. Para um assunto que não é projeto nem contato, devolve o que a busca acha.",
        "inputSchema": {
            "type": "object",
            "properties": {"nome": {"type": "string", "description": "Nome, parte do nome ou id."}},
            "required": ["nome"],
        },
    },
    {
        "name": "buscar",
        "description": "Busca em tudo: registros de todas as coleções (com as anotações) e "
        "as notas do cofre. Aceita palavras soltas e ignora acentos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "texto": {"type": "string"},
                "tipo": {
                    "type": "string",
                    "enum": ["", "registro", "nota"],
                    "description": "Restringe a registros ou a notas. Vazio busca nos dois.",
                },
                "limite": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
            },
            "required": ["texto"],
        },
    },
    {
        "name": "listar",
        "description": "Lista registros de uma coleção, com filtros. Tarefas e reuniões "
        "saem pela data; o id de cada uma vem entre crases.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "colecao": _COLLECTION_ARG,
                "status": {"type": "string", "description": "Ex.: a_fazer, pendente, ativo."},
                "projeto": {"type": "string", "description": "Nome ou id do projeto."},
                "texto": {"type": "string", "description": "Parte do título."},
                "abertos": {
                    "type": "boolean",
                    "description": "Só o que não está concluído/pago/realizado.",
                },
                "limite": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30},
            },
            "required": ["colecao"],
        },
    },
    {
        "name": "ver",
        "description": "Todos os campos e as anotações de um registro.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "colecao": _COLLECTION_ARG,
                "registro": {"type": "string", "description": "Id ou título."},
            },
            "required": ["colecao", "registro"],
        },
    },
    {
        "name": "ver_nota",
        "description": "Texto de uma nota do cofre, pelo caminho (como aparece em `buscar`), "
        "e quais notas ligam para ela.",
        "inputSchema": {
            "type": "object",
            "properties": {"caminho": {"type": "string"}},
            "required": ["caminho"],
        },
    },
    {
        "name": "linha_do_tempo",
        "description": "O que mudou dia a dia (registros criados, status trocados, campos "
        "editados, sessões do Claude Code nas pastas dos projetos), de todo o sistema ou de "
        "um projeto. Bom para saber o que foi feito desde a última conversa.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "projeto": {"type": "string", "description": "Nome ou id. Vazio: tudo."},
                "dias": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7},
            },
        },
    },
    {
        "name": "notas_ligacoes",
        "description": "Como as notas do cofre se ligam: para uma pasta (a base de um "
        "projeto, como Projetos/Aurora) ou para o cofre todo, as notas de cada pasta, "
        "os links entre elas, as que ligam para fora e as soltas (sem nenhum link). Com "
        "`nota`, só as ligações daquela nota (para onde aponta e quem aponta para ela). "
        "Use para organizar: achar notas soltas, duplicadas ou na pasta errada.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pasta": {"type": "string", "description": "Pasta do cofre. Vazio: o cofre todo."},
                "nota": {"type": "string", "description": "Caminho ou título de uma nota."},
            },
        },
    },
    {
        "name": "projetos_conferir",
        "description": "Confere se cada projeto está inteiro: um projeto é uma coisa só, com "
        "a ficha na Gestão, a base de notas no cofre (Projetos/<nome>) e a pasta do código. "
        "Mostra o que falta, as pastas de código sem projeto, as pastas de notas sem ficha e "
        "as notas sobre o projeto que estão fora da base, com sugestões de como unir. Só "
        "confere: quem une é o usuário, pelos botões da aba Notas. Use quando o projeto da "
        "sessão parecer incompleto ou quando for organizar notas e memória.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

_FIELDS_ARG = {
    "type": "object",
    "additionalProperties": True,
    "description": "Campo → valor, pelo rótulo do campo. Opções e status pelo rótulo "
    "(“Em andamento”), datas em AAAA-MM-DD, hora em HH:MM, dinheiro em reais (1600 ou "
    "“1.600,00”), projeto e outras relações pelo nome ou id, etiquetas em lista. "
    "Ícone: deixe sem e o gestão escolhe pelo assunto do título; para outro, um nome da "
    "biblioteca Lucide ou uma palavra (reunião, contrato, site). Ícone já posto não muda. ",
}
_FIELDS_HELP = _FIELDS_ARG["description"]


def _refresh_collections() -> None:
    """As ferramentas dizem as coleções e os campos que existem agora: um pacote ligado no
    Marketplace traz listas novas. As definições dividem estes mesmos objetos."""
    known = COLLECTIONS.values()
    _COLLECTION_ARG["enum"] = [c.slug for c in known]
    _COLLECTION_ARG["description"] = "Coleção: " + ", ".join(f"{c.slug} ({c.label})" for c in known)
    fields = "; ".join(f"{c.slug}: {writes.field_names(c)}" for c in known)
    _FIELDS_ARG["description"] = f"{_FIELDS_HELP}Campos de cada coleção — {fields}." + "".join(
        f" Regras só de {c.slug}: {rule}" for c in known if (rule := packages.rules(c.slug))
    )


_refresh_collections()
_RECORD_ARG = {"type": "string", "description": "Id (como vem entre crases) ou título."}

TOOLS += [
    {
        "name": "pacotes",
        "description": "Pacotes do Marketplace: listas próprias que se somam ao gestão. Sem "
        "`chave`, lista todos e o estado de cada um; com ela, devolve o JSON do pacote, para "
        "ler ou partir dele. Com `guia: tela`, ensina a fazer um pacote com tela própria.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chave": {"type": "string"},
                "guia": {"type": "string", "enum": ["tela"]},
            },
        },
    },
    {
        "name": "pacote_propor",
        "description": "Monta um pacote: uma ou mais listas novas no gestão, com campos, "
        "visões e item no menu, para o usuário controlar algo que as coleções atuais não "
        "cobrem (conteúdo, estoque, viagens…), ou uma TELA PRÓPRIA ao vivo sobre os dados do "
        "gestão (painel, comparação, cronômetro): para tela, leia antes `pacotes` com "
        "`guia: tela`. Fica como proposta: só ele instala, no "
        "Marketplace. Antes, veja se uma coleção já resolve e olhe `pacotes`; comece com "
        "poucos campos. Para mudar um instalado, leia com `pacotes` e mande inteiro com a "
        "mesma chave, sem trocar a `chave` dos campos. " + packages.HOW_TO,
        "inputSchema": {
            "type": "object",
            "properties": {"pacote": {"type": "object", "additionalProperties": True}},
            "required": ["pacote"],
        },
    },
    {
        "name": "criar",
        "description": "Cria um registro: tarefa, lançamento, projeto, reunião, contato ou "
        "meta. Precisa de título. Antes, use `buscar` ou `listar` para não repetir o que já "
        "existe; tarefa, projeto, contato e meta com título igual a um vivo são recusados. "
        "Fica no histórico com o seu nome e devolve o número da mudança.",
        "inputSchema": {
            "type": "object",
            "properties": {"colecao": _COLLECTION_ARG, "campos": _FIELDS_ARG},
            "required": ["colecao", "campos"],
        },
    },
    {
        "name": "editar",
        "description": "Muda campos de um registro: só os enviados mudam. Serve para ligar "
        "uma reunião ao projeto, escrever a ata ou as anotações, trocar prazo, status ou "
        "responsável. Valor vazio limpa o campo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "colecao": _COLLECTION_ARG,
                "registro": _RECORD_ARG,
                "campos": _FIELDS_ARG,
            },
            "required": ["colecao", "registro", "campos"],
        },
    },
    {
        "name": "concluir",
        "description": "Conclui no sentido da coleção: tarefa concluída, lançamento pago, "
        "reunião realizada, projeto ou meta concluídos. Só quando o trabalho foi feito e "
        "conferido, ou quando o usuário mandou.",
        "inputSchema": {
            "type": "object",
            "properties": {"colecao": _COLLECTION_ARG, "registro": _RECORD_ARG},
            "required": ["colecao", "registro"],
        },
    },
    {
        "name": "reunioes_sem_ata",
        "description": "Reuniões com a transcrição do Meet guardada e ainda sem ata, da mais "
        "recente para trás. Leia a transcrição com `ver_nota` na página da reunião e grave "
        "com `reuniao_ata`.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "reuniao_ata",
        "description": "Grava a ata de uma reunião de uma vez: o resumo no campo Ata, a "
        "seção “Ata” no topo da página, a ligação com o projeto, as tarefas combinadas (já "
        "no projeto, citando a reunião) e as decisões no log do projeto. Leia antes a "
        "transcrição na página da reunião; escreva só o que foi dito. Só vira tarefa o que é "
        "da equipe (responsável do cadastro, ou sem responsável); compromisso de cliente ou "
        "parceiro vai com o nome dele em responsavel e fica na ata como “Aguardando de fora”. "
        "Não ponha o nome de quem faz no título. Chamar de novo troca a ata e não repete "
        "tarefa que já existe.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "reuniao": {"type": "string", "description": "Id ou título da reunião."},
                "resumo": {
                    "type": "string",
                    "description": "3 a 6 frases: assunto, conclusão e próximo passo.",
                },
                "decisoes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "O que foi de fato decidido, uma por item.",
                },
                "tarefas": {
                    "type": "array",
                    "description": "O que alguém se comprometeu a fazer.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "titulo": {"type": "string"},
                            "responsavel": {"type": "string"},
                            "prazo": {"type": "string", "description": "AAAA-MM-DD, se dito."},
                        },
                        "required": ["titulo"],
                    },
                },
                "pendencias": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "O que ficou em aberto ou não ficou claro.",
                },
                "projeto": {
                    "type": "string",
                    "description": "Projeto da reunião (nome ou id), se ela ainda não tem um.",
                },
            },
            "required": ["reuniao", "resumo"],
        },
    },
    {
        "name": "desfazer",
        "description": "Reverte uma mudança sua pelo número que `criar`, `editar` ou "
        "`concluir` devolveu: o registro criado vai para a lixeira, o editado volta ao que "
        "era. Só a última mudança do registro, e só as feitas por você.",
        "inputSchema": {
            "type": "object",
            "properties": {"seq": {"type": "integer", "description": "Número da mudança."}},
            "required": ["seq"],
        },
    },
]


# Nomes que os agentes escrevem no lugar do certo: cada um vale para o primeiro
# parâmetro da lista que a ferramenta tem e que ainda não veio.
_ALIASES = {
    "termo": ("texto", "nome"),
    "busca": ("texto", "nome"),
    "consulta": ("texto", "nome"),
    "query": ("texto", "nome"),
    "q": ("texto", "nome"),
    "text": ("texto",),
    "texto": ("nome",),
    "alvo": ("nome", "registro", "projeto"),
    "assunto": ("nome", "texto"),
    "projeto": ("nome",),
    "contato": ("nome",),
    "name": ("nome",),
    "nome": ("registro", "texto", "projeto"),
    "titulo": ("registro", "texto"),
    "id": ("registro", "nome", "reuniao"),
    "registro": ("nome", "reuniao"),
    "collection": ("colecao",),
    "tabela": ("colecao",),
    "fields": ("campos",),
    "dados": ("campos",),
    "limit": ("limite",),
    "days": ("dias",),
    "path": ("caminho",),
    "nota": ("caminho",),
}


def _fit(name: str, handler: Callable[..., str], args: dict[str, Any]) -> dict[str, Any]:
    """Acerta os argumentos antes de chamar: o apelido conhecido vira o nome certo, e o
    que a ferramenta não tem volta num erro que diz o que ela aceita (em vez do
    "unexpected keyword argument" do Python, que o agente não sabe consertar)."""
    wanted = inspect.signature(handler).parameters
    out = {key: value for key, value in args.items() if key in wanted}
    unknown = []
    for key, value in args.items():
        if key in wanted:
            continue
        target = next(
            (t for t in _ALIASES.get(key.lower(), ()) if t in wanted and t not in out), ""
        )
        if target:
            out[target] = value
        elif wanted:  # ferramenta sem argumento nenhum ignora o que veio a mais
            unknown.append(key)
    if unknown:
        accepted = ", ".join(wanted)
        raise knowledge.KnowledgeError(
            f"“{name}” não tem o argumento {', '.join(f'“{k}”' for k in unknown)}. "
            f"Argumentos: {accepted}."
        )
    missing = [
        key for key, param in wanted.items() if param.default is param.empty and key not in out
    ]
    if missing:
        raise knowledge.KnowledgeError(
            f"“{name}” precisa de {', '.join(f'“{k}”' for k in missing)}. "
            f"Argumentos: {', '.join(wanted)}."
        )
    return out


class Gestao:
    """As ferramentas, cada chamada com uma sessão nova do banco."""

    def __init__(
        self,
        settings: Settings | None = None,
        index_path: Path | None = None,
        db: Database | None = None,
    ) -> None:
        self.settings = settings or Settings()
        # Dentro do app (o conector), o banco é o mesmo do app; sozinho, abre o próprio.
        self.db = db or Database(self.settings.database_url)
        self.vault = Vault(self.settings.vault_dir)
        brand.configure(Path(self.settings.vault_dir).parent, self.settings.workspace_name)
        # O logo das marcas, para o ícone automático não cobrir "Notion - plano anual".
        logos.from_disk(Path(self.settings.media_dir) / "logos" / "svgl.json")
        self.index_path = index_path or PROJECT_ROOT / "data" / "indice.db"
        # Quem grava: o CLI que se apresentar no `initialize`, ou GESTAO_AUTOR.
        self.author = os.environ.get("GESTAO_AUTOR", "").strip() or "agente"
        self.connector = False  # verdadeiro quando o pedido vem de fora do PC
        self._columns_ready = False
        # Dentro do app as chamadas chegam em threads diferentes ao mesmo tempo: cada
        # uma enxerga só a própria sessão do banco.
        self._local = threading.local()
        self.handlers: dict[str, Callable[..., str]] = {
            "criar": self.criar,
            "editar": self.editar,
            "concluir": self.concluir,
            "desfazer": self.desfazer,
            "reunioes_sem_ata": self.reunioes_sem_ata,
            "reuniao_ata": self.reuniao_ata,
            "briefing": self.briefing,
            "panorama": self.panorama,
            "contexto": self.contexto,
            "buscar": self.buscar,
            "listar": self.listar,
            "ver": self.ver,
            "ver_nota": self.ver_nota,
            "linha_do_tempo": self.linha_do_tempo,
            "notas_ligacoes": self.notas_ligacoes,
            "projetos_conferir": self.projetos_conferir,
            "pacotes": self.pacotes,
            "pacote_propor": self.pacote_propor,
        }

    def call(self, name: str, args: dict[str, Any]) -> str:
        if name == "plano":
            return plan_ack(args)
        if name in session_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return session_tools.call(name, args, self.settings.port, state)
        answer = self._call(name, args)
        # Carona da mesa: notas novas do outro agente e recados do usuário vão junto do
        # resultado de qualquer ferramenta da Gestão (o Antigravity não tem hook).
        news = session_tools.board_news(
            self.settings.port, Path(self.settings.vault_dir) / ".gestao"
        )
        return f"{answer}\n\n---\n{news}" if news else answer

    def _call(self, name: str, args: dict[str, Any]) -> str:
        if name in browser_tools.NAMES:  # não usa o banco: fala com o app aberto
            state = Path(self.settings.vault_dir) / ".gestao"
            return browser_tools.call(name, args, self.settings.port, state)
        if name in desktop_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return desktop_tools.call(name, args, self.settings.port, state)
        if name in preview_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return preview_tools.call(name, args, self.settings.port, state)
        if name in panel_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return panel_tools.call(name, args, self.settings.port, state)
        if name in action_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return action_tools.call(
                name, args, self.settings.port, state, self.author, self.connector
            )
        if name in whatsapp_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return whatsapp_tools.call(name, args, self.settings.port, state)
        if name in project_tools.NAMES:
            state = Path(self.settings.vault_dir) / ".gestao"
            return project_tools.call(name, args, self.settings.port, state)
        handler = self.handlers.get(name)
        if handler is None:
            raise knowledge.KnowledgeError(f"Ferramenta “{name}” não existe.")
        self._ready()  # a leitura do log também precisa da coluna do autor
        with self.db.session() as session:
            catalog.reload(session)  # rótulos de responsáveis, categorias, etiquetas
            packages.load(session)  # um pacote pode ter entrado ou saído desde a última
            self.session = session
            return handler(**_fit(name, handler, args))

    @property
    def session(self) -> Session:
        return self._local.session

    @session.setter
    def session(self, value: Session) -> None:
        self._local.session = value

    def load_packages(self) -> None:
        """As listas dos pacotes, antes de dizer que ferramentas e coleções existem."""
        try:
            self._ready()
            with self.db.session() as session:
                packages.load(session)
        except Exception:  # noqa: BLE001 — sem os pacotes, o resto continua funcionando
            traceback.print_exc(file=sys.stderr)
        _refresh_collections()

    def warm(self) -> None:
        try:
            self._ready()
            with self.db.session() as session:
                catalog.reload(session)
                packages.load(session)
                knowledge.Index(self.index_path, session, self.vault).refresh()
        except Exception:  # noqa: BLE001 — só um adiantamento: a ferramenta refaz se precisar
            traceback.print_exc(file=sys.stderr)

    def _index(self) -> knowledge.Index:
        return knowledge.Index(self.index_path, self.session, self.vault)

    def notas_ligacoes(self, pasta: str = "", nota: str = "") -> str:
        from gestao.services import note_links

        return note_links.describe(self.vault, pasta, nota)

    def projetos_conferir(self) -> str:
        from gestao.services import project_unity

        report = project_unity.check(self.session, self.vault)
        return project_unity.summary(report) or "Nenhum projeto cadastrado."

    def briefing(self) -> str:
        from gestao.services import briefing

        return briefing.text(briefing.build(self.session, self.vault, date.today()))

    def panorama(self) -> str:
        return knowledge.overview_text(self.session, date.today())

    def contexto(self, nome: str) -> str:
        return knowledge.context_text(self.session, self._index(), nome, date.today())

    def buscar(self, texto: str, tipo: str = "", limite: int = 15) -> str:
        return knowledge.search_text(self._index(), texto, kind=tipo, limit=limite)

    def listar(
        self,
        colecao: str,
        status: str = "",
        projeto: str = "",
        texto: str = "",
        abertos: bool = False,
        limite: int = 30,
    ) -> str:
        collection = knowledge.collection_of(colecao)
        text = knowledge.list_text(
            self.session,
            collection,
            status=status,
            project=projeto,
            text=texto,
            open_only=abertos,
            limit=limite,
        )
        rule = packages.rules(collection.slug)
        return f"{text}\n\nRegras desta lista, do pacote dela: {rule}" if rule else text

    def ver(self, colecao: str, registro: str) -> str:
        collection = knowledge.collection_of(colecao)
        record = knowledge.find_record(self.session, collection, registro)
        text = knowledge.describe(collection, record)
        page = record_pages.page_body(self.vault, collection.slug, record.id)
        if page and page[1]:
            text += f"\n\n#### Página (`{page[0]}`)\n\n{page[1]}"
        return text

    def ver_nota(self, caminho: str) -> str:
        try:
            text = self.vault.read(caminho)
        except VaultError as error:
            # Página da base que mora junto do código de um projeto (só leitura).
            if found := project_kb.read(self.session, caminho):
                return f"# {caminho}\n(base do código de {found[0]})\n\n{found[1]}"
            raise knowledge.KnowledgeError(str(error)) from error
        path = self.vault.relative(self.vault.resolve(caminho))
        links = ", ".join(self._index().backlinks(path)) or "nenhuma"
        return f"# {path}\n\n{text}\n\n---\nNotas que ligam para esta: {links}"

    # -- escrita -------------------------------------------------------------------

    def pacotes(self, chave: str = "", guia: str = "") -> str:
        if guia:
            return packages.PAGE_HOW_TO
        if chave:
            spec = packages.get(self.session, chave)
            page = spec.get("pagina") or {}
            if page.get("completa") and len(page["html"]) > 300_000:  # não cabe na conversa
                spec = {**spec, "pagina": {**page, "html": "(grande demais para mostrar)"}}
            return json.dumps(spec, ensure_ascii=False, indent=2)
        rows = []
        for item in packages.listing(self.session):
            spec = item["spec"]
            state = (
                "à espera do sim no Marketplace"
                if item["waiting"]
                else ("ligado" if item["on"] else "desligado")
                if item["installed"]
                else "pronto para instalar"
            )
            lists = ", ".join(x["chave"] for x in spec["listas"])
            page = " Tem tela própria." if "pagina" in spec else ""
            rows.append(
                f"- {spec['nome']} (`{item['key']}`), {state}. Listas: {lists or 'nenhuma'}.{page}"
            )
        return "\n".join(rows) or "Nenhum pacote."

    def pacote_propor(self, pacote: Any) -> str:
        if isinstance(pacote, str):  # alguns modelos mandam o objeto como texto
            pacote = json.loads(pacote)
        spec = packages.propose(self.session, pacote, self.author)
        return (
            f"Proposta do pacote {spec['nome']} guardada, ainda NÃO instalada. Diga ao usuário "
            "para abrir o [Marketplace](/marketplace), ver o que ela traz e clicar em "
            "Instalar: só ele instala. Depois disso as listas aceitam `criar` e `listar`. "
            "Para corrigir, proponha de novo com a mesma chave."
        )

    def _ready(self) -> None:
        """O app pode estar fechado ou rodando uma versão anterior: a coluna do autor
        entra aqui, antes da primeira gravação."""
        if not self._columns_ready:
            self.db.ensure_columns()
            self._columns_ready = True

    def _written(self, verb: str, collection, result) -> str:
        record, seq, notice = result
        text = (
            f"{verb} por {writes.author_label(self.author)}. Mudança nº {seq} "
            f"(`desfazer` com seq {seq} volta atrás).\n\n{knowledge.describe(collection, record)}"
        )
        field = collection.icon_field
        icon = getattr(record, field, None) if field else None
        if icon and not str(icon).startswith("/media/"):
            text += f"\nÍcone: {icon}"
        return f"{text}\n\nAviso: {notice}" if notice else text

    def criar(self, colecao: str, campos: dict[str, Any]) -> str:
        self._ready()
        collection = knowledge.collection_of(colecao)
        return self._written(
            "Criado",
            collection,
            writes.create(self.session, self.vault, collection, campos, self.author),
        )

    def editar(self, colecao: str, registro: str, campos: dict[str, Any]) -> str:
        self._ready()
        collection = knowledge.collection_of(colecao)
        return self._written(
            "Editado",
            collection,
            writes.update(self.session, self.vault, collection, registro, campos, self.author),
        )

    def concluir(self, colecao: str, registro: str) -> str:
        self._ready()
        collection = knowledge.collection_of(colecao)
        return self._written(
            "Concluído",
            collection,
            writes.finish(self.session, self.vault, collection, registro, self.author),
        )

    def desfazer(self, seq: int) -> str:
        self._ready()
        return writes.undo(self.session, self.vault, int(seq), self.author, own_only=True)

    def reunioes_sem_ata(self) -> str:
        from gestao.services import minutes

        found = minutes.pending(self.session, self.vault)
        if not found:
            return "Nenhuma reunião com transcrição está sem ata."
        lines = [f"Reuniões com transcrição e sem ata ({len(found)}):"]
        for meeting in found:
            lines.append(
                f"- {meeting.title} · {minutes.when(meeting)} · "
                f"{minutes.project_name(self.session, meeting) or 'sem projeto'} "
                f"(`reunioes:{meeting.id}`)"
            )
        return "\n".join(lines)

    def reuniao_ata(
        self,
        reuniao: str,
        resumo: str,
        decisoes: list[str] | None = None,
        tarefas: list[dict[str, Any]] | None = None,
        pendencias: list[str] | None = None,
        projeto: str = "",
    ) -> str:
        from gestao.services import minutes

        self._ready()
        data = {
            "resumo": resumo,
            "decisoes": decisoes or [],
            "tarefas": tarefas or [],
            "pendencias": pendencias or [],
            "projeto": projeto,
        }
        meeting = minutes.find(self.session, reuniao)
        result = minutes.apply(self.session, self.vault, meeting, data, self.author)
        seqs = ", ".join(str(seq) for seq in result["seqs"])
        return (
            f"{minutes.report(result)} Página: {result['path']}. Mudanças nº {seqs} "
            "(`desfazer` reverte uma a uma, da última para a primeira)."
        )

    def linha_do_tempo(self, projeto: str = "", dias: int = 7) -> str:
        from datetime import timedelta

        from gestao.services import timeline

        project_id = None
        if projeto:
            project_id = knowledge.find_record(self.session, COLLECTIONS["projetos"], projeto).id
        today = date.today()
        start = today - timedelta(days=max(min(dias, 90), 1) - 1)
        return timeline.text(self.session, start, today, project_id)


# -- protocolo -------------------------------------------------------------------


# A lista de tarefas do turno, para quem não tem uma própria (o Claude Code tem o
# TodoWrite). O app lê a chamada no caminho do agente e a mostra embaixo da resposta;
# aqui só se confirma.
PLAN_TOOL: dict[str, Any] = {
    "name": "plano",
    "description": "Mostra ao usuário a lista de etapas deste pedido, embaixo da sua resposta, "
    "e o quanto já foi feito. Chame no começo de um pedido com várias etapas, com a lista "
    "inteira, e de novo a cada etapa que muda de estado (sempre a lista inteira): uma em "
    "andamento por vez. Não use para pedido de um passo só.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "itens": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "texto": {"type": "string", "description": "A etapa, curta."},
                        "estado": {"type": "string", "enum": ["pendente", "andamento", "feito"]},
                    },
                    "required": ["texto", "estado"],
                },
            }
        },
        "required": ["itens"],
    },
}


def plan_ack(args: dict[str, Any]) -> str:
    items = args.get("itens")
    if not isinstance(items, list) or not items:
        raise ValueError("Mande a lista inteira em `itens`, cada um com texto e estado.")
    done = sum(1 for i in items if isinstance(i, dict) and i.get("estado") == "feito")
    return f"Lista atualizada: {done} de {len(items)} feitas. O usuário a vê embaixo da resposta."


def all_tools() -> list[dict[str, Any]]:
    """Todas as ferramentas que este servidor oferece."""
    return (
        TOOLS
        + [PLAN_TOOL]
        + browser_tools.TOOLS
        + desktop_tools.TOOLS
        + session_tools.TOOLS
        + preview_tools.TOOLS
        + project_tools.TOOLS
        + whatsapp_tools.TOOLS
        + action_tools.TOOLS
        + panel_tools.TOOLS
    )


def handle(gestao: Gestao, message: dict[str, Any]) -> dict[str, Any] | None:
    method, msg_id = message.get("method"), message.get("id")
    if msg_id is None:  # notificação: não tem resposta
        return None

    def ok(result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method == "initialize":
        gestao.load_packages()
        params = message.get("params") or {}
        asked = params.get("protocolVersion") or PROTOCOL
        if not os.environ.get("GESTAO_AUTOR", "").strip():
            gestao.author = writes.author_of(params.get("clientInfo"))
        return ok(
            {
                "protocolVersion": asked,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "gestao", "title": "Tzolkin Gestão", "version": __version__},
                "instructions": INSTRUCTIONS + packages.instructions(),
            }
        )
    if method == "ping":
        return ok({})
    if method == "tools/list":
        gestao.load_packages()
        return ok({"tools": all_tools()})
    if method == "tools/call":
        params = message.get("params") or {}
        name, args = params.get("name", ""), params.get("arguments") or {}
        try:
            text, error = gestao.call(name, args), False
        except (knowledge.KnowledgeError, TypeError, ValueError) as exc:
            text, error = str(exc), True
        except Exception:  # noqa: BLE001 — o agente recebe o erro em vez de travar
            traceback.print_exc(file=sys.stderr)
            text, error = "Erro interno da Gestão; detalhes no log do servidor MCP.", True
        content = [{"type": "text", "text": text}]
        if name in desktop_tools.NAMES and not error:
            content += desktop_tools.pictures(text)
        return ok({"content": content, "isError": error})
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Método não suportado: {method}"},
    }


def main() -> None:
    stdin = open(sys.stdin.fileno(), encoding="utf-8", closefd=False)  # noqa: SIM115
    stdout = open(sys.stdout.fileno(), "w", encoding="utf-8", newline="\n", closefd=False)  # noqa: SIM115
    gestao = Gestao()
    # O índice é posto em dia em segundo plano enquanto o agente ainda está começando:
    # a primeira busca não paga essa conferência.
    threading.Thread(target=gestao.warm, daemon=True).start()
    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "JSON inválido."},
            }
        else:
            reply = handle(gestao, message)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    main()
