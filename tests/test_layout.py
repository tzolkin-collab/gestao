"""Defeitos de layout que já aconteceram e não podem voltar."""

import re
from datetime import date, timedelta
from pathlib import Path

from gestao.domain.collections import COLLECTIONS
from gestao.web.pages import _lucide

CSS = Path(__file__).parents[1] / "src/gestao/web/static/css"
TEMPLATES = CSS.parents[1] / "templates"


def test_a_hidden_column_takes_its_col_along():
    """Com o <col> ainda na tabela, a coluna seguinte caía na largura zero da escondida."""
    css = (CSS / "parts.css").read_text(encoding="utf-8")
    assert ".col-hidden { display: none; }" in css
    assert "col.col-hidden" not in css


def test_the_title_in_the_side_panel_wraps_instead_of_being_cut(client):
    title = "Um título comprido que não cabe numa linha só do painel lateral da tarefa"
    task = client.post("/api/c/tarefas", json={"title": title}).json()["id"]
    peek = client.get(f"/c/tarefas/{task}/peek").text
    assert re.search(
        rf'<textarea class="field title-field"[^>]*data-field="title"[^>]*>{title}<', peek
    )


def test_every_icon_named_in_the_templates_has_a_drawing(client):
    """Sem o desenho, o botão fica na tela invisível: foi assim com o "Escolher ícone"."""
    icons = (TEMPLATES / "partials/icons.html").read_text(encoding="utf-8")
    drawn = set(re.findall(r'^  "([a-z0-9_-]+)": "', icons, re.M)) | set(_lucide())
    named = {
        name
        for page in TEMPLATES.rglob("*.html")
        for name in re.findall(r"""\bicon\(\s*["']([a-z0-9_-]+)["']""", page.read_text("utf-8"))
    }
    named |= {p.kind.value for c in COLLECTIONS.values() for p in c.properties}
    named |= {c.icon for c in COLLECTIONS.values()}
    assert named - {"title", "icon", "long_text"} <= drawn


def test_hidden_wins_over_the_display_of_a_piece():
    css = (CSS / "base.css").read_text(encoding="utf-8")
    assert "[hidden]:not(.drive-view-step) { display: none !important; }" in css


def test_finishing_a_task_can_be_undone_from_the_notice(client):
    task = client.post("/api/c/tarefas", json={"title": "Sem querer"}).json()["id"]
    done = client.patch(f"/api/c/tarefas/{task}", json={"status": "concluida"}).json()
    assert client.post(f"/api/changes/{done['mudanca']}/undo").status_code == 200
    assert client.get("/api/c/tarefas").json()[0]["status"] == "a_fazer"


def test_the_day_view_opens_today_from_the_week_that_has_it(client):
    today = date.today()
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    page = client.get(f"/calendario?visao=semana&dia={sunday}").text
    assert f"/calendario?visao=dia&dia={today}" in page.split("cal-kinds")[0]
    before = sunday - timedelta(days=14)
    page = client.get(f"/calendario?visao=semana&dia={before}").text
    assert f"/calendario?visao=dia&dia={before}" in page.split("cal-kinds")[0]
