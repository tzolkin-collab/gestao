"""O cofre: notas em Markdown numa pasta, no estilo do Obsidian.

Cada nota é um arquivo `.md`; pastas organizam. `[[Nome]]` liga notas pelo
nome do arquivo, e `#etiqueta` marca. Como é só uma pasta de arquivos, o
Claude Code e o Antigravity leem e escrevem nela direto, sem passar pelo app.
"""

import html
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import markdown

_WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")
_TAG = re.compile(r"(?<![\w/&#])#([\wÀ-ÿ][\w\-/À-ÿ]*)")
# Marca de tarefa no fim de uma caixa (`- [ ] x ^t-<id>`): vira um atalho para a tarefa.
_TASK_REF = re.compile(r"[ \t]+\^t-([0-9a-f-]{36})(?=[ \t]*$)", re.M)
_CODE = re.compile(r"(```.*?```|`[^`\n]+`)", re.S)
_COMMENT = re.compile("<!--.*?-->", re.S)
_ATTR_URL = re.compile(r"""(\b(?:href|src)\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_CTRL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]+")
_SCHEME = re.compile(r"^([a-z][a-z0-9+.-]*):", re.I)
_SAFE_SCHEMES = {"http", "https", "mailto", "tel"}
_TRASH = ".lixeira"
_HIDDEN = (".", "_")  # pastas de sistema (lixeira, dados do chat) ficam fora da árvore


class VaultError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Note:
    path: str  # relativo ao cofre, com "/"
    title: str
    modified: datetime
    size: int

    @property
    def folder(self) -> str:
        return self.path.rpartition("/")[0]


_LINKS: dict[str, tuple[float, int, set[str]]] = {}


class Vault:
    def __init__(self, root: Path) -> None:
        self.root = root

    # -- arquivos ----------------------------------------------------------

    def ensure(self) -> None:
        if self.root.exists():
            return
        self.root.mkdir(parents=True)
        (self.root / "Início.md").write_text(_WELCOME, encoding="utf-8")

    def ensure_central(self) -> list[str]:
        """Cria as pastas da base central que faltam (Empresa e Fontes), cada uma com uma
        nota de partida. Devolve as notas criadas."""
        made = []
        for folder, name, text in _CENTRAL:
            if not (self.root / folder).exists():
                made.append(self.write(f"{folder}/{name}", text))
        return made

    def resolve(self, path: str) -> Path:
        """Caminho de uma nota, sem sair do cofre."""
        clean = path.strip().strip("/").replace("\\", "/")
        if not clean:
            raise VaultError("Nota sem nome.")
        if not clean.endswith(".md"):
            clean += ".md"
        target = (self.root / clean).resolve()
        if not target.is_relative_to(self.root.resolve()):
            raise VaultError("Caminho fora do cofre.")
        return target

    def relative(self, target: Path) -> str:
        return target.resolve().relative_to(self.root.resolve()).as_posix()

    def notes(self, *, hidden: bool = False) -> list[Note]:
        """Todas as notas. Anda pelas pastas com os.scandir, que já traz tamanho e data
        (no Windows, sem abrir cada arquivo), e nem entra na lixeira nem, sem `hidden`,
        nas pastas de sistema."""
        self.ensure()
        found: list[Note] = []
        stack = [(str(self.root), "")]
        while stack:
            folder, prefix = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if name == _TRASH or (not hidden and name.startswith(_HIDDEN)):
                            continue
                        stack.append((entry.path, f"{prefix}{name}/"))
                    elif name.endswith(".md"):
                        stat = entry.stat()
                        found.append(
                            Note(
                                f"{prefix}{name}",
                                name[:-3],
                                datetime.fromtimestamp(stat.st_mtime),
                                stat.st_size,
                            )
                        )
                except OSError:
                    continue
        return sorted(found, key=lambda n: n.path.lower())

    def tree(self, *, hidden: bool = False) -> list[dict]:
        """Pastas e notas aninhadas, para a barra lateral do cofre."""
        root: dict = {"folders": {}, "notes": []}
        for note in self.notes(hidden=hidden):
            node = root
            for part in note.path.split("/")[:-1]:
                node = node["folders"].setdefault(part, {"folders": {}, "notes": []})
            node["notes"].append(note)

        def flatten(node: dict, prefix: str) -> list[dict]:
            items = [
                {
                    "folder": name,
                    "path": f"{prefix}{name}",
                    "children": flatten(child, f"{prefix}{name}/"),
                }
                for name, child in sorted(node["folders"].items(), key=lambda kv: kv[0].lower())
            ]
            return items + [{"note": n} for n in node["notes"]]

        return flatten(root, "")

    def read(self, path: str) -> str:
        target = self.resolve(path)
        if not target.exists():
            raise VaultError("Nota não encontrada.")
        return target.read_text(encoding="utf-8")

    def write(self, path: str, text: str) -> str:
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return self.relative(target)

    def create(self, folder: str = "", title: str = "") -> str:
        base = (title or "Sem título").strip().replace("/", "-")
        name, counter = base, 2
        while self.resolve(f"{folder}/{name}" if folder else name).exists():
            name, counter = f"{base} {counter}", counter + 1
        path = f"{folder}/{name}" if folder else name
        return self.write(path, f"# {name}\n\n")

    def rename(self, path: str, new_path: str) -> str:
        source, target = self.resolve(path), self.resolve(new_path)
        if target.exists():
            raise VaultError("Já existe uma nota com esse nome.")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        # Quem apontava para o nome antigo passa a apontar para o novo.
        old, new = source.stem, target.stem
        if old != new:
            for note in self.notes(hidden=True):
                file = self.resolve(note.path)
                text = file.read_text(encoding="utf-8")
                updated = _WIKILINK.sub(
                    lambda m: (
                        m.group(0).replace(m.group(1), new)
                        if m.group(1).strip().lower() == old.lower()
                        else m.group(0)
                    ),
                    text,
                )
                if updated != text:
                    file.write_text(updated, encoding="utf-8")
        return self.relative(target)

    def trash(self, path: str) -> None:
        """Move a nota para a lixeira do cofre (nada é apagado de vez)."""
        source = self.resolve(path)
        bin_ = self.root / _TRASH / datetime.now().strftime("%Y-%m-%d %H%M%S")
        bin_.mkdir(parents=True, exist_ok=True)
        target, n = bin_ / source.name, 2
        while target.exists():  # dois arquivos de mesmo nome no mesmo segundo
            target = bin_ / f"{source.stem} ({n}){source.suffix}"
            n += 1
        shutil.move(source, target)

    # -- ligações ----------------------------------------------------------

    def _by_stem(self) -> dict[str, str]:
        return {n.title.lower(): n.path for n in self.notes(hidden=True)}

    def links(self, text: str) -> list[str]:
        return [m.group(1).strip() for m in _WIKILINK.finditer(text)]

    def backlinks(self, path: str) -> list[Note]:
        stem = Path(path).stem.lower()
        result = []
        for note in self.notes(hidden=True):
            if note.path != path and stem in self._links_of(note):
                result.append(note)
        return result

    def _links_of(self, note: Note) -> set[str]:
        """Os [[links]] de uma nota, em minúsculas, guardados enquanto ela não muda:
        abrir uma nota procura quem liga para ela, e isso relia o cofre inteiro."""
        key = f"{self.root}|{note.path}"
        stamp = (note.modified.timestamp(), note.size)
        cached = _LINKS.get(key)
        if cached is not None and cached[:2] == stamp:
            return cached[2]
        try:
            text = (self.root / note.path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return set()
        links = {link.lower() for link in self.links(text)}
        _LINKS[key] = (*stamp, links)
        return links

    def search(self, query: str, limit: int = 40) -> list[dict]:
        query = query.strip().lower()
        if not query:
            return []
        hits = []
        for note in self.notes(hidden=True):
            text = self.resolve(note.path).read_text(encoding="utf-8", errors="replace")
            where = text.lower().find(query)
            if query in note.title.lower() or where >= 0:
                start = max(where - 60, 0)
                snippet = text[start : start + 160].replace("\n", " ") if where >= 0 else ""
                hits.append({"path": note.path, "title": note.title, "snippet": snippet})
            if len(hits) >= limit:
                break
        return hits

    def graph(self) -> dict:
        notes = self.notes()
        stems = {n.title.lower(): n.path for n in notes}
        edges = set()
        for note in notes:
            text = self.resolve(note.path).read_text(encoding="utf-8", errors="replace")
            for link in self.links(text):
                target = stems.get(link.lower())
                if target and target != note.path:
                    edges.add(tuple(sorted((note.path, target))))
        return {
            "nodes": [{"id": n.path, "title": n.title, "folder": n.folder} for n in notes],
            "edges": [{"source": a, "target": b} for a, b in sorted(edges)],
        }

    def render(self, text: str, chips: dict[str, str] | None = None) -> str:
        """Markdown em HTML, com `[[ligações]]` e `#etiquetas` clicáveis.

        `chips` dá, por caminho de nota, o HTML de chip (ícone e status) das páginas de
        registro, com `{label}` onde vai o texto da ligação."""
        stems = self._by_stem()
        chips = chips or {}

        def link(match: re.Match) -> str:
            name = match.group(1).strip()
            label = (match.group(2) or name).strip()
            target = stems.get(name.lower())
            chip = chips.get(target) if target else chips.get(f"title:{name.lower()}")
            if chip:
                inner = chip.replace("{label}", _escape(label))
                ref = _escape(target or name)
                return f'<a class="wikilink record-chip" data-note="{ref}">{inner}</a>'
            css = "wikilink" if target else "wikilink missing"
            return f'<a class="{css}" data-note="{_escape(target or name)}">{_escape(label)}</a>'

        def prose(part: str) -> str:
            # HTML cru vira texto (as fontes de contexto não são confiáveis);
            # só as ligações e etiquetas geradas aqui saem como HTML.
            part = _COMMENT.sub("", part)  # comentário fica invisível, como no Obsidian
            part = _WIKILINK.sub(link, part.replace("<", "&lt;"))
            part = _TASK_REF.sub(
                lambda m: (
                    f' <a class="task-ref" href="/c/tarefas?open={m.group(1)}" '
                    'title="Abrir a tarefa na Gestão">↗</a>'
                ),
                part,
            )
            return _TAG.sub(lambda m: f'<span class="note-tag">#{m.group(1)}</span>', part)

        # Código fica como está: nem ligações, nem etiquetas, nem escape duplo.
        body = "".join(part if i % 2 else prose(part) for i, part in enumerate(_CODE.split(text)))
        rendered = markdown.markdown(
            # Sem nl2br: arquivos escritos por IAs costumam quebrar linhas no meio do parágrafo.
            body,
            extensions=["extra", "sane_lists"],
            output_format="html",
        )
        return _sanitize_urls(rendered)


def _sanitize_urls(rendered: str) -> str:
    """Remove esquemas executáveis (javascript:, vbscript:, data:, etc.) de href/src."""

    def clean(match: re.Match) -> str:
        prefix, quote, url = match.groups()
        normalized = _CTRL_OR_SPACE.sub("", html.unescape(url))
        scheme = _SCHEME.match(normalized)
        if scheme and scheme.group(1).lower() not in _SAFE_SCHEMES:
            return f"{prefix}{quote}{quote}"
        return match.group(0)

    return _ATTR_URL.sub(clean, rendered)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


_CENTRAL = (
    (
        "Empresa",
        "Empresa",
        """O que vale para a Tzolkin inteira, e não para um projeto só. As IAs leem daqui.

## Quem somos

## Ofertas e preços

## Processos

## Decisões gerais
""",
    ),
    (
        "Fontes",
        "Sobre as fontes",
        """Material bruto que não é de um projeto só: contratos, transcrições, e-mails, propostas.

- O que entra aqui não é editado. As páginas resumem e citam a fonte.
- Fonte de um projeto vai na base dele: `Projetos/<projeto>/raw/`.
""",
    ),
)

_WELCOME = """Este é o cofre: notas em Markdown que você, o Claude Code e o Antigravity
leem e escrevem.

- Ligue notas com `[[Nome da nota]]`. Se a nota não existe, clicar cria.
- Marque com `#etiqueta`.
- O que configura as IAs (instruções, memória, skills, plugins) não fica aqui:
  fica em **IA › Plugins** e na engrenagem **Configurações**, que abrem os
  arquivos originais.
- As conversas do chat ficam em `Chats/`.

Comece por [[Ideias]] ou crie uma nota nova.
"""
