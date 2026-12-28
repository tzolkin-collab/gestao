from gestao.services import explain


def test_a_diagram_is_read_and_checked():
    answer = """Claro!
```json
{"titulo": "Como funciona um reator nuclear",
 "caixas": [
  {"id": "a", "titulo": "Fissão do urânio", "texto": "O núcleo se divide.", "icone": "atom"},
  {"id": "b", "titulo": "Água ferve", "texto": "O calor vira vapor.", "icone": "nao-existe"},
  {"id": "a", "titulo": "Turbina gira", "texto": "O vapor move a turbina.", "icone": "zap"},
  {"id": "c", "titulo": "", "texto": "sem título", "icone": "flame"}
 ],
 "ligacoes": [["a", "b"], ["b", "a2"], ["b", "zz"], ["a", "a"], ["a", "b"]]}
```"""
    data = explain.parse(answer, {"atom", "zap", "circle-dot"})
    assert data["titulo"] == "Como funciona um reator nuclear"
    assert [b["titulo"] for b in data["caixas"]] == [
        "Fissão do urânio",
        "Água ferve",
        "Turbina gira",
    ]
    assert [b["icone"] for b in data["caixas"]] == ["atom", "circle-dot", "zap"]
    assert [b["id"] for b in data["caixas"]] == ["a", "b", "a2"]
    assert data["ligacoes"] == [["a", "b"], ["b", "a2"]]


def test_no_links_follow_the_order_and_an_order_draws_nothing():
    data = explain.parse(
        '{"titulo": "x", "caixas": [{"id": "1", "titulo": "Um"}, {"id": "2", "titulo": "Dois"}]}'
    )
    assert data["ligacoes"] == [["1", "2"]]
    assert explain.parse('{"titulo": "", "caixas": [], "ligacoes": []}')["caixas"] == []
    assert explain.parse("não sei")["caixas"] == []
    many = {"caixas": [{"id": str(i), "titulo": f"Passo {i}"} for i in range(20)]}
    import json

    assert len(explain.parse(json.dumps(many))["caixas"]) == explain.MAX_BOXES


def test_the_route_draws_icons_and_reports_failures(client, monkeypatch):
    calls = []

    def fake(program, question, focus=""):
        calls.append((question, focus))
        return {
            "titulo": "Fotossíntese",
            "caixas": [{"id": "a", "titulo": "Luz", "texto": "", "icone": "sun"}],
            "ligacoes": [],
            "modelo": "Claude Haiku",
            "ms": 3100,
        }

    monkeypatch.setattr(explain, "diagram", fake)
    data = client.post(
        "/api/atom/diagrama", json={"pergunta": "como funciona a fotossíntese?", "foco": "Luz"}
    ).json()
    assert calls == [("como funciona a fotossíntese?", "Luz")]
    assert data["caixas"][0]["svg"].startswith("<")
    assert client.post("/api/atom/diagrama", json={}).status_code == 422

    def broken(program, question, focus=""):
        raise RuntimeError("O Claude não respondeu.")

    monkeypatch.setattr(explain, "diagram", broken)
    response = client.post("/api/atom/diagrama", json={"pergunta": "x"})
    assert response.status_code == 502 and "não respondeu" in response.json()["detail"]


def test_visuals_are_checked_and_unsafe_drawings_dropped():
    from gestao.services.explain import visual

    chart = visual(
        {
            "tipo": "grafico",
            "forma": "pizza",
            "rotulos": ["a", "b"],
            "series": [{"nome": "x", "valores": [1, "2", "z", 4]}],
        }
    )
    assert chart["forma"] == "pizza" and chart["series"][0]["valores"] == [1.0, 2.0]
    assert visual({"tipo": "grafico", "rotulos": [], "series": []}) is None
    assert visual({"tipo": "numero", "valor": "384 mil km"})["valor"] == "384 mil km"
    assert visual({"tipo": "tempo", "itens": [{"quando": "1961", "texto": "a"}]}) is None
    scene = visual(
        {
            "tipo": "cena3d",
            "objetos": [
                {"forma": "esfera", "cor": "terra", "tamanho": 9, "pos": [0, 99]},
                {"forma": "pirâmide"},
                {"forma": "esfera", "orbita": {"centro": 0, "raio": 3}},
            ],
        }
    )
    assert len(scene["objetos"]) == 2
    assert scene["objetos"][0]["tamanho"] == 3 and scene["objetos"][0]["pos"] == [0, 5, 0]
    assert scene["objetos"][1]["cor"] == "indigo" and scene["objetos"][1]["orbita"]["raio"] == 3
    ok = visual({"tipo": "desenho", "html": "<div class=a></div>", "css": ".a{color:var(--c1)}"})
    assert ok["html"] == "<div class=a></div>"
    for bad in (
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "<div style=\"background:url('https://x.y/a.png')\"></div>",
        "<iframe src=//x></iframe>",
    ):
        assert visual({"tipo": "desenho", "html": bad, "css": ""}) is None
    assert visual({"tipo": "desenho", "html": "<div></div>", "css": "x" * 4000}) is None
    assert visual({"tipo": "outro"}) is None


def test_a_box_keeps_its_visual_and_the_prompt_carries_the_brandbook():
    from gestao.services import explain

    answer = (
        '{"titulo": "Lua", "caixas": [{"id": "a", "titulo": "Viagem", "texto": "t", '
        '"icone": "rocket", "visual": {"tipo": "numero", "valor": "384 mil km"}}, '
        '{"id": "b", "titulo": "Pouso", "texto": "t", "icone": "star"}], "ligacoes": []}'
    )
    data = explain.parse(answer)
    assert data["caixas"][0]["visual"]["tipo"] == "numero"
    assert "visual" not in data["caixas"][1]
    prompt = explain.PROMPT.format(max=8, question="q", brandbook=explain.BRANDBOOK)
    assert "Brandbook do Atom" in prompt and '"tipo": "cena3d"' in prompt


def test_a_failed_diagram_says_what_claude_said_even_on_the_normal_output(monkeypatch):
    import subprocess

    import pytest

    def fake(*args, **kwargs):
        return subprocess.CompletedProcess(args, 1, b"Limite de uso atingido.\n", b"")

    monkeypatch.setattr(subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="Limite de uso atingido"):
        explain.diagram("claude", "como funciona um foguete?")
