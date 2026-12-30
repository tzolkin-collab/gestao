"""Conta Google: autorizar pelo navegador, desconectar e abrir links externos."""

import secrets
import webbrowser
from html import escape
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.integrations import build_google, run_connector
from gestao.models import IntegrationRun

router = APIRouter(tags=["google"])
SessionDep = Annotated[Session, Depends(get_session)]

_OPENABLE = ("google.com", "stripe.com")


class Link(BaseModel):
    url: str


@router.post("/google/connect")
def connect(request: Request) -> dict[str, bool | str]:
    """Abre a tela de autorização do Google no navegador padrão desta máquina."""
    google = build_google(request.app.state.settings)
    if not google.configured:
        raise HTTPException(422, f"Defina {google.env_var} no .env.")
    state = secrets.token_urlsafe(24)
    redirect_uri = str(request.url_for("google_callback")).replace("//localhost:", "//127.0.0.1:")
    request.app.state.google_oauth = (state, redirect_uri)
    webbrowser.open(google.authorize_url(redirect_uri, state))
    return {"ok": True, "message": "Abri o navegador. Autorize a conta e volte para cá."}


@router.get("/google/callback", name="google_callback", include_in_schema=False)
def callback(
    request: Request, session: SessionDep, code: str = "", state: str = "", error: str = ""
) -> HTMLResponse:
    from gestao.api import social  # evita import circular

    if social.is_youtube(request, state):
        return social.finish_youtube(request, session, code, error, _page)
    expected = getattr(request.app.state, "google_oauth", None)
    if error or not code or expected is None or not secrets.compare_digest(state, expected[0]):
        return _page(
            "Não foi possível conectar",
            error or "Pedido de autorização inválido ou vencido. Tente de novo pelo app.",
        )
    request.app.state.google_oauth = None
    google = build_google(request.app.state.settings)
    try:
        email = google.connect(session, code, expected[1])
    except Exception as failure:  # mostra o motivo em vez de uma página de erro crua
        session.rollback()
        return _page("Não foi possível conectar", str(failure))
    session.add(IntegrationRun(connector=google.name, ok=True, message=f"Conta {email} conectada."))
    session.commit()
    run_connector(google, session)
    return _page("Conta Google conectada", f"{email} está ligada ao app. Pode fechar esta aba.")


@router.post("/google/disconnect")
def disconnect(request: Request, session: SessionDep) -> dict[str, bool | str]:
    google = build_google(request.app.state.settings)
    google.disconnect(session)
    session.add(IntegrationRun(connector=google.name, ok=True, message="Conta desconectada."))
    session.commit()
    return {"ok": True, "message": "Conta Google desconectada e eventos removidos do calendário."}


@router.post("/open")
def open_external(link: Link) -> dict[str, bool]:
    """Abre um link no navegador padrão; a janela do app não navega para fora."""
    parts = urlsplit(link.url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not any(host == d or host.endswith(f".{d}") for d in _OPENABLE):
        raise HTTPException(422, "Só é possível abrir links do Google e da Stripe.")
    webbrowser.open(link.url)
    return {"ok": True}


def _page(title: str, text: str) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        '<body style="margin:0;height:100vh;display:grid;place-items:center;background:#191919;'
        'color:#e6e6e4;font:15px ui-sans-serif,Segoe UI,sans-serif">'
        '<div style="max-width:420px;padding:24px">'
        f'<h1 style="font-size:22px;margin:0 0 8px">{escape(title)}</h1>'
        f'<p style="color:#a3a29e;margin:0">{escape(text)}</p></div></body></html>'
    )


@router.post("/google/contacts/import")
def import_contacts(request: Request, session: SessionDep) -> dict[str, bool | str]:
    google = build_google(request.app.state.settings)
    if not google.configured:
        return {"ok": False, "message": f"Defina {google.env_var} no .env para conectar o Google."}
    try:
        result = google.import_contacts(session)
    except Exception as failure:
        session.rollback()
        return {"ok": False, "message": f"Não consegui importar: {failure}"}
    session.add(IntegrationRun(connector=google.name, ok=result.ok, message=result.message))
    session.commit()
    return {"ok": result.ok, "message": result.message}
