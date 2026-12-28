"""Ícone pelo assunto, em português.

A biblioteca de ícones (Lucide, `static/vendor/lucide.json`) tem nomes e palavras-chave só
em inglês ("rocket", "megaphone"). Um agente, ou o usuário no seletor, pensa no assunto em
português: "subir o site", "campanha de tráfego", "reunião com o cliente". Este dicionário
liga essas palavras aos ícones, e `pick` escolhe o que combina com um título.

Cada regra tem um peso: 3 para o assunto (WhatsApp, site, funil, contrato), 2 para algo
menos certeiro, 1 para um verbo genérico (revisar, enviar). O assunto ganha do verbo: em
"Enviar a proposta ao César", o ícone é o da proposta, não o de enviar.

Uma chave casa no começo de uma palavra ("reuni" acha reunião e reuniões); chaves com
menos de 4 letras, ou terminadas em "!", só casam com a palavra inteira ("ia", "api",
"som!" não acha "sombra").
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import cache
from pathlib import Path

_LUCIDE = Path(__file__).resolve().parents[1] / "web" / "static" / "vendor" / "lucide.json"

# (chaves, ícone, peso). A ordem desempata: em pé de igualdade, vale a regra de cima.
RULES: list[tuple[tuple[str, ...], str, int]] = [
    # Canais e ferramentas
    (("whatsapp", "zap!", "evolution"), "message-circle", 3),
    (("instagram", "reels", "stories"), "camera", 3),
    (("youtube", "canal"), "tv-minimal-play", 3),
    (("tiktok",), "circle-play", 3),
    (("e mail", "email", "gmail", "caixa de entrada"), "mail", 3),
    (("newsletter",), "newspaper", 3),
    (("hubspot", "crm", "lead", "leads"), "contact", 3),
    (("clarity", "analytics", "metrica", "dashboard", "relatorio de", "kpi"), "chart-line", 3),
    (("planilha", "sheets", "excel", "csv"), "sheet", 3),
    (("notion", "documentacao", "docs!", "wiki", "manual"), "book-open", 3),
    (("drive", "arquivo", "arquivos", "pasta"), "folder-open", 2),
    (("git!", "github", "commit", "branch", "pull request", "merge"), "git-branch", 3),
    (
        (
            "claude",
            "ia!",
            "robo",
            "agente",
            "agentes",
            "gpt",
            "gemini",
            "assistente",
            "skill",
            "skills",
            "prompt",
        ),
        "bot",
        3,
    ),
    # Site e produto
    (("sitemap", "noindex", "seo", "indexa", "google search"), "search", 3),
    (("og image", "miniatura", "thumbnail", "imagem", "imagens", "foto", "fotos"), "image", 3),
    (("galeria",), "images", 3),
    (("landing", "lp!", "pagina de vendas"), "panel-top", 3),
    (("blog", "artigo", "artigos", "post!", "posts"), "file-text", 3),
    (("site", "sites", "home!", "dominio", "dns!"), "globe", 3),
    (("redirecion", "link", "links", "utm", "url!"), "link", 3),
    (("formulario", "formularios", "pesquisa de", "questionario"), "clipboard-list", 3),
    (("funil", "pipeline", "checkout"), "funnel", 3),
    (("automac", "workflow", "fluxo", "gatilho", "webhook"), "workflow", 3),
    (("notificac", "alerta", "som!", "sons!", "lembrete"), "bell", 3),
    (("login", "oauth", "senha", "autentica", "acesso"), "log-in", 3),
    (("token", "chave", "credencia", "permiss"), "key-round", 3),
    (("api!", "integracao", "integrar", "conectar", "conector", "mcp!"), "plug", 3),
    (("ligar",), "plug", 2),  # "ligar a Clarity ao painel"; "ligar para" é telefone
    (("servidor", "easypanel", "vercel", "hospedagem", "vps!", "docker"), "server", 3),
    (("deploy", "producao", "no ar"), "rocket", 3),
    (("banco de dados", "database", "supabase", "sqlite", "postgres", "backup"), "database", 3),
    (("bug", "bugs", "erro", "erros", "quebrad", "falha", "travad", "divergencia"), "bug", 3),
    (("teste", "testar", "testes", "qa!", "homologa"), "flask-conical", 3),
    (("admin", "painel"), "layout-dashboard", 3),
    (("app!", "aplicativo", "celular", "mobile", "android", "iphone"), "smartphone", 3),
    (("tela", "telas", "layout", "interface", "ux!", "ui!", "editor"), "app-window", 2),
    (("rust", "codigo", "refator", "script", "sistema"), "code", 2),
    (("migra", "mover para", "transferir"), "arrow-right-left", 3),
    (("seguranca", "lgpd", "privacidade"), "shield", 3),
    # Marketing e conteúdo
    (
        ("trafego", "campanha", "anuncio", "anunciar", "ads!", "meta ads", "impulsion"),
        "megaphone",
        3,
    ),
    (
        (
            "criativo",
            "criativos",
            "design",
            "designer",
            "identidade visual",
            "logo",
            "logotipo",
            "marca",
        ),
        "palette",
        3,
    ),
    (
        ("video", "videos", "gravacao", "gravar", "edicao de video", "roteiro", "onboarding"),
        "video",
        3,
    ),
    (("transcric", "audio", "podcast", "narracao", "locucao"), "audio-lines", 3),
    (("texto", "copy!", "conteudo", "legenda", "apresentacao de"), "pen-line", 2),
    (("palestra", "apresentar", "apresentacao", "slides", "pitch"), "presentation", 3),
    (("material", "materiais", "kit!"), "package", 3),
    (("evento", "eventos", "lancamento"), "calendar-days", 3),
    # Gente e conversas
    (("reuniao", "reunioes", "call!", "meet!", "alinhamento", "sentar com"), "calendar", 3),
    (("ligar para", "ligacao", "telefone", "telefonar", "numero"), "phone", 3),
    (
        ("treinamento", "mentoria", "aula", "curso", "faculdade", "estudar", "aprender"),
        "graduation-cap",
        3,
    ),
    (("time!", "equipe", "contratar", "contratacao", "entrevista", "pj!", "clt!"), "users", 3),
    (("cliente", "clientes"), "handshake", 2),
    (("agenda", "agendar", "horario", "marcar"), "calendar-clock", 2),
    # Dinheiro e papéis
    (("proposta", "orcamento", "cotacao"), "file-pen", 3),
    (("contrato", "assinatura", "assinar"), "signature", 3),
    (
        ("nota fiscal", "nf!", "nfe", "imposto", "impostos", "das!", "recibo", "boleto"),
        "receipt",
        3,
    ),
    (("pagamento", "pagar", "pix!", "fatura", "cartao", "assinatura mensal"), "credit-card", 3),
    (("cobranca", "receber", "recebimento"), "hand-coins", 3),
    (("cobrar",), "hand-coins", 2),  # "cobrar o retorno" é acompanhar, não dinheiro
    (
        ("financeiro", "dinheiro", "faturamento", "receita", "salario", "investimento", "k mes"),
        "wallet",
        3,
    ),
    (("preco", "precos", "precificacao", "tabela de"), "tag", 3),
    (
        ("comprar", "compra", "compras", "loja", "e commerce", "ecommerce", "produto"),
        "shopping-cart",
        3,
    ),
    (("estoque", "entrega", "frete", "envio de produto"), "truck", 2),
    # Vida pessoal
    (("ler!", "livro", "livros", "leitura"), "book", 3),
    (("exercit", "academia", "treino", "correr", "saude"), "dumbbell", 3),
    (("viagem", "viajar", "voo!", "passagem"), "plane", 3),
    (("casa", "apartamento", "mudanca", "parede", "paredes", "reforma"), "house", 3),
    (("ingles", "idioma", "espanhol"), "languages", 3),
    (("jogo", "jogos", "game", "games", "rpg!"), "gamepad-2", 3),
    (("filme", "filmes", "cinema", "serie"), "film", 3),
    (("social", "amigos", "familia"), "users-round", 2),
    # Verbos genéricos: só valem quando nada mais casa
    (("corrigir", "arrumar", "consertar", "resolver", "ajustar", "configurar"), "wrench", 1),
    (("revisar", "revisao", "conferir", "verificar", "checar", "validar"), "list-checks", 1),
    (("enviar", "mandar", "encaminhar"), "send", 1),
    (("avisar", "comunicar", "informar"), "megaphone", 1),
    (("pedir", "solicitar", "perguntar", "cobrar resposta", "responder"), "message-square-text", 1),
    (("subir", "publicar", "upload", "liberar", "lancar"), "cloud-upload", 1),
    (
        (
            "criar",
            "montar",
            "fazer",
            "construir",
            "desenvolver",
            "implementar",
            "adicionar",
            "incluir",
        ),
        "square-pen",
        1,
    ),
    (("organizar", "reorganizar", "limpar", "padroniz", "simplificar"), "layout-list", 1),
    (("planejar", "plano", "estrategia", "ideia", "pensar", "rever a ideia"), "lightbulb", 1),
    (("pesquisar", "levantar", "investigar", "analisar", "estudo"), "search", 1),
    (("finalizar", "entregar", "concluir", "fechar"), "circle-check", 1),
]


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _pattern(key: str) -> str:
    exact = key.endswith("!") or len(key.rstrip("!")) < 4
    words = _plain(key.rstrip("!"))
    return r"\b" + re.escape(words) + (r"\b" if exact else "")


@cache
def _compiled() -> list[tuple[re.Pattern[str], str, int, tuple[str, ...]]]:
    return [
        (re.compile("|".join(_pattern(k) for k in keys)), icon, weight, keys)
        for keys, icon, weight in RULES
    ]


@cache
def names() -> frozenset[str]:
    """Os nomes que a biblioteca de ícones tem."""
    return frozenset(json.loads(_LUCIDE.read_text(encoding="utf-8")))


def suggest(title: str, details: str = "", limit: int = 5) -> list[tuple[str, int]]:
    """Ícones que combinam com o título (e, com menos peso, com o texto), do melhor ao pior."""
    head, body = _plain(title), _plain(details)[:600]
    best: dict[str, tuple[float, int]] = {}
    for order, (pattern, icon, weight, _keys) in enumerate(_compiled()):
        found = pattern.search(head)
        if found:
            score = weight * 2 - found.start() / 1000  # no título; mais cedo desempata
        elif weight > 1 and pattern.search(body):
            score = weight - 1.5  # o texto ajuda, mas o título manda
        else:
            continue
        if icon not in best or score > best[icon][0]:
            best[icon] = (score, order)
    ranked = sorted(best.items(), key=lambda item: (-item[1][0], item[1][1]))
    return [(icon, round(score)) for icon, (score, _) in ranked[:limit]]


def pick(title: str, details: str = "") -> str | None:
    """O ícone que mais combina, ou None quando nada no texto diz o assunto."""
    found = suggest(title, details, limit=1)
    return found[0][0] if found else None


# Nomes antigos da Lucide, que os modelos ainda usam.
_RENAMED = {
    "bar-chart": "chart-no-axes-column-increasing",
    "bar-chart-2": "chart-no-axes-column",
    "bar-chart-3": "chart-column",
    "line-chart": "chart-line",
    "pie-chart": "chart-pie",
    "area-chart": "chart-area",
}


def resolve(value: str, title: str = "", details: str = "") -> str | None:
    """Um ícone pedido por um agente: o nome da biblioteca, ou uma palavra em português
    ("reunião", "dinheiro") traduzida pelo dicionário; None se não der para entender."""
    raw = str(value or "").strip()
    raw = _RENAMED.get(raw, raw)
    if raw in names() or raw.startswith("/media/"):
        return raw
    if raw.lower().replace(" ", "-") in names():
        return raw.lower().replace(" ", "-")
    return pick(raw) or (pick(title, details) if title else None)


@cache
def words_by_icon() -> dict[str, str]:
    """As palavras em português de cada ícone, para a busca do seletor."""
    out: dict[str, list[str]] = {}
    for keys, icon, _weight in RULES:
        out.setdefault(icon, []).extend(_plain(k.rstrip("!")) for k in keys)
    return {icon: " ".join(dict.fromkeys(words)) for icon, words in out.items()}
