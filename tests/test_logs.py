"""Rotação dos logs: uma semana de histórico, não só as últimas aberturas."""

import os
import time

from gestao import logs


def _open(log, text):
    logs.rotate(log)
    log.write_text(text, encoding="utf-8")


def test_a_day_of_restarts_keeps_the_morning(tmp_path):
    log = tmp_path / "server.log"
    for n in range(12):
        _open(log, f"abertura {n}")
    assert (tmp_path / "server.11.log").read_text(encoding="utf-8") == "abertura 0"


def test_old_logs_leave_but_the_last_five_stay(tmp_path):
    log = tmp_path / "server.log"
    for n in range(9):
        _open(log, f"abertura {n}")
    month_ago = time.time() - 30 * 86400
    for f in tmp_path.glob("server.*.log"):
        os.utime(f, (month_ago, month_ago))
    _open(log, "hoje")
    names = sorted(f.name for f in tmp_path.glob("server.*.log"))
    assert names == [f"server.{n}.log" for n in range(1, 6)]
