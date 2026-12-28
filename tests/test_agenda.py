"""Agendados no calendário e as abas Tarefas e Calendário do painel da sessão."""

import re
from datetime import date, timedelta
from pathlib import Path

from gestao.services import calendar

STATIC = Path(__file__).parents[1] / "src/gestao/web/static/js"
TODAY = date(2026, 12, 23)  # quarta-feira


def schedule(**fields):
    return {
        "id": "abc",
        "title": "Resumo do dia",
        "days": [2, 4],
        "time": "08:30",
        "enabled": True,
        "last_run": "",
        "options": {},
        **fields,
    }


def shown(session, start, end, *schedules, project_id=None):
    days = calendar.between(session, start, end, TODAY, schedules=schedules, project_id=project_id)
    return {day: items for day, items in days.items() if items}


def test_schedules_show_on_the_days_they_will_run(client):
    session = client.app.state.db.session()
    start, end = TODAY - timedelta(days=7), TODAY + timedelta(days=7)

    found = shown(session, start, end, schedule())
    # Para trás não se sabe se ele já existia: só o que rodou de verdade aparece.
    assert list(found) == [TODAY, date(2026, 12, 25), date(2026, 12, 30)]
    item = found[TODAY][0]
    assert (item.kind, item.start, item.done) == ("schedule", "08:30", False)
    assert item.href == "/ia/agendados#agendada-abc"

    ran = schedule(last_run="2026-12-18T08:30", enabled=False)
    found = shown(session, start, end, ran)
    assert [(day, items[0].done) for day, items in found.items()] == [(date(2026, 12, 18), True)]

    # No filtro de um projeto entra só o agendado que é dele.
    assert not shown(session, start, end, schedule(), project_id="p1")
    assert shown(session, start, end, schedule(options={"project": "p1"}), project_id="p1")


def test_the_calendar_page_links_to_the_schedule(client):
    created = client.post(
        "/api/ai/schedules",
        json={
            "title": "Revisar a caixa de entrada",
            "prompt": "Leia e resuma.",
            "days": list(range(7)),
            "time": "09:00",
            "agents": ["claude"],
        },
    )
    assert created.status_code in (200, 201), created.text
    link = f"/ia/agendados#agendada-{created.json()['id']}"
    for view in ("", "?visao=semana", "?visao=dia"):
        page = client.get(f"/calendario{view}").text
        assert link in page and "Revisar a caixa de entrada" in page
    assert link in client.get("/ia/painel/calendario").text


def test_the_tasks_tab_follows_the_project_of_the_session(client):
    today = date.today()
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()["id"]
    for title, fields in {
        "Ligar hoje": {"due_on": today.isoformat(), "project_id": project},
        "Passou da hora": {"due_on": (today - timedelta(days=2)).isoformat()},
        "Um dia desses": {},
        "Já foi": {"due_on": today.isoformat(), "status": "concluida"},
    }.items():
        client.post("/api/c/tarefas", json={"title": title, **fields})

    everything = client.get("/ia/painel/tarefas").text
    groups = re.findall(r"(Atrasadas|Hoje|Sem prazo) <span", everything)
    assert groups == ["Atrasadas", "Hoje", "Sem prazo"]
    assert "Já foi" not in everything
    assert "data-agenda-all" not in everything  # sem projeto não há o que escolher

    only = client.get(f"/ia/painel/tarefas?projeto={project}").text
    assert "Ligar hoje" in only and "Passou da hora" not in only
    assert f'data-project="{project}"' in only  # a tarefa nova já nasce no projeto
    assert "Passou da hora" in client.get(f"/ia/painel/tarefas?projeto={project}&todas=true").text


def test_the_calendar_tab_moves_between_months(client):
    client.post("/api/c/tarefas", json={"title": "Fechar o mês", "due_on": "2027-01-31"})
    page = client.get("/ia/painel/calendario?dia=2027-01-31").text
    assert "Fechar o mês" in page and 'aria-pressed="true"' in page
    assert client.get("/ia/painel/calendario?dia=nada").status_code == 200


def test_every_panel_tab_has_its_pane_and_its_name_in_the_scripts(client):
    page = client.get("/ia").text
    tabs = re.findall(r'data-work-tab="(\w+)"', page)
    assert {"tasks", "calendar"} <= set(tabs)
    assert set(tabs) == set(re.findall(r'data-work-pane="(\w+)"', page))
    for script in ("ai-work.js", "ai-dock.js"):
        names = re.search(
            r"const (?:PANES|NAMES) = \[(.*?)\]", (STATIC / script).read_text("utf-8")
        )
        assert re.findall(r"\w+", names[1]) == tabs, script


def test_only_the_phone_watches_for_the_pc_going_away(client):
    assert "pc-away.js" not in client.get("/ia").text
    assert "pc-away.js" in client.get("/ia", headers={"x-tzolkin-remote": "1"}).text
