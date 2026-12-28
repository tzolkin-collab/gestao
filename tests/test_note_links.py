from gestao.services import note_links
from gestao.services.vault import Vault


def _vault(tmp_path):
    vault = Vault(tmp_path / "cofre")
    vault.ensure()
    base = vault.root / "Projetos" / "Loja"
    base.mkdir(parents=True, exist_ok=True)
    (base / "Loja.md").write_text("# Loja\n\nVer [[Plano]].\n", encoding="utf-8")
    (base / "Plano.md").write_text("# Plano\n\nNada aqui.\n", encoding="utf-8")
    (base / "Rascunho.md").write_text("# Rascunho\n", encoding="utf-8")
    return vault


def test_folder_report_shows_links_and_lonely_notes(tmp_path):
    text = note_links.describe(_vault(tmp_path), "Projetos/Loja")
    assert text.startswith("3 notas em Projetos/Loja")
    assert "- Loja: → Plano" in text
    assert "- Rascunho: solta" in text
    assert "Soltas: Rascunho" in text


def test_single_note_report(tmp_path):
    text = note_links.describe(_vault(tmp_path), note="Plano")
    assert "Apontam para ela: Projetos/Loja/Loja.md" in text
    assert "solta" in note_links.describe(_vault(tmp_path), note="Rascunho")
    assert "Não achei" in note_links.describe(_vault(tmp_path), note="Nada")


def test_session_gets_all_project_folders(client, tmp_path):
    from gestao.api.workbench import project_context

    site, app = tmp_path / "site", tmp_path / "app"
    site.mkdir()
    app.mkdir()
    made = client.post("/api/ai/projects/new", json={"name": "Loja"}).json()
    for path in (site, app):
        client.post(
            "/api/ai/projects/unify",
            json={"action": "link_code", "project_id": made["id"], "path": str(path)},
        )

    class Fake:
        app = client.app

    context = project_context(Fake, made["id"])
    assert context["folder"] == str(site.resolve())
    assert context["others"] == [str(app.resolve())]
