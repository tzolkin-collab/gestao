"""A tela Criar: modelos prontos e pontos de partida. Cada um só abre a conversa com o pedido
escrito, ou o agendado preenchido: nada roda nem é gravado antes de a pessoa confirmar."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from gestao.i18n import Ui, t

WEEKDAYS = "0,1,2,3,4"
EVERY_DAY = "0,1,2,3,4,5,6"
_FRONT = re.compile(r"\A---\n.*?\n---\n", re.S)
_LINK = re.compile(r"!?\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|!?\[([^\]]*)\]\([^)]*\)")
_MARKS = re.compile(r"<[^>]+>|[*_`#>|~]+|^\s*[-+] (?:\[.\] )?|-{3,}", re.M)


@dataclass(frozen=True)
class Model:
    key: str
    icon: str
    title: str
    about: str
    ask: str
    time: str = ""  # com hora, vira agendado
    days: str = ""

    def __post_init__(self) -> None:
        for name in ("title", "about", "ask"):
            object.__setattr__(self, name, Ui(getattr(self, name)))

    @property
    def href(self) -> str:
        if not self.time:
            return f"/ia?{urlencode({'escreva': t(self.ask)})}#nova"
        fields = {
            "nome": t(self.title),
            "pedido": t(self.ask),
            "hora": self.time,
            "dias": self.days,
        }
        return f"/ia/agendados?{urlencode(fields)}"


FEATURED = (
    Model(
        "conversas",
        "chat",
        "Conversas para responder",
        "O que espera resposta sua, por urgência",
        "Veja as conversas de WhatsApp que liberei para os agentes e liste as que esperam uma "
        "resposta minha, da mais urgente para a menos. Prepare o rascunho de cada resposta para "
        "eu aprovar, sem enviar nada.",
    ),
    Model(
        "caixa",
        "chart",
        "Caixa da semana",
        "O que entra, o que sai e o que venceu",
        "Monte o caixa desta semana com os lançamentos da gestão: o que entra, o que sai, o que "
        "já venceu e como fica o saldo no fim. Aponte o dia mais apertado.",
    ),
    Model(
        "reunioes",
        "video",
        "Notas de reuniões",
        "Resumo, decisões e tarefas das reuniões que ainda estão sem ata",
        "Procure as reuniões com transcrição e sem ata. Mostre a lista e, para as que eu "
        "escolher, escreva a ata com resumo, decisões e as tarefas combinadas.",
    ),
)

MORE = (
    Model(
        "dia",
        "list-checks",
        "Tarefas do dia",
        "O que falta hoje, em ordem",
        "Liste as minhas tarefas de hoje e as atrasadas, na ordem em que eu deveria fazer, com "
        "uma linha dizendo o motivo de cada posição.",
    ),
    Model(
        "manha",
        "sunrise",
        "Resumo matinal",
        "Seu dia antes de começar, de segunda a sexta",
        "Faça o resumo do meu dia: reuniões de hoje, tarefas que vencem, contas a pagar e a "
        "receber e o que mais pede atenção. Curto, com o mais importante primeiro.",
        "07:30",
        WEEKDAYS,
    ),
    Model(
        "semana",
        "trending-up",
        "Resumo semanal",
        "A semana que passou, toda sexta-feira",
        "Resuma a semana: o que foi concluído, o que atrasou, o que entrou e saiu do caixa e os "
        "três pontos mais importantes da próxima semana.",
        "17:00",
        "4",
    ),
    Model(
        "cobrancas",
        "receipt",
        "Cobranças em atraso",
        "Quem deve, há quanto tempo e o que dizer",
        "Liste os recebimentos vencidos por cliente, com valor e dias de atraso, e escreva uma "
        "mensagem de cobrança educada para cada um. Não envie nada.",
    ),
    Model(
        "despesas",
        "dollar-sign",
        "Organizador de despesas",
        "Gastos do mês por categoria",
        "Agrupe as despesas deste mês por categoria, compare com o mês passado e aponte o que "
        "subiu, o que parece repetido e o que está sem categoria.",
    ),
    Model(
        "noticias",
        "newspaper",
        "Feed de notícias",
        "As novidades do seu assunto, uma vez por dia",
        "Pesquise na web as notícias das últimas 24 horas sobre [escreva o assunto] e resuma as "
        "cinco mais importantes, cada uma com o link da fonte.",
        "08:00",
        EVERY_DAY,
    ),
)

SCRATCH = (
    Model(
        "app",
        "store",
        "App",
        "Uma lista ou um painel só seu",
        "Crie um app para o meu gestão, como pacote do Marketplace. Ele serve para: ",
    ),
    Model("pagina", "globe", "Página da web", "", "Crie uma página da web em HTML sobre: "),
    Model("documento", "file-text", "Documento", "", "Escreva uma nota no cofre sobre: "),
    Model(
        "apresentacao",
        "presentation",
        "Apresentação",
        "",
        "Crie uma apresentação de slides em um arquivo HTML sobre: ",
    ),
    Model("planilha", "table", "Planilha", "", "Crie uma planilha (.xlsx) com: "),
    Model(
        "dados",
        "chart-column",
        "Gráfico",
        "",
        "Com os dados da gestão, crie um gráfico em um arquivo HTML que mostre: ",
    ),
    Model("diagrama", "workflow", "Diagrama", "", "Desenhe um diagrama em SVG que explique: "),
)


def excerpt(text: str, size: int = 260) -> str:
    """O começo de uma nota sem as marcas do Markdown, para a miniatura."""
    text = _FRONT.sub("", text.replace("\r\n", "\n"))[: size * 6]
    text = _LINK.sub(lambda m: m[1] or m[2] or "", text)
    return " ".join(_MARKS.sub(" ", text).split())[:size]


def recent(items: list[dict], read: Callable[[str], str], limit: int = 5) -> list[dict[str, Any]]:
    """As últimas notas e apps, com o começo do texto de cada nota.
    O diário fica de fora: quem escreve nele é o próprio gestão."""
    found: list[dict[str, Any]] = []
    for item in items:
        if len(found) == limit:
            break
        if item["kind"] == "app":
            found.append(item)
        elif item["kind"] == "nota" and not item["path"].startswith("Diário/"):
            try:
                text = read(item["path"])
            except (OSError, ValueError):
                continue  # sumiu entre a lista e a leitura
            found.append({**item, "text": excerpt(text)})
    return found
