import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gestao.app import create_app
from gestao.config import Settings

# O cliente de testes chama o app por este nome; fora daqui ele é recusado.
os.environ["GESTAO_ALLOWED_HOSTS"] = "testserver"


class _Screen(TestClient):
    """Apaga como a tela: o navegador manda Origin em todo DELETE, e a API exige isso para
    apagar. Um teste que quer o caminho de um agente passa `headers={"origin": ""}`."""

    def delete(self, url, **kwargs):
        headers = {"origin": "http://testserver", **(kwargs.pop("headers", None) or {})}
        return super().delete(url, headers=headers, **kwargs)


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    """Aplicativo inteiro sobre um banco em memória, sem ler o .env. Cofre, mídia e a
    pasta pessoal (~/.claude) ficam numa pasta temporária, longe dos dados reais."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    from gestao.services import logos

    monkeypatch.setattr(logos, "_index", {"at": 9e18, "by_key": {"x": {}}})
    settings = Settings(
        database_url="sqlite://",
        vault_dir=tmp_path / "cofre",
        media_dir=tmp_path / "media",
        # Os testes nunca chamam os CLIs de verdade.
        ai_claude_command="cli-de-teste-inexistente",
        ai_antigravity_command="cli-de-teste-inexistente {prompt}",
        ai_workspace=tmp_path / "trabalho",
        whisper_python="",  # sem transcrição de verdade nos testes
        _env_file=None,
    )
    return _Screen(create_app(settings))
