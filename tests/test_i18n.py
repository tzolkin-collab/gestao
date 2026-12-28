"""O idioma das telas: o português não muda, o inglês traduz só o que é do app."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from gestao import i18n

SCREEN = {"origin": "http://testserver"}
ENGLISH = {"accept-language": "en-US,en;q=0.9"}
EN = i18n.catalog("en").get


@pytest.fixture(autouse=True)
def _portuguese_after():
    yield
    i18n.use("pt")


def test_empty_dictionary_keeps_every_file_the_same():
    for file in i18n.screens():
        source = file.read_text(encoding="utf-8")
        change = i18n.translate_template if file.suffix == ".html" else i18n.translate_script
        assert change(source, lambda _key: None) == source, file.name


def test_dictionary_keeps_the_values_of_each_phrase():
    """Toda {0} da tradução existe no original: senão sobraria um {0} na tela."""
    fields = lambda text: set(i18n.re.findall(r"\{\w+\}", text))  # noqa: E731
    for key, value in i18n.catalog("en").items():
        assert fields(value) <= fields(key), key


def test_portuguese_is_the_default(client):
    page = client.get("/c/tarefas").text
    assert 'lang="pt-BR"' in page and "Responsável" in page


def test_browser_language_and_preference(client):
    page = client.get("/c/tarefas", headers=ENGLISH).text
    assert 'lang="en-GB"' in page and "Assignee" in page and "Responsável" not in page
    assert client.patch("/api/preferencias", json={"idioma": "pt"}, headers=SCREEN).is_success
    assert "Responsável" in client.get("/c/tarefas", headers=ENGLISH).text


def test_what_the_person_wrote_is_never_translated(client):
    client.post("/api/c/tarefas", json={"title": "Tarefas"})
    client.post("/api/c/tarefas", json={"title": "Concluir"})
    page = client.get("/c/tarefas", headers=ENGLISH).text
    assert page.count(">Tarefas<") + page.count('"Tarefas"') >= 1
    assert "Concluir" in page


def test_messages_from_the_api(client):
    sent = client.post("/api/c/nada", json={"title": "x"}, headers=ENGLISH)
    assert sent.status_code == 404
    i18n.use("en")
    assert i18n.message("Falta preencher: ID do cliente.") == "Still to fill in: ID do cliente."
    assert i18n.message("um texto qualquer") == "um texto qualquer"


def test_compared_text_is_a_value():
    known = {"Projetos": "Projects"}.get
    assert i18n.translate_script('if (a === "Projetos") b("Projetos")', known) == (
        'if (a === "Projetos") b("Projects")'
    )
    assert i18n.translate_template('{% if a == "Projetos" %}Projetos{% endif %}', known) == (
        '{% if a == "Projetos" %}Projects{% endif %}'
    )


def test_notes_are_written_in_portuguese():
    i18n.use("en")
    with i18n.original():
        assert i18n.t("Hoje") == "Hoje"
    assert i18n.t("Hoje") == "Today"


@pytest.mark.skipif(not shutil.which("node"), reason="precisa do Node")
def test_translated_scripts_are_valid(tmp_path: Path):
    files = []
    for file in i18n.screens():
        if file.suffix == ".js":
            target = tmp_path / f"{file.stem}.mjs"
            target.write_text(
                i18n.translate_script(file.read_text(encoding="utf-8"), EN), encoding="utf-8"
            )
            files.append(target.as_posix())
    check = (
        "const {readFileSync}=require('fs'),vm=require('vm');"
        "for(const f of JSON.parse(readFileSync(0,'utf8'))){"
        "try{new vm.SourceTextModule(readFileSync(f,'utf8'))}"
        "catch(e){console.log(f,e.message);process.exitCode=1}}"
    )
    done = subprocess.run(
        ["node", "--experimental-vm-modules", "-e", check],
        input=json.dumps(files),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stdout + done.stderr
