"""A base de cada projeto dentro do cofre, no padrão Karpathy LLM-Wiki v2.0 da Tzolkin.

    Projetos/Aurora/
      Aurora.md        página do projeto: campos da Gestão + síntese (o papel do overview)
      index.md           catálogo da base (a Gestão mantém sozinha)
      log.md             só cresce: o que aconteceu no projeto, dia a dia
      tracking.canvas    linha do tempo do projeto, para abrir no Obsidian (gerada)
      raw/               fontes originais, imutáveis (contratos, transcrições, e-mails)
      architecture/ features/ integrations/ security/ workflows/
      decisions/ stakeholders/ outputs/
      Reuniões/ Tarefas/ páginas dos registros do projeto

Diferenças em relação ao template de repositório: a página do projeto faz o papel do
`overview.md` (os campos vivos ficam nela) e o `index.md` é refeito pelo app a partir
dos arquivos, então nunca fica desatualizado. As regras continuam as mesmas: raw é
imutável, log só cresce, links relativos, hipóteses com `🟡 HIPÓTESE`.
"""

from gestao.services.vault import Vault

WIKI_DIRS = (
    ("architecture", "Arquitetura"),
    ("features", "Features"),
    ("integrations", "Integrações"),
    ("security", "Segurança"),
    ("workflows", "Fluxos"),
    ("decisions", "Decisões (ADRs)"),
    ("stakeholders", "Pessoas e organizações"),
    ("outputs", "Respostas arquivadas"),
)
RAW = "raw"
RECORD_DIRS = (("Reuniões", "Reuniões"), ("Tarefas", "Tarefas"))
GENERATED = ("index.md", "log.md")
_INDEX_HEAD = "<!-- Gerado pela Gestão a partir dos arquivos da pasta: não edite à mão. -->"


def ensure(vault: Vault, folder: str) -> bool:
    """Cria o que falta da estrutura. Devolve se criou algo."""
    root = vault.root / folder
    if not root.is_dir():
        return False
    made = False
    for name in (RAW, *(d for d, _ in WIKI_DIRS)):
        if not (root / name).exists():
            (root / name).mkdir(parents=True)
            made = True
    log = root / "log.md"
    if not log.exists():
        name = folder.rsplit("/", 1)[-1]
        log.write_text(
            f"# Log · {name}\n\n"
            "Só cresce: cada linha nova vai no fim, nada é reescrito. A Gestão acrescenta "
            "o que muda nos registros do projeto; as IAs acrescentam ingestões e decisões "
            "no formato `## [AAAA-MM-DD] tipo | título`.\n",
            encoding="utf-8",
        )
        made = True
    return refresh_index(vault, folder) or made


def refresh_index(vault: Vault, folder: str) -> bool:
    """Refaz o `index.md` da base. Só grava se mudou (o índice de busca usa as datas)."""
    root = vault.root / folder
    if not root.is_dir():
        return False
    name = folder.rsplit("/", 1)[-1]
    groups: dict[str, list[str]] = {}
    loose: list[str] = []
    # Subprojetos: pastas com a nota de mesmo nome dentro. Entram como um link para a
    # página deles; as notas de dentro ficam no índice de cada um.
    subs = sorted(d.name for d in root.iterdir() if d.is_dir() and (d / f"{d.name}.md").is_file())
    for note in vault.notes():
        if not note.path.startswith(f"{folder}/"):
            continue
        rest = note.path[len(folder) + 1 :]
        if rest in GENERATED or rest == f"{name}.md" or rest.split("/", 1)[0] in subs:
            continue
        top, _, inner = rest.partition("/")
        link = f"- [{note.title}]({_url(rest)})"
        (groups.setdefault(top, []) if inner else loose).append(link)
    lines = [
        _INDEX_HEAD,
        f"# Índice · {name}",
        "",
        f"- [{name}]({_url(name + '.md')}): a página do projeto (campos e síntese)",
        "- [Log](log.md): o que aconteceu, dia a dia · [Linha do tempo](tracking.canvas)",
        "",
    ]
    if subs:
        lines += ["## Subprojetos", ""]
        lines += [
            f"- [{s}]({_url(f'{s}/{s}.md')}) · [índice]({_url(f'{s}/index.md')})" for s in subs
        ]
        lines.append("")
    labels = dict(WIKI_DIRS) | dict(RECORD_DIRS) | {RAW: "Fontes (raw, imutáveis)"}
    order = [*dict(RECORD_DIRS), *dict(WIKI_DIRS), RAW]
    for key in order + sorted(set(groups) - set(order)):
        if key in groups:
            lines += [f"## {labels.get(key, key)}", "", *sorted(groups[key]), ""]
    if loose:
        lines += ["## Notas", "", *sorted(loose), ""]
    if len(lines) <= 6:
        lines += ["Ainda não há páginas na base além da página do projeto.", ""]
    text = "\n".join(lines)
    target = root / "index.md"
    if target.exists() and target.read_text(encoding="utf-8") == text:
        return False
    target.write_text(text, encoding="utf-8")
    return True


def append_log(vault: Vault, folder: str, lines: list[str]) -> None:
    """Acrescenta no fim do `log.md` (nunca reescreve o que já está lá)."""
    if not lines:
        return
    ensure(vault, folder)
    target = vault.root / folder / "log.md"
    current = target.read_text(encoding="utf-8")
    joiner = "" if current.endswith("\n\n") else ("\n" if current.endswith("\n") else "\n\n")
    with target.open("a", encoding="utf-8") as file:
        file.write(joiner + "\n".join(lines).rstrip() + "\n")


def _url(path: str) -> str:
    return path.replace(" ", "%20")


def is_generated(path: str) -> bool:
    parts = path.split("/")
    # O índice e o log de uma base, também a de um subprojeto (Projetos/A/B/index.md).
    return len(parts) >= 3 and parts[0] == "Projetos" and parts[-1] in GENERATED
