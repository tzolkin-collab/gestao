"""A conversa da voz no widget de sessão e os quadros que o agente desenha nela."""

from pathlib import Path

import pytest

from gestao.services import atom_desk


def _agent(client, action: str, params: dict) -> dict:
    from gestao.api import panel as api

    client.app.dependency_overrides[api.agent_only] = lambda: None
    response = client.post("/api/panel/call", json={"action": action, "params": params})
    assert response.status_code == 200
    return response.json()


def test_what_is_picked_in_the_widget_is_where_the_next_request_goes(client):
    chat = client.post("/api/ai/chats").json()
    assert client.post("/api/atom/sessao/pegar").json() == {"tem": False, "chat": ""}

    assert client.post("/api/atom/sessao", json={"chat": chat["id"]}).status_code == 200
    state = client.get("/api/atom/sessao").json()
    assert state["escolhida"] == chat["id"]
    assert [s["id"] for s in state["sessoes"]] == [chat["id"]]  # aparece mesmo sem ser falada
    assert client.post("/api/atom/sessao/pegar").json() == {"tem": True, "chat": chat["id"]}
    assert client.post("/api/atom/sessao/pegar").json()["tem"] is False  # uma vez só

    client.post("/api/atom/sessao", json={"chat": ""})  # "nova conversa"
    assert client.post("/api/atom/sessao/pegar").json() == {"tem": True, "chat": ""}
    assert client.post("/api/atom/sessao", json={"chat": "nao-existe"}).status_code == 404


def test_the_voice_tells_where_it_is(client):
    chat = client.post("/api/ai/chats").json()
    client.post("/api/atom/sessao/atual", json={"chat": chat["id"]})
    assert client.get("/api/atom/sessao").json()["atual"] == chat["id"]


def test_a_session_moves_to_another_project(client):
    project = client.post("/api/c/projetos", json={"name": "Aurora"}).json()
    chat = client.post("/api/ai/chats").json()
    moved = client.post(
        "/api/atom/sessao/projeto", json={"chat": chat["id"], "projeto": project["id"]}
    )
    assert moved.status_code == 200 and moved.json()["projeto"] == project["id"]
    assert client.get(f"/api/ai/chats/{chat['id']}").json()["options"]["project"] == project["id"]
    row = client.get("/api/atom/sessao").json()
    assert {"id": project["id"], "nome": "Aurora"} in row["projetos"]

    back = client.post("/api/atom/sessao/projeto", json={"chat": chat["id"], "projeto": ""})
    assert back.json()["projeto"] == ""


def test_a_drawing_is_saved_in_the_session_and_opens_on_the_wallpaper(client):
    chat = client.post("/api/ai/chats").json()
    html = "<h1>Como a Aurora funciona</h1><script>document.title = 'ok'</script>"
    saved = _agent(client, "draw", {"chat": chat["id"], "titulo": "Aurora", "html": html})
    assert saved["ok"], saved
    entry = saved["data"]
    assert entry["tipo"] == "quadro" and entry["caminho"].endswith(".html")
    assert "Anexos" in entry["caminho"] and chat["id"][:8] in entry["caminho"]

    client.post("/api/atom/sessao/atual", json={"chat": chat["id"]})
    state = client.get("/api/atom/sessao").json()
    opened = {"chat": chat["id"], "id": entry["id"], "titulo": "Aurora"}
    assert state["aberto"] == {**opened, "versoes": [entry["id"]], "partes": 0}
    assert [q["titulo"] for q in state["quadros"]] == ["Aurora"]
    assert client.get(f"/api/ai/chats/{chat['id']}").json()["quadros"][0]["id"] == entry["id"]

    page = client.get(f"/api/atom/quadro/{chat['id']}/{entry['id']}")
    assert page.status_code == 200 and "Como a Aurora funciona" in page.text
    assert 'gestao !== "pointer"' in page.text  # a ponte do mouse
    policy = page.headers["content-security-policy"]
    assert "sandbox allow-scripts" in policy and "default-src 'none'" in policy

    assert client.post("/api/atom/quadro/fechar").json() == {"ok": True}
    assert client.get("/api/atom/sessao").json()["aberto"] is None
    reopened = client.post("/api/atom/quadro/abrir", json={"chat": chat["id"], "id": entry["id"]})
    assert reopened.status_code == 200
    assert client.get("/api/atom/sessao").json()["aberto"]["id"] == entry["id"]
    assert client.get(f"/api/atom/quadro/{chat['id']}/00000000000000").status_code == 404


def test_a_document_is_saved_as_a_file_of_the_session(client):
    chat = client.post("/api/ai/chats").json()
    params = {"chat": chat["id"], "titulo": "Lista", "formato": "csv", "conteudo": "a;b\n1;2\n"}
    saved = _agent(client, "document", params)
    assert saved["ok"], saved
    with open(saved["data"]["caminho"], encoding="utf-8-sig") as file:
        assert file.read() == "a;b\n1;2\n"
    assert saved["data"]["tipo"] == "documento" and saved["data"]["ext"] == "csv"

    assert not _agent(client, "document", {**params, "formato": "exe"})["ok"]
    assert not _agent(client, "draw", {"chat": chat["id"], "titulo": "x", "html": " "})["ok"]
    assert not _agent(client, "draw", {"chat": "", "titulo": "x", "html": "<p>oi</p>"})["ok"]


def test_a_pdf_comes_out_of_the_html(tmp_path):
    if not atom_desk.edge():
        pytest.skip("sem o Edge nesta máquina")
    pdf = atom_desk.to_pdf("<h1>Proposta</h1><p>Texto.</p>", tmp_path)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    assert list(tmp_path.iterdir()) == []  # os arquivos de trabalho saem


def test_the_frame_gets_the_whole_page_and_the_mouse_bridge():
    assert atom_desk.framed("<p>oi</p>").count("<body>") == 1
    whole = "<html><body><p>oi</p></body></html>"
    framed = atom_desk.framed(whole)
    assert framed.index("<script>") < framed.index("</body>")
    assert framed.startswith(
        '<html><meta http-equiv="Content-Security-Policy" content="default-src'
    )
    assert "--marca:#0a6cff" in framed and "html{background:" in framed
    assert atom_desk.slug("Visão geral: Aurora!") == "visao-geral-aurora"
    with pytest.raises(ValueError):
        atom_desk.folder(tmp := __import__("pathlib").Path("."), "../fora")
    assert tmp


def test_picking_again_undoes_the_choice_and_sessions_carry_the_project_folder(client):
    chat = client.post("/api/ai/chats").json()
    client.post("/api/atom/sessao", json={"chat": chat["id"]})
    state = client.get("/api/atom/sessao").json()
    assert state["escolhida"] == chat["id"] and "pasta" in state["sessoes"][0]
    client.post("/api/atom/sessao", json={"chat": None})
    assert client.get("/api/atom/sessao").json()["escolhida"] is None


def _board(client, title="Mapa"):
    chat = client.post("/api/ai/chats").json()
    params = {"chat": chat["id"], "titulo": title, "html": "<h1>oi</h1>"}
    return chat["id"], _agent(client, "draw", params)["data"]["id"]


def test_a_board_is_dragged_pinned_as_an_app_and_survives_a_restart(client):
    chat, board = _board(client)
    box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}
    where = {"chat": chat, "id": board}
    assert client.post("/api/atom/quadro/mover", json={**where, **box}).json() == {"ok": True}
    assert client.get("/api/atom/sessao").json()["aberto"]["x"] == 0.1
    assert client.post("/api/atom/quadro/fixar", json={**where, **box}).status_code == 200
    state = client.get("/api/atom/sessao").json()
    pinned = {**where, "titulo": "Mapa", **box, "versoes": [board], "partes": 0}
    assert state["aberto"] is None and state["apps"] == [pinned]
    client.post("/api/atom/quadro/mover", json={**where, **box, "x": 0.5})
    del client.app.state.atom_desk  # o app reiniciou: os apps voltam do arquivo
    assert client.get("/api/atom/sessao").json()["apps"][0]["x"] == 0.5


def test_opening_a_pinned_board_does_not_open_a_second_window(client):
    chat, board = _board(client)
    where = {"chat": chat, "id": board}
    client.post("/api/atom/quadro/fixar", json=where)
    client.post("/api/atom/quadro/abrir", json=where)
    state = client.get("/api/atom/sessao").json()
    assert state["aberto"] is None and len(state["apps"]) == 1


def test_unpinning_takes_it_off_or_turns_it_back_into_the_open_board(client):
    chat, board = _board(client)
    where = {"chat": chat, "id": board, "x": 0.2, "y": 0.2, "w": 0.4, "h": 0.4}
    client.post("/api/atom/quadro/fixar", json=where)
    client.post("/api/atom/quadro/soltar", json={**where, "abrir": True})
    state = client.get("/api/atom/sessao").json()
    assert state["apps"] == [] and state["aberto"]["id"] == board and state["aberto"]["w"] == 0.4
    client.post("/api/atom/quadro/fixar", json=where)
    client.post("/api/atom/quadro/soltar", json=where)
    state = client.get("/api/atom/sessao").json()
    assert state["apps"] == [] and state["aberto"] is None


def test_a_window_cannot_be_thrown_off_the_screen():
    from gestao.services import atom_desk

    box = atom_desk.box_of({"x": 5, "y": -3, "w": 0.01, "h": 9})
    assert box == {"x": 0.96, "y": 0.0, "w": 0.12, "h": 1.0}
    assert atom_desk.box_of({"x": "a"}) is None


def test_every_board_gets_the_system_look_and_the_agent_is_told_how_to_use_it():
    from gestao.services import atom_desk, atom_kit, panel_tools

    page = atom_desk.framed("<div class='q-card'>oi</div>")
    assert ".q-card{" in page and "--marca:#0a6cff" in page
    draw = next(t for t in panel_tools.TOOLS if t["name"] == "painel_desenhar")
    assert ".q-card" in draw["description"] and "7c6cff" not in draw["description"]
    assert atom_kit.EXAMPLE in draw["description"]


def test_the_reference_board_follows_the_pattern_and_the_agent_knows_where_it_is():
    from gestao.services import atom_kit, panel_tools

    html = atom_kit.REFERENCE.read_text(encoding="utf-8")
    assert "q-page" in html and "q-tabs" in html and "linear-gradient" not in html
    assert "<script src" not in html and "http" not in html  # nada de fora
    draw = next(t for t in panel_tools.TOOLS if t["name"] == "painel_desenhar")
    assert str(atom_kit.REFERENCE) in draw["description"]


def test_improving_a_board_keeps_the_old_version_and_stays_in_the_same_window(client):
    chat, first = _board(client, "Funil")
    box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}
    client.post("/api/atom/quadro/fixar", json={"chat": chat, "id": first, **box})
    import time

    time.sleep(1.1)  # o id do quadro é o segundo em que foi salvo
    params = {"chat": chat, "titulo": "funil", "html": "<h1>melhor</h1>"}
    second = _agent(client, "draw", params)["data"]["id"]
    client.post("/api/atom/sessao/atual", json={"chat": chat})
    state = client.get("/api/atom/sessao").json()
    app = state["apps"][0]
    assert state["aberto"] is None and len(state["apps"]) == 1
    assert app["id"] == second and app["x"] == 0.1 and app["versoes"] == [first, second]
    assert [(q["id"], q["versoes"]) for q in state["quadros"]] == [(second, 2)]
    assert client.get(f"/api/atom/quadro/{chat}/{first}").status_code == 200  # não apagou

    back = {"chat": chat, "id": second, "para": first}
    assert client.post("/api/atom/quadro/versao", json=back).json() == {"ok": True}
    assert client.get("/api/atom/sessao").json()["apps"][0]["id"] == first


def test_the_agent_is_told_what_it_already_drew_and_to_improve_instead_of_redoing(client):
    from gestao.services import chat_text

    chat, _board_id = _board(client, "Funil")
    stored = (
        client.app.state.chat_store.get(chat) if hasattr(client.app.state, "chat_store") else None
    )
    data = stored or {
        "id": chat,
        "quadros": [{"tipo": "quadro", "titulo": "Funil", "arquivo": "x.html"}],
    }
    data = {**data, "messages": [{"role": "user", "text": "melhora", "voice": True}]}
    text = chat_text.transcript(data)
    assert '"Funil"' in text and "MESMO título" in text and f"Anexos/quadros/{chat[:8]}/" in text


def test_the_chat_list_only_rereads_what_changed(client, monkeypatch):
    from gestao.services import chat_store

    first = client.post("/api/ai/chats").json()["id"]
    second = client.post("/api/ai/chats").json()["id"]
    assert {first, second} <= {c["id"] for c in client.get("/api/ai/chats").json()}

    reads = []
    real = chat_store._read_json
    monkeypatch.setattr(chat_store, "_read_json", lambda f: reads.append(f.name) or real(f))
    client.get("/api/atom/sessao")
    client.get("/api/ai/chats")
    assert reads == []  # nada mudou: nada relido

    client.patch(f"/api/ai/chats/{first}", json={"title": "Outro nome"})
    reads.clear()
    listed = {c["id"]: c["title"] for c in client.get("/api/ai/chats").json()}
    assert listed[first] == "Outro nome" and f"{second}.json" not in reads


def test_the_agent_draws_a_board_part_by_part(client):
    """painel_acrescentar: a parte entra no arquivo do quadro, a sessão conta as partes e a
    janela aberta busca só as que ainda não mostrou."""
    chat, board = _board(client, "Foguete")

    def said(**params):
        return _agent(client, "append", {"chat": chat, **params})

    first = said(titulo="foguete", html="<p>Motor</p><script>window.n = 1</script>")
    assert first["ok"] and first["data"]["parte"] == 1
    second = said(titulo="Foguete", html="<p>Tanque</p>", em="#lista")
    assert second["data"]["parte"] == 2 and second["data"]["id"] == board

    state = client.get("/api/atom/sessao").json()
    assert state["aberto"]["id"] == board and state["aberto"]["partes"] == 2
    parts = client.get(f"/api/atom/quadro/partes/{chat}/{board}?desde=1").json()["partes"]
    assert parts == [{"n": 1, "em": "#lista", "modo": "acrescentar", "html": "<p>Tanque</p>"}]

    page = client.get(f"/api/atom/quadro/{chat}/{board}").text
    assert page.count("data-q-parte=") == 2 and "window.q3d" in page  # partes e o 3D do kit
    assert len(client.get("/api/atom/sessao").json()["quadros"]) == 1  # não vira versão nova

    missing = said(titulo="Outro", html="<p>x</p>")
    assert not missing["ok"] and "painel_desenhar" in missing["error"]


FOTO = "<img src='q-img:bocal'>"


def test_a_part_can_replace_a_place_and_photos_are_embedded(client, tmp_path):
    """Melhorar ao vivo: uma parte troca o conteúdo de um lugar. Foto de referência: fica
    na pasta da conversa e entra embutida onde a página cita `q-img:nome`."""
    chat, board = _board(client, "Motor")
    swapped = _agent(
        client,
        "append",
        {"chat": chat, "titulo": "Motor", "em": "#a", "modo": "trocar", "html": FOTO},
    )
    assert swapped["ok"]
    parts = client.get(f"/api/atom/quadro/partes/{chat}/{board}").json()["partes"]
    assert parts[0]["modo"] == "trocar" and "q-img:bocal" in parts[0]["html"]  # ainda sem a foto

    path = Path(swapped["data"]["caminho"])
    vault = path.parents[3]
    assert atom_desk.save_image(vault, chat, "Bocal", b"jpeg-de-teste") == "q-img:bocal"
    parts = client.get(f"/api/atom/quadro/partes/{chat}/{board}").json()["partes"]
    assert "data:image/jpeg;base64," in parts[0]["html"] and "q-img:" not in parts[0]["html"]
    page = client.get(f"/api/atom/quadro/{chat}/{board}").text
    assert 'data-modo="trocar"' in page and "data:image/jpeg;base64," in page


def test_an_image_address_must_be_public(monkeypatch):
    for url in ("file:///c:/x.jpg", "http://127.0.0.1:8400/x.jpg", "http://localhost/x.jpg", "x"):
        with pytest.raises(ValueError):
            atom_desk.fetch_image(url)


def test_atom_asks_for_the_camera_mode_and_the_app_sees_the_request(client):
    """painel_camera: o servidor só guarda o pedido (um contador); o app, que é outro
    processo, confere e abre a janela. A página do modo câmera existe e carrega as mãos."""
    assert client.get("/api/atom/camera").json() == {"aberta": False, "pedido": 0}
    asked = _agent(client, "camera", {})
    assert asked["data"] == {"aberta": True, "pedido": 1}
    assert _agent(client, "camera", {"abrir": False})["data"] == {"aberta": False, "pedido": 2}
    assert client.post("/api/atom/camera", json={"abrir": True}).json()["pedido"] == 3
    assert client.get("/api/atom/camera").json() == {"aberta": True, "pedido": 3}

    page = client.get("/camera")
    assert page.status_code == 200
    assert "js/camera.js" in page.text and "data-window-template" in page.text
    for file in ("vision_bundle.js", "wasm/vision_wasm_internal.wasm", "hand_landmarker.task"):
        assert client.get(f"/static/vendor/mediapipe/{file}").status_code == 200


def test_atom_brings_back_a_board_that_already_exists(client):
    """painel_abrir: o quadro já desenhado volta para a tela pelo nome, de qualquer
    conversa, sem redesenhar. Sem achar, a resposta diz os que existem."""
    chat, board = _board(client, "Foguete de Dois Estágios")
    _other, _sql = _board(client, "Como funciona o SQL")
    client.post("/api/atom/quadro/fechar")
    assert client.get("/api/atom/sessao").json()["aberto"] is None

    found = _agent(client, "bring", {"nome": "foguete"})["data"]
    assert found == {"achou": True, "titulo": "Foguete de Dois Estágios", "chat": chat, "id": board}
    assert client.get("/api/atom/sessao").json()["aberto"]["id"] == board

    spoken = client.post("/api/atom/quadro/trazer", json={"nome": "sql"}).json()
    assert spoken["achou"] and spoken["titulo"] == "Como funciona o SQL"

    missing = _agent(client, "bring", {"nome": "reator nuclear"})["data"]
    assert missing["achou"] is False
    assert set(missing["existem"]) == {"Foguete de Dois Estágios", "Como funciona o SQL"}


def test_a_video_from_the_computer_plays_inside_the_board(client, tmp_path):
    """painel_video: o arquivo é copiado para a conversa, o quadro o cita como
    `q-video:nome` e a página recebe o endereço do arquivo no app. A moldura segue sem
    rede: quem a abre busca o arquivo e o entrega como blob."""
    source = tmp_path / "Onboarding final.mp4"
    source.write_bytes(b"0123456789" * 50)
    chat = client.post("/api/ai/chats").json()["id"]

    refused = _agent(
        client, "video", {"chat": chat, "nome": "x", "arquivo": str(tmp_path / "a.exe")}
    )
    assert not refused["ok"] and "mp4" in refused["error"]
    missing = _agent(
        client, "video", {"chat": chat, "nome": "x", "arquivo": str(tmp_path / "b.mp4")}
    )
    assert not missing["ok"] and "Não achei" in missing["error"]

    saved = _agent(client, "video", {"chat": chat, "nome": "Onboarding", "arquivo": str(source)})
    assert saved["ok"] and saved["data"] == {"ref": "q-video:onboarding", "bytes": 500}

    html = '<figure class="q-video"><video src="q-video:onboarding"></video></figure>'
    html += "<i>q-video:outro</i>"
    board = _agent(client, "draw", {"chat": chat, "titulo": "Vídeo", "html": html})["data"]["id"]
    response = client.get(f"/api/atom/quadro/{chat}/{board}")
    address = f"/api/atom/quadro/video/{chat[:8]}/onboarding"
    assert f'src="{address}"' in response.text and "q-video:outro" in response.text
    assert "media-src data: blob:;" in response.headers["content-security-policy"]
    assert 'parent.postMessage({ gestao: "video"' in response.text

    whole = client.get(address)
    assert whole.status_code == 200 and whole.headers["content-type"] == "video/mp4"
    assert len(whole.content) == 500
    piece = client.get(address, headers={"Range": "bytes=10-19"})
    assert piece.status_code == 206 and piece.content == b"0123456789"
    assert client.get(f"/api/atom/quadro/video/{chat[:8]}/nada").status_code == 404
    assert client.get("/api/atom/quadro/video/zzzzzzzz/onboarding").status_code == 404
