import json
import sys
from pathlib import Path

import pytest

from gestao.services import agents, mesa
from gestao.services.vault import Vault, VaultError


@pytest.fixture
def vault(tmp_path) -> Vault:
    v = Vault(tmp_path / "cofre")
    v.ensure()
    return v


def test_vault_stays_inside_its_folder(vault):
    with pytest.raises(VaultError):
        vault.resolve("../fora")
    with pytest.raises(VaultError):
        vault.resolve("")
    assert vault.resolve("Pasta/nota").name == "nota.md"


def test_vault_links_backlinks_and_rename(vault):
    vault.write("Projetos/Aurora.md", "Cliente da [[Carol]]. #cliente")
    vault.write("Carol.md", "Indica projetos.")
    assert [n.path for n in vault.backlinks("Carol.md")] == ["Projetos/Aurora.md"]

    html = vault.render(vault.read("Projetos/Aurora.md"))
    assert 'class="wikilink" data-note="Carol.md"' in html
    assert 'class="note-tag">#cliente' in html
    assert 'wikilink missing" data-note="Nada"' in vault.render("[[Nada]]")
    # Código fica literal e HTML cru não passa.
    code = vault.render("Use `[[Carol]]` e `#tag`.\n\n<img src=x onerror=alert(1)>")
    assert "<code>[[Carol]]</code>" in code and "<code>#tag</code>" in code
    assert "<img" not in code

    assert vault.rename("Carol.md", "Pessoas/Carol Melo") == "Pessoas/Carol Melo.md"
    assert "[[Carol Melo]]" in vault.read("Projetos/Aurora.md")
    graph = vault.graph()
    assert {"source": "Pessoas/Carol Melo.md", "target": "Projetos/Aurora.md"} in graph["edges"]
    assert vault.search("indica")[0]["title"] == "Carol Melo"


def test_vault_create_numbers_duplicates_and_trash_keeps_file(vault):
    first = vault.create("", "Ideia")
    second = vault.create("", "Ideia")
    assert (first, second) == ("Ideia.md", "Ideia 2.md")
    vault.trash(second)
    assert not vault.resolve(second).exists()
    assert list((vault.root / ".lixeira").rglob("Ideia 2.md"))
    assert all(not n.path.startswith(".") for n in vault.notes())


def _fake(key: str, script: str) -> agents.Agent:
    return agents.Agent(key, key.title(), f'"{sys.executable}" -c "{script}"')


FAKE_PAIR = r"""
import sys
sys.stdin.reconfigure(encoding="utf-8")
me, t = sys.argv[1], sys.stdin.read()
if "resposta única do turno" in t:
    print('pronto\n```entrega\n{"resumo": "tudo junto", "feito": [{"quem": "Claude", '
          '"o_que": "api"}], "verificado": ["testes"], "pendente": []}\n```')
elif "como uma dupla" in t:
    print(f"fiz a parte {me}")
else:
    print(f"respondi {me}")
"""


def _pair(tmp_path):
    script = tmp_path / "fake.py"
    script.write_text(FAKE_PAIR, encoding="utf-8")
    return [
        agents.Agent(k, k.title(), f'"{sys.executable}" "{script}" {k}')
        for k in ("claude", "antigravity")
    ]


def test_two_agents_work_together_at_the_mesa(tmp_path):
    """Os dois trabalham ao mesmo tempo, coordenados pela mesa; o dono da vez junta as
    duas partes numa resposta só."""
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    pair = _pair(tmp_path)
    run = agents.run_turn(store, chat["id"], "Façam em dupla a tela e a API", pair, tmp_path, 30)
    lines = []
    for raw in run:
        lines.append(json.loads(raw))
        if len(lines) == 1:  # o outro agente deixa uma nota no meio
            mesa.write(chat["id"], "antigravity", "fico com a tela")
    starts = [(x["agent"], x["phase"]) for x in lines if x.get("start")]
    assert sorted(starts[:2]) == [("antigravity", "mesa"), ("claude", "mesa")]
    assert starts[2][1] == "unir" and len(starts) == 3
    saved = store.get(chat["id"])["messages"]
    assert sorted(m["text"] for m in saved if m.get("phase") == "mesa") == [
        "fiz a parte antigravity",
        "fiz a parte claude",
    ]
    final = saved[-1]
    assert final["phase"] == "unir"
    assert final["delivery"]["resumo"] == "tudo junto"
    assert final["delivery"]["feito"] == [{"quem": "claude", "o_que": "api"}]
    assert [n["text"] for n in final["mesa"]] == ["fico com a tela"]
    assert not mesa.is_open(chat["id"])
    assert list(Path(tmp_path, "Chats").glob("*.md"))


def test_routing_short_question_and_mentions(tmp_path):
    store = agents.ChatStore(tmp_path)
    pair = _pair(tmp_path)
    chat = store.create()
    list(agents.run_turn(store, chat["id"], "Bom dia, tudo certo?", pair, tmp_path, 30))
    replies = store.get(chat["id"])["messages"][1:]
    assert len(replies) == 1 and replies[0]["text"].startswith("respondi")
    other = store.create()
    list(agents.run_turn(store, other["id"], "@Antigravity olha o rodapé", pair, tmp_path, 30))
    assert [m["role"] for m in store.get(other["id"])["messages"][1:]] == ["antigravity"]
    # Pergunta que pede ação vai para a dupla.
    assert len(agents.route("Corrige o login?", pair, {"messages": []})) == 2


def test_note_nobody_read_becomes_the_next_message(tmp_path):
    """O usuário escreveu depois da última ação dos agentes: o turno responde em seguida."""
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    solo = [_fake("claude", "print('feito')")]
    events = []
    for raw in agents.run_turn(store, chat["id"], "Faz o rodapé", solo, tmp_path, 30):
        events.append(json.loads(raw))
        if len(events) == 1:
            mesa.write(chat["id"], mesa.USER, "e troca a cor também")
    saved = store.get(chat["id"])["messages"]
    assert [m["role"] for m in saved] == ["user", "claude", "user", "claude"]
    assert saved[2]["text"] == "e troca a cor também" and saved[2]["recado"] is True
    # Os turnos seguintes leem o recado na conversa sem tropeçar nele.
    assert "e troca a cor também" in agents.transcript(store.get(chat["id"]))
    assert any(e.get("followup") == "e troca a cor também" for e in events)


def test_mesa_delivers_each_note_once_and_not_your_own():
    mesa.open_board("x")
    mesa.write("x", "claude", "pego o backend")
    mesa.write("x", mesa.USER, "use o tema escuro")
    fresh = mesa.unread("x", "antigravity")
    assert [n["text"] for n in fresh] == ["pego o backend", "use o tema escuro"]
    assert "usuário escreveu" in mesa.delivery(fresh)
    assert mesa.unread("x", "antigravity") == []
    assert [n["text"] for n in mesa.unread("x", "claude")] == ["use o tema escuro"]
    assert mesa.take_unanswered("x") == []  # já foi lida
    mesa.close_board("x")
    with pytest.raises(ValueError):
        mesa.write("x", "claude", "  ")


def test_mesa_endpoint_only_while_a_turn_runs(client):
    chat = client.post("/api/ai/chats").json()
    url = f"/api/ai/chats/{chat['id']}/mesa"
    assert client.post(url, json={"text": "oi"}).status_code == 409
    mesa.open_board(chat["id"])
    assert client.post(url, json={"text": "e o rodapé"}).status_code == 200
    assert client.get(url).json()["notes"][0]["text"] == "e o rodapé"
    mesa.close_board(chat["id"])


def test_claude_gets_the_mesa_hook():
    agent = agents.Agent("claude", "Claude", "claude -p", hook='"py" "mesa_hook.py" 1 "s"')
    flags = agent.flags(agents.default_options(), [])
    hooks = json.loads(next(f for f in flags if f.startswith("--settings="))[11:])["hooks"]
    assert hooks["PostToolUse"][0]["hooks"][0]["command"].endswith(" post")
    assert hooks["Stop"][0]["hooks"][0]["command"].endswith(" stop")


def test_plan_accepts_the_old_shape_and_drops_empty_stages():
    old = '```divisao\n{"claude": {"tarefas": ["a"]}, "antigravity": {"tarefas": []}}\n```'
    plan = agents.parse_plan(old)
    assert plan["contrato"] == [] and len(plan["etapas"]) == 1
    empty = '```divisao\n{"etapas": [{"claude": {"tarefas": []}}]}\n```'
    assert agents.parse_plan(empty) is None
    many = [{"claude": {"tarefas": [str(i)]}} for i in range(6)]
    assert (
        len(agents.parse_plan("```divisao\n" + json.dumps({"etapas": many}) + "\n```")["etapas"])
        == 3
    )


def test_run_turn_reports_missing_cli(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    ghost = agents.Agent("claude", "Fantasma", "programa-que-nao-existe-123")
    assert not ghost.available
    list(agents.run_turn(store, chat["id"], "oi", [ghost], tmp_path, 5))
    assert "não consegui rodar" in store.get(chat["id"])["messages"][-1]["text"]


def test_ai_pages_and_vault_api(client):
    for path in ("/ia", "/ia/notas", "/ia/agendados", "/ia/plugins"):
        assert client.get(path).status_code == 200, path
    # Endereços antigos seguem para os novos.
    old = client.get("/ia?aba=cofre&nota=X.md", follow_redirects=False)
    assert old.status_code == 307 and old.headers["location"] == "/ia/notas?nota=X.md"
    assert (
        client.get("/ia?aba=contexto", follow_redirects=False).headers["location"] == "/ia/plugins"
    )
    created = client.post("/api/vault/note", json={"folder": "", "title": "Teste"}).json()
    assert (
        client.put(
            "/api/vault/note", json={"path": created["path"], "text": "[[Início]]"}
        ).status_code
        == 200
    )
    note = client.get("/api/vault/note", params={"path": "Início.md"}).json()
    assert note["backlinks"] == [{"path": "Teste.md", "title": "Teste"}]
    assert client.get("/api/vault/note", params={"path": "../x"}).status_code == 422
    # Arquivos dos agentes: só Markdown dentro das pastas permitidas.
    assert client.get("/api/ai/file", params={"path": "C:/Windows/win.ini"}).status_code in (
        403,
        404,
    )
    assert client.get("/ia/notas?nota=Teste.md").status_code == 200
    chat = client.post("/api/ai/chats").json()
    assert client.get("/api/ai/chats").json()[0]["id"] == chat["id"]
    assert client.post(f"/api/ai/chats/{chat['id']}/messages", json={"text": ""}).status_code == 422


def test_note_left_between_turns_opens_the_next_one():
    """Recado deixado com a mesa fechada: o outro agente recebe na primeira leitura do
    turno seguinte, e quem escreveu não recebe a própria nota de volta."""
    left = [mesa.note("claude", "revisei o runbook, falta commitar")]
    mesa.open_board("entre-turnos")
    mesa.restore("entre-turnos", left)
    assert [n["text"] for n in mesa.unread("entre-turnos", "antigravity")] == [left[0]["text"]]
    assert mesa.unread("entre-turnos", "claude") == []
    mesa.close_board("entre-turnos")


def test_vault_render_blocks_dangerous_url_schemes(vault):
    md = (
        "[js](javascript:alert(1)) "
        "[mixed](JaVaScRiPt:alert(2)) "
        "[ent](&#106;avascript:alert(3)) "
        "[vb](vbscript:msgbox(1)) "
        "[data](data:text/html,oi) "
        "[ok](https://tzolkin.com.br) "
        "[mail](mailto:oi@tzolkin.com.br) "
        "[rel](/c/tarefas)"
    )
    rendered = vault.render(md)
    assert "javascript:" not in rendered.lower()
    assert "vbscript:" not in rendered.lower()
    assert "data:text/html" not in rendered.lower()
    assert 'href="https://tzolkin.com.br"' in rendered
    assert 'href="mailto:oi@tzolkin.com.br"' in rendered
    assert 'href="/c/tarefas"' in rendered


def test_api_ai_and_records_reject_foreign_origin(client):
    foreign = {"Origin": "https://site-malicioso.example"}
    assert client.post("/api/ai/chats", headers=foreign).status_code == 403
    assert client.get("/api/ai/chats", headers=foreign).status_code == 403
    assert client.post("/api/c/tarefas", json={"title": "x"}, headers=foreign).status_code == 403
    # Mesma origem (Host do TestClient é testserver) continua liberada.
    assert client.post("/api/ai/chats", headers={"Origin": "http://testserver"}).status_code == 201


def test_vault_note_catalog_and_side_support_etag_304(client):
    first = client.get("/api/vault/note", params={"path": "Início.md"})
    assert first.status_code == 200
    tag = first.headers["etag"]
    assert (
        client.get(
            "/api/vault/note", params={"path": "Início.md"}, headers={"If-None-Match": tag}
        ).status_code
        == 304
    )

    # Alterar a nota muda o ETag e devolve 200.
    client.put("/api/vault/note", json={"path": "Início.md", "text": "# Novo texto"})
    updated = client.get(
        "/api/vault/note", params={"path": "Início.md"}, headers={"If-None-Match": tag}
    )
    assert updated.status_code == 200 and updated.headers["etag"] != tag

    cat = client.get("/api/vault/catalog")
    assert cat.status_code == 200
    assert (
        client.get("/api/vault/catalog", headers={"If-None-Match": cat.headers["etag"]}).status_code
        == 304
    )

    side = client.get("/api/vault/side", params={"path": "Início.md"})
    assert side.status_code == 200
    assert (
        client.get(
            "/api/vault/side",
            params={"path": "Início.md"},
            headers={"If-None-Match": side.headers["etag"]},
        ).status_code
        == 304
    )


def test_light_chat_leaves_long_steps_for_later(client, tmp_path):
    """A conversa leve vai sem a saída dos passos; a tela pede os completos ao abrir."""
    store = agents.ChatStore(client.app.state.settings.vault_dir)
    chat = store.create(agents.clean_options({}))
    path = "C:/" + "pasta/" * 30 + "nota.md"
    long = {
        "id": "a",
        "name": "Write",
        "detail": "x" * 500,
        "args": {"file_path": path, "content": "y" * 900, "linhas": 3},
        "output": "gravado",
    }
    short = {"id": "b", "name": "Read", "detail": "nota.md", "args": {"n": 1}}
    chat["messages"] = [
        {"role": "user", "text": "oi"},
        {"role": "claude", "text": "pronto", "steps": [long, short]},
    ]
    store.save(chat)
    url = f"/api/ai/chats/{chat['id']}"

    first, second = client.get(url, params={"leve": True}).json()["messages"][1]["steps"]
    assert first["leve"] and "output" not in first
    assert first["args"]["file_path"] == path and first["args"]["linhas"] == 3
    assert len(first["args"]["content"]) < 100 and len(first["detail"]) < 200
    assert second == short  # nada a cortar: vai igual e sem marca

    assert client.get(url).json()["messages"][1]["steps"] == [long, short]
    assert client.get(f"{url}/passos/1").json() == [long, short]
    assert client.get(f"{url}/passos/0").json() == []
    assert client.get(f"{url}/passos/9").status_code == 404
