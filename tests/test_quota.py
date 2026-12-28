"""Cota dos agentes: o evento do Claude Code e a saída do `agy usage`."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from gestao.services import agent_stream, quota


def test_claude_event_is_kept_and_expires(tmp_path):
    file = tmp_path / "cota.json"
    quota.configure(file)
    soon = datetime.now(UTC) + timedelta(hours=2)
    reader = agent_stream.Reader()
    event = {
        "type": "rate_limit_event",
        "rate_limit_info": {
            "status": "allowed_warning",
            "resetsAt": int(soon.timestamp()),
            "rateLimitType": "five_hour",
            "utilization": 0.91,
        },
    }
    assert reader.feed(json.dumps(event) + "\n") == []
    row = quota.claude()["rows"][0]
    assert row["window"] == "5 horas" and row["state"] == "perto" and row["used_percent"] == 91
    assert json.loads(file.read_text(encoding="utf-8"))["five_hour"]["status"] == "allowed_warning"

    # Passada a hora de renovar, a leitura antiga não diz mais que está perto.
    later = quota.claude(now=soon + timedelta(minutes=1))["rows"][0]
    assert later["renewed"] and later["state"] == "ok" and later["used_percent"] is None

    quota.configure(file)  # o app reabre e lê o que ficou guardado
    assert quota.claude()["known"]
    quota.configure(None)


def test_antigravity_usage_is_parsed(tmp_path, monkeypatch):
    exe = tmp_path / "agy.exe"
    exe.write_text("")
    quota.configure(None, f"{exe} -p {{prompt}}")
    out = {
        "command": {
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "window": "weekly",
                                "remaining_fraction": 0,
                                "reset_time": "2026-12-15T20:32:15Z",
                            },
                            {"window": "5h", "disabled": True, "remaining_fraction": 0.85},
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [{"window": "5h", "remaining_fraction": 0.12}],
                    },
                ]
            }
        }
    }
    calls = []

    def run(args, **_kw):
        calls.append(args)
        return SimpleNamespace(stdout="aviso\n" + json.dumps(out))

    monkeypatch.setattr(quota.subprocess, "run", run)
    rows = quota.antigravity(fresh=True)["rows"]
    assert calls[0][1:] == ["usage", "--json"]
    assert [(r["group"], r["window"], r["left_percent"], r["state"]) for r in rows] == [
        ("Gemini Models", "semanal", 0, "bloqueado"),
        ("Claude and GPT models", "5 horas", 12, "perto"),
    ]
    quota.antigravity()  # dentro de um minuto, não pergunta de novo
    assert len(calls) == 1
    text = quota.text(fresh=False)
    assert "resta 0%" in text and "Sem leitura ainda" in text
    quota.configure(None)


def test_unknown_limit_keys_get_a_readable_name():
    from gestao.services.quota import window_label

    assert window_label("seven_day") == "semanal"
    assert window_label("seven_day_overage_included") == "semanal (uso extra)"
    assert window_label("seven_day_opus") == "semanal (Opus)"
    assert window_label("five_hour_algo_novo") == "5 horas"
    assert window_label("outro_limite") == "outro limite"
    assert window_label("") == "limite"
