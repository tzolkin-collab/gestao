"""Os testes de JavaScript (tests/js, `node --test`) rodam junto com a suíte."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent


@pytest.mark.skipif(shutil.which("node") is None, reason="precisa do Node para os testes de JS")
def test_javascript_suite():
    files = sorted(str(f) for f in (ROOT / "js").glob("*.test.mjs"))
    assert files, "nenhum teste de JS encontrado"
    run = subprocess.run(  # noqa: S603
        [shutil.which("node"), "--test", *files],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=ROOT.parent,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-2000:]
