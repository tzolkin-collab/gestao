"""Ligações entre as notas, em texto para os agentes: a mesma informação do grafo da
tela (notas por pasta, links, notas soltas), para organizar o cofre."""

from __future__ import annotations

from collections import defaultdict

from gestao.services.vault import Vault

_LIMIT = 120  # notas listadas por resposta


def describe(vault: Vault, folder: str = "", note: str = "") -> str:
    data = vault.graph()
    nodes = {n["id"]: n for n in data["nodes"]}
    out_links: dict[str, set[str]] = defaultdict(set)
    in_links: dict[str, set[str]] = defaultdict(set)
    for edge in data["edges"]:
        if edge["source"] in nodes and edge["target"] in nodes and edge["source"] != edge["target"]:
            out_links[edge["source"]].add(edge["target"])
            in_links[edge["target"]].add(edge["source"])
    title = lambda path: nodes[path]["title"]  # noqa: E731

    if note.strip():
        wanted = note.strip().removesuffix(".md").lower()
        found = [
            p
            for p in nodes
            if p.removesuffix(".md").lower() == wanted or title(p).lower() == wanted
        ]
        if not found:
            return f"Não achei a nota “{note}”."
        path = found[0]
        lines = [f"# {path}"]
        lines.append("Aponta para: " + (", ".join(sorted(out_links[path])) or "nenhuma"))
        lines.append("Apontam para ela: " + (", ".join(sorted(in_links[path])) or "nenhuma"))
        if not out_links[path] and not in_links[path]:
            lines.append("Nota solta: nenhum link de ou para ela.")
        return "\n".join(lines)

    prefix = folder.strip().strip("/")
    inside = [p for p in nodes if not prefix or p.startswith(prefix + "/")]
    if not inside:
        return f"Nenhuma nota em {prefix or 'o cofre'}."
    by_folder: dict[str, list[str]] = defaultdict(list)
    for path in sorted(inside):
        by_folder[nodes[path].get("folder") or "(raiz)"].append(path)
    # O index.md de cada base é gerado pelo app: não conta como nota solta.
    lonely = [
        p for p in inside if not out_links[p] and not in_links[p] and not p.endswith("/index.md")
    ]
    lines = [
        f"{len(inside)} notas em {prefix or 'todo o cofre'}, "
        f"{sum(len(out_links[p]) for p in inside)} links saindo delas, {len(lonely)} soltas."
    ]
    shown = 0
    for name, paths in sorted(by_folder.items()):
        lines.append(f"\n## {name} ({len(paths)})")
        for path in paths:
            if shown >= _LIMIT:
                break
            shown += 1
            to = sorted(out_links[path])
            back = len(in_links[path])
            if not to and not back:
                kind = "solta" if path in lonely else "índice gerado pelo app"
                lines.append(f"- {title(path)}: {kind}")
                continue
            outside = [t for t in to if prefix and not t.startswith(prefix + "/")]
            parts = []
            if to:
                parts.append(
                    "→ " + ", ".join(title(t) for t in to[:8]) + ("…" if len(to) > 8 else "")
                )
            if back:
                parts.append(f"← {back}")
            if outside:
                parts.append(f"{len(outside)} para fora")
            lines.append(f"- {title(path)}: " + "; ".join(parts))
    if shown >= _LIMIT:
        lines.append(f"\n(mostrando {_LIMIT} de {len(inside)}; peça uma pasta para ver o resto)")
    if lonely:
        lines.append(
            "\nSoltas: "
            + ", ".join(title(p) for p in lonely[:40])
            + ("…" if len(lonely) > 40 else "")
            + ". Ligue com [[links]] à nota do projeto ou ao assunto, ou leve para a pasta certa."
        )
    return "\n".join(lines)
