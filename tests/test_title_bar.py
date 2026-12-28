"""Faixa de título da janela do app: só a janela do Windows a usa; o navegador e o
celular pela nuvem ficam como estavam."""

from gestao.desktop import _WindowApi


def test_page_carries_window_controls_only_locally(client):
    local = client.get("/").text
    assert 'class="win-controls"' in local and 'data-win-edge="cima"' in local
    # Ligada só onde existe chrome.webview (a janela do app); no navegador fica escondida.
    assert "window.chrome && window.chrome.webview" in local

    remote = client.get("/", headers={"x-tzolkin-remote": "1"}).text
    assert "win-controls" not in remote and "chrome.webview" not in remote


def test_window_api_without_title_bar_says_so():
    """Sem a faixa própria (outro sistema, ou ela não pôde ser instalada), a página
    fica sabendo e não põe os botões; os pedidos não fazem nada."""
    api = _WindowApi()
    assert api.janela_estado() == {"propria": False, "maximizada": False}
    assert api.janela("fechar") is False
    assert api.janela_arrastar("titulo") is False
    assert api.janela_menu() is False
