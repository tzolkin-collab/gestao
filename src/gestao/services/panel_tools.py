"""Ferramentas `painel_*` do servidor MCP: a mesa de trabalho do Atom no wallpaper.

O agente monta cartões (com gráfico, número, linha do tempo, cena 3D ou desenho em
HTML+CSS), marca o que está fazendo e o que terminou, abre um cartão grande e lê o que o
usuário fez neles. Quem desenha é o app aberto (api/panel.py); as regras de aparência
estão no brandbook (services/brandbook_atom.md).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gestao.services import atom_kit
from gestao.services.browser_tools import ask_app

BRANDBOOK = str(Path(__file__).with_name("brandbook_atom.md"))

_VISUAL = (
    "Opcional, em `visual`: "
    '{"tipo":"numero","valor":"384 mil km","legenda":"..."} | '
    '{"tipo":"grafico","forma":"barras|linha|area|pizza","rotulos":[...],'
    '"series":[{"nome":"...","valores":[...]}],"unidade":"..."} | '
    '{"tipo":"tempo","itens":[{"quando":"1961","texto":"..."}]} | '
    '{"tipo":"cena3d","objetos":[{"forma":"esfera|cubo|cilindro|cone|anel|toro",'
    '"cor":"indigo|verde|ambar|azul|vermelho|branco|cinza|terra|lua|sol","tamanho":1,'
    '"pos":[0,0,0],"gira":true,"orbita":{"centro":0,"raio":3,"segundos":12},"rotulo":"..."}]} | '
    '{"tipo":"desenho","html":"...","css":"..."} (área 280x160, variáveis --accent, --c1 a '
    "--c5, --text; animações calmas; sem script, imagem ou fonte de fora; até 3000 "
    f"caracteres). Aparência e quando usar cada um: leia o brandbook em {BRANDBOOK}."
)


def _tool(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": f"painel_{name}", "description": description, "inputSchema": schema}


TOOLS: list[dict[str, Any]] = [
    _tool(
        "mostrar",
        "Mesa de trabalho do assistente de voz (o painel escuro do wallpaper, que o usuário e quem "
        "estiver com ele veem): põe cartões de vidro ligados por setas. Use para explicar "
        "algo visualmente, mostrar um plano, comparar números ou acompanhar um trabalho "
        "passo a passo (um cartão por passo, marcado com painel_marcar). Cada caixa: id "
        "curto, titulo (até 4 palavras), texto (até 14), icone (nome Lucide). "
        + _VISUAL
        + " Com acrescentar=true, junta aos cartões que já estão (o mesmo id substitui).",
        {
            "titulo": {"type": "string"},
            "caixas": {"type": "array", "items": {"type": "object"}},
            "ligacoes": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "string"}},
                "description": 'Setas, como [["a","b"]].',
            },
            "acrescentar": {"type": "boolean"},
        },
        ["caixas"],
    ),
    _tool(
        "marcar",
        "Mesa de trabalho: marca um cartão como fazendo, feito ou erro, com uma nota curta "
        "(até 80 caracteres) que aparece nele. Estado vazio tira a marca. Marque 'fazendo' "
        "ao começar o passo e 'feito' ao terminar: é assim que quem olha acompanha.",
        {
            "caixa": {"type": "string"},
            "estado": {"type": "string", "enum": ["fazendo", "feito", "erro", ""]},
            "nota": {"type": "string"},
        },
        ["caixa", "estado"],
    ),
    _tool(
        "focar",
        "Mesa de trabalho: abre um cartão grande no meio do painel (o gráfico com todos os "
        "rótulos, a cena 3D maior). Caixa vazia fecha o que estiver aberto.",
        {"caixa": {"type": "string"}},
        ["caixa"],
    ),
    _tool("limpar", "Mesa de trabalho: tira todos os cartões do painel.", {}, []),
    _tool(
        "ler",
        "Mesa de trabalho: devolve os cartões que estão no painel e o que o usuário fez neles "
        "desde a última leitura (abriu, detalhou, descartou). Leia antes de mexer num painel "
        "que ele pode ter mudado.",
        {},
        [],
    ),
]

TOOLS += [
    _tool(
        "desenhar",
        "Quadro livre do assistente: você escreve uma página inteira (HTML, CSS e JavaScript) e "
        "ela abre grande no wallpaper, na frente do usuário, e fica salva na conversa (ele "
        "reabre depois pelo widget de sessão). É o jeito de explicar de verdade: desenhe o "
        "assunto (SVG, canvas, animação), deixe mexer (abas, passos, controles, simulação), "
        "mostre os números. Prefira isto aos cartões sempre que a explicação tiver mais de "
        "uma ideia ou ganhar com interação. Regras: tudo dentro do html (sem rede: nada de "
        "CDN, fonte ou imagem de fora; imagem só como data:); a área é a janela inteira "
        "(layout fluido); o mouse chega por eventos (click, pointermove, wheel funcionam; "
        "`:hover` não acende: use a classe `.is-hover` que o elemento sob o cursor recebe); "
        "não há teclado. Até 600 mil caracteres. Chamar de novo com o mesmo título guarda "
        "uma versão nova. "
        + atom_kit.GUIDE
        + " Exemplo mínimo no padrão: "
        + atom_kit.EXAMPLE
        + " Um quadro completo e interativo no padrão, para ler antes do seu primeiro: "
        + str(atom_kit.REFERENCE),
        {
            "titulo": {"type": "string", "description": "Nome curto do quadro."},
            "html": {"type": "string", "description": "A página: HTML com <style> e <script>."},
        },
        ["titulo", "html"],
    ),
    _tool(
        "acrescentar",
        "Desenhar AO VIVO: acrescenta uma parte a um quadro que você já abriu com "
        "painel_desenhar (mesmo `titulo`). A parte aparece na janela na hora, animada, sem "
        "recarregar, enquanto ele olha; fica salva no mesmo quadro. É assim que se explica "
        "montando: abra primeiro o quadro só com o esqueleto (título, o lugar do desenho, o "
        "lugar da lista) e chame esta ferramenta uma vez por parte do assunto, na ordem em "
        "que você explicaria falando. `html` é um trecho (elementos, e pode ter <style> e "
        "<script>, que roda ao entrar: use para acrescentar a peça ao desenho, por exemplo "
        "`modelo.peca({...})` do q3d ou um novo grupo no seu SVG). `em` é o seletor CSS de "
        "onde o trecho entra (padrão: o elemento com data-q-partes, senão .q-page). Variáveis "
        "que as partes usam precisam ser globais (window.modelo = ...). Entre uma parte e "
        "outra, diga em uma frase o que acabou de entrar.",
        {
            "titulo": {"type": "string", "description": "O título do quadro já aberto."},
            "html": {"type": "string", "description": "O trecho que entra agora."},
            "em": {"type": "string", "description": "Seletor CSS de onde entra (opcional)."},
            "modo": {
                "type": "string",
                "enum": ["acrescentar", "trocar"],
                "description": "trocar = substitui o conteúdo de `em` (para melhorar um "
                "trecho que já está na tela); o padrão acrescenta.",
            },
        },
        ["titulo", "html"],
    ),
    _tool(
        "abrir",
        "TRAZ para a tela um quadro que JÁ FOI DESENHADO, nesta ou em outra conversa, "
        "como estava: não redesenha, não gasta tempo. Use sempre que ele pedir para ver, "
        'trazer, abrir, mostrar de novo ou voltar a algo que já existe ("traz o '
        'foguete", "mostra aquele quadro do SQL"). `nome` são as palavras do título '
        "que ele disse. Só desenhe de novo (painel_desenhar) se ele pedir um quadro novo "
        "ou se este disser que não achou; para mudar um que já existe, traga e use "
        "painel_acrescentar. Sem achar, devolve a lista dos que existem.",
        {"nome": {"type": "string", "description": "Palavras do título do quadro."}},
        ["nome"],
    ),
    _tool(
        "camera",
        "Abre (ou fecha) o MODO CÂMERA: uma janela com a webcam do usuário ao fundo e os "
        "quadros que você desenha por cima, ao lado dele, que ele pega, gira e arremessa "
        "com as mãos. É o que ele compartilha numa chamada para explicar algo com você "
        "desenhando no vídeo. Use quando ele pedir o modo câmera, quiser explicar algo "
        "numa chamada ou reunião, ou quiser mexer nos quadros com as mãos. Depois de "
        "abrir, desenhe normalmente (painel_desenhar, painel_acrescentar): os quadros "
        "aparecem lá e no wallpaper. Lá as janelas são estreitas: prefira o modelo 3D e "
        "pouco texto.",
        {"abrir": {"type": "boolean", "description": "false fecha; o padrão abre."}},
        [],
    ),
    _tool(
        "imagem",
        "Traz uma FOTO DE REFERÊNCIA real para o quadro: o Gestão baixa a imagem do "
        "endereço, reduz e guarda na conversa (a página do quadro não tem rede, então é "
        "o único jeito de mostrar foto). Use para a peça de verdade ao lado do desenho: o "
        "motor real, o componente, o lugar. `url` é o endereço DIRETO do arquivo (.jpg, "
        ".png, .webp), achado numa busca; prefira Wikimedia Commons (upload.wikimedia.org) "
        "e fontes oficiais, e nunca invente endereço. `nome` é um nome curto (motor-merlin). "
        "Devolve a referência `q-img:nome`: escreva-a no quadro como "
        '<img src="q-img:nome"> ou em `foto:` de uma peça do q3d, e a foto entra embutida. '
        "Se o download falhar, tente outro endereço ou siga sem a foto.",
        {
            "url": {"type": "string", "description": "Endereço direto da imagem."},
            "nome": {"type": "string", "description": "Nome curto, sem espaços."},
        },
        ["url", "nome"],
    ),
    _tool(
        "video",
        "Põe um VÍDEO do computador do usuário no quadro: o Gestão copia o arquivo (mp4, "
        "webm ou m4v) para a conversa e o quadro o toca (a página do quadro não tem rede, "
        "então é o único jeito). `arquivo` é o caminho completo do vídeo; `nome` é um nome "
        "curto (onboarding). Devolve a referência `q-video:nome`: escreva no quadro "
        '<figure class="q-video"><video src="q-video:nome"></video><figcaption>legenda'
        "</figcaption></figure> e o tocador (tocar, pausar, avançar na barra, som) já vem "
        "pronto. Para pular a um ponto pelo seu script: "
        "`document.querySelector('video').currentTime = segundos`.",
        {
            "arquivo": {"type": "string", "description": "Caminho completo do vídeo."},
            "nome": {"type": "string", "description": "Nome curto, sem espaços."},
        },
        ["arquivo", "nome"],
    ),
    _tool(
        "documento",
        "Gera um documento e salva no computador do usuário, dentro do cofre, anotado na "
        "conversa (ele abre pelo widget de sessão). formato pdf: mande em `conteudo` o HTML "
        "do documento (com <style>; use @page para margens e tamanho), que é impresso em "
        "PDF. Outros formatos (md, txt, csv, json, html): `conteudo` é o texto do arquivo. "
        "Devolve o caminho do arquivo.",
        {
            "titulo": {"type": "string"},
            "formato": {"type": "string", "enum": ["pdf", "md", "txt", "csv", "json", "html"]},
            "conteudo": {"type": "string"},
        },
        ["titulo", "conteudo"],
    ),
]

NAMES = {tool["name"] for tool in TOOLS}

_ACTIONS: dict[str, tuple[str, dict[str, str]]] = {
    "painel_mostrar": (
        "show",
        {
            "titulo": "titulo",
            "caixas": "caixas",
            "ligacoes": "ligacoes",
            "acrescentar": "acrescentar",
        },
    ),
    "painel_marcar": ("mark", {"caixa": "caixa", "estado": "estado", "nota": "nota"}),
    "painel_focar": ("focus", {"caixa": "caixa"}),
    "painel_limpar": ("clear", {}),
    "painel_ler": ("read", {}),
    "painel_desenhar": ("draw", {"titulo": "titulo", "html": "html"}),
    "painel_acrescentar": (
        "append",
        {"titulo": "titulo", "html": "html", "em": "em", "modo": "modo"},
    ),
    "painel_imagem": ("image", {"url": "url", "nome": "nome"}),
    "painel_video": ("video", {"arquivo": "arquivo", "nome": "nome"}),
    "painel_camera": ("camera", {"abrir": "abrir"}),
    "painel_abrir": ("bring", {"nome": "nome"}),
    "painel_documento": (
        "document",
        {"titulo": "titulo", "formato": "formato", "conteudo": "conteudo"},
    ),
}


def _text(data: dict[str, Any]) -> str:
    boxes = data.get("caixas") or []
    marks = data.get("marcas") or {}
    lines = [f"Painel: {data.get('titulo') or '(vazio)'} · {len(boxes)} cartões."]
    for box in boxes:
        mark = marks.get(box["id"], {})
        state = f" [{mark.get('estado')}]" if mark.get("estado") else ""
        kind = f" ({box['visual']['tipo']})" if box.get("visual") else ""
        lines.append(f"- {box['id']}: {box['titulo']}{kind}{state}")
    if data.get("foco"):
        lines.append(f"Aberto grande: {data['foco']}")
    for event in data.get("eventos") or []:
        lines.append(
            f"usuário {event['tipo']} '{event['titulo'] or event['caixa']}' às {event['quando']}"
        )
    return "\n".join(lines)


def call(name: str, args: dict[str, Any], port: int, state_dir: Path) -> str:
    import os

    action, mapping = _ACTIONS[name]
    if action == "bring":
        found = ask_app(
            "panel",
            action,
            {**mapping, "chat": "chat"},
            {**args, "chat": os.environ.get("GESTAO_CHAT_ID", "")},
            port,
            state_dir,
        )
        if found.get("achou"):
            return (
                f"{found['titulo']}: trazido para a tela como estava, sem redesenhar. Para "
                "mudar algo nele, use painel_acrescentar com este título."
            )
        have = "; ".join(found.get("existem") or []) or "nenhum ainda"
        return f"Não achei um quadro com esse nome. Já desenhados: {have}."
    if action == "camera":
        saved = ask_app("panel", action, mapping, args, port, state_dir) or {}
        if not saved.get("aberta"):
            return "Pedi para fechar o modo câmera."
        return (
            "Modo câmera aberto: a webcam dele ao fundo e os seus quadros por cima, que ele "
            "move com as mãos. Desenhe com painel_desenhar e painel_acrescentar: aparece lá."
        )
    if action in ("draw", "document", "append", "image", "video"):
        # A conversa e o agente vêm do ambiente do turno (agent_process.py).
        extra = {
            "chat": os.environ.get("GESTAO_CHAT_ID", ""),
            "quem": os.environ.get("GESTAO_AGENT", ""),
        }
        saved = ask_app(
            "panel",
            action,
            {**mapping, "chat": "chat", "quem": "quem"},
            {**args, **extra},
            port,
            state_dir,
        )
        if action == "video":
            return (
                f"Vídeo guardado ({saved['bytes'] // 1_000_000} MB). No quadro, cite como "
                f'<figure class="q-video"><video src="{saved["ref"]}"></video></figure>.'
            )
        if action == "image":
            return (
                f"Foto guardada ({saved['bytes'] // 1024} KB). No quadro, cite como "
                f'{saved["ref"]} (em <img src="{saved["ref"]}"> ou em foto: de uma peça do q3d).'
            )
        if action == "append":
            return (
                f"{saved['titulo']}: parte {saved['parte']} entrou no quadro, na frente dele. "
                "Siga com a próxima parte."
            )
        where = "aberto no wallpaper e salvo" if action == "draw" else "salvo"
        return f"{saved['titulo']}: {where} na conversa. Arquivo: {saved['caminho']}"
    return _text(ask_app("panel", action, mapping, args, port, state_dir) or {})
