"""O chat enxuto: erro de CLI vira aviso (e o agente sem cota sai dos turnos), ruído e
negociação ficam fora da nota legível, e pedido curto vai para um agente só."""

import json
import sys
from datetime import datetime

import pytest

from gestao.config import PROJECT_ROOT
from gestao.services import agent_prompts, agents
from gestao.services.agent_stream import Reader

NOW = datetime(2026, 12, 10, 14, 0)

LIMITED = r"""
import sys
sys.stdin.reconfigure(encoding="utf-8")
me, t = sys.argv[1], sys.stdin.read()
if me == "claude":
    print("You've hit your session limit · resets 3pm (America/Sao_Paulo)")
elif "resposta única do turno" in t:
    print("juntei")
else:
    print("fiz sozinho")
"""


def _pair(tmp_path, source=LIMITED):
    script = tmp_path / "fake.py"
    script.write_text(source, encoding="utf-8")
    return [
        agents.Agent(k, agents.AGENTS[k], f'"{sys.executable}" "{script}" {k}')
        for k in ("claude", "antigravity")
    ]


def test_cli_errors_are_told_apart_from_answers():
    session = agents.cli_failure(
        "You've hit your session limit · resets 3pm (America/Sao_Paulo)", NOW
    )
    assert session == {
        "kind": "limite",
        "why": "You've hit your session limit · resets 3pm (America/Sao_Paulo)",
        "until": "2026-12-10T15:00",
    }
    weekly = agents.cli_failure("You've hit your weekly limit · resets Dec 14, 9am", NOW)
    assert weekly["until"] == "2026-12-14T09:00"
    # Hora que já passou hoje é a de amanhã; sem hora na mensagem, um intervalo padrão.
    assert agents.cli_failure("You've hit your session limit · resets 9:30am", NOW)["until"] == (
        "2026-12-11T09:30"
    )
    assert agents.cli_failure("You've hit your weekly limit", NOW)["until"] == "2026-12-11T02:00"
    assert agents.cli_failure("OAuth token has expired. Please run /login", NOW)["kind"] == "login"
    denied = agents.cli_failure("jetski: permission for git push in headless mode: auto-denied")
    assert denied["kind"] == "permissao" and "until" not in denied
    model = agents.cli_failure("invalid model selection: flash conflicts with --effort")
    assert model["kind"] == "modelo" and "until" not in model
    assert agents.cli_failure("Subi a API e conferi o login.") is None
    # Uma resposta de verdade que cita o erro não é o erro.
    assert agents.cli_failure("O push foi auto-denied. " + "Segue o que fiz. " * 60) is None


def test_reader_drops_cli_progress_lines():
    reader = Reader()
    events = reader.feed("pronto\nroot agent idle; waiting for 1 background task(s)\nfim\n")
    assert reader.answer == "pronto\nfim"
    assert [e["delta"] for e in events] == ["pronto\n", "fim\n"]


def test_agent_out_of_quota_leaves_and_the_other_answers_alone(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    pair = _pair(tmp_path)
    lines = [
        json.loads(x)
        for x in agents.run_turn(
            store, chat["id"], "Façam em dupla a tela e a API", pair, tmp_path, 30
        )
    ]
    # Sem a etapa de juntar: quem sobrou responde sozinho.
    assert [x["phase"] for x in lines if x.get("start")] == ["mesa", "mesa"]
    failed = next(x for x in lines if x.get("error"))
    assert failed["agent"] == "claude" and "sem cota" in failed["note"]
    saved = store.get(chat["id"])
    notice = next(m for m in saved["messages"] if m.get("error"))
    assert notice["role"] == "claude" and notice["error"] == "limite"
    assert "hit your" not in notice["text"] and "Antigravity segue sozinho" in notice["text"]
    answer = next(m for m in saved["messages"] if m["role"] == "antigravity")
    assert answer["text"] == "fiz sozinho" and "phase" not in answer
    assert agents.is_down(saved, "claude", NOW) or saved["down"]["claude"]["until"]

    # No pedido seguinte o Claude nem é chamado, e não há segundo aviso.
    saved["down"]["claude"]["until"] = "2999-01-01T00:00"
    store.save(saved)
    again = [
        json.loads(x)
        for x in agents.run_turn(store, chat["id"], "Faz o rodapé e o menu", pair, tmp_path, 30)
    ]
    assert {x["agent"] for x in again if x.get("start")} == {"antigravity"}
    after = store.get(chat["id"])["messages"]
    assert sum(1 for m in after if m.get("error")) == 1

    # Quando a hora chega, ele volta a ser chamado.
    saved = store.get(chat["id"])
    saved["down"]["claude"]["until"] = "2000-01-01T00:00"
    store.save(saved)
    back = [
        json.loads(x)
        for x in agents.run_turn(
            store, chat["id"], "Façam em dupla o cabeçalho e a busca", pair, tmp_path, 30
        )
    ]
    assert {x["agent"] for x in back if x.get("start")} == {"antigravity", "claude"}


def test_single_agent_out_of_quota_is_covered_by_the_other_chosen(tmp_path):
    """Pedido curto vai para um só; se ele está sem cota, o outro escolhido assume."""
    store = agents.ChatStore(tmp_path)
    pair = _pair(tmp_path)
    chat = store.create()
    # Chamado pelo nome, o pedido vai só para o Claude, que está sem cota.
    list(agents.run_turn(store, chat["id"], "@Claude Eai?", pair, tmp_path, 30))
    replies = [m for m in store.get(chat["id"])["messages"] if m["role"] != "user"]
    assert replies[-2]["error"] == "limite" and replies[-2]["role"] == "claude"
    assert (replies[-1]["role"], replies[-1]["text"]) == ("antigravity", "fiz sozinho")


def test_short_follow_up_goes_back_to_who_answered_last():
    """ "Cadê os vídeos?" depois de o Claude entregar: volta para o Claude, não para o
    outro agente só porque era a vez dele."""
    pair = [agents.Agent(k, agents.AGENTS[k], "x") for k in ("claude", "antigravity")]
    chat = {
        "messages": [
            {"role": "user", "text": "Enriquece a documentação"},
            {"role": "antigravity", "text": "[de acordo]", "phase": "mesa"},
            {"role": "claude", "text": "Criei três páginas."},
            {"role": "user", "text": "Deixa eu ver como ficou"},
        ]
    }
    assert [a.key for a in agents.route("Cadê os vídeos?", pair, chat)] == ["claude"]
    # Resposta morta (sem cota) não conta: vale a última de verdade.
    chat["messages"].append({"role": "antigravity", "text": "sem cota", "error": "limite"})
    assert [a.key for a in agents.route("E aí?", pair, chat)] == ["claude"]
    # Chamado pelo nome, vai quem foi chamado.
    assert [a.key for a in agents.route("@Antigravity e aí?", pair, chat)] == ["antigravity"]


def test_short_request_without_action_goes_to_one_agent(tmp_path):
    pair = _pair(tmp_path)
    empty = {"messages": []}
    for text in ("Eai?", "preciso ver local", "O que falta para finalizarmos o projeto?"):
        assert len(agents.route(text, pair, empty)) == 1, text
    for text in ("Faça as confs e os testes visuais", "Revise a API", "Corrige o login?"):
        assert len(agents.route(text, pair, empty)) == 2, text
    assert len(agents.route("preciso ver local", pair, empty, files=[{"name": "a.png"}])) == 2
    assert len(agents.route("primeira linha\nsegunda linha", pair, empty)) == 2


PLAN = {
    "contrato": ["rota /leads devolve owner"],
    "etapas": [{"claude": {"tarefas": ["API"], "arquivos": ["api.go"]}}],
}
BLOCK = "```divisao\n" + json.dumps(PLAN) + "\n```"
DELIVERY = (
    'Pronto: rodízio no ar.\n```entrega\n{"resumo": "Pronto: rodízio no ar.", "feito": '
    '[{"quem": "claude", "o_que": "API"}], "como_ver": ["abra /leads"], "arquivos": ["api.go"], '
    '"verificado": ["cliquei em Atribuir"], "pendente": []}\n```'
)


def test_note_keeps_only_what_was_said_to_the_user(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    chat["messages"] = [
        {"role": "user", "text": "Faz o rodízio"},
        {"role": "claude", "text": "analisei", "phase": "analise"},
        {"role": "claude", "text": f"proponho\n{BLOCK}", "phase": "propor", "plan": PLAN},
        {"role": "antigravity", "text": f"ajusto\n{BLOCK}", "phase": "revisar", "plan": PLAN},
        {"role": "user", "auto": "divisao", "text": "Divisão combinada", "plan": PLAN},
        {"role": "user", "auto": "divisao", "text": "Divisão combinada", "plan": PLAN},
        {"role": "claude", "text": "fiz a API", "phase": "execucao"},
        {"role": "claude", "text": DELIVERY, "phase": "entrega"},
        {"role": "user", "text": "E a tela?"},
        {"role": "claude", "text": "minha parte", "phase": "mesa"},
        {"role": "antigravity", "text": "[de acordo]", "phase": "mesa"},
        {
            "role": "claude",
            "text": "A tela está pronta.\nroot agent idle; waiting for 2 background task(s)",
            "phase": "unir",
        },
        {"role": "antigravity", "text": "[de acordo]", "round": 2},
        {"role": "claude", "text": "ainda escrevendo", "partial": True},
    ]
    store.save(chat)
    note = next((tmp_path / "Chats").glob("*.md")).read_text(encoding="utf-8")
    assert note.count("### Divisão combinada") == 1
    assert "- Contrato: rota /leads devolve owner" in note and "- Claude Code: API" in note
    for gone in ("```divisao", "proponho", "ajusto", "analisei", "fiz a API", "minha parte"):
        assert gone not in note, gone
    assert "[de acordo]" not in note and "root agent idle" not in note
    assert "ainda escrevendo" not in note
    # A ficha da entrega vira itens; o resumo, que repete o texto, não entra duas vezes.
    assert "```entrega" not in note and note.count("Pronto: rodízio no ar.") == 1
    assert "- Como ver: abra /leads" in note and "- Verificado: cliquei em Atribuir" in note
    assert "A tela está pronta." in note
    # A conversa guardada continua inteira.
    assert len(store.get(chat["id"])["messages"]) == 14


def test_clicked_option_carries_its_question(tmp_path):
    store = agents.ChatStore(tmp_path)
    chat = store.create()
    solo = [agents.Agent("claude", "Claude Code", f'"{sys.executable}" -c "print(1)"')]
    meta = {"answers": "Qual banco uso na prévia?"}
    list(agents.run_turn(store, chat["id"], "Isolado em memória", solo, tmp_path, 30, meta=meta))
    saved = store.get(chat["id"])
    assert saved["messages"][0]["answers"] == "Qual banco uso na prévia?"
    assert '(resposta à pergunta: "Qual banco uso na prévia?")' in agents.transcript(saved)


def test_prompt_tells_agents_how_to_answer_and_that_gestao_writes(tmp_path):
    chat = {"messages": [{"role": "user", "text": "oi"}], "options": {}}
    agent = agents.Agent("claude", "Claude Code", "claude")
    prompt = agent_prompts._prompt(chat, agent, [], tmp_path, tmp_path)
    for piece in ("criar(colecao, campos)", "desfazer(seq)", "Comece pelo resultado", "verificado"):
        assert piece in prompt, piece


def test_antigravity_effort_follows_the_model_family():
    """No Antigravity o nível vai no nome do modelo: o esforço da conversa troca o sufixo
    pelo nível mais próximo que a família tem, e a flag `--effort` não vai junto."""
    from gestao.services.agents import fit_effort

    known = ["gemini-4-carbon-low", "gemini-4-carbon-medium", "gemini-4-carbon-high"]
    assert fit_effort("gemini-4-carbon-medium", "max", known) == ("gemini-4-carbon-high", "")
    assert fit_effort("gemini-4-carbon-high", "low", known) == ("gemini-4-carbon-low", "")
    assert fit_effort("gemini-4-carbon-high", "", known) == ("gemini-4-carbon-high", "")
    assert fit_effort("gemini-4-carbon-high", "xhigh", []) == ("gemini-4-carbon-high", "")
    assert fit_effort("gemini-pro-orchestrator", "high", known) == ("gemini-pro-orchestrator", "")
    assert fit_effort("", "high", known) == ("", "high")


def test_login_failure_does_not_lock_the_agent_out():
    """Sem login o aviso sai, mas o agente não fica de fora: quem acabou de entrar de novo
    não espera 10 minutos para ser chamado."""
    failure = agents.cli_failure(
        "Failed to authenticate: OAuth session expired and could not be refreshed", NOW
    )
    assert failure["kind"] == "login" and "until" not in failure
    chat = {"down": {"claude": failure}}
    assert not agents.is_down(chat, "claude", NOW)


def test_child_cli_does_not_inherit_another_claude_session():
    """Servidor aberto de dentro de uma sessão do Claude: o CLI filho não recebe as
    variáveis dela (a de renovação pelo hospedeiro derruba o login), só as da pessoa."""
    inside = {
        "PATH": "x",
        "CLAUDECODE": "1",
        "CLAUDE_CODE_SDK_HAS_HOST_AUTH_REFRESH": "1",
        "CLAUDE_CODE_SESSION_ID": "abc",
        "CLAUDE_AGENT_SDK_VERSION": "1",
        "CLAUDE_PID": "9",
        "CLAUDE_CODE_OAUTH_TOKEN": "t",
        "CLAUDE_CONFIG_DIR": "c",
        "ANTHROPIC_BASE_URL": "u",
    }
    assert set(agents.clean_env(inside)) == {
        "PATH",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CONFIG_DIR",
        "ANTHROPIC_BASE_URL",
    }
    # Fora de uma sessão, o que a pessoa configurou com esse prefixo fica.
    outside = {"PATH": "x", "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "9"}
    assert agents.clean_env(outside) == outside


def test_antigravity_quota_reset_in_hours():
    failure = agents.cli_failure(
        "RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 66h21m4s.", NOW
    )
    assert failure["kind"] == "limite"
    assert failure["until"] == "2026-12-13T08:21"  # 10/12 14:00 + 66h21m


def test_duo_part_loses_blocks_meant_for_the_user():
    """Na fase em dupla, a parte de cada agente é um relato: botões e quadros saem dela."""
    part = (
        "Fiz o passo 1 e conferi no ar.\n\n```opcoes\n"
        '{"pergunta": "Por onde?", "opcoes": ["A", "B"]}\n```\n\nPendente: passo 2.\n'
        "```widget\n<div>x</div>\n```"
    )
    clean = agents.internal_part(part)
    assert clean == "Fiz o passo 1 e conferi no ar.\n\nPendente: passo 2."
    assert agents.internal_part("```opcoes\n{}\n```") == "```opcoes\n{}\n```"  # nunca vazio
    assert "Não escreva na mesa nada dirigido ao usuário" in agent_prompts._MESA
    assert "pergunta do bloco proximo" in agent_prompts._DELIVER_MESA


def test_mesa_refuses_long_notes_and_asks_to_the_user():
    from gestao.services import mesa

    mesa.open_board("c1")
    try:
        mesa.write("c1", "claude", "Peguei o passo 1; mexo em apps/api.")
        with pytest.raises(ValueError, match="longa demais"):
            mesa.write("c1", "claude", "x" * (mesa.NOTE_LIMIT + 1))
        with pytest.raises(ValueError, match="só entre os agentes"):
            mesa.write("c1", "antigravity", "```opcoes\n{}\n```")
        mesa.write("c1", mesa.USER, "y" * 2000)  # o recado do usuário não tem esse limite
    finally:
        mesa.close_board("c1")


def test_agent_knows_the_app_it_runs_in(tmp_path):
    """ "O projeto da IDE em que estamos conversando" é o app de gestão, não um cliente."""
    agent = agents.Agent("claude", "Claude Code", "claude")
    chat = {"messages": [{"role": "user", "text": "Vocês veem o projeto da id?"}], "options": {}}

    def prompt(folder):
        return agent_prompts._prompt(chat, agent, [], tmp_path / "cofre", folder)

    for folder in (PROJECT_ROOT, PROJECT_ROOT / "src", PROJECT_ROOT.parents[1], tmp_path):
        assert f"código em {PROJECT_ROOT}" in prompt(folder)
        assert '"a IDE"' in prompt(folder)
    assert "A pasta atual é a dele." in prompt(PROJECT_ROOT)
    assert "Ele fica dentro da pasta atual" in prompt(PROJECT_ROOT.parents[1])
    # Num projeto de cliente, a pasta atual não é a do app.
    assert "A pasta atual é a dele." not in prompt(tmp_path)
    assert "Ele fica dentro da pasta atual" not in prompt(tmp_path)


DENIED = r"""
import sys
sys.stdin.reconfigure(encoding="utf-8")
me, t = sys.argv[1], sys.stdin.read()
if me == "antigravity":
    print("jetski: no output produced — a tool required the command permission that "
          "headless mode cannot prompt for, so it was auto-denied.")
else:
    print("commit feito e enviado")
"""


def test_antigravity_denied_a_command_hands_the_request_to_the_other_agent(tmp_path):
    """ "Commita e sobe" com só o Antigravity na conversa: sem tela ele não roda git
    commit nem push. O pedido não morre ali: o Claude, instalado, assume."""
    store = agents.ChatStore(tmp_path)
    claude, agy = _pair(tmp_path, DENIED)
    chat = store.create()
    pool = {"claude": claude, "antigravity": agy}
    list(agents.run_turn(store, chat["id"], "Commita e sobe", [agy], tmp_path, 30, pool=pool))
    replies = [m for m in store.get(chat["id"])["messages"] if m["role"] != "user"]
    assert [m["role"] for m in replies] == ["antigravity", "claude"]
    assert replies[0]["error"] == "permissao" and "assume o pedido" in replies[0]["text"]
    assert replies[1]["text"] == "commit feito e enviado"
    # Sem outro agente para assumir, o aviso continua dizendo o que fazer.
    alone = store.create()
    list(agents.run_turn(store, alone["id"], "Commita e sobe", [agy], tmp_path, 30))
    last = store.get(alone["id"])["messages"][-1]
    assert last["role"] == "antigravity" and "rode você" in last["text"]


def test_answer_ends_at_the_next_box_and_hook_chatter_stays_out():
    """Depois da caixa `proximo`, o agente respondia ao aviso automático de entrega
    ("Os 22 arquivos são do cofre…", "seguem 4 commits sem push…") em toda resposta."""
    box = '```proximo\n{"pergunta": "Subo?", "botoes": ["Sim"]}\n```'
    text = f"Feito.\n\n{box}\n\nOs 22 arquivos são do cofre.\n\nSeguem 4 commits sem push."
    assert agents._closed(text) == f"Feito.\n\n{box}"
    assert agents._closed(f"Feito.\n\n{box}\n") == f"Feito.\n\n{box}\n"
    assert agents._closed("Sem caixa.\n\nSegue normal.") == "Sem caixa.\n\nSegue normal."

    reader = Reader()
    said = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Feito."}}
    reader.feed(json.dumps({"type": "stream_event", "event": said}) + "\n")
    hook = {"type": "user", "message": {"role": "user", "content": "Stop hook feedback:\nAntes"}}
    reader.feed(json.dumps(hook) + "\n")
    said["delta"]["text"] = "Os 22 arquivos são do cofre."
    assert reader.feed(json.dumps({"type": "stream_event", "event": said}) + "\n") == []
    assert reader.answer == "Feito."


def test_connector_result_with_media_gets_a_player_and_shell_output_does_not():
    """A voz que o ElevenLabs devolve vira player no chat; um endereço num log de terminal, não."""
    mp3 = "https://cdn.exemplo.com/gen/abc/content.mp3?Expires=1798074000&Signature=x_y="
    png = "https://cdn.exemplo.com/capa.PNG"

    def run(name: str, output: str) -> dict:
        reader = Reader()
        use = {"type": "tool_use", "id": "t1", "name": name, "input": {"prompt": "oi"}}
        reader.feed(json.dumps({"type": "assistant", "message": {"content": [use]}}) + "\n")
        result = {
            "type": "tool_result",
            "tool_use_id": "t1",
            "content": [{"type": "text", "text": output}],
        }
        events = reader.feed(json.dumps({"type": "user", "message": {"content": [result]}}) + "\n")
        return events[-1]["step"]

    body = json.dumps(
        {"audio": mp3, "again": mp3, "cover": png, "page": "https://exemplo.com/app/flows/1"}
    )
    step = run("mcp__claude_ai_Elevenlabs_MCP__creative_get_flow_run_status", body)
    assert step["media"] == [{"kind": "audio", "url": mp3}, {"kind": "image", "url": png}]
    assert "media" not in run("Bash", f"curl -o a.mp3 {mp3}")
    assert "media" not in run(
        "mcp__gestao__buscar", "nada de mídia aqui: https://exemplo.com/pagina"
    )


def test_turn_records_the_model_the_program_reports():
    """O modelo vem do evento de início do Claude; o esforço, do que foi pedido a ele."""
    from gestao.services import agents

    reader = Reader()
    list(reader.feed('{"type":"system","subtype":"init","session_id":"s1","model":"claude-x"}\n'))
    assert reader.model == "claude-x"
    assert agents._asked(["-p", "--model", "sonnet", "--effort", "high"]) == {
        "model": "sonnet",
        "effort": "high",
    }
    assert agents._asked(["-p"]) == {}
