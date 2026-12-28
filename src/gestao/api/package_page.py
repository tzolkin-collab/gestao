"""O que a tela de um pacote pede ao gestão. Fica fora de `/api/packages`, que instala e
remove e não abre no celular: usar uma tela já instalada, abre."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from gestao.api.ai import vault_of
from gestao.db import get_session
from gestao.services import package_page, packages

router = APIRouter(prefix="/telas", tags=["pacotes"])


@router.post("/{key}")
def page_call(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    key: str,
    ask: Annotated[dict[str, Any], Body()],
) -> Any:
    spec = packages.page_of(key)
    if spec is None:
        raise HTTPException(404, "Este pacote está desligado ou não tem tela.")
    try:
        return package_page.call(session, vault_of(request), spec, ask)
    except package_page.Forbidden as error:
        raise HTTPException(403, str(error)) from None
    except package_page.PageError as error:
        raise HTTPException(422, str(error)) from None
