import logging

from gestao.services import slowness


def test_slow_answers_and_frozen_screens_are_logged(client, caplog):
    caplog.set_level(logging.INFO, logger="gestao.lentidao")
    slowness.log.propagate = True
    try:
        slowness.server("GET", "/api/rapida", 200, 40)
        slowness.server("GET", "/api/lenta", 200, 812)
        slowness.server("POST", "/api/browser/poll", 200, 20000)
        answer = client.post(
            "/api/sistema/lentidao",
            json={"itens": [{"pagina": "/ia", "ms": 340, "oque": "click em button"}, {"ms": 90}]},
            headers={"origin": "http://testserver"},
        )
        assert answer.json() == {"anotados": 2}
        assert (
            client.post(
                "/api/sistema/lentidao", json={"itens": []}, headers={"origin": "http://evil"}
            ).status_code
            == 403
        )
    finally:
        slowness.log.propagate = False
    lines = [r.getMessage() for r in caplog.records if r.name == "gestao.lentidao"]
    # Numa suíte carregada, a própria chamada de teste pode passar de 0,5 s e entrar também.
    assert "servidor GET /api/lenta 200 812 ms" in lines
    assert "tela /ia 340 ms click em button" in lines
    assert not any("/api/rapida" in line or "/browser/poll" in line for line in lines)
    assert not any(" 90 ms" in line for line in lines)
