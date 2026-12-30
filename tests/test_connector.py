"""Conector remoto: lista fixa de ferramentas, gravação desligada por padrão e a marca
que só o túnel põe (docs/conector-remoto.md, etapa 1)."""

import base64
import json

import httpx
import pytest
from sqlalchemy import select

from gestao.config import Settings
from gestao.db import Database
from gestao.domain.collections import COLLECTIONS
from gestao.mcp_server import TOOLS, all_tools
from gestao.models import Change
from gestao.services import catalog, connector, remote_control
from gestao.services.records import RecordService
from gestao.services.timeline import author_label

# -- a lista fixa --------------------------------------------------------------------


def test_toda_ferramenta_da_lista_existe_no_mcp():
    names = {tool["name"] for tool in all_tools()}
    assert names >= connector.READ_TOOLS | connector.WRITE_TOOLS


def test_nada_que_mexe_no_pc_entra_na_lista():
    allowed = connector.READ_TOOLS | connector.WRITE_TOOLS
    local_only = {tool["name"] for tool in all_tools()} - {tool["name"] for tool in TOOLS}
    # Estas têm a permissão do dono por ação ou por conversa.
    local_only -= {"acoes", "agir", "redes_ler", "whatsapp_conversas", "whatsapp_ler"}
    assert local_only, "as ferramentas de navegador, computador e sessões sumiram?"
    assert not allowed & local_only
    for name in allowed:
        assert not name.startswith(("navegador", "computador", "sessao", "preview", "mesa"))


def test_so_leitura_lista_so_as_de_leitura():
    assert {t["name"] for t in connector.tools(write=False)} == connector.READ_TOOLS
    with_write = {t["name"] for t in connector.tools(write=True)}
    assert with_write == connector.READ_TOOLS | connector.WRITE_TOOLS


def test_nome_do_cliente_vira_autor_limpo_e_separado_do_claude_local():
    assert connector.author("duet") == "conector-duet"
    assert connector.author("Claude.ai!") == "conector-claudeai"
    assert connector.author("") == "conector-desconhecido"
    assert connector.author("x" * 90) == "conector-" + "x" * 40
    assert author_label("conector-duet") == "Duet (conector)"
    assert author_label("claude") == "Claude"


# -- o servidor do conector ------------------------------------------------------------


@pytest.fixture
def server(tmp_path) -> connector.Server:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}",
        vault_dir=tmp_path / "cofre",
        _env_file=None,
    )
    db = Database(settings.database_url)
    db.create_schema()
    with db.session() as session:
        catalog.ensure(session)
        RecordService(session).create(
            COLLECTIONS["projetos"], {"name": "Aurora", "status": "ativo"}
        )
        session.commit()
    (tmp_path / "cofre").mkdir()
    return connector.Server(settings, db)


def call(server, name, write=False, client="duet", **args):
    reply = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
        client,
        write,
    )
    result = reply["result"]
    return result["content"][0]["text"], result["isError"]


def changes(server) -> list[Change]:
    with server.db.session() as session:
        return list(session.scalars(select(Change).where(Change.author.like("conector-%"))))


def test_initialize_avisa_que_e_so_leitura(server):
    reply = server.handle({"id": 0, "method": "initialize", "params": {}}, "duet", False)
    info = reply["result"]
    assert info["serverInfo"]["name"] == "gestao"
    assert "só de leitura" in info["instructions"]
    assert "navegador" not in info["instructions"]


def test_leitura_funciona(server):
    text, error = call(server, "contexto", nome="Aurora")
    assert not error and "Aurora" in text


def test_ferramenta_de_fora_da_lista_e_recusada(server):
    for name in ("computador_captura", "navegador_abrir", "sessao_abrir", "mesa_ler", "nada"):
        text, error = call(server, name)
        assert error and "não está disponível" in text


def test_gravacao_desligada_e_recusada_sem_gravar_nada(server):
    text, error = call(server, "criar", colecao="tarefas", campos={"Tarefa": "Não devia existir"})
    assert error and "só de leitura" in text
    assert changes(server) == []


def test_gravacao_ligada_grava_com_o_autor_do_conector(server):
    text, error = call(
        server, "criar", write=True, colecao="tarefas", campos={"Tarefa": "Ligar para a Carol"}
    )
    assert not error, text
    assert "Duet (conector)" in text
    [change] = changes(server)
    assert change.author == "conector-duet"


def test_argumentos_que_nao_sao_objeto_dao_erro(server):
    reply = server.handle(
        {"id": 2, "method": "tools/call", "params": {"name": "panorama", "arguments": [1]}},
        "duet",
        False,
    )
    assert reply["result"]["isError"]


def test_notificacao_nao_tem_resposta_e_metodo_desconhecido_da_erro(server):
    assert server.handle({"method": "notifications/initialized"}, "duet", False) is None
    reply = server.handle({"id": 3, "method": "resources/list"}, "duet", False)
    assert reply["error"]["code"] == -32601


# -- a rota /api/mcp -------------------------------------------------------------------

LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def marked(scope="leitura", client="duet"):
    return dict(connector.mark_headers({"cliente": client, "escopo": scope}))


def test_rota_recusa_pedido_sem_a_marca(client):
    assert client.post("/api/mcp", json=LIST).status_code == 403
    forged = {connector.MARK: "chute", connector.CLIENT: "duet"}
    assert client.post("/api/mcp", json=LIST, headers=forged).status_code == 403


def test_rota_com_a_marca_responde(client):
    response = client.post("/api/mcp", json=LIST, headers=marked())
    assert response.status_code == 200
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert names == connector.READ_TOOLS


def test_escopo_de_gravacao_sem_a_chave_do_pc_continua_so_leitura(client):
    response = client.post("/api/mcp", json=LIST, headers=marked(scope="gravacao"))
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert names == connector.READ_TOOLS


def test_chave_do_pc_ligada_sem_escopo_de_gravacao_continua_so_leitura(client):
    client.app.state.settings.connector_write = True
    response = client.post("/api/mcp", json=LIST, headers=marked(scope="leitura"))
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert names == connector.READ_TOOLS
    response = client.post("/api/mcp", json=LIST, headers=marked(scope="gravacao"))
    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    assert names == connector.READ_TOOLS | connector.WRITE_TOOLS


def test_rota_notificacao_json_ruim_e_get(client):
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert client.post("/api/mcp", json=note, headers=marked()).status_code == 202
    bad = client.post(
        "/api/mcp", content=b"{", headers={**marked(), "content-type": "application/json"}
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == -32700
    batch = client.post("/api/mcp", json=[LIST], headers=marked())
    assert batch.status_code == 400
    assert client.get("/api/mcp").status_code == 405


# -- o túnel ---------------------------------------------------------------------------


def relay(job):
    seen, parts = {}, []

    def app(request):
        seen["path"] = request.url.path
        seen["headers"] = request.headers
        return httpx.Response(200, json={"ok": True})

    def send(data, head, done):
        parts.append((data, head, done))
        return True

    with httpx.Client(transport=httpx.MockTransport(app)) as local:
        remote_control.answer(job, local, 8400, send)
    return seen, parts


def job(path="/api/mcp", method="POST", headers=(), **extra):
    body = base64.b64encode(json.dumps(LIST).encode()).decode()
    return {
        "id": "j",
        "method": method,
        "path": path,
        "headers": list(headers),
        "body": body,
        **extra,
    }


def test_tunel_marca_o_pedido_do_conector():
    seen, _ = relay(job(conector={"cliente": "Duet", "escopo": "gravacao"}))
    assert connector.is_marked(seen["headers"][connector.MARK])
    assert seen["headers"][connector.CLIENT] == "duet"
    assert seen["headers"][connector.SCOPE] == "gravacao"


def test_tunel_escopo_desconhecido_vira_leitura():
    seen, _ = relay(job(conector={"cliente": "duet", "escopo": "tudo"}))
    assert seen["headers"][connector.SCOPE] == "leitura"


def test_tunel_nao_deixa_o_conector_sair_da_rota_do_mcp():
    for path, method in (
        ("/api/c/tarefas", "POST"),
        ("/api/mcp", "GET"),
        ("/api/mcp?x=1", "POST"),
        ("/", "GET"),
    ):
        seen, parts = relay(job(path=path, method=method, conector={"cliente": "duet"}))
        assert seen == {}, path
        assert parts[0][1]["status"] == 403


def test_tunel_apaga_marca_que_vem_de_fora():
    forged = [
        [connector.MARK, "chute"],
        [connector.SCOPE, "gravacao"],
        ["X-Gestao-Conector-Cliente", "x"],
    ]
    seen, _ = relay(job(headers=forged))
    assert not any(connector.is_mark_header(name) for name in seen["headers"])


def test_aparelho_comum_chega_a_rota_sem_marca():
    seen, _ = relay(job())
    assert seen["path"] == "/api/mcp"
    assert connector.MARK not in seen["headers"]
