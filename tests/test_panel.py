import pytest

from gestao.services import panel_tools
from gestao.services.panel import Panel


def test_the_agent_builds_marks_and_reads_the_board():
    board = Panel()
    snap = board.show(
        "Lançamento",
        [
            {"id": "a", "titulo": "Briefing", "texto": "t", "icone": "file-text"},
            {
                "id": "b",
                "titulo": "Custo",
                "visual": {"tipo": "numero", "valor": "R$ 12 mil"},
            },
        ],
    )
    assert snap["versao"] == 1 and [b["id"] for b in snap["caixas"]] == ["a", "b"]
    assert snap["ligacoes"] == []  # cartões soltos não ganham setas sozinhos
    assert snap["caixas"][1]["visual"]["tipo"] == "numero"
    snap = board.mark("a", "fazendo", "lendo o briefing")
    assert snap["marcas"]["a"] == {"estado": "fazendo", "nota": "lendo o briefing"}
    snap = board.show("", [{"id": "c", "titulo": "Entrega"}], [["a", "c"]], acrescentar=True)
    assert [b["id"] for b in snap["caixas"]] == ["a", "b", "c"]
    assert snap["marcas"]["a"]["estado"] == "fazendo" and snap["titulo"] == "Lançamento"
    assert board.focus("b")["foco"] == "b"
    with pytest.raises(ValueError):
        board.mark("zz", "feito")
    with pytest.raises(ValueError):
        board.show("x", [{"id": "q"}])


def test_what_the_user_does_reaches_the_agent_once():
    board = Panel()
    board.show("t", [{"id": "a", "titulo": "A"}, {"id": "b", "titulo": "B"}], [["a", "b"]])
    board.event("abriu", "a", "A")
    board.event("descartou", "b", "B")
    first = board.read()
    assert [e["tipo"] for e in first["eventos"]] == ["abriu", "descartou"]
    assert [b["id"] for b in first["caixas"]] == ["a"] and first["ligacoes"] == []
    assert board.read()["eventos"] == []
    board.event("limpou")
    assert board.read()["caixas"] == []


def test_the_tools_reach_the_app_and_the_wallpaper_follows(client):
    from gestao.api import panel as api

    client.app.dependency_overrides[api.agent_only] = lambda: None
    body = {
        "action": "show",
        "params": {
            "titulo": "Plano",
            "caixas": [{"id": "a", "titulo": "Passo", "icone": "rocket"}],
        },
    }
    answer = client.post("/api/panel/call", json=body).json()
    assert answer["ok"] and answer["data"]["versao"] == 1
    seen = client.get("/api/atom/painel").json()
    assert seen["caixas"][0]["svg"]  # o desenho do ícone vai junto
    assert client.get("/api/atom/painel?versao=1").json() == {"versao": 1, "igual": True}
    client.post("/api/atom/painel/evento", json={"tipo": "abriu", "caixa": "a", "titulo": "Passo"})
    read = client.post("/api/panel/call", json={"action": "read", "params": {}}).json()
    assert read["data"]["eventos"][0]["tipo"] == "abriu"
    assert "usuário abriu 'Passo'" in panel_tools._text(read["data"])
    assert client.post("/api/panel/call", json={"action": "nada"}).json()["ok"] is False
    client.app.dependency_overrides.clear()


def test_the_painel_tools_are_offered_to_the_agents():
    from gestao.mcp_server import all_tools

    names = {t["name"] for t in all_tools()}
    assert {
        "painel_mostrar",
        "painel_marcar",
        "painel_focar",
        "painel_limpar",
        "painel_ler",
    } <= names
