"""Guardar e apagar as chaves dos apps do Marketplace (services/app_keys.py). Só pela tela."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.services import app_keys, owner_gate, packages


def _on_screen(request: Request) -> None:
    if not owner_gate.from_screen(request.headers):
        raise HTTPException(403, "As chaves só mudam pela tela do gestão, no PC.")


router = APIRouter(prefix="/chaves", tags=["pacotes"], dependencies=[Depends(_on_screen)])
SessionDep = Annotated[Session, Depends(get_session)]


def _installed(session: Session, key: str) -> dict[str, Any]:
    spec = packages.installed(session, key)
    if spec is None or not spec.get("chaves"):
        raise HTTPException(404, "Este app não está instalado ou não pede chaves.")
    return spec


@router.post("/{key}")
def save_keys(
    session: SessionDep, key: str, data: Annotated[dict[str, Any], Body()]
) -> dict[str, Any]:
    spec = _installed(session, key)
    try:
        app_keys.save(session, spec, data)
    except app_keys.KeyProblem as error:
        raise HTTPException(422, str(error)) from None
    session.commit()
    return {"ok": True, "message": f"Chaves de {spec['nome']} guardadas neste computador."}


@router.post("/{key}/apagar")
def forget_keys(session: SessionDep, key: str) -> dict[str, Any]:
    spec = _installed(session, key)
    app_keys.forget(session, key)
    session.commit()
    return {"ok": True, "message": f"As chaves de {spec['nome']} foram apagadas."}
