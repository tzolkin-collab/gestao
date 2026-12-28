"""A dupla por padrão: um agente executa, o outro só confere o que mexeu em arquivo."""

import json
import sys

from gestao.services import agents
from gestao.services.agent_stream import Reader

FAKE = r"""
import sys
sys.stdin.reconfigure(encoding="utf-8")
me, t = sys.argv[1], sys.stdin.read()
if "Você é o conferente" in t:
    print(sys.argv[2])
elif "apontou os problemas" in t:
    print(f"corrigi, {me}")
else:
    if "pelo terminal" in t:  # escreve sem Edit nem Write, como um `cat > arquivo`
        open("saida.txt", "w").write("feito")
    if "retoque" in t:
        open("pagina.html", "a").write("<p>ok</p>")
    print("AVISADO" if "confere o resultado depois de você" in t else "SEM AVISO")
    print(f"respondi {me}")
"""


def _pair(tmp_path, verdict):
    script = tmp_path / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    return [
        agents.Agent(k, k.title(), f'"{sys.executable}" "{script}" {k} "{verdict}"')
        for k in ("claude", "antigravity")
    ]


def _run(tmp_path, text, verdict="[de acordo] abri em 1280 e 390"):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    run = agents.run_turn(store, chat["id"], text, _pair(tmp_path, verdict), tmp_path, 30)
    starts = [(x["agent"], x["phase"]) for x in map(json.loads, run) if x.get("start")]
    return starts, store.get(chat["id"])["messages"]


def test_without_file_changes_only_one_agent_runs(tmp_path):
    starts, saved = _run(tmp_path, "Faz um resumo do projeto e organiza as ideias")
    assert len(starts) == 1 and starts[0][1] == ""
    assert [m["role"] for m in saved] == ["user", starts[0][0]]


def test_the_other_agent_checks_what_changed_files(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "changed_files", lambda steps: ["site/index.html"])
    starts, saved = _run(tmp_path, "Faz a tela e a API")
    doer, checker = starts[0][0], starts[1][0]
    assert doer != checker and [p for _, p in starts] == ["", "conferir"]
    assert saved[-1]["phase"] == "conferir" and saved[-1]["text"].startswith("[de acordo]")


def test_a_file_written_by_a_command_is_checked_too(tmp_path):
    starts, saved = _run(tmp_path, "Faz o arquivo pelo terminal e grava a saída")
    assert [p for _, p in starts] == ["", "conferir"]
    assert (tmp_path / "saida.txt").read_text() == "feito"


def test_a_touch_up_is_not_worth_a_checker(tmp_path):
    (tmp_path / "pagina.html").write_text("<h1>Titulo</h1>", encoding="utf-8")
    starts, saved = _run(tmp_path, "Faz um retoque na página e organiza o texto")
    assert [p for _, p in starts] == [""]
    assert "<p>ok</p>" in (tmp_path / "pagina.html").read_text()
    # Quem executa sabe que há um conferente: não pergunta se deve conferir.
    assert saved[-1]["text"].startswith("AVISADO")


def test_faults_send_the_work_back_once(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "changed_files", lambda steps: ["site/index.html"])
    starts, saved = _run(tmp_path, "Faz a tela e a API", "- cortado em 390")
    assert [p for _, p in starts] == ["", "conferir", "corrigir"]
    assert starts[2][0] == starts[0][0] and saved[-1]["text"].startswith("corrigi")
    assert "não tire capturas" not in agents._prompt(
        {"messages": saved, "options": {}},
        _pair(tmp_path, "x")[0],
        ["B"],
        tmp_path,
        tmp_path,
        phase="conferir",
        owner="site/index.html",
    )
    # A continuação curta volta para quem executou, não para o conferente.
    pair = _pair(tmp_path, "x")
    chat = {"messages": saved[:3]}
    assert agents._last_speaker(chat, pair).key == starts[0][0]


def test_when_the_doer_cannot_answer_the_other_takes_the_request(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    out = "print('Failed to authenticate: OAuth session expired and could not be refreshed')"
    pair = [
        agents.Agent("claude", "Claude", f'"{sys.executable}" -c "{out}"'),
        agents.Agent("antigravity", "Antigravity", f'"{sys.executable}" -c "print(\'fiz\')"'),
    ]
    run = agents.run_turn(store, chat["id"], "Faz a tela e a API", pair, tmp_path, 30)
    starts = [x["agent"] for x in map(json.loads, run) if x.get("start")]
    saved = store.get(chat["id"])["messages"]
    assert starts == ["claude", "antigravity"]
    assert saved[1]["error"] == "login" and saved[2]["text"] == "fiz"


def test_asking_for_both_keeps_the_pair():
    assert agents.wants_pair("Façam em dupla a tela e a API")
    assert agents.wants_pair("@claude e @antigravity, vejam isso")
    assert not agents.wants_pair("Faz a tela e a API")


def test_changed_files_come_from_write_tools():
    steps = [
        {"name": "Read", "args": {"file_path": "a.py"}},
        {"name": "Edit", "args": {"file_path": "a.py"}},
        {"name": "edit_file", "args": {"Path": "b.css"}},
        {"name": "Edit", "args": {"file_path": "a.py"}},
    ]
    assert agents.changed_files(steps) == ["a.py", "b.css"]


def test_typed_work_in_a_voice_chat_runs_at_medium():
    voice = {"models": {"claude": "sonnet", "antigravity": "x"}, "effort": "low"}
    spoken = {"role": "user", "text": "quantas tarefas?", "voice": True}
    typed = {"role": "user", "text": "refaz a página"}
    assert agents.typed_after_voice({"messages": [spoken]}, voice) == voice
    lifted = agents.typed_after_voice({"messages": [spoken, typed]}, voice)
    assert lifted["effort"] == "medium" and lifted["models"] == {"antigravity": "x"}
    # Quem escolheu baixo numa conversa digitada fica com o que escolheu.
    assert agents.typed_after_voice({"messages": [typed]}, voice) == voice


def test_antigravity_failed_step_keeps_the_error_message():
    def step(state, info):
        update = {"step_index": 2, "state": state, "step_type": "tool", "tool_name": "read_file"}
        return json.dumps({"event": "step_update", "step_update": {**update, "tool_info": info}})

    reader = Reader()
    error = {"type": "TOOL_ERROR", "message": "file does not exist"}
    reader.feed(step("ERROR", {"parameters": {"Path": "x.txt"}, "error": error}) + "\n")
    assert reader.steps[0]["state"] == "error"
    assert reader.steps[0]["output"] == "erro: file does not exist"
    reader = Reader()
    out = "Command exited with code 1.\n\nfatal: not a git repository"
    reader.feed(step("DONE", {"parameters": {"CommandLine": "git push"}, "output": out}) + "\n")
    assert reader.steps[0]["state"] == "error" and "fatal" in reader.steps[0]["output"]


GHOST = r"""
import pathlib, sys
sys.stdin.reconfigure(encoding="utf-8")
t = sys.stdin.read()
target = pathlib.Path(sys.argv[1])
if "arquivos que não" in t:
    target.write_text("def soma(a, b):\n    return a + b\n")
    print("agora sim")
else:
    print(f"Criei [calc.py](file:///{target.as_posix()}).")
"""


def test_an_answer_that_cites_a_missing_file_goes_back_to_the_agent(tmp_path):
    script = tmp_path / "ghost.py"
    script.write_text(GHOST, encoding="utf-8")
    target = tmp_path / "obra" / "calc.py"
    target.parent.mkdir()
    solo = [agents.Agent("claude", "Claude", f'"{sys.executable}" "{script}" "{target}"')]
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    run = agents.run_turn(store, chat["id"], "Cria o calc.py com a soma", solo, tmp_path, 30)
    starts = [x["phase"] for x in map(json.loads, run) if x.get("start")]
    saved = store.get(chat["id"])["messages"]
    assert starts == ["", "corrigir"] and target.exists()
    assert saved[1]["text"].startswith("Criei") and saved[2]["text"] == "agora sim"
