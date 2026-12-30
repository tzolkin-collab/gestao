"""As ligações dos apps com o resto do gestão (services/app_links.py)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from gestao.db import get_session
from gestao.i18n import t
from gestao.services import app_links

router = APIRouter(prefix="/ligacoes", tags=["pacotes"])
SessionDep = Annotated[Session, Depends(get_session)]


@router.post("/habitos/{habit_id}")
def mark_habit(
    session: SessionDep, habit_id: str, feito: Annotated[bool, Body(embed=True)]
) -> dict[str, bool]:
    app_links.mark_habit(session, habit_id, date.today(), feito)
    session.commit()
    return {"feito": feito}


@router.post("/{slug}/{record_id}/passo")
def take_step(session: SessionDep, slug: str, record_id: str) -> dict[str, Any]:
    made = app_links.take_step(session, slug, record_id)
    session.commit()
    return {**made, "aviso": t(made["aviso"]) if made["aviso"] else ""}
