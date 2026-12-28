"""Registro = página: projetos, contatos, reuniões, metas e tarefas têm uma nota no cofre.

Os campos (status, prazo, valor) continuam no banco; o texto do registro é um arquivo
`.md` com a identidade no topo:

    ---
    gestao: projetos/89fcadb9-…
    ---

O arquivo fica na pasta da coleção (`Projetos/Aurora.md`), então `[[Aurora]]` já é
o link para o projeto no app, no Obsidian e para as IAs. O editor do app não mostra o
topo: o servidor o separa na leitura e o devolve ao salvar.
"""

import re
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.domain.collections import COLLECTIONS, Collection
from gestao.domain.properties import Kind, read_cell
from gestao.i18n import original
from gestao.models import Record
from gestao.services import project_base
from gestao.services.vault import Vault, VaultError

FOLDERS = {
    "projetos": "Projetos",
    "contatos": "Contatos",
    "reunioes": "Reuniões",
    "metas": "Metas",
    "tarefas": "Tarefas",
}
# Coleções em que todo registro tem página; tarefas só quando têm texto.
ALWAYS = ("projetos", "contatos", "reunioes", "metas")
_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_IDENTITY = re.compile(r"^gestao:\s*([a-z]+)/([\w-]+)\s*$", re.M)
_UNSAFE = re.compile(r'[\\/:*?"<>|#^\[\]]+')
_SKIP = {Kind.TITLE, Kind.ICON, Kind.LONG_TEXT}


def split_front(text: str) -> tuple[str, str]:
    """(topo com os traços, corpo). Sem topo, o primeiro vem vazio."""
    match = _FRONT.match(text)
    if not match:
        return "", text
    return match.group(0), text[match.end() :].lstrip("\r\n")


def identity(text: str) -> tuple[str, str] | None:
    front, _ = split_front(text)
    match = _IDENTITY.search(front)
    if not match or match.group(1) not in FOLDERS:
        return None
    return match.group(1), match.group(2)


def join_front(front: str, body: str) -> str:
    """Devolve o topo ao texto que veio do editor (que nunca o mostra)."""
    if not front or body.startswith("---\n") or body.startswith("---\r\n"):
        return body
    return f"{front.rstrip()}\n\n{body.lstrip()}"


# O que o começo de cada nota diz, guardado enquanto a nota não muda (data e tamanho):
# o índice é pedido a cada tela e quase nenhuma nota muda entre uma e outra.
_HEADS: dict[str, tuple[float, int, tuple[str, str] | None]] = {}


def page_index(vault: Vault) -> dict[tuple[str, str], str]:
    """Qual nota é a página de cada registro, lendo só o começo de cada arquivo."""
    found: dict[tuple[str, str], str] = {}
    root = str(vault.root)
    for note in vault.notes():
        stamp = (note.modified.timestamp(), note.size)
        cache_key = f"{root}|{note.path}"
        cached = _HEADS.get(cache_key)
        if cached is not None and cached[:2] == stamp:
            key = cached[2]
        else:
            try:
                with (vault.root / note.path).open(encoding="utf-8", errors="replace") as file:
                    head = file.read(400)
            except OSError:
                continue
            key = identity(head)
            _HEADS[cache_key] = (*stamp, key)
        if key:
            found.setdefault(key, note.path)
    return found


def _alive(session: Session, collection: Collection) -> list[Record]:
    model = collection.model
    return list(session.scalars(select(model).where(model.deleted_at.is_(None))))


def _status(collection: Collection, record: Record) -> dict[str, str] | None:
    prop = next((p for p in collection.properties if p.kind is Kind.STATUS), None)
    if prop is None:
        return None
    cell = read_cell(record, prop)
    return {"label": cell.text, "color": cell.color or "gray"} if cell.text else None


def _is_open(collection: Collection, record: Record) -> bool:
    done = collection.done or {}
    return not done or any(getattr(record, k, None) != v for k, v in done.items())


def title_of(collection: Collection, record: Record) -> str:
    return read_cell(record, collection.title).text or "Sem título"


def catalog(session: Session, vault: Vault, icon=None) -> list[dict[str, Any]]:
    """Os registros que podem ser ligados com [[ ]]: os que já têm página e os abertos."""
    pages = page_index(vault)
    items = []
    for slug in FOLDERS:
        collection = COLLECTIONS[slug]
        for record in _alive(session, collection):
            path = pages.get((slug, record.id))
            if path is None and slug == "tarefas" and not _is_open(collection, record):
                continue
            items.append(
                {
                    "title": title_of(collection, record),
                    "collection": slug,
                    "singular": collection.singular,
                    "id": record.id,
                    "path": path,
                    "status": _status(collection, record),
                    "icon": str(icon(record, collection)) if icon else "",
                }
            )
    return items


def info(session: Session, slug: str, record_id: str, icon=None) -> dict[str, Any] | None:
    """Propriedades do registro para o topo da página. None se o registro sumiu."""
    collection = COLLECTIONS.get(slug)
    if collection is None or slug not in FOLDERS:
        return None
    record = session.get(collection.model, record_id)
    if record is None or record.deleted_at is not None:
        return None
    fields, notes = [], ""
    for prop in collection.properties:
        cell = read_cell(record, prop)
        if prop.kind is Kind.LONG_TEXT:
            notes = notes or cell.text
            continue
        if prop.kind in _SKIP or prop.name == "color" or not cell.text:
            continue
        colors = [{"label": o.label, "color": o.color} for o in cell.items]
        fields.append(
            {
                "label": prop.label,
                "kind": prop.kind.value,
                "text": cell.text,
                "color": cell.color,
                "items": colors,
            }
        )
    return {
        "collection": slug,
        "label": collection.label,
        "singular": collection.singular,
        "id": record.id,
        "title": title_of(collection, record),
        "status": _status(collection, record),
        "fields": fields,
        "notes": notes,  # campo Anotações do banco, mostrado em cima até virar texto da página
        "url": f"/c/{slug}?open={record.id}",
        "icon": str(icon(record, collection)) if icon else "",
    }


def _safe_name(title: str) -> str:
    words = _UNSAFE.sub(" ", title).split()
    return " ".join(words).strip(" .") or "Sem título"


def project_folder(vault: Vault, project_id: str, index: dict[tuple[str, str], str]) -> str | None:
    """Pasta do projeto no cofre (`Projetos/Aurora`): é a base dele. Só existe quando a
    página do projeto é a nota da pasta (`Projetos/Aurora/Aurora.md`)."""
    path = index.get(("projetos", project_id))
    if not path:
        return None
    folder, _, name = path.rpartition("/")
    return folder if folder and folder.rsplit("/", 1)[-1] == name.removesuffix(".md") else None


def project_for(session: Session, vault: Vault, path: str, front: str = "") -> str | None:
    """De que projeto é uma nota: o da página de registro, ou o da pasta onde ela está."""
    if key := identity(front) if front else None:
        slug, record_id = key
        if slug == "projetos":
            return record_id
        record = session.get(COLLECTIONS[slug].model, record_id)
        if record is not None and getattr(record, "project_id", None):
            return record.project_id
        if record is not None and getattr(record, "project_ids", None):
            return record.project_ids[0]
    if base := base_of(vault, path):
        try:
            key = identity(vault.read(f"{base}/{base.rsplit('/', 1)[-1]}")[:400])
        except VaultError:
            return None
        if key and key[0] == "projetos":
            return key[1]
    return None


def base_of(vault: Vault, path: str) -> str | None:
    """A base de projeto mais funda que contém a nota (a de um subprojeto ganha da do
    pai): a pasta `Projetos/…/X` que tem a nota `X.md` dentro."""
    parts = path.replace("\\", "/").split("/")
    if len(parts) < 3 or parts[0] != FOLDERS["projetos"]:
        return None
    for end in range(len(parts) - 1, 1, -1):
        folder = "/".join(parts[:end])
        if (vault.root / folder / f"{parts[end - 1]}.md").is_file():
            return folder
    return None


def _project_home(session: Session, vault: Vault, project: Record, index) -> str:
    """Pasta onde fica a base do projeto: `Projetos`, ou a base do projeto pai."""
    parent_id = getattr(project, "parent_id", None)
    if parent_id and parent_id != project.id:
        try:
            ensure_page(session, vault, "projetos", parent_id, index)
        except VaultError:  # pai apagado: o subprojeto volta para a raiz
            return FOLDERS["projetos"]
        if folder := project_folder(vault, parent_id, index):
            return folder
    return FOLDERS["projetos"]


def _parent_base(page: str) -> str | None:
    """A base do projeto pai de uma página de projeto, se ela estiver dentro de uma."""
    folder = page.rpartition("/")[0]
    parent = folder.rpartition("/")[0]
    if not parent.startswith(f"{FOLDERS['projetos']}/"):
        return None
    return parent


def _home(session: Session, vault: Vault, slug: str, record: Record, index) -> str:
    """Pasta onde nasce a página: reuniões e tarefas de um projeto ficam na base dele."""
    project_id = getattr(record, "project_id", None)
    if slug in ("reunioes", "tarefas") and project_id:
        ensure_page(session, vault, "projetos", project_id, index)
        if folder := project_folder(vault, project_id, index):
            return f"{folder}/{FOLDERS[slug]}"
    return FOLDERS[slug]


@original()
def ensure_page(
    session: Session,
    vault: Vault,
    slug: str,
    record_id: str,
    index: dict[tuple[str, str], str] | None = None,
) -> str:
    """Caminho da página do registro, criando a nota se ainda não existe."""
    if slug not in FOLDERS:
        raise VaultError("Esta coleção não tem páginas.")
    collection = COLLECTIONS[slug]
    record = session.get(collection.model, record_id)
    if record is None or record.deleted_at is not None:
        raise VaultError("Registro não encontrado.")
    index = page_index(vault) if index is None else index
    if path := index.get((slug, record_id)):
        return path
    base = _safe_name(title_of(collection, record))
    name, counter = base, 2
    if slug == "projetos":
        # O projeto é uma pasta (a base dele) e a página é a nota da pasta. Um subprojeto
        # mora dentro da pasta do pai.
        home = _project_home(session, vault, record, index)
        root = vault.root / home
        while (root / name).exists() or vault.resolve(f"{home}/{name}").exists():
            name, counter = f"{base} {counter}", counter + 1
        target = f"{home}/{name}/{name}"
    else:
        home = _home(session, vault, slug, record, index)
        while vault.resolve(f"{home}/{name}").exists():
            name, counter = f"{base} {counter}", counter + 1
        target = f"{home}/{name}"
    path = vault.write(target, f"---\ngestao: {slug}/{record_id}\n---\n\n")
    from gestao.services import note_side  # evita import circular

    note_side.mark(vault, path)
    index[(slug, record_id)] = path
    if slug == "projetos":
        project_base.ensure(vault, path.rpartition("/")[0])  # a base Karpathy do projeto
        if (parent := _parent_base(path)) is not None:
            project_base.refresh_index(vault, parent)  # o pai lista o subprojeto novo
    elif base := base_of(vault, path):
        project_base.refresh_index(vault, base)
    return path


def organize_projects(session: Session, vault: Vault) -> int:
    """Passa o cofre para uma base por projeto: `Projetos/X.md` vira `Projetos/X/X.md` e
    as páginas de reuniões e tarefas do projeto vão para a pasta dele. O nome dos
    arquivos não muda, então as [[ligações]] continuam valendo. Devolve quantas moveu."""
    index = page_index(vault)
    moved = 0
    for (slug, record_id), path in sorted(index.items()):
        if slug != "projetos" or project_folder(vault, record_id, index):
            continue
        folder, _, name = path.rpartition("/")
        stem = name.removesuffix(".md")
        target = f"{folder}/{stem}/{stem}" if folder else f"{FOLDERS[slug]}/{stem}/{stem}"
        if vault.resolve(target).exists():
            continue
        index[(slug, record_id)] = vault.rename(path, target)
        moved += 1
    for slug in ("reunioes", "tarefas"):
        collection = COLLECTIONS[slug]
        for record in _alive(session, collection):
            path = index.get((slug, record.id))
            project_id = getattr(record, "project_id", None)
            if not path or not project_id:
                continue
            folder = project_folder(vault, project_id, index)
            if not folder or path.startswith(f"{folder}/"):
                continue
            target = f"{folder}/{FOLDERS[slug]}/{path.rsplit('/', 1)[-1]}"
            if vault.resolve(target).exists():
                continue
            index[(slug, record.id)] = vault.rename(path, target)
            moved += 1
    # Cada pasta de projeto ganha a estrutura da base (Karpathy) e o índice em dia.
    for (slug, record_id), _path in list(index.items()):
        if slug == "projetos" and (folder := project_folder(vault, record_id, index)):
            project_base.ensure(vault, folder)
    return moved


def page_body(
    vault: Vault, slug: str, record_id: str, index: dict[tuple[str, str], str] | None = None
) -> tuple[str, str] | None:
    """(caminho, texto sem o topo) da página do registro, se existir. Quem lê várias de
    uma vez passa o `index`: montá-lo percorre o cofre inteiro."""
    index = page_index(vault) if index is None else index
    path = index.get((slug, record_id))
    if path is None:
        return None
    return path, split_front(vault.read(path))[1].strip()


def _blank(body: str) -> bool:
    """Página sem nada escrito por você: vazia ou só com a seção que o app escreve
    (as reuniões de um contato)."""
    body = re.sub(
        r"^## Reuniões e chamadas[ \t]*\n.*?<!-- reunioes:fim -->[ \t]*\n?",
        "",
        body,
        flags=re.S | re.M,
    )
    return not body.strip()


def _machine_only(body: str) -> bool:
    """Página que só tem o que o app escreveu: além do que `_blank` já aceita, a seção
    "Chamada no Meet" de uma chamada sem transcrição (quando, quem, sala)."""
    section = re.search(
        r"^## Chamada no Meet[ \t]*\n.*?<!-- meet:fim -->[ \t]*\n?", body, re.S | re.M
    )
    if section and "### Transcrição" not in section.group(0):
        body = body.replace(section.group(0), "")
    return _blank(body)


_BASE_FILES = {"index.md", "log.md", "tracking.canvas"}  # o que o app gera numa base


def _trash_folder(vault: Vault, folder) -> None:
    """Leva uma pasta inteira para a lixeira do cofre (nada é apagado de vez)."""
    import shutil
    from datetime import datetime

    bin_ = vault.root / ".lixeira" / datetime.now().strftime("%Y-%m-%d %H%M%S")
    bin_.mkdir(parents=True, exist_ok=True)
    target, n = bin_ / folder.name, 2
    while target.exists():
        target = bin_ / f"{folder.name} ({n})"
        n += 1
    shutil.move(folder, target)


def shell_folders(vault: Vault) -> list[str]:
    """Bases de projeto que ficaram só com a casca: a pasta tem os arquivos que o app
    gera (índice, log, linha do tempo) e as subpastas vazias, mas nenhuma página, nem a
    do projeto. É o que sobra quando o projeto é apagado ou renomeado."""
    root = vault.root / FOLDERS["projetos"]
    if not root.is_dir():
        return []
    found = []
    for folder in sorted(p for p in root.rglob("*") if p.is_dir()):
        files = [f for f in folder.rglob("*") if f.is_file()]
        if not files or any(f.name not in _BASE_FILES for f in files):
            continue
        if not (folder / "index.md").is_file():  # subpasta de uma base, não uma base
            continue
        if folder.with_name(folder.name + ".md").is_file():  # a página está ao lado
            continue
        if any(folder.is_relative_to(vault.root / other) for other in found):
            continue
        found.append(folder.relative_to(vault.root).as_posix())
    return found


def sweep_deleted(session: Session, vault: Vault) -> int:
    """Leva para a lixeira do cofre as páginas vazias de registros apagados (vazia: sem
    nada escrito por você, só o que o app gera) e as bases de projeto que ficaram só com
    a casca. Página com texto seu fica (o texto é seu, mesmo com o registro na lixeira)."""
    moved = 0
    index = page_index(vault)
    for (slug, record_id), path in list(index.items()):
        collection = COLLECTIONS.get(slug)
        if collection is None:
            continue
        record = session.get(collection.model, record_id)
        if record is not None and record.deleted_at is None:
            continue
        # A ficha repetida que o app juntou numa pessoa: a página passa a ser dela.
        heir = _heir(session, collection, record, index)
        if heir is not None:
            front, body = split_front(vault.read(path))
            front = re.sub(rf"(gestao:\s*{slug}/){record_id}", rf"\g<1>{heir.id}", front)
            vault.write(path, join_front(front, body))
            index[(slug, heir.id)] = path
            continue
        try:
            text = vault.read(path)
        except Exception:  # noqa: BLE001 — ilegível: deixa onde está
            continue
        if _machine_only(split_front(text)[1]):
            vault.trash(path)
            moved += 1
    for folder in shell_folders(vault):  # a base que ficou sem o projeto
        _trash_folder(vault, vault.root / folder)
        moved += 1
    return moved


def _heir(session: Session, collection: Collection, record, index) -> Record | None:
    """O registro vivo de mesmo título e sem página própria, para herdar a página de
    um que foi apagado (contato repetido juntado no principal)."""
    if record is None:
        return None
    title = (title_of(collection, record) or "").strip().lower()
    if not title or title in ("sem título", "sem nome"):
        return None
    alive = [
        r
        for r in _alive(session, collection)
        if (title_of(collection, r) or "").strip().lower() == title
        and (collection.slug, r.id) not in index
    ]
    return alive[0] if len(alive) == 1 else None


def ensure_all(session: Session, vault: Vault) -> int:
    """Cria as páginas que faltam nas coleções em que todo registro tem página."""
    index = page_index(vault)
    before = len(index)
    for slug in ALWAYS:
        for record in _alive(session, COLLECTIONS[slug]):
            ensure_page(session, vault, slug, record.id, index)
    return len(index) - before


@original()
def move_notes(session: Session, vault: Vault, service) -> int:
    """Passa o campo Anotações de cada registro para a página dele (que passa a ser o
    lugar do texto) e esvazia o campo pela RecordService, que registra a mudança."""
    index = page_index(vault)
    moved = 0
    for slug in FOLDERS:
        collection = COLLECTIONS[slug]
        prop = next((p for p in collection.properties if p.kind is Kind.LONG_TEXT), None)
        if prop is None:
            continue
        for record in _alive(session, collection):
            text = (getattr(record, prop.name, None) or "").strip()
            if not text:
                continue
            path = ensure_page(session, vault, slug, record.id, index)
            front, body = split_front(vault.read(path))
            body = body.strip()
            if text not in body:
                body = f"{body}\n\n## {prop.label}\n\n{text}" if body else text
            vault.write(path, f"{front.rstrip()}\n\n{body}\n")
            service.update(collection, record.id, {prop.name: ""})
            moved += 1
    return moved


# -- o cofre acompanha o registro ------------------------------------------------------


def follow(
    session: Session,
    vault: Vault,
    slug: str,
    record_id: str,
    index: dict[tuple[str, str], str] | None = None,
) -> str | None:
    """Depois de renomear um registro (ou mudar o projeto pai), a página dele no cofre
    acompanha: o arquivo ganha o nome novo, quem apontava com [[ ]] passa a apontar para
    ele e, se for um projeto, a pasta da base vai junto (para dentro do pai, se tiver).
    Devolve o caminho novo, ou None se o registro não tem página."""
    if slug not in FOLDERS:
        return None
    index = page_index(vault) if index is None else index
    path = index.get((slug, record_id))
    record = session.get(COLLECTIONS[slug].model, record_id)
    if not path or record is None or record.deleted_at is not None:
        return None
    name = _safe_name(title_of(COLLECTIONS[slug], record))
    folder = project_folder(vault, record_id, index) if slug == "projetos" else None
    if folder is None:  # uma nota solta: só o nome muda
        home, _, file = path.rpartition("/")
        stem = file.removesuffix(".md")
        new_name = stem if _numbered(stem, name) else _free(vault, home, name, path)
        if new_name == stem:
            return path
        new = _rename_note(vault, path, f"{home}/{new_name}")
        _reindex(index, path, new)
        if base := base_of(vault, new):
            project_base.refresh_index(vault, base)
        return new

    home = _project_home(session, vault, record, index)
    stem = folder.rsplit("/", 1)[-1]
    if f"{home}/".startswith(f"{folder}/"):  # não cabe dentro de si mesma
        return path
    in_place = folder.rpartition("/")[0] == home
    new_name = stem if in_place and _numbered(stem, name) else _free(vault, home, name, folder)
    target = f"{home}/{new_name}"
    if target == folder:
        return path
    old_parent = _parent_base(path)
    # Primeiro a nota (reescreve os [[links]]), depois a pasta inteira.
    note = path if new_name == stem else _rename_note(vault, path, f"{folder}/{new_name}")
    _move_folder(vault, folder, target)
    new = f"{target}/{note.rsplit('/', 1)[-1]}"
    _reindex(index, folder, target, prefix=True)
    index[(slug, record_id)] = new
    project_base.refresh_index(vault, target)
    for parent in {old_parent, _parent_base(new)} - {None}:
        project_base.refresh_index(vault, parent)
    project_base.append_log(
        vault,
        target,
        [f"- {_today()} · a base passou de `{folder}` para `{target}` (nome ou projeto pai)."],
    )
    return new


def follow_all(session: Session, vault: Vault) -> int:
    """Põe todas as páginas no nome e no lugar certos (o botão de arrumar o cofre).
    Projetos de cima primeiro, para o pai já estar no lugar quando o filho for para
    dentro dele. Devolve quantas mudaram."""
    index = page_index(vault)
    changed = 0
    for slug in FOLDERS:
        records = _alive(session, COLLECTIONS[slug])
        if slug == "projetos":
            records.sort(key=lambda p: len(p.path))
        for record in records:
            before = index.get((slug, record.id))
            try:
                after = follow(session, vault, slug, record.id, index)
            except (VaultError, OSError):
                continue  # uma nota presa (aberta em outro programa) não para o resto
            changed += bool(after and after != before)
    return changed


def _numbered(stem: str, name: str) -> bool:
    """ "Rafael 2" já é o nome certo para "Rafael" quando o outro "Rafael" está ocupado:
    não vale renomear de novo a cada vez."""
    rest = stem[len(name) :] if stem.startswith(name) else ""
    return stem == name or (rest.startswith(" ") and rest[1:].isdigit())


def rehome(session: Session, vault: Vault, slug: str, record_id: str) -> str | None:
    """Quando uma reunião ou tarefa ganha projeto, a página dela vai para a base dele
    (o nome do arquivo não muda, então as [[ligações]] continuam valendo). Devolve o
    caminho da página, ou None se o registro não tem uma."""
    index = page_index(vault)
    path = index.get((slug, record_id))
    record = session.get(COLLECTIONS[slug].model, record_id)
    if not path or record is None or slug not in ("reunioes", "tarefas"):
        return path
    home = _home(session, vault, slug, record, index)
    if path.rpartition("/")[0] == home or not getattr(record, "project_id", None):
        return path
    target = f"{home}/{path.rsplit('/', 1)[-1]}"
    if vault.resolve(target).exists():
        return path
    new = vault.rename(path, target)
    for base in {base_of(vault, path), base_of(vault, new)} - {None}:
        project_base.refresh_index(vault, base)
    return new


def _free(vault: Vault, home: str, name: str, current: str) -> str:
    """O nome livre em `home` para `name` ("Rafael", "Rafael 2"…). O próprio registro
    não conta como ocupado (trocar só maiúsculas e minúsculas, no Windows)."""
    mine = current.removesuffix(".md").lower()
    candidate, counter = name, 2
    while True:
        taken = f"{home}/{candidate}".lower() != mine and (
            (vault.root / home / candidate).exists()
            or vault.resolve(f"{home}/{candidate}").exists()
        )
        if not taken:
            return candidate
        candidate, counter = f"{name} {counter}", counter + 1


def _rename_note(vault: Vault, path: str, new_path: str) -> str:
    if path.removesuffix(".md").lower() == new_path.removesuffix(".md").lower():
        # Só maiúsculas: o Windows acha que o arquivo já existe; renomeia direto.
        source, target = vault.resolve(path), vault.resolve(new_path)
        source.rename(target)
        return vault.relative(target)
    return vault.rename(path, new_path)


def _move_folder(vault: Vault, folder: str, target: str) -> None:
    source, destination = vault.root / folder, vault.root / target
    destination.parent.mkdir(parents=True, exist_ok=True)
    if folder.lower() == target.lower():  # só maiúsculas: passa por um nome provisório
        temporary = source.with_name(f"{source.name}.renomeando")
        _rename(source, temporary)
        source = temporary
    _rename(source, destination)


def _rename(source: Path, destination: Path, tries: int = 6, wait: float = 0.4) -> None:
    """Renomeia insistindo um pouco. No Windows, uma pasta que outro programa acabou de ler
    (o Obsidian, o antivírus, um agente listando arquivos) recusa a mudança com "Acesso
    negado" por um instante: em 21/12 isso deixou o projeto mudado no banco e a pasta no
    lugar antigo. Se continuar presa depois das tentativas, o erro sobe como antes e a
    próxima varredura das páginas tenta de novo."""
    for attempt in range(tries):
        try:
            source.rename(destination)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)


def _reindex(index: dict, old: str, new: str, *, prefix: bool = False) -> None:
    for key, value in list(index.items()):
        if value == old:
            index[key] = new
        elif prefix and value.startswith(f"{old}/"):
            index[key] = f"{new}{value[len(old) :]}"


def _today() -> str:
    from datetime import date

    return date.today().isoformat()
