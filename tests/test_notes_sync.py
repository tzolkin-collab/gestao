"""Sincronização do cofre com a nuvem, com uma nuvem de mentira que segue a
mesma regra do servidor (`notes.rs`): só aceita a nota se a base confere."""

import hashlib
import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from gestao.models import Base, VaultNote
from gestao.services.vault import Vault
from gestao.sync.notes import NotesSync


def _state(body: str | None) -> str:
    return "" if body is None else hashlib.sha256(body.encode()).hexdigest()


class FakeCloud:
    def __init__(self) -> None:
        self.notes: dict[str, dict] = {}
        self.rev = 0

    def _write(self, device, path, body, deleted):
        self.rev += 1
        self.notes[path] = {
            "path": path,
            "body": "" if deleted else body,
            "hash": "" if deleted else _state(body),
            "deleted": deleted,
            "rev": self.rev,
            "device": device,
        }

    def device(self, name: str) -> "FakeRemote":
        return FakeRemote(self, name)


class FakeRemote:
    def __init__(self, cloud: FakeCloud, name: str) -> None:
        self.cloud, self.name = cloud, name
        self.pushes: list[list[dict]] = []

    def notes_push(self, notes):
        self.pushes.append(notes)
        applied, conflicts = [], []
        for note in notes:
            assert set(note) == {"path", "body", "base", "deleted"}
            current = self.cloud.notes.get(note["path"])
            state = None if current is None else current["hash"]
            new = "" if note["deleted"] else _state(note["body"])
            if new != (state or ""):
                free = (note["base"] or "") == (state or "") or (
                    state == "" and not note["deleted"]
                )
                if not free:
                    conflicts.append({k: v for k, v in current.items() if k != "device"})
                    continue
                self.cloud._write(self.name, note["path"], note["body"], note["deleted"])
            applied.append({"path": note["path"], "hash": new, "rev": self.cloud.rev})
        return {"applied": applied, "conflicts": conflicts, "errors": []}

    def notes_pull(self, since):
        rows = sorted(
            (n for n in self.cloud.notes.values() if n["rev"] > since), key=lambda n: n["rev"]
        )
        mine = [
            {k: v for k, v in n.items() if k != "device"} for n in rows if n["device"] != self.name
        ]
        return {"notes": mine, "cursor": rows[-1]["rev"] if rows else since, "more": False}


class Pc:
    def __init__(self, tmp_path, cloud: FakeCloud, name: str) -> None:
        self.root = tmp_path / name
        self.root.mkdir()
        engine = create_engine(f"sqlite:///{tmp_path / (name + '.db')}")
        Base.metadata.create_all(engine)
        self.session = Session(engine)
        self.remote = cloud.device(name)

    def sync(self):
        return NotesSync(self.session, Vault(self.root), self.remote).run()

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())

    def read(self, path: str) -> str:
        return (self.root / path).read_bytes().decode()

    def notes(self) -> list[str]:
        return [n.path for n in Vault(self.root).notes()]


@pytest.fixture
def cloud():
    return FakeCloud()


@pytest.fixture
def pcs(tmp_path, cloud):
    return Pc(tmp_path, cloud, "pc"), Pc(tmp_path, cloud, "vps")


def test_nota_sobe_e_desce_igual_byte_a_byte(pcs, cloud):
    pc, vps = pcs
    pc.write("Projetos/Ata.md", "# Ata\r\nlinha com acento: ção\n")
    report = pc.sync()
    assert report.sent == 1 and cloud.notes["Projetos/Ata.md"]["body"].startswith("# Ata\r\n")

    assert vps.sync().received == 1
    assert (vps.root / "Projetos/Ata.md").read_bytes() == (pc.root / "Projetos/Ata.md").read_bytes()
    # O que desceu não volta a subir.
    assert vps.sync().sent == 0 and len(vps.remote.pushes) == 0


def test_sem_mudanca_nada_e_relido_nem_enviado(pcs):
    pc, _ = pcs
    pc.write("A.md", "um")
    pc.sync()
    pushes = len(pc.remote.pushes)
    assert pc.sync().sent == 0 and len(pc.remote.pushes) == pushes


def test_edicao_na_outra_ponta_chega_aqui(pcs):
    pc, vps = pcs
    pc.write("A.md", "um")
    pc.sync(), vps.sync()
    vps.write("A.md", "um\ndois, escrito pelo agente")
    assert vps.sync().sent == 1
    assert pc.sync().received == 1
    assert pc.read("A.md") == "um\ndois, escrito pelo agente"
    assert pc.notes() == ["A.md"]


def test_as_duas_pontas_editam_nada_se_perde(pcs):
    pc, vps = pcs
    pc.write("A.md", "base")
    pc.sync(), vps.sync()
    vps.write("A.md", "versão da vps")
    vps.sync()
    pc.write("A.md", "versão do pc")
    report = pc.sync()

    assert pc.read("A.md") == "versão da vps"
    assert len(report.conflicts) == 1 and "(conflito" in report.conflicts[0]
    assert pc.read(report.conflicts[0]) == "versão do pc"
    # A cópia do conflito sobe como nota nova e chega na outra ponta.
    vps.sync()
    assert vps.read(report.conflicts[0]) == "versão do pc"
    assert vps.read("A.md") == "versão da vps"


def test_apagar_aqui_apaga_la_pela_lixeira(pcs, cloud):
    pc, vps = pcs
    pc.write("A.md", "um")
    pc.write("B.md", "dois")
    pc.sync(), vps.sync()
    os.remove(pc.root / "A.md")
    pc.sync()
    assert cloud.notes["A.md"]["deleted"]
    vps.sync()
    assert vps.notes() == ["B.md"]
    assert list((vps.root / ".lixeira").rglob("A.md"))  # recuperável


def test_editar_vence_apagar(pcs):
    pc, vps = pcs
    pc.write("A.md", "um")
    pc.sync(), vps.sync()
    os.remove(pc.root / "A.md")
    pc.sync()
    vps.write("A.md", "um, com mais coisa")
    vps.sync()
    assert vps.read("A.md") == "um, com mais coisa"
    pc.sync()
    assert pc.read("A.md") == "um, com mais coisa"


def test_cofre_fora_do_ar_nao_apaga_a_nuvem(pcs, cloud):
    pc, _ = pcs
    for n in range(30):
        pc.write(f"N{n:02}.md", f"nota {n}")
    pc.sync()
    for n in range(30):
        os.remove(pc.root / f"N{n:02}.md")
    report = pc.sync()
    assert report.held_deletions == 30
    assert not any(note["deleted"] for note in cloud.notes.values())


def test_pasta_do_cofre_sumida_nao_faz_nada(tmp_path, cloud):
    pc = Pc(tmp_path, cloud, "pc")
    pc.write("A.md", "um")
    pc.sync()
    os.remove(pc.root / "A.md")
    pc.root.rmdir()
    assert pc.sync().sent == 0 and not cloud.notes["A.md"]["deleted"]


def test_pastas_de_sistema_e_notas_grandes_ficam_de_fora(pcs, cloud):
    pc, _ = pcs
    pc.write(".gestao/ponte.md", "segredo")
    pc.write("Chats/.dados/x.md", "interno")
    pc.write("Grande.md", "x" * 1_000_001)
    pc.write("Ok.md", "ok")
    report = pc.sync()
    assert list(cloud.notes) == ["Ok.md"] and report.skipped == ["Grande.md"]


def test_caminho_malicioso_da_nuvem_e_recusado(pcs, cloud, tmp_path):
    pc, _ = pcs
    cloud._write("outro", "../fora.md", "x", False)
    cloud._write("outro", ".gestao/dentro.md", "x", False)
    report = pc.sync()
    assert len(report.errors) == 2
    assert not (tmp_path / "fora.md").exists() and not (pc.root / ".gestao").exists()


def test_banco_novo_com_cofre_igual_nao_duplica(tmp_path, cloud):
    pc = Pc(tmp_path, cloud, "pc")
    pc.write("A.md", "um")
    pc.sync()
    pc.session.query(VaultNote).delete()
    pc.session.commit()
    report = pc.sync()
    assert report.conflicts == [] and pc.notes() == ["A.md"] and cloud.rev == 1
