"""Cadastros (opções), ações em massa e arquivos de imagem: logos, fotos, ícones."""

import re
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from gestao.api.records import CollectionDep, ServiceDep
from gestao.db import get_session
from gestao.services import catalog, logo_variants

router = APIRouter(tags=["cadastros"])
SessionDep = Annotated[Session, Depends(get_session)]
Payload = Annotated[dict[str, Any], Body()]

_IMAGE_TYPES = {
    "image/svg+xml": ".svg",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_MAX_BYTES = 5 * 1024 * 1024
_UPLOAD_ID = re.compile(r"-[0-9a-f]{8}$")  # o final que o envio põe no nome
_SVGL_API = "https://api.svgl.app"
# Só baixa imagens destes endereços: a busca de logos e as fotos do Google.
_TRUSTED_HOSTS = ("svgl.app", "simpleicons.org", "googleusercontent.com")


# -- cadastros ---------------------------------------------------------------


@router.get("/catalogs")
def list_catalogs(session: SessionDep) -> list[dict[str, Any]]:
    return catalog.listing(session)


@router.post("/catalogs/{name}", status_code=201)
def add_choice(name: str, session: SessionDep, data: Payload) -> dict[str, Any]:
    try:
        choice = catalog.add(session, name, str(data.get("label", "")), data.get("color"))
    except catalog.CatalogError as error:
        raise HTTPException(422, str(error)) from None
    session.commit()
    return choice.to_dict()


@router.patch("/choices/{choice_id}")
def update_choice(choice_id: str, session: SessionDep, data: Payload) -> dict[str, Any]:
    try:
        choice = catalog.update(session, choice_id, data)
    except catalog.CatalogError as error:
        raise HTTPException(422, str(error)) from None
    session.commit()
    return choice.to_dict()


# -- ações em massa ----------------------------------------------------------


@router.post("/c/{slug}/bulk")
def bulk(collection: CollectionDep, service: ServiceDep, data: Payload) -> dict[str, Any]:
    """`{"ids": [...], "action": "done" | "duplicate" | "delete" | "set", "set": {...}}`."""
    ids = [str(i) for i in data.get("ids", [])]
    action = data.get("action")
    if not ids:
        raise HTTPException(422, "Selecione ao menos um registro.")
    for record_id in ids:
        if action == "done" and collection.done:
            service.update(collection, record_id, dict(collection.done))
        elif action == "set" and isinstance(data.get("set"), dict):
            service.update(collection, record_id, data["set"])
        elif action == "duplicate":
            service.duplicate(collection, record_id)
        elif action == "delete":
            service.delete(collection, record_id)
        else:
            raise HTTPException(422, "Ação desconhecida.")
    service.session.commit()
    return {"count": len(ids)}


@router.post("/c/{slug}/{record_id}/duplicate", status_code=201)
def duplicate(collection: CollectionDep, service: ServiceDep, record_id: str) -> dict[str, Any]:
    record = service.duplicate(collection, record_id)
    service.session.commit()
    return record.to_dict()


# -- imagens -----------------------------------------------------------------


def _store(media: Path, content: bytes, kind: str, hint: str = "") -> str:
    suffix = _IMAGE_TYPES.get(kind.split(";")[0].strip())
    if suffix is None:
        raise HTTPException(422, "Envie uma imagem SVG, PNG, JPG, WEBP ou GIF.")
    if len(content) > _MAX_BYTES:
        raise HTTPException(422, "Imagem maior que 5 MB.")
    media.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^a-z0-9]+", "-", hint.lower()).strip("-")[:40] or "imagem"
    name = f"{stem}-{uuid4().hex[:8]}{suffix}"
    (media / name).write_bytes(content)
    logo_variants.ensure(media / name)  # SVG de uma cor: a cópia para o outro tema
    return f"/media/{name}"


def _download(url: str) -> tuple[bytes, str]:
    host = urlparse(url).hostname or ""
    if urlparse(url).scheme != "https" or not any(
        host == h or host.endswith("." + h) for h in _TRUSTED_HOSTS
    ):
        raise HTTPException(422, "Endereço de imagem não permitido.")
    try:
        response = httpx.get(url, timeout=15, follow_redirects=False)
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(502, f"Não consegui baixar a imagem: {error}") from None
    kind = response.headers.get("content-type", "")
    if url.endswith(".svg") or "simpleicons.org" in host:
        kind = "image/svg+xml"
    return response.content, kind


def _media_path(media: Path, url: str) -> Path:
    name = url.removeprefix("/media/")
    if not url.startswith("/media/") or not name or "/" in name or ".." in name:
        raise HTTPException(422, "Escolha primeiro um logo guardado no app.")
    path = media / name
    if not path.is_file() or logo_variants.is_variant(path):
        raise HTTPException(404, "Logo não encontrado.")
    return path


@router.get("/media")
def gallery(request: Request, session: SessionDep) -> list[dict[str, str]]:
    """As imagens que já estão no app, para reaproveitar no seletor de ícones:
    primeiro as fotos das pessoas (contatos e participantes, com o nome delas),
    depois as enviadas, logos e fotos guardadas, das mais novas para as mais antigas."""
    from gestao.models import Contact

    images: list[dict[str, str]] = []
    seen: set[str] = set()
    people = session.query(Contact).filter(Contact.deleted_at.is_(None)).order_by(Contact.name)
    for person in people:
        photo = (person.icon or "").strip()
        if photo.startswith(("https://", "/media/")) and photo not in seen:
            seen.add(photo)
            images.append({"url": photo, "name": person.name or "Contato", "kind": "pessoa"})
    media: Path = request.app.state.settings.media_dir
    if not media.is_dir():
        return images
    suffixes = set(_IMAGE_TYPES.values())
    files = [f for f in media.rglob("*") if f.is_file() and f.suffix.lower() in suffixes]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    for f in files:
        url = f"/media/{f.relative_to(media).as_posix()}"
        if url not in seen and not logo_variants.is_variant(f):
            seen.add(url)
            images.append({"url": url, "name": _UPLOAD_ID.sub("", f.stem).replace("-", " ")})
    return images


@router.post("/media", status_code=201)
async def upload(request: Request, file: UploadFile) -> dict[str, str]:
    content = await file.read(_MAX_BYTES + 1)
    kind = file.content_type or ""
    if kind not in _IMAGE_TYPES and (file.filename or "").lower().endswith(".svg"):
        kind = "image/svg+xml"
    stem = Path(file.filename or "").stem
    return {"url": _store(request.app.state.settings.media_dir, content, kind, stem)}


@router.post("/media/fetch", status_code=201)
def fetch_image(request: Request, data: Payload) -> dict[str, str]:
    """Baixa uma imagem de um endereço confiável e guarda uma cópia local. Com "dark",
    guarda também a versão do logo para o tema escuro."""
    media = request.app.state.settings.media_dir
    content, kind = _download(str(data.get("url", "")))
    saved = _store(media, content, kind, str(data.get("name", "")))
    dark = str(data.get("dark") or "")
    if dark and dark != data.get("url"):
        dark_content, _ = _download(dark)
        path = media / saved.removeprefix("/media/")
        logo_variants.sibling(path, "dark").write_bytes(dark_content)
    return {"url": saved}


@router.post("/media/variant", status_code=201)
async def upload_variant(
    request: Request, file: UploadFile, of: str = Form(...), theme: str = Form(...)
) -> dict[str, str]:
    """Envia a versão de um logo guardado para um tema: "dark" aparece no tema escuro,
    "light" no claro. Precisa ser do mesmo tipo do logo (SVG com SVG, PNG com PNG)."""
    if theme not in logo_variants.THEMES:
        raise HTTPException(422, "Tema inválido.")
    media = request.app.state.settings.media_dir
    path = _media_path(media, of)
    content = await file.read(_MAX_BYTES + 1)
    if len(content) > _MAX_BYTES:
        raise HTTPException(422, "Imagem maior que 5 MB.")
    kind = file.content_type or ""
    if (file.filename or "").lower().endswith(".svg"):
        kind = "image/svg+xml"
    if _IMAGE_TYPES.get(kind.split(";")[0].strip()) != path.suffix.lower():
        raise HTTPException(
            422, f"Envie um arquivo {path.suffix.lstrip('.').upper()}, como o logo."
        )
    twin = logo_variants.sibling(path, theme)
    twin.write_bytes(content)
    return {"url": f"/media/{twin.name}"}


@router.delete("/media/variant")
def remove_variant(request: Request, of: str, theme: str) -> dict[str, bool]:
    """Tira a versão de um tema: o logo original volta a valer para os dois."""
    if theme not in logo_variants.THEMES:
        raise HTTPException(422, "Tema inválido.")
    twin = logo_variants.sibling(_media_path(request.app.state.settings.media_dir, of), theme)
    twin.unlink(missing_ok=True)
    return {"ok": True}


@router.get("/media/variant")
def list_variants(request: Request, of: str) -> dict[str, str]:
    """As versões por tema de um logo guardado."""
    return logo_variants.variants(request.app.state.settings.media_dir, of)


@router.get("/logos/catalog")
def logo_catalog(request: Request) -> dict[str, Any]:
    """Os catálogos inteiros do svgl.app e da Simple Icons (guardados no app e renovados
    de tempos em tempos),
    para a galeria de logos do seletor de ícones: cada logo com a versão clara, a
    escura e as categorias."""

    from gestao.services import logos

    cache = request.app.state.settings.media_dir / "logos" / "svgl.json"
    items = logos.catalog(cache)  # svgl + Simple Icons, guardados no app
    logos.load(cache)  # o logo automático passa a usar os dois também
    found, categories = [], {}
    for item in items if isinstance(items, list) else []:
        route = item.get("route")
        light = route.get("light") if isinstance(route, dict) else route
        dark = route.get("dark") if isinstance(route, dict) else route
        if not light:
            continue
        kinds = item.get("category") or []
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        for kind in kinds:
            categories[kind] = categories.get(kind, 0) + 1
        found.append(
            {
                "title": item.get("title", ""),
                "light": light,
                "dark": dark or light,
                "category": kinds,
            }
        )
    found.sort(key=lambda logo: logo["title"].lower())
    ordered = sorted(categories, key=lambda kind: (-categories[kind], kind.lower()))
    return {"logos": found, "categories": ordered}


@router.get("/logos")
def search_logos(q: str = "") -> list[dict[str, str]]:
    """Busca logos no svgl.app. Cada resultado traz a versão clara e a escura."""
    if not q.strip():
        return []
    try:
        response = httpx.get(_SVGL_API, params={"search": q.strip()}, timeout=15)
        response.raise_for_status()
        found = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise HTTPException(502, f"O svgl não respondeu: {error}") from None
    logos = []
    for item in found if isinstance(found, list) else []:
        route = item.get("route")
        light = route.get("light") if isinstance(route, dict) else route
        dark = route.get("dark") if isinstance(route, dict) else route
        if light:
            logos.append({"title": item.get("title", ""), "light": light, "dark": dark or light})
    return logos[:30]
