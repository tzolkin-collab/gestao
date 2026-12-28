"""A tela PC: só o dono, por uma tela da Gestão, vê e mexe no computador."""

import httpx
import pytest

from gestao.services import desktop, owner_gate, pc_mirror, remote_control
from gestao.services.desktop import Desktop, DesktopError

SCREEN = {"Origin": "http://testserver"}


class Calls:
    """No lugar do Desktop de verdade: guarda o que foi pedido."""

    def __init__(self, enabled=True):
        self.enabled, self.seen = enabled, []

    def status(self):
        return {"enabled": self.enabled, "apps": [], "session": [], "supported": True}

    def call(self, action, params, owner=False):
        if not self.enabled:
            raise DesktopError("O controle do computador está desligado.")
        self.seen.append((action, params, owner))
        return {"feito": "ok", "janela": "Bloco de notas", "app": "notepad.exe"}


def test_acao_sem_origem_e_recusada_e_nada_e_feito(client):
    calls = client.app.state.desktop = Calls()
    for path, body in (
        ("toque", {"x": 0.5, "y": 0.5}),
        ("texto", {"texto": "oi"}),
        ("tecla", {"tecla": "enter"}),
        ("energia", {"acao": "travar"}),
        ("atom", {}),
    ):
        assert client.post(f"/api/pc/{path}", json=body).status_code == 403
    assert calls.seen == []


def test_a_tela_do_app_toca_digita_e_fica_registrado(client, tmp_path):
    calls = client.app.state.desktop = Calls()
    body = {"tela": 2, "x": 0.25, "y": 0.75, "duplo": True}
    answer = client.post("/api/pc/toque", json=body, headers=SCREEN)
    assert answer.json() == {"ok": True, "janela": "Bloco de notas"}
    assert client.post("/api/pc/texto", json={"texto": "minha senha"}, headers=SCREEN).is_success
    assert client.post("/api/pc/tecla", json={"tecla": "ctrl+c"}, headers=SCREEN).is_success
    assert calls.seen == [
        ("tap", {"screen": 2, "fx": 0.25, "fy": 0.75, "button": "esquerdo", "double": True}, True),
        ("type", {"text": "minha senha"}, True),
        ("key", {"key": "ctrl+c"}, True),
    ]
    log = client.get("/api/pc/status").json()["acoes"]
    assert [row["o_que"] for row in log] == [
        "Tecla ctrl+c",
        "Digitou 11 caracteres",  # o texto digitado não vai para o registro
        "Clique duplo em (0.25, 0.75)",
    ]
    assert {row["quem"] for row in log} == {"PC"}


def test_o_celular_pareado_passa_pela_marca_do_tunel(client):
    calls = client.app.state.desktop = Calls()
    marked = dict(owner_gate.mark_headers())
    assert client.post("/api/pc/tecla", json={"tecla": "esc"}, headers=marked).is_success
    assert calls.seen[0][0] == "key"
    assert client.get("/api/pc/status", headers=marked).json()["acoes"][0]["quem"] == "celular"
    forged = {owner_gate.MARK: "chute"}
    assert client.post("/api/pc/tecla", json={"tecla": "esc"}, headers=forged).status_code == 403


def test_com_a_chave_desligada_nada_passa(client):
    client.app.state.desktop = Calls(enabled=False)
    assert client.get("/api/pc/status").json()["ligado"] is False
    assert client.post("/api/pc/tecla", json={"tecla": "esc"}, headers=SCREEN).status_code == 409
    assert (
        client.post("/api/pc/energia", json={"acao": "travar"}, headers=SCREEN).status_code == 409
    )
    assert client.get("/api/pc/tela").status_code == 409


def test_o_tunel_marca_o_aparelho_e_descarta_a_marca_que_vem_de_fora():
    seen = {}

    def app(request):
        seen["mark"] = request.headers.get_list(owner_gate.MARK)
        return httpx.Response(200, json={})

    job = {"path": "/api/pc/tecla", "method": "POST", "headers": [[owner_gate.MARK, "chute"]]}
    with httpx.Client(transport=httpx.MockTransport(app)) as local:
        remote_control.answer(job, local, 8400, lambda *_: True)
    assert len(seen["mark"]) == 1 and owner_gate.from_device({owner_gate.MARK: seen["mark"][0]})
    assert remote_control._allowed_remote_path("/api/pc/tela")
    assert not remote_control._allowed_remote_path("/api/computer/call")


def test_dono_nao_recebe_caixa_de_aprovacao_mas_nao_chega_ao_cofre_de_senhas(tmp_path):
    asked = []
    desk = Desktop(tmp_path, ask=lambda app, what: asked.append(app) or "deny")
    desk._owner = True
    desk._allowed(1, "notepad.exe", "clicar")
    desk._allowed(1, "", "clicar")
    with pytest.raises(DesktopError, match="senhas"):
        desk._allowed(1, "1password.exe", "clicar")
    assert asked == []
    desk._owner = False
    with pytest.raises(DesktopError, match="negou"):
        desk._allowed(1, "notepad.exe", "clicar")


def test_o_toque_em_fracao_vira_o_pixel_da_captura(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "_frame", lambda screen: ((1920, 0, 2560, 1440, 0.5), 2, 2))
    desk = Desktop(tmp_path)
    assert desk._spot(2, 0.5, 0.25) == (640.0, 180.0)
    x, y = desk._spot(2, 7, -3)  # fora da imagem: fica na borda, dentro da tela
    assert 0 <= x < 1280 and y == 0


def test_energia_roda_o_comando_certo_e_recusa_o_desconhecido():
    ran = []

    def run(command, **_):
        ran.append(command)
        return type("Done", (), {"returncode": 0, "stderr": ""})()

    assert pc_mirror.power("desligar", run) == "Desliga em 30 segundos."
    assert ran == [["shutdown", "/s", "/t", "30"]]
    with pytest.raises(DesktopError):
        pc_mirror.power("formatar", run)
    assert len(ran) == 1


def test_atom_devolve_a_conversa_e_cria_uma_quando_nao_ha(client):
    assert client.get("/api/pc/atom").json()["chat"] == ""
    made = client.post("/api/pc/atom", headers=SCREEN).json()["chat"]
    assert made and client.get(f"/api/ai/chats/{made}").json()["title"] == "Atom"


def test_a_pagina_abre_e_esta_no_menu(client):
    page = client.get("/pc").text
    assert "data-pc-img" in page and 'href="/pc"' in page


def test_resposta_longa_do_atom_chega_pelo_fim():
    from gestao.api.pc import ending

    assert ending("curta") == "curta"
    long = "\n\n".join(["Vou procurar. " * 30, "Li as notas. " * 30, "A resposta é 42."])
    assert ending(long).startswith("… ") and ending(long).endswith("A resposta é 42.")
    assert "Vou procurar" not in ending(long)


def test_o_que_o_dono_faz_pela_aba_da_conversa_fica_anotado_nela(client):
    client.app.state.desktop = Calls()
    chat = client.post("/api/ai/chats", json={}).json()["id"]
    for key in ("esc", "enter"):
        body = {"tecla": key, "chat": chat}
        assert client.post("/api/pc/tecla", json=body, headers=SCREEN).is_success
    body = {"texto": "segredo", "chat": chat}
    assert client.post("/api/pc/texto", json=body, headers=SCREEN).is_success
    messages = client.get(f"/api/ai/chats/{chat}").json()["messages"]
    assert len(messages) == 1  # ações seguidas: uma anotação só, uma linha por ação
    note = messages[0]
    assert (note["role"], note["auto"]) == ("user", "pc")
    lines = note["text"].splitlines()
    assert [line.split(" ", 2)[2] for line in lines] == [
        "Tecla esc · Bloco de notas",
        "Tecla enter · Bloco de notas",
        "Digitou 7 caracteres · Bloco de notas",
    ]
    assert "segredo" not in note["text"]
    # Sem conversa (a página PC) e com conversa que não existe: a ação vale, nada quebra.
    assert client.post("/api/pc/tecla", json={"tecla": "esc"}, headers=SCREEN).is_success
    gone = {"tecla": "esc", "chat": "0" * 32}
    assert client.post("/api/pc/tecla", json=gone, headers=SCREEN).is_success


def test_a_aba_pc_esta_no_painel_das_sessoes_e_na_barra_de_baixo(client):
    page = client.get("/ia").text
    assert 'data-work-tab="pc"' in page and "data-pc-pane" in page and "data-pc-img" in page
    assert 'href="/pc" aria-label="PC"' in page


def test_quadro_igual_nao_viaja_de_novo(client, monkeypatch):
    client.app.state.desktop = Calls()
    client.app.state.desktop._front = lambda: {"janela": "x", "app": "notepad.exe"}
    pixels = {"now": b"primeiro"}
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(desktop, "_frame", lambda screen: ((0, 0, 1920, 1080, 1.0), 1, 2))
    monkeypatch.setattr(desktop, "_grab", lambda frame: (pixels["now"], 960, 540))
    monkeypatch.setattr(pc_mirror, "jpeg", lambda png: (b"JPEG:" + png, "image/jpeg"))
    first = client.get("/api/pc/tela")
    assert first.status_code == 200 and first.content == b"JPEG:primeiro"
    mark = first.headers["X-Marca"]
    same = client.get(f"/api/pc/tela?sabe={mark}")
    assert same.status_code == 204 and same.content == b"" and same.headers["X-Marca"] == mark
    assert same.headers["X-Telas"] == "2"
    pixels["now"] = b"mudou"
    changed = client.get(f"/api/pc/tela?sabe={mark}")
    assert changed.status_code == 200 and changed.headers["X-Marca"] != mark


def test_o_fluxo_manda_so_quadro_que_mudou_e_fecha_sozinho(monkeypatch):
    import json

    now = {"t": 0.0}
    pixels = iter([b"a", b"a", b"b", b"b"])
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(desktop, "_frame", lambda screen: ((0, 0, 1920, 1080, 1.0), 1, 1))
    monkeypatch.setattr(desktop, "_grab", lambda frame: (next(pixels), 960, 540))
    monkeypatch.setattr(pc_mirror, "jpeg", lambda png: (b"J" + png, "image/jpeg"))
    desk = Calls()
    desk._front = lambda: {"janela": "x", "app": "notepad.exe"}

    def sleep(seconds):
        now["t"] += 0.25

    lines = [
        json.loads(line)
        for line in pc_mirror.frames(
            desk, None, 960, rate=4, limit=1.0, clock=lambda: now["t"], sleep=sleep
        )
    ]
    pictures = [line["imagem"] for line in lines if "imagem" in line]
    assert pictures == ["SmE=", "SmI="]  # "Ja" e "Jb": dois quadros para quatro capturas
    assert lines[-1] == {"fim": True}


def test_o_fluxo_avisa_quando_o_controle_esta_desligado(client):
    client.app.state.desktop = Calls(enabled=False)
    response = client.get("/api/pc/fluxo")
    assert response.status_code == 200
    assert "erro" in response.text
