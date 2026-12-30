"""A barra lateral do gestão: o que aparece, em que seção e em que ordem.

O padrão é curto de propósito: o que se abre todo dia em cima, seções que recolhem no meio e
o que se abre de vez em quando em "Mais". A pessoa muda tudo em Organizar a barra; a arrumação
dela fica nas preferências (`barra`) e vale no PC e no celular.
"""

from collections.abc import Iterable
from typing import Any

from gestao.i18n import ui
from gestao.services import packages

GROUPS = ui(
    {
        "topo": "Dia a dia",
        "trabalho": "Trabalho",
        "financeiro": "Financeiro",
        "apps": "Apps",
        "mais": "Mais",
    }
)
# chave: (seção de fábrica, endereço, ícone, nome). A chave é a mesma do `active` das páginas.
ITEMS = ui(
    {
        "tarefas": ("topo", "/c/tarefas", "check", "Tarefas"),
        "projetos": ("topo", "/c/projetos", "folder", "Projetos"),
        "calendario": ("topo", "/calendario", "date", "Calendário"),
        "reunioes": ("trabalho", "/c/reunioes", "video", "Reuniões"),
        "linha": ("trabalho", "/linha-do-tempo", "timeline", "Linha do tempo"),
        "metas": ("trabalho", "/c/metas", "target", "Metas"),
        "financeiro": ("financeiro", "/financeiro", "chart", "Visão geral"),
        "lancamentos": ("financeiro", "/c/lancamentos", "list", "Lançamentos"),
        "comunicacoes": ("apps", "/comunicacoes", "chat", "Comunicações"),
        "contatos": ("apps", "/c/contatos", "users", "Contatos"),
        "drive": ("apps", "/drive", "drive", "Drive"),
        "pc": ("mais", "/pc", "monitor", "PC"),
        "cadastros": ("mais", "/cadastros", "library", "Cadastros"),
        "integracoes": ("mais", "/integracoes", "plug", "Integrações"),
    }
)
_CLOSED = {"mais"}  # as seções que nascem recolhidas
COOKIE = "barra"  # as que a pessoa virou neste aparelho, separadas por ponto


def _known() -> dict[str, tuple[str, str, str, Any]]:
    """O que existe agora: as telas do gestão e os apps ligados."""
    found = {k: v for k, v in ITEMS.items() if k not in packages.SCREENS or packages.ours_on(k)}
    for item in packages.menu():
        found[item.slug] = ("apps", f"/c/{item.slug}", item.icon, item.label)
    for page in packages.pages():
        key = f"pagina:{page['key']}"
        found[key] = ("apps", f"/pagina/{page['key']}", page["icone"], page["nome"])
    return found


def valid(value: Any) -> bool:
    """A arrumação que a tela manda: {seção: [chaves]}, sem repetir nenhuma."""
    if not isinstance(value, dict) or set(value) - set(GROUPS):
        return False
    lists = list(value.values())
    if not all(isinstance(x, list) and all(isinstance(k, str) for k in x) for x in lists):
        return False
    keys = [k for x in lists for k in x]
    return len(keys) <= 200 and len(set(keys)) == len(keys) and all(len(k) <= 60 for k in keys)


def _placed(saved: dict[str, list[str]], known: Iterable[str]) -> dict[str, str]:
    return {k: group for group, keys in saved.items() for k in keys if k in known}


def build(saved: dict[str, list[str]], active: str = "", flipped: str = "") -> list[dict[str, Any]]:
    """As seções prontas para desenhar. Um app novo, que a arrumação guardada ainda não
    conhece, entra no fim da seção de fábrica dele."""
    known, turned = _known(), set(flipped.split("."))
    placed = _placed(saved, known)
    groups = []
    for group, label in GROUPS.items():
        keys = [k for k in saved.get(group, ()) if k in known]
        keys += [k for k, item in known.items() if k not in placed and item[0] == group]
        items = []
        for key in keys:
            home, href, icon, name = known[key]
            if key == "financeiro" and group != "financeiro":  # "Visão geral" de quê?
                name = GROUPS["financeiro"]
            # Ao mostrar de novo, volta para a seção dela; o que nasce em Mais, para a primeira.
            back = "topo" if home == "mais" else home
            items.append({"key": key, "href": href, "icon": icon, "label": name, "home": back})
        groups.append(
            {
                "key": group,
                "label": label,
                "items": items,
                # A tela aberta nunca fica escondida numa seção recolhida.
                "open": (group in _CLOSED) == (group in turned) or active in keys,
            }
        )
    return groups
