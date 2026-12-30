"""Índice, contexto e servidor MCP: o que os agentes enxergam da empresa."""

from datetime import date, timedelta

import pytest

from gestao.config import Settings
from gestao.db import Database
from gestao.domain.collections import COLLECTIONS
from gestao.mcp_server import TOOLS, Gestao, handle
from gestao.services import (
    action_tools,
    browser_tools,
    catalog,
    desktop_tools,
    panel_tools,
    preview_tools,
    project_tools,
    session_tools,
    whatsapp_tools,
)
from gestao.services.records import RecordService


@pytest.fixture
def gestao(tmp_path) -> Gestao:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    db = Database(settings.database_url)
    db.create_schema()
    today = date.today()
    with db.session() as session:
        catalog.ensure(session)
        records = RecordService(session)
        project = records.create(
            COLLECTIONS["projetos"],
            {
                "name": "Aurora",
                "client": "Carol",
                "status": "ativo",
                "contract_value_cents": 400000,
            },
        )
        records.create(
            COLLECTIONS["tarefas"],
            {
                "title": "Finalizar CRM",
                "status": "a_fazer",
                "due_on": today.isoformat(),
                "project_id": project.id,
                "notes": "Falta a tela de funil e a integração com o HubSpot.",
            },
        )
        records.create(
            COLLECTIONS["tarefas"],
            {
                "title": "Revisar contrato",
                "status": "a_fazer",
                "due_on": (today - timedelta(days=2)).isoformat(),
            },
        )
        records.create(
            COLLECTIONS["contatos"],
            {"name": "Carol Melo", "role": "Cliente", "project_ids": [project.id]},
        )
        session.commit()
    vault = tmp_path / "cofre"
    vault.mkdir()
    (vault / "Ideias.md").write_text("Proposta de funil para a Aurora com IA.", encoding="utf-8")
    return Gestao(settings, index_path=tmp_path / "indice.db")


def call(gestao: Gestao, name: str, **args) -> dict:
    reply = handle(
        gestao,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
    )
    return reply["result"]


def text(gestao: Gestao, name: str, **args) -> str:
    result = call(gestao, name, **args)
    assert not result["isError"], result
    return result["content"][0]["text"]


def test_handshake_and_tool_list(gestao):
    init = handle(
        gestao,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
    )
    assert init["result"]["serverInfo"]["name"] == "gestao"
    assert "tools" in init["result"]["capabilities"]
    assert handle(gestao, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = {
        t["name"]
        for t in handle(gestao, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"][
            "tools"
        ]
    }
    assert (
        names
        == {t["name"] for t in TOOLS}
        | {"plano"}
        | browser_tools.NAMES
        | desktop_tools.NAMES
        | session_tools.NAMES
        | preview_tools.NAMES
        | project_tools.NAMES
        | whatsapp_tools.NAMES
        | action_tools.NAMES
        | panel_tools.NAMES
        == {
            "painel_mostrar",
            "painel_marcar",
            "painel_focar",
            "painel_limpar",
            "painel_ler",
            "painel_desenhar",
            "painel_acrescentar",
            "painel_imagem",
            "painel_video",
            "painel_camera",
            "painel_abrir",
            "painel_documento",
            "acoes",
            "agir",
            "redes_ler",
            "pacotes",
            "pacote_propor",
            "panorama",
            "briefing",
            "contexto",
            "buscar",
            "listar",
            "ver",
            "ver_nota",
            "linha_do_tempo",
            "projetos_conferir",
            "criar",
            "editar",
            "concluir",
            "desfazer",
            "reunioes_sem_ata",
            "reuniao_ata",
            "plano",
        }
        | {
            f"navegador_{n}"
            for n in "abas abrir ir ler clicar digitar tecla rolar captura fechar".split()  # noqa: SIM905
        }
        | {
            f"computador_{n}"
            for n in [
                "apontar",
                "passos",
                "captura",
                "gravar",
                "gravacao",
                "janelas",
                "focar",
                "abrir",
                "clicar",
                "mover",
                "rolar",
                "digitar",
                "tecla",
            ]  # noqa: SIM905
        }
        | {f"sessao_{n}" for n in ("abrir", "listar", "ver", "mensagem", "parar")}
        | {"discussao_pedir", "claude_pedir", "projeto_escolher", "notas_ligacoes"}
        | {"whatsapp_conversas", "whatsapp_ler", "whatsapp_responder", "avisar_celular"}
        | {"mesa_escrever", "mesa_ler"}
        | {f"preview_{n}" for n in ("iniciar", "abrir", "captura", "logs", "listar", "parar")}
    )
    unknown = handle(gestao, {"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
    assert unknown["error"]["code"] == -32601


def test_search_finds_records_notes_and_annotations_without_accents(gestao):
    found = text(gestao, "buscar", texto="hubspot")
    assert "Finalizar CRM" in found  # achou pela anotação da tarefa
    assert "Ideias" in text(gestao, "buscar", texto="funil", tipo="nota")
    assert "Nada encontrado" in text(gestao, "buscar", texto="inexistentexyz")


def test_context_of_project_and_contact(gestao):
    project = text(gestao, "contexto", nome="aurora")
    assert "# Contexto: Aurora" in project
    assert "Finalizar CRM" in project and "Carol Melo" in project
    assert "## Financeiro" in project and "Contratado" in project
    assert "Ideias" in project  # nota que cita o projeto
    contact = text(gestao, "contexto", nome="Carol Melo")
    assert "Aurora" in contact


def test_overview_groups_tasks_by_deadline(gestao):
    overview = text(gestao, "panorama")
    late = overview.split("Atrasadas")[1].split("##")[0]
    assert "Revisar contrato" in late
    assert "Finalizar CRM" in overview.split("Para hoje")[1].split("##")[0]


def test_list_and_view(gestao):
    listed = text(gestao, "listar", colecao="tarefas", projeto="Aurora", abertos=True)
    assert "Finalizar CRM" in listed and "Revisar contrato" not in listed
    detail = text(gestao, "ver", colecao="tarefas", registro="Finalizar CRM")
    assert "HubSpot" in detail and "id `" in detail


def test_errors_come_back_as_tool_errors(gestao):
    assert call(gestao, "ver", colecao="tarefas", registro="nada disso")["isError"]
    assert call(gestao, "listar", colecao="inexistente")["isError"]
    assert call(gestao, "ver_nota", caminho="../fora")["isError"]
    assert "Proposta de funil" in text(gestao, "ver_nota", caminho="Ideias")


def test_index_updates_only_what_changed(gestao):
    vault = gestao.vault
    vault.write("Notas/Alfa.md", "fala de girassol e [[Beta]]")
    vault.write("Notas/Beta.md", "nota beta")
    assert "Alfa" in gestao.call("buscar", {"texto": "girassol"})

    with gestao.db.session() as session:
        gestao.session = session
        index = gestao._index()  # noqa: SLF001
        assert index.refresh() is False  # nada mudou: nem relê

        vault.write("Notas/Alfa.md", "agora fala de orquidea")
        assert index.refresh() is True
        assert index.search("orquidea") and not index.search("girassol")
        assert index.backlinks("Notas/Beta.md") == []  # o link saiu da Alfa

        (vault.root / "Notas" / "Alfa.md").unlink()
        index.refresh()
        assert not index.search("orquidea")  # a nota apagada sai do índice

    vault.write("Notas/Gama.md", "ver [[Beta]]")
    assert "Gama" in gestao.call("ver_nota", {"caminho": "Notas/Beta"})


def test_tools_accept_the_argument_names_agents_guess(gestao):
    assert "Finalizar CRM" in text(gestao, "buscar", termo="Finalizar CRM")
    assert "Aurora" in text(gestao, "contexto", alvo="Aurora")
    assert "Aurora" in text(gestao, "contexto", projeto="Aurora")
    assert not call(gestao, "panorama", limite=5)["isError"]  # sem argumentos: ignora o resto
    wrong = call(gestao, "buscar", texto="crm", ordem="data")
    assert wrong["isError"] and "Argumentos: texto, tipo, limite" in wrong["content"][0]["text"]
    missing = call(gestao, "ver", colecao="tarefas")
    assert missing["isError"] and "precisa de “registro”" in missing["content"][0]["text"]


def test_title_is_the_name_field_of_any_collection_even_quoted(gestao):
    made = text(gestao, "criar", colecao="tarefas", campos={"'Título'": "Ligar para o banco"})
    assert "Ligar para o banco" in made
    assert "Ligar para o banco" in text(gestao, "listar", colecao="tarefas", texto="banco")


def test_context_shows_changes_in_local_time():
    from datetime import UTC, datetime

    from gestao.services import knowledge

    stored = datetime(2026, 12, 21, 14, 26)  # como o SQLite devolve: UTC, sem fuso
    assert knowledge._local(stored) == datetime(2026, 12, 21, 14, 26, tzinfo=UTC)
