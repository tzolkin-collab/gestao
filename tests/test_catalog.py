from datetime import date

from gestao.domain.collections import TASKS
from gestao.domain.periods import bounds
from gestao.integrations.google import _to_contact, sync_meetings
from gestao.models import Meeting
from gestao.services.records import RecordService


def test_catalog_options_can_be_added_archived_and_used_as_tags(client):
    listing = {c["name"]: c for c in client.get("/api/catalogs").json()}
    assert {"etiquetas", "categorias", "responsaveis", "areas"} <= set(listing)

    added = client.post("/api/catalogs/etiquetas", json={"label": "Proposta Nova"}).json()
    assert added["value"] == "proposta-nova"
    again = client.post("/api/catalogs/etiquetas", json={"label": "proposta nova"}).json()
    assert again["id"] == added["id"]
    assert client.post("/api/catalogs/nada", json={"label": "x"}).status_code == 422
    assert client.post("/api/catalogs/etiquetas", json={"label": " "}).status_code == 422

    task = client.post("/api/c/tarefas", json={"title": "Enviar", "tags": ["proposta-nova"]}).json()
    assert task["tags"] == ["proposta-nova"]
    assert (
        client.patch(f"/api/c/tarefas/{task['id']}", json={"tags": ["inventada"]}).status_code
        == 422
    )

    service = RecordService(client.app.state.db.session())
    assert [r.id for r in service.find(TASKS, filters={"tags": "proposta-nova"})] == [task["id"]]

    client.patch(f"/api/choices/{added['id']}", json={"archived": True, "label": "Proposta"})
    assert client.patch(f"/api/choices/{added['id']}", json={"color": "neon"}).status_code == 422
    assert client.get("/cadastros").status_code == 200


def test_duplicate_and_bulk_actions(client):
    project = client.post(
        "/api/c/projetos", json={"name": "Site", "contract_value_cents": 1500}
    ).json()
    copy = client.post(f"/api/c/projetos/{project['id']}/duplicate").json()
    # O valor é copiado como está, sem passar de novo pela conversão de reais.
    assert copy["name"] == "Site (cópia)"
    assert copy["contract_value_cents"] == project["contract_value_cents"] > 0

    ids = [client.post("/api/c/tarefas", json={"title": f"T{i}"}).json()["id"] for i in range(3)]
    assert client.post("/api/c/tarefas/bulk", json={"ids": ids[:2], "action": "done"}).json() == {
        "count": 2
    }
    statuses = {t["id"]: t["status"] for t in client.get("/api/c/tarefas").json()}
    assert statuses[ids[0]] == statuses[ids[1]] != statuses[ids[2]]
    client.post(
        "/api/c/tarefas/bulk", json={"ids": ids, "action": "set", "set": {"priority": "alta"}}
    )
    client.post("/api/c/tarefas/bulk", json={"ids": [ids[2]], "action": "delete"})
    assert len(client.get("/api/c/tarefas").json()) == 2
    assert client.post("/api/c/tarefas/bulk", json={"ids": [], "action": "done"}).status_code == 422
    assert (
        client.post("/api/c/tarefas/bulk", json={"ids": ids[:1], "action": "x"}).status_code == 422
    )


def test_periods():
    today = date(2026, 12, 8)
    assert bounds("hoje", today) == (today, today)
    assert bounds("este-mes", today) == (date(2026, 12, 1), date(2026, 12, 31))
    assert bounds("proximo-mes", today) == (date(2027, 1, 1), date(2027, 1, 31))
    assert bounds("mes-passado", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert bounds("sem-data", today) == (None, None)
    assert bounds("inventado", today) is None


def test_new_pages_render(client):
    for path in (
        "/c/contatos",
        "/c/reunioes",
        "/c/reunioes?view=passadas",
        "/c/metas",
        "/c/tarefas?periodo=este-mes",
        "/calendario?visao=semana&dia=2026-12-08",
        "/calendario?projeto=nada",
    ):
        assert client.get(path).status_code == 200, path


def test_meet_events_become_meetings(client):
    session = client.app.state.db.session()
    items = [
        {
            "id": "ev1",
            "summary": "Kickoff Aurora",
            "start": {"dateTime": "2026-12-01T14:00:00-03:00"},
            "hangoutLink": "https://meet.google.com/abc",
            "attendees": [{"email": "eu@x.com", "self": True}, {"displayName": "Carol"}],
            "attachments": [
                {
                    "fileUrl": "https://docs.google.com/d/1",
                    "mimeType": "application/vnd.google-apps.document",
                }
            ],
        },
        {"id": "ev2", "summary": "Sem Meet", "start": {"date": "2026-12-10"}},
    ]
    meet_only = [i for i in items if i.get("hangoutLink")]
    assert sync_meetings(session, meet_only, date(2026, 12, 8)) == 1
    assert sync_meetings(session, meet_only, date(2026, 12, 8)) == 0
    meeting = session.query(Meeting).one()
    assert (meeting.status, meeting.attendees, meeting.link) == (
        "realizada",
        "Carol",
        "https://meet.google.com/abc",
    )
    assert meeting.notes_url == "https://docs.google.com/d/1"


def test_google_person_to_contact():
    person = {
        "resourceName": "people/c1",
        "names": [{"displayName": "Carol", "metadata": {"primary": True}}],
        "emailAddresses": [{"value": "carol@aurora.com"}],
        "organizations": [{"name": "Aurora", "title": "CEO"}],
        "photos": [{"url": "https://lh3.googleusercontent.com/x", "default": True}],
    }
    contact = _to_contact(person)
    assert contact["name"] == "Carol" and contact["company"] == "Aurora"
    assert contact["icon"] == ""  # a foto padrão do Google não vale como foto
