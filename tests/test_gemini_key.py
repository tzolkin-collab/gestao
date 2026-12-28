"""Chave do Gemini em Integrações: testada antes de guardar, nunca mostrada inteira."""

import httpx

from gestao.integrations import gemini

KEY = "AIzaTeste-chave-de-mentira-1234"


def _google(seen: list[httpx.Request], status: int = 200, body: dict | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json=body or {})
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-9-flash",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/gemini-9-flash-lite",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {"name": "models/embedding-9", "supportedGenerationMethods": ["embedContent"]},
                ]
            },
        )

    return httpx.MockTransport(handler)


def test_key_is_checked_then_saved_and_never_shown_whole(client):
    seen: list[httpx.Request] = []
    client.app.state.gemini_transport = _google(seen)

    response = client.post("/api/integrations/gemini/key", json={"key": f"  {KEY} ", "paid": True})

    assert response.status_code == 200
    assert "2 modelos" in response.json()["message"]
    # A chave vai no cabeçalho, nunca no endereço.
    assert seen[0].headers["x-goog-api-key"] == KEY
    assert KEY not in str(seen[0].url)

    page = client.get("/integracoes?aba=ia").text
    assert "Pronta" in page
    assert "1234" in page and KEY not in page
    assert "gemini-9-flash</code>" in page


def test_refused_key_is_not_saved(client):
    refusal = {"error": {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}}
    client.app.state.gemini_transport = _google([], 400, refusal)

    response = client.post("/api/integrations/gemini/key", json={"key": KEY, "paid": True})

    assert response.status_code == 422
    assert "recusou a chave" in response.json()["detail"]
    assert "Chave terminada em" not in client.get("/integracoes?aba=ia").text


def test_free_key_waits_for_billing(client):
    client.app.state.gemini_transport = _google([])

    response = client.post("/api/integrations/gemini/key", json={"key": KEY, "paid": False})

    assert "só usa depois do faturamento" in response.json()["message"]
    page = client.get("/integracoes?aba=ia").text
    assert "Falta o faturamento" in page
    assert "plano grátis" in page  # o passo a passo continua à vista


def test_disabled_api_is_explained():
    refusal = {
        "error": {"status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}
    }
    result = gemini.check(KEY, _google([], 403, refusal))
    assert not result.ok
    assert "não está ligada" in result.message


def test_test_and_forget(client):
    client.app.state.gemini_transport = _google([])
    assert client.post("/api/integrations/gemini/test").status_code == 409

    client.post("/api/integrations/gemini/key", json={"key": KEY, "paid": True})
    assert client.post("/api/integrations/gemini/test").json()["ok"] is True

    client.post("/api/integrations/gemini/forget")
    assert "Chave terminada em" not in client.get("/integracoes?aba=ia").text


def test_quota_panel_shows_gemini(client):
    assert client.get("/api/ai/quota").json()["gemini"]["state"] == "sem-chave"

    client.app.state.gemini_transport = _google([])
    client.post("/api/integrations/gemini/key", json={"key": KEY, "paid": True})

    panel = client.get("/api/ai/quota").json()["gemini"]
    assert panel["label"] == "Pago por uso"
    assert panel["ending"] == "1234"
    assert KEY not in str(panel)


def test_billing_can_be_confirmed_without_pasting_again(client):
    assert client.post("/api/integrations/gemini/paid").status_code == 409
    client.app.state.gemini_transport = _google([])
    client.post("/api/integrations/gemini/key", json={"key": KEY, "paid": False})
    assert "Liguei o faturamento</button>" in client.get("/integracoes?aba=ia").text

    assert client.post("/api/integrations/gemini/paid").status_code == 200

    page = client.get("/integracoes?aba=ia").text
    assert "Pronta" in page and "Liguei o faturamento</button>" not in page


def test_flash_shown_is_a_text_model():
    models = [
        "gemini-2.5-flash-preview-tts",
        "gemini-2.5-flash-image",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-2.5-flash",
    ]
    assert gemini._flash(models) == "gemini-2.5-flash"


def test_flash_picks_highest_version_and_skips_other_families():
    models = [
        "gemini-omni-1.2-flash",
        "gemini-3.8-flash",
        "gemini-3.10-flash",
        "gemini-3.8-flash-tts",
    ]
    assert gemini._flash(models) == "gemini-3.10-flash"
    assert gemini._flash(["gemini-flash-latest"]) is None
