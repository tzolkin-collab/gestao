from datetime import date, timedelta

from gestao.services import wallpaper


def _task_id(client, title):
    return next(t["id"] for t in client.get("/api/c/tarefas").json() if t["title"] == title)


def test_today_widget_lists_today_late_and_coming(client):
    today = date.today()
    for title, due, extra in (
        ("Atrasada antiga", today - timedelta(days=3), {"priority": "baixa"}),
        ("De hoje urgente", today, {"priority": "alta"}),
        ("De hoje calma", today, {"priority": "baixa"}),
        ("Amanhã cedo", today + timedelta(days=1), {}),
        ("Semana que vem", today + timedelta(days=5), {}),
        ("Longe demais", today + timedelta(days=30), {}),
        ("Feita", today, {"status": "concluida"}),
    ):
        client.post("/api/c/tarefas", json={"title": title, "due_on": due.isoformat(), **extra})
    client.post("/api/c/tarefas", json={"title": "Sem prazo"})

    page = client.get("/widgets/hoje")
    assert page.status_code == 200
    html = page.text
    assert "widget-hoje.js" in html and "widgets.css" in html and "tokens.css" in html
    assert "app.js" not in html  # sem a casca do app
    assert f'data-today="{today.isoformat()}"' in html and "Nova tarefa para hoje" in html
    order = [
        html.index(t)
        for t in ("Atrasada antiga", "De hoje urgente", "De hoje calma", "Amanhã cedo")
    ]
    assert order == sorted(order)
    assert "Próximos dias" in html and "Amanhã" in html and "Semana que vem" in html
    for gone in ("Longe demais", "Feita", "Sem prazo"):
        assert gone not in html
    assert "3 tarefas" in html and "1 atrasada" in html
    assert "Nenhum compromisso hoje." in html

    part = client.get("/widgets/hoje", params={"parte": "lista"}).text
    assert "<html" not in part and "De hoje urgente" in part and "Nova tarefa" not in part

    client.patch(
        f"/api/c/tarefas/{_task_id(client, 'De hoje calma')}", json={"status": "concluida"}
    )
    after = client.get("/widgets/hoje", params={"parte": "lista"}).text
    assert "De hoje calma" not in after and "2 tarefas" in after


def test_today_widget_shows_the_day_agenda(client):
    today = date.today()
    client.post(
        "/api/c/reunioes",
        json={"title": "Alinhamento com a Carol", "day": today.isoformat(), "time": "10:30"},
    )
    client.post(
        "/api/c/reunioes",
        json={"title": "Reunião de amanhã", "day": (today + timedelta(days=1)).isoformat()},
    )
    html = client.get("/widgets/hoje").text
    assert "Alinhamento com a Carol" in html and "10:30" in html
    assert "Reunião de amanhã" not in html and "Nenhum compromisso hoje." not in html


def test_today_widget_when_nothing_is_due(client):
    html = client.get("/widgets/hoje").text
    assert "Nada pendente para hoje." in html and "Nada nos próximos 7 dias." in html


def test_backdrop_serves_only_the_wallpapers(client, tmp_path, monkeypatch):
    image = tmp_path / "parede.jpg"
    image.write_bytes(b"\xff\xd8 imagem")
    shown = [wallpaper.Monitor(-1920, 0, 0, 1080, image)]
    monkeypatch.setattr(wallpaper, "monitors", lambda: shown)
    monkeypatch.setattr(wallpaper, "fit", lambda: "cover")

    data = client.get("/widgets/fundo").json()
    assert data["fit"] == "cover"
    (monitor,) = data["monitors"]
    assert (monitor["left"], monitor["width"], monitor["height"]) == (-1920, 1920, 1080)
    assert monitor["image"].startswith("/widgets/fundo/0?v=")

    served = client.get(monitor["image"])
    assert served.status_code == 200 and served.content == image.read_bytes()
    assert client.get("/widgets/fundo/1").status_code == 404
    assert client.get("/widgets/fundo/-1").status_code == 404


def test_backdrop_without_windows_is_empty(monkeypatch):
    def broken():
        raise OSError("sem COM")

    monkeypatch.setattr(wallpaper, "_ask_windows", broken)
    assert wallpaper.monitors() == []  # o widget fica com o fundo sólido do cartão


def test_the_notes_graph_stays_in_the_app_and_the_3d_one_in_the_wallpaper(client):
    """São dois grafos: o funcional, em SVG, na página Notas e na aba Notas das conversas;
    e o 3D, que é só do wallpaper. Um não substitui o outro."""
    notes = client.get("/ia/notas").text
    assert "data-graph-dialog" in notes and "data-graph-svg viewBox" in notes
    assert 'title="Grafo"' in notes
    chat = client.get("/ia").text
    assert 'data-notes-view="graph"' in chat and "data-notes-graph" in chat
    script = client.get("/static/js/ai-graph.js").text
    assert "export function drawGraph" in script and "three" not in script
    assert client.get("/mapa").status_code == 404  # o 3D não volta para a janela do app
    scene = client.get("/static/js/graph3d.js").text
    assert "export class NoteGraph" in scene and "mountGraph" not in scene


def test_wallpaper_page_loads_the_scene_offline(client):
    page = client.get("/wallpaper")
    assert page.status_code == 200
    assert '"three": "/static/vendor/three/three.module.js"' in page.text
    assert "js/wallpaper.js" in page.text and "data-wallpaper" in page.text
    # Os cartões do raciocínio e os ícones de cada tipo de ação (ai-tools.js dá a chave).
    assert "data-thinking" in page.text and "data-thought" in page.text
    assert "data-labels" in page.text and "data-voice-bar" in page.text  # notas acesas e a voz
    assert "data-chat" in page.text and "img/brands/claude.svg" in page.text  # a conversa e o logo
    # A nota abre ali mesmo: janela com título, texto, abrir no gestão e fechar.
    for part in ("data-note-panel", "data-note-body", "data-note-gestao", "data-note-close"):
        assert part in page.text
    # O widget Hoje mora dentro do wallpaper; a caixinha de nova tarefa é uma página à parte.
    assert 'data-widget-panel="hoje"' in page.text and "data-add-task" in page.text
    # A nota aberta vira widget: o alfinete e o molde da nota fixada.
    assert "data-note-pin" in page.text and "data-pinned-template" in page.text
    box = client.get("/widgets/nova-tarefa")
    assert box.status_code == 200 and "data-quick" in box.text and "/api/c/tarefas" in box.text
    for key in ("terminal", "files", "search", "web", "agent", "gestao", "mcp", "other"):
        assert f'data-icon="{key}"' in page.text
    module = client.get("/static/vendor/three/three.module.js")
    assert module.status_code == 200 and "./three.core.js" in module.text
    assert client.get("/static/vendor/three/three.core.js").status_code == 200


def test_the_wallpaper_has_the_atom_diagram(client):
    page = client.get("/wallpaper").text
    for mark in ("data-diagram", "data-diagram-pill", "data-diagram-board", "wp-dia-arrow"):
        assert mark in page
    script = client.get("/static/js/wallpaper-diagram.js")
    assert script.status_code == 200 and "/api/atom/diagrama" in script.text


def test_the_wallpaper_rests_after_two_minutes_untouched(client):
    script = client.get("/static/js/wallpaper.js").text
    assert "const REST_AFTER = 120000;" in script
    assert "touch()" in script  # mouse, voz, diagrama e bandeja acordam
    css = client.get("/static/css/wallpaper.css").text
    assert "body.wallpaper.is-resting > :not(canvas)" in css


def test_the_widget_rail_opens_and_closes_by_an_arrow(client):
    page = client.get("/wallpaper").text
    assert "data-rail-toggle" in page
    script = client.get("/static/js/wallpaper.js").text
    assert '"wallpaper-trilho"' in script and "setRail(!railOpen)" in script
