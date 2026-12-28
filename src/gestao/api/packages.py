"""Pacotes do Marketplace: receber um arquivo, instalar, exportar e o perfil de quem cria."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.orm import Session

from gestao.api.ai import vault_of
from gestao.db import get_session
from gestao.domain.packages import PackageError
from gestao.services import creator, owner_gate, package_page, packages, page_import


def _on_screen(request: Request) -> None:
    # As instruções de um pacote vão para a IA: um agente propõe pela ferramenta dele, e
    # instalar é só pela tela, no PC ou no celular pareado. Pelo túnel passam só instalar,
    # ligar, descartar e remover (`remote_control._STORE`).
    if request.method != "GET" and not owner_gate.trusted(request.headers):
        raise HTTPException(403, "Os pacotes só mudam pela tela do gestão.")


router = APIRouter(prefix="/packages", tags=["pacotes"], dependencies=[Depends(_on_screen)])
SessionDep = Annotated[Session, Depends(get_session)]


def _said(action, *args) -> Any:
    try:
        return action(*args)
    except PackageError as error:
        raise HTTPException(422, str(error)) from None


@router.post("")
def add_package(session: SessionDep, pacote: Annotated[Any, Body()]) -> dict[str, str]:
    spec = _said(packages.propose, session, pacote, "arquivo")
    return {"key": spec["chave"], "message": f"{spec['nome']} chegou. Confira e instale."}


@router.get("/{key}.json")
def download_package(session: SessionDep, key: str) -> JSONResponse:
    spec = _said(packages.get, session, key)
    name = f'attachment; filename="{spec["chave"]}.json"'
    return JSONResponse(spec, headers={"Content-Disposition": name})


@router.get("/{key}.html")
def export_package(session: SessionDep, key: str) -> HTMLResponse:
    """O app num arquivo só. O CSP vale se alguém o abrir por este endereço."""
    from gestao.web.pages import lucide_svg  # evita import circular

    spec = _said(packages.get, session, key)
    html = package_page.standalone(spec, lucide_svg)
    if html is None:
        raise HTTPException(422, f"{spec['nome']} é um site à parte e não vira arquivo.")
    name = f'attachment; filename="{spec["chave"]}.html"'
    headers = {"Content-Disposition": name, "Content-Security-Policy": package_page.CSP}
    return HTMLResponse(html, headers=headers)


@router.post("/importar")
def import_page(session: SessionDep, data: Annotated[dict[str, Any], Body()]) -> dict[str, Any]:
    """Uma página pronta (um artefato do Claude, por exemplo) vira uma proposta de app."""
    html, name = data.get("html"), data.get("nome") or ""
    if not isinstance(html, str) or not isinstance(name, str) or len(html) > page_import.MAX_FILE:
        raise HTTPException(422, "Não consegui ler esta página, ou ela é grande demais.")
    try:
        found = page_import.bring(html, name)
    except page_import.ImportProblem as error:
        raise HTTPException(422, str(error)) from None
    author = data.get("autor") if isinstance(data.get("autor"), str) else ""
    spec = {
        "nome": found["nome"],
        "chave": packages.free_key(session, found["nome"]),
        "descricao": "Uma página que você trouxe.",
        "icone": "app-window",
        "autor": author,
        "pagina": {"html": found["html"], "completa": True},
    }
    spec = _said(packages.propose, session, spec, "arquivo")
    return {"key": spec["chave"], "nome": spec["nome"], "notas": found["notas"]}


@router.put("/perfil")
def save_creator(request: Request, data: Annotated[Any, Body()]) -> dict[str, Any]:
    try:
        return creator.save(vault_of(request).root, data)
    except creator.CreatorError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/{key}/install")
def install_package(session: SessionDep, key: str) -> dict[str, str]:
    spec = _said(packages.install, session, key)
    return {"message": f"{spec['nome']} instalado. Já está na barra lateral."}


@router.post("/{key}/discard")
def discard_package(session: SessionDep, key: str) -> dict[str, str]:
    return {"message": f"Proposta de {_said(packages.discard, session, key)} descartada."}


@router.post("/{key}/switch")
def switch_package(
    session: SessionDep, key: str, data: Annotated[dict[str, Any], Body()]
) -> dict[str, str]:
    on = data.get("on") is True
    spec = _said(packages.switch, session, key, on)
    kept = "ligado." if on else "desligado. Os registros ficam guardados."
    return {"message": f"{spec['nome']} {kept}"}


@router.post("/{key}/remove")
def remove_package(session: SessionDep, key: str) -> dict[str, str]:
    return {"message": f"{_said(packages.remove, session, key)} removido."}
