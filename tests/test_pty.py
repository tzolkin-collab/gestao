"""O terminal de verdade da bancada: um shell vivo que recebe o que se digita."""

import json
import os
import sys
import threading
import time

import pytest

from gestao.services import pty_sessions

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ConPTY só existe no Windows")


def _read(session, into):
    for raw in session.follow(0):
        into.extend(json.loads(line) for line in raw.decode().splitlines())


def _until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def test_a_program_that_asks_gets_the_answer_typed_later(tmp_path):
    session = pty_sessions.open_session("cmd", tmp_path, dict(os.environ))
    out: list[dict] = []
    reader = threading.Thread(target=_read, args=(session, out), daemon=True)
    reader.start()
    text = lambda: "".join(piece.get("d", "") for piece in out)  # noqa: E731
    try:
        assert _until(lambda: ">" in text())
        session.write("set /p NOME=quem? \r")
        assert _until(lambda: "quem?" in text().split("set /p")[-1])
        session.write("usuário\r")
        session.write("echo ola %NOME%\r")
        assert _until(lambda: "ola usuário" in text())
        # Quem volta para a aba pede só o que falta, a partir de onde parou.
        at = max(piece["at"] for piece in out if "at" in piece)
        session.write("exit\r")
        reader.join(10)
        assert out[-1] == {"exit": 0}
        again = [json.loads(x) for raw in session.follow(at) for x in raw.decode().splitlines()]
        assert again[-1] == {"exit": 0} and "ola usuário" not in json.dumps(again)
    finally:
        pty_sessions.close(session.id)


def test_routes_open_type_and_close(client, tmp_path):
    made = client.post("/api/ai/work/terminal/sessoes", json={"cwd": str(tmp_path), "shell": "cmd"})
    assert made.status_code == 201 and made.json()["cwd"] == str(tmp_path.resolve())
    base = f"/api/ai/work/terminal/sessoes/{made.json()['id']}"
    try:
        assert client.get(base).json()["alive"] is True
        assert client.post(f"{base}/entrada", json={"data": "echo 7 vezes 6\r"}).json() == {
            "ok": True
        }
        assert client.post(f"{base}/tamanho", json={"cols": 120, "rows": 30}).json() == {"ok": True}
        session = pty_sessions.get(made.json()["id"])
        assert _until(lambda: "7 vezes 6" in session._text.split("echo")[-1])
    finally:
        assert client.post(f"{base}/fechar").json() == {"ok": True}
    assert client.get(base).status_code == 404
    bad = client.post("/api/ai/work/terminal/sessoes", json={"cwd": str(tmp_path), "shell": "bash"})
    assert bad.status_code == 422
