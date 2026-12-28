"""Explicações visuais do Atom: uma pergunta vira um diagrama de caixas ligadas.

Quando o usuário pergunta por voz como algo funciona, o wallpaper pede aqui um diagrama
curto e o desenha em cartões de vidro, com setas, enquanto a sessão de IA prepara a
resposta falada. Quem monta é o Claude Code com o Haiku, numa chamada avulsa (sem os
servidores MCP e sem raciocínio estendido, que só atrasariam): uns 5 segundos.

Abrir um cartão pede o mesmo, com `focus`: o diagrama de dentro daquela caixa.

`parse` não depende do CLI e tem teste: aceita o JSON cercado de crase, corta o que passa
dos limites e descarta ligações para caixas que não existem.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from gestao.services import icon_words
from gestao.services.agent_engines import clean_env

MAX_BOXES = 8
BRANDBOOK = (Path(__file__).with_name("brandbook_atom.md")).read_text(encoding="utf-8")
COLORS = {"indigo", "verde", "ambar", "azul", "vermelho", "branco", "cinza", "terra", "lua", "sol"}
SHAPES = {"esfera", "cubo", "cilindro", "cone", "anel", "toro"}
CHARTS = {"barras", "linha", "area", "pizza"}
DRAWING_MAX = 3000
SECONDS = 60
MODEL = "haiku"
MODEL_LABEL = "Claude Haiku"

PROMPT = """Você desenha explicações visuais curtas para o assistente de voz de um app de \
gestão. Responda SÓ com um objeto JSON, sem texto antes ou depois:
{{"titulo": "até 5 palavras",
 "caixas": [{{"id": "a", "titulo": "até 4 palavras", "texto": "até 14 palavras", \
"icone": "nome de ícone Lucide", "visual": {{...}} (opcional)}}],
 "ligacoes": [["a", "b"]],
 "busca": "", "tipos": []}}
Regras: de 3 a {max} caixas, na ordem em que o processo acontece; cada ligação vai de \
uma caixa a outra pelo id (o caminho principal liga todas em sequência; ramos são \
opcionais). Português do Brasil, frases simples, sem siglas soltas. Ícones Lucide \
comuns (atom, flame, zap, droplets, factory, cpu, database, server, globe, user, \
users, mail, file-text, folder, calendar, clock, check, search, settings, \
shopping-cart, credit-card, wallet, chart-line, layers, git-branch, cloud, lock, \
key, sun, leaf, heart, brain, lightbulb, rocket, truck, building, phone, camera, \
image, music, book, code, terminal, wrench, package, link, target, flag, star).
Vídeos, fotos e sites: quando o pedido pede para ver ou mostrar vídeos, fotos, \
imagens ou sites, ou quando o assunto se entende muito melhor vendo (um lugar, um \
produto, um animal, uma máquina, uma obra), ponha em "busca" o que procurar na web (até \
8 palavras) e em "tipos" o que mostrar, entre "video", "imagem" e "site". Senão, deixe \
"busca" vazio. Um pedido só de mídia ("me mostra fotos de...") pode vir sem caixas.
Visuais (opcional, em até metade das caixas, quando mostram o que o texto não mostra):
 {{"tipo": "numero", "valor": "384 mil km", "legenda": "..."}}
 {{"tipo": "grafico", "forma": "barras|linha|area|pizza", "rotulos": ["..."], \
"series": [{{"nome": "...", "valores": [1, 2]}}], "unidade": "..."}}
 {{"tipo": "tempo", "itens": [{{"quando": "1961", "texto": "..."}}]}}
 {{"tipo": "cena3d", "objetos": [{{"forma": "esfera", "cor": "terra", "tamanho": 1, \
"pos": [0, 0, 0], "gira": true, "orbita": {{"centro": 0, "raio": 3, "segundos": 12}}, \
"rotulo": "Terra"}}]}}
 {{"tipo": "desenho", "html": "<div class=f>...</div>", "css": ".f{{...}}"}}
Siga o brandbook abaixo na aparência; o assunto decide o conteúdo e quantos visuais.
<brandbook>
{brandbook}
</brandbook>
Se o pedido não for uma pergunta nem um pedido para ver algo (por exemplo, uma ordem \
como criar uma tarefa ou mandar uma mensagem), responda \
{{"titulo": "", "caixas": [], "ligacoes": [], "busca": "", "tipos": []}}.
Pedido: {question}"""

# Abrir uma caixa: o pedido passa a ser o que acontece dentro dela (o assunto vai junto).
FOCUS = (
    'Explique por dentro, em mais detalhe, a etapa "{focus}" (parte de: {question}). '
    'Não repita o processo inteiro: só os passos de "{focus}".'
)


def _text(value: Any, size: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def _num(value: Any, low: float, high: float, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number)) if number == number else default


_UNSAFE = re.compile(
    r"<\s*/?\s*(script|iframe|object|embed|link|meta|base|form)\b|\bon\w+\s*=|javascript:|@import|url\s*\(\s*['\"]?\s*(https?:|//)",
    re.I,
)


def visual(raw: Any) -> dict[str, Any] | None:
    """O visual de uma caixa conferido; o que não cabe nas regras some (sem quebrar)."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("tipo")
    if kind == "numero":
        value = _text(raw.get("valor"), 18)
        return (
            {"tipo": kind, "valor": value, "legenda": _text(raw.get("legenda"), 70)}
            if value
            else None
        )
    if kind == "grafico":
        labels = [_text(x, 16) for x in (raw.get("rotulos") or [])[:12] if str(x).strip()]
        series = []
        for item in (raw.get("series") or [])[:3]:
            if not isinstance(item, dict):
                continue
            values = []
            for v in (item.get("valores") or [])[: len(labels)]:
                try:
                    values.append(float(v))
                except (TypeError, ValueError):
                    values.append(0.0)
            if values:
                series.append({"nome": _text(item.get("nome"), 24), "valores": values})
        if not labels or not series:
            return None
        form = raw.get("forma") if raw.get("forma") in CHARTS else "barras"
        return {
            "tipo": kind,
            "forma": form,
            "rotulos": labels,
            "series": series,
            "unidade": _text(raw.get("unidade"), 12),
        }
    if kind == "tempo":
        items = [
            {"quando": _text(i.get("quando"), 14), "texto": _text(i.get("texto"), 60)}
            for i in (raw.get("itens") or [])[:6]
            if isinstance(i, dict) and str(i.get("quando") or "").strip()
        ]
        return {"tipo": kind, "itens": items} if len(items) >= 2 else None
    if kind == "cena3d":
        objects = []
        for item in (raw.get("objetos") or [])[:12]:
            if not isinstance(item, dict) or item.get("forma") not in SHAPES:
                continue
            pos = item.get("pos") if isinstance(item.get("pos"), list) else []
            obj = {
                "forma": item["forma"],
                "cor": item.get("cor") if item.get("cor") in COLORS else "indigo",
                "tamanho": _num(item.get("tamanho"), 0.1, 3, 1),
                "pos": [_num(pos[i] if i < len(pos) else 0, -5, 5, 0) for i in range(3)],
                "gira": bool(item.get("gira")),
                "rotulo": _text(item.get("rotulo"), 24),
            }
            orbit = item.get("orbita")
            if isinstance(orbit, dict):
                obj["orbita"] = {
                    "centro": int(_num(orbit.get("centro"), 0, 11, 0)),
                    "raio": _num(orbit.get("raio"), 0.5, 5, 2),
                    "segundos": _num(orbit.get("segundos"), 2, 60, 12),
                }
            objects.append(obj)
        return {"tipo": kind, "objetos": objects} if objects else None
    if kind == "desenho":
        html = str(raw.get("html") or "")
        css = str(raw.get("css") or "")
        if not html.strip() or len(html) + len(css) > DRAWING_MAX or _UNSAFE.search(html + css):
            return None
        return {"tipo": kind, "html": html, "css": css}
    return None


def parse(
    answer: str, icons: set[str] | None = None, limit: int = MAX_BOXES, keep_unlinked: bool = False
) -> dict[str, Any]:
    """O diagrama do texto do modelo, conferido. Sem JSON, um diagrama vazio."""
    found = re.search(r"\{.*\}", answer, flags=re.S)
    try:
        data = json.loads(found.group(0)) if found else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    boxes: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("caixas") or []):
        if not isinstance(raw, dict) or len(boxes) >= limit:
            continue
        title = _text(raw.get("titulo"), 40)
        if not title:
            continue
        box_id = _text(raw.get("id"), 12) or f"c{i}"
        if box_id in seen:
            box_id = f"{box_id}{i}"
        seen.add(box_id)
        icon = str(raw.get("icone") or "").strip().lower()
        if icons is not None and icon not in icons:
            # Um nome que não existe: o assunto do cartão escolhe.
            icon = icon_words.resolve(icon, title, str(raw.get("texto") or "")) or "circle-dot"
            if icon not in icons:
                icon = "circle-dot"
        box = {"id": box_id, "titulo": title, "texto": _text(raw.get("texto"), 110), "icone": icon}
        if shown := visual(raw.get("visual")):
            box["visual"] = shown
        boxes.append(box)
    links: list[list[str]] = []
    for pair in data.get("ligacoes") or []:
        if (
            isinstance(pair, list)
            and len(pair) == 2
            and pair[0] in seen
            and pair[1] in seen
            and pair[0] != pair[1]
            and list(pair) not in links
        ):
            links.append([pair[0], pair[1]])
    if boxes and not links and not keep_unlinked:  # sem ligações: segue a ordem das caixas
        links = [[a["id"], b["id"]] for a, b in zip(boxes, boxes[1:], strict=False)]
    search = _text(data.get("busca"), 120)
    kinds = [k for k in (data.get("tipos") or []) if k in ("video", "imagem", "site")]
    return {
        "titulo": _text(data.get("titulo"), 60) if boxes or search else "",
        "caixas": boxes,
        "ligacoes": links,
        "busca": search,
        "tipos": kinds if search else [],
    }


def diagram(
    program: str, question: str, focus: str = "", workdir: Path | None = None
) -> dict[str, Any]:
    """Pergunta ao Claude Code (Haiku) e devolve o diagrama, com o modelo e quanto levou."""
    question = _text(question, 400)
    if not question:
        return {"titulo": "", "caixas": [], "ligacoes": [], "busca": "", "tipos": []}
    if focus:
        question = FOCUS.format(focus=_text(focus, 60), question=question)
    prompt = PROMPT.format(max=MAX_BOXES, question=question, brandbook=BRANDBOOK)
    started = time.monotonic()
    try:
        done = subprocess.run(
            [program, "-p", "--model", MODEL, "--strict-mcp-config", "--output-format", "text"],
            cwd=workdir or tempfile.gettempdir(),  # sem as instruções de um projeto
            input=prompt.encode("utf-8"),
            capture_output=True,
            timeout=SECONDS,
            # Sem raciocínio estendido: com ele o Haiku pensava 5 mil tokens (30 s) antes de
            # um JSON de 400; sem, a resposta sai em uns 3 s.
            env={**clean_env(), "MAX_THINKING_TOKENS": "0"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("O Claude demorou demais para montar a explicação.") from None
    except OSError as error:
        raise RuntimeError(f"Não consegui rodar o Claude Code: {error}") from None
    answer = done.stdout.decode("utf-8", "replace")
    if done.returncode != 0:
        # Sem cota ou sem login o Claude Code explica na saída normal, não na de erro.
        said = done.stderr.decode("utf-8", "replace").strip() or answer.strip()
        lines = said.splitlines()
        raise RuntimeError(lines[-1][:300] if lines else "O Claude não respondeu.")
    from gestao.web.pages import _lucide

    result = parse(answer, set(_lucide()))
    result["modelo"] = MODEL_LABEL
    result["ms"] = int((time.monotonic() - started) * 1000)
    return result
