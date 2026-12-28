"""Configurar: chaves guardadas pela tela, o comando do servidor e o diagnóstico."""

import re

import pytest

from gestao.config import PROJECT_ROOT, Settings
from gestao.services import env_file, setup

SCREEN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    file = tmp_path / "config"
    monkeypatch.setattr(env_file, "FILE", file)
    monkeypatch.setattr(setup, "_voice", lambda _settings: (setup.READY, ""))
    return file


def test_the_file_keeps_comments_and_other_keys(config):
    config.write_text("# nota\nGESTAO_PORT=8400\nOUTRA=1\n", encoding="utf-8")
    env_file.write({"GESTAO_PORT": "9000", "GESTAO_WORKSPACE_NAME": "Casa da Ana's #1"})
    assert config.read_text(encoding="utf-8").startswith("# nota\nGESTAO_PORT=9000\nOUTRA=1\n")
    assert Settings(_env_file=config).workspace_name == "Casa da Ana's #1"
    env_file.write({"GESTAO_PORT": ""})
    assert env_file.read("GESTAO_PORT") is None
    for name, value in (("PATH", "x"), ("GESTAO_PORT", "1\nPATH=x")):
        with pytest.raises(ValueError):
            env_file.write({name: value})


def test_keys_are_saved_only_by_the_screen_of_this_pc(client, config):
    keys = {"google_client_id": "id-1", "google_client_secret": "segredo-1"}
    assert client.post("/api/setup/google", json=keys).status_code == 403
    assert not config.exists()
    said = client.post("/api/setup/google", json=keys, headers=SCREEN)
    assert said.status_code == 200 and "segredo-1" not in said.text
    assert "GESTAO_GOOGLE_CLIENT_SECRET=segredo-1" in config.read_text(encoding="utf-8")
    lacking = client.post("/api/setup/stripe", json={}, headers=SCREEN)
    assert lacking.status_code == 422 and "Chave restrita" in lacking.json()["detail"]
    assert client.post("/api/setup/inventada", json={}, headers=SCREEN).status_code == 422


def test_the_page_never_shows_a_secret(client, monkeypatch):
    settings = client.app.state.settings
    monkeypatch.setattr(settings, "google_client_id", "id-visivel")
    monkeypatch.setattr(settings, "google_client_secret", "nao-mostrar")
    page = client.get("/configurar").text
    assert "id-visivel" in page and "nao-mostrar" not in page
    for part in setup.PARTS:
        assert part.title in page


def test_the_server_command_carries_only_the_public_code(client):
    def ask(text):
        return client.post("/api/setup/nuvem/comando", json={"dominio": text}, headers=SCREEN)

    command = ask("https://Gestao.Exemplo.com/").json()["command"]
    token = env_file.read("GESTAO_REMOTE_TOKEN")
    assert token and token not in command
    assert re.search(r"\./instalar\.sh gestao\.exemplo\.com [0-9a-f]{64}$", command)
    assert ask("gestao.exemplo.com").json()["command"] == command  # o PC não troca de código
    english = client.post(
        "/api/setup/nuvem/comando",
        json={"dominio": "gestao.exemplo.com"},
        headers={**SCREEN, "accept-language": "en-US"},
    ).json()["command"]
    assert english == command.replace("./instalar.sh", "IDIOMA=en ./instalar.sh")
    for wrong in ("", "exemplo", "a.com; rm -rf /", "a.com$(x)", "-x.com"):
        assert ask(wrong).status_code == 422


def test_the_address_is_saved_only_when_the_server_accepts(client, monkeypatch):
    from gestao.sync import HttpRemote, RemoteError

    def ask():
        body = {"endereco": "gestao.exemplo.com"}
        return client.post("/api/setup/nuvem/ligar", json=body, headers=SCREEN)

    assert "passo 1" in ask().json()["detail"]
    env_file.write({"GESTAO_REMOTE_TOKEN": "tzg_x"})

    def refuse(*_args, **_kwargs):
        raise RemoteError("401")

    monkeypatch.setattr(HttpRemote, "_json", refuse)
    assert ask().status_code == 422 and env_file.read("GESTAO_REMOTE_URL") is None
    monkeypatch.setattr(HttpRemote, "_json", lambda *_a, **_k: {"name": "PC"})
    assert "PC" in ask().json()["message"]
    assert env_file.read("GESTAO_REMOTE_URL") == "https://gestao.exemplo.com"


@pytest.mark.parametrize(
    "wrong", ["", "http://site.com", "site", "https://a:b@site.com", "ftp://a.b"]
)
def test_a_wrong_address_is_refused(wrong):
    with pytest.raises(setup.SetupError):
        setup.address(wrong)


def test_every_setting_is_explained_in_the_example_file():
    text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    missing = [f for f in Settings.model_fields if env_file.variable(f) not in text]
    assert not missing, f"Explique no arquivo de exemplo: {missing}"


def test_the_check_command_runs(capsys, monkeypatch):
    from gestao import verificar

    monkeypatch.setattr(verificar.sys, "stdout", verificar.sys.stdout)
    monkeypatch.setattr(verificar.sys.stdout, "reconfigure", lambda **_: None, raising=False)
    verificar.main()
    said = capsys.readouterr().out
    assert "Suas IAs" in said and "/configurar" in said
