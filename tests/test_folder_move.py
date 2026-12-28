"""Mudar a pasta de um projeto no cofre quando o Windows a segura por um instante."""

from pathlib import Path

import pytest

from gestao.services import record_pages


def test_move_insists_when_the_folder_is_briefly_held(tmp_path, monkeypatch):
    source, target = tmp_path / "Projetos" / "A", tmp_path / "Interno" / "A"
    source.mkdir(parents=True)
    target.parent.mkdir()
    real, calls = Path.rename, []

    def held(self, destination):
        calls.append(self)
        if len(calls) < 3:
            raise PermissionError(5, "Acesso negado")
        return real(self, destination)

    monkeypatch.setattr(Path, "rename", held)
    record_pages._rename(source, target, wait=0)
    assert target.is_dir() and not source.exists() and len(calls) == 3


def test_move_gives_up_when_the_folder_stays_held(tmp_path, monkeypatch):
    def held(self, destination):
        raise PermissionError(5, "Acesso negado")

    monkeypatch.setattr(Path, "rename", held)
    with pytest.raises(PermissionError):
        record_pages._rename(tmp_path / "a", tmp_path / "b", tries=2, wait=0)
