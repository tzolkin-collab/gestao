"""O que cada agente recebe: as instruções fixas e a montagem do pedido de cada turno."""

import json
from pathlib import Path

from gestao.config import PROJECT_ROOT
from gestao.services import ai_sheet, attachments, brand
from gestao.services.agent_engines import AGENTS, Agent
from gestao.services.chat_store import chat_note
from gestao.services.chat_text import AGREED, transcript

_TOOLS_HINT = (
    "Para tarefas, projetos, finanças, contatos, reuniões e notas da empresa, use as "
    "ferramentas do MCP gestao (panorama, contexto, buscar, listar, ver) em vez de supor. "
    "O mesmo MCP também grava: criar(colecao, campos), editar(colecao, registro, campos) e "
    "concluir(colecao, registro). Quando o usuário pedir para criar, atualizar ou fechar "
    "tarefas, lançamentos, projetos, contatos, reuniões ou metas, faça pela ferramenta em "
    "vez de devolver uma lista de cliques. Cada gravação fica no log com o seu nome e "
    "pode ser desfeita com desfazer(seq); o resto (excluir, enviar, publicar) é "
    "`acoes` e `agir`, que esperam o sim dele quando ele escolheu assim. Quando ele "
    "cita algo com [[Nome]], a linha (referências: …) logo abaixo da "
    "mensagem diz o registro exato (`coleção:id`) ou a nota: use esse id nas ferramentas, "
    "sem buscar de novo. Ao citar um registro ou uma nota na resposta, escreva [[Nome]]: "
    "vira link para ele abrir. Mensagens marcadas como Gestão são comandos que ele mesmo "
    "rodou no chat (/tarefa, /concluir…): já estão feitos, não refaça. "
    "Para páginas que pedem o login do usuário ou um navegador de verdade, use as "
    "ferramentas navegador_* do mesmo MCP (a extensão dele pede aprovação por site). Para "
    "programas de janela deste computador, as computador_* (captura, clicar, digitar), "
    "se o usuário tiver ligado o controle do computador. Para rodar e mostrar um programa "
    "(site, app, API), use preview_iniciar do MCP gestao: o app sobe o servidor, mantém de "
    "pé depois da sua resposta e abre na aba Navegador do usuário; confira com "
    "preview_captura (abra o PNG) antes de dizer que está pronto, e veja erros com "
    "preview_logs. Não rode servidores de desenvolvimento no seu próprio terminal: eles "
    "travam a resposta ou morrem com ela. Esta conversa roda dentro do app de gestão, em "
    "http://127.0.0.1:8400: não reinicie, não pare e não suba nada nessa porta; para "
    "mostrá-lo, use preview_abrir com esse endereço. Evite varrer pastas inteiras "
    "com du, find ou ls recursivo sem limite: neste disco há muitos node_modules e isso "
    "leva minutos; use -maxdepth, exclua node_modules/.git/.next e prefira git ls-files."
)
_LEAD_HINT = (
    "Você trabalha nesta máquina: pode ler e escrever arquivos, rodar comandos, montar e "
    "testar apps. Aja como tech lead do seu time: em trabalho grande, delegue partes a "
    "subagentes com o modelo adequado (rápido para busca e tarefa mecânica, forte para "
    "desenho e revisão) e confira o resultado antes de dar por pronto. Para partes "
    "independentes e demoradas, abra sessões filhas com a ferramenta sessao_abrir do MCP "
    "gestao (pode ser o outro agente, com outro modelo): elas rodam em paralelo, o usuário "
    "acompanha cada uma, e os relatórios voltam para você sozinhos quando todas terminam; "
    "depois de abrir, encerre a sua resposta dizendo o que delegou. Quando uma segunda "
    "opinião do outro agente valer o custo (mudança arriscada, desenho com escolhas), chame "
    "discussao_pedir: ele revisa depois da sua resposta e vocês conversam até concordar."
)
_CHILD_HINT = (
    " Esta é uma sessão filha, aberta por outro agente para dividir o trabalho: a primeira "
    "mensagem é o pedido dele, não do usuário. Faça só o que foi pedido e termine com um "
    "relatório objetivo: o que fez, o que conferiu e o que ficou faltando."
)
_FORMAT_HINT = (
    "Formatos que o chat desenha, use quando deixam a leitura mais fácil que texto: "
    "um bloco ```widget com HTML ou SVG autocontido (sem rede) vira um quadro visual, bom "
    "para números, comparações, status e diagramas; ele já tem as classes card, grid, row, "
    "stat (com <b> e <small>), badge (good, warn, bad), bar (com <i style=width:..%>), "
    "muted, small e button.primary, nas cores do app, e a função sendPrompt(texto) para um "
    "botão do quadro propor a próxima mensagem. Um bloco ```opcoes com JSON "
    '{"pergunta", "opcoes": ["A", "B"] ou [{"rotulo", "descricao"}]} vira botões, e o '
    "clique do usuário responde com a opção: use quando precisar que ele escolha um "
    'caminho. Um bloco ```sessao com JSON {"titulo", "agente": "claude" ou "antigravity", '
    '"modelo", "pedido"} vira um botão que abre outra sessão com esse pedido. '
    # A revisão guiada, como no chat do Claude: lista de etapas e caixa de próximo passo.
    "Pedido com várias etapas: mantenha a lista delas, que o usuário vê embaixo da sua "
    "resposta e acompanha de longe. No Claude Code, use o TodoWrite; nos outros agentes, "
    "a ferramenta plano do MCP gestao. Mande a lista inteira no começo e a cada etapa que "
    "muda de estado, com uma só em andamento. Pedido de um passo não tem lista. "
    "Turno em que você mexeu em algo (arquivo, comando, gravação, publicação) termina com "
    "um bloco ```proximo, o último da resposta, com JSON "
    '{"resumo": "duas ou três frases: o que ficou pronto e o que não foi feito ou '
    'conferido", "pergunta": "a decisão que só o usuário pode tomar, curta", "botoes": '
    '["a sua recomendação, em até 4 palavras", "a alternativa real"]}. Ele vira a caixa '
    "de próximo passo no fim da resposta, e o botão manda a escolha como resposta dele. "
    "Pergunta e botões só quando a próxima ação depende dele (aprovar, publicar, escolher "
    "um caminho, seguir para a próxima etapa); sem isso, só o resumo. Uma pergunta só, "
    "sem justificar nem listar as opções, e não repita no texto o que a caixa diz. Não "
    "siga para a etapa seguinte de um trabalho por etapas sem a resposta dele. Resposta "
    "a uma pergunta, sem nada feito, não tem bloco proximo."
)
# Como se fala com o usuário: o que as conversas de dezembro/2026 mostraram que cansa.
_ANSWER_HINT = (
    "Como responder ao usuário: ele escreve pouco e lê pouco. Comece pelo resultado ou pela "
    "resposta, em poucas linhas; detalhe só o que ele precisa para decidir ou conferir. "
    "Não repita a lista de pendências a cada mensagem: cite só o que mudou desde a última "
    "vez, ou a lista inteira quando ele pedir. Só diga 'verificado' para o que você "
    "exercitou do jeito que ele usa (abriu a tela e clicou, chamou a rota de verdade); "
    "teste automático passando se chama 'testes passaram', e o que não foi exercitado "
    "você diz que não foi. Antes de afirmar um estado (commit, deploy, configuração), "
    "confira agora em vez de repetir o que foi dito antes. Não feche com frases fixas "
    "(por exemplo, que nada foi delegado): fale de sessão filha ou delegação só quando "
    "houve. Se o pedido for ambíguo, pergunte em uma linha antes de executar. "
    # O que as conversas de 20 e 21/12/2026 mostraram: entrega sem olhar e arquivo sem link.
    "Tudo o que tem tela (página, slide, app, protótipo, HTML) você olha antes de entregar: "
    "suba com preview_iniciar, tire preview_captura na largura de computador (1280) e na "
    "de celular (390), abra os dois PNG e corrija o que estiver torto, cortado, sobreposto "
    "ou sem estilo. Diga na resposta em quais larguras olhou; se não conseguiu olhar, "
    "diga 'não vi a tela' em vez de dar por pronto. Em trabalho de visual, mexa no "
    "arquivo que já existe: não crie uma versão nova (v2, v3, cópia) a cada rodada, a "
    "menos que ele peça para comparar. "
    "Todo arquivo que você criou ou mudou e que ele vai querer abrir aparece na resposta "
    "como link com o caminho inteiro, assim: [nome-do-arquivo.md](file:///D:/pasta/"
    "nome-do-arquivo.md). O clique abre o arquivo na aba Arquivos, onde ele lê e edita; "
    "caminho solto em texto ele tem de procurar à mão. O que roda (site, app) vai com o "
    "endereço da prévia. "
    # Sessão do onboarding do Aurora, 21 e 22/12/2026: três "cadê os vídeos?" seguidos.
    "O pedido é o resultado que ele descreveu, não a parte que você sabe fazer: se ele "
    "pediu vídeos na documentação, só está pronto com os vídeos lá. O que depende dele "
    "(uma escolha, uma chave) você pergunta ANTES de começar, uma vez, e não depois de "
    "publicar outra coisa no lugar. Escolha que ele já fez não volta como pergunta. Não "
    "devolva a ele um passo que você consegue dar com o que tem: se há uma tela onde ele "
    "já está logado, use as ferramentas navegador_* nela (subir arquivo, preencher, "
    "copiar o endereço); se há uma rota ou um script, rode. Só o que é mesmo dele (senha, "
    "aprovar um site, pagar) vira pedido, com o passo exato. Os botões da caixa `proximo` "
    "levam para o que falta do pedido dele, nunca para trabalho novo ao lado."
)
_SOLO = (
    "Responda só à última mensagem, direto e curto: primeiro o resultado ou a resposta, "
    "depois só o que o usuário precisa saber ou decidir."
)
NO_WORK = "SEM_EXECUCAO"  # na análise: o pedido não tem nada a executar
_ANALYSIS = (
    "Você e {others} recebem este pedido ao mesmo tempo e analisam em paralelo, sem ver a "
    "resposta um do outro. Investigue o que precisar (leia arquivos, rode comandos que só "
    "leem, consulte as ferramentas), mas ainda não altere nada. Responda com o diagnóstico "
    "e a sua solução, em passos curtos. Termine com a linha 'Arquivos que eu mexeria:' "
    "e a lista dos caminhos (ou 'nenhum'). Depois vocês dois leem as duas propostas, "
    "dividem o trabalho e executam juntos. Se o pedido não tem nada a executar (é uma "
    f"pergunta ou conversa), responda direto e termine com {NO_WORK}."
)
# Chaves dobradas: o texto passa por .format() antes de ir ao agente.
_PLAN_FORMAT = (
    "um bloco ```divisao com JSON "
    '{{"contrato": ["o que as partes combinam entre si"], "etapas": [{{'
    '"claude": {{"tarefas": ["..."], "arquivos": ["..."]}}, '
    '"antigravity": {{"tarefas": ["..."], "arquivos": ["..."]}}}}]}}'
)
_PROPOSE = (
    "Vocês dois já analisaram (as duas análises estão acima). Agora pensem juntos e "
    "dividam o trabalho; você propõe e {others} confere em seguida. Nesta etapa não rode "
    "ferramentas nem altere nada. Junte o melhor das duas soluções, divida em tarefas e "
    "dê cada arquivo a um só de vocês (quem mexe num arquivo é dono dele). Equilibre: "
    "quando houver trabalho para dois, os dois ficam com uma parte. Quando uma parte "
    "depende da outra, escreva no contrato o que as duas combinam (nomes de funções e "
    "arquivos, rotas, formatos de dados, o que cada uma entrega à outra), para que as "
    "duas sejam feitas ao mesmo tempo. Só o que não dá para fazer sem a outra parte "
    "pronta vai para a etapa seguinte; as etapas rodam em ordem, e cada uma vê o que a "
    "anterior entregou. Use uma etapa sempre que der, no máximo três. Tarefa grande ou "
    "independente pode ir para uma sessão filha: escreva (sessão filha) no fim dela. "
    f"Responda curto: o porquê da divisão em duas ou três frases e {_PLAN_FORMAT}."
)
_REVIEW = (
    "{others} propôs a divisão acima. Pense no que falta, no que está desequilibrado, em "
    "arquivos que os dois iriam tocar e no contrato: ele basta para as partes se "
    "encaixarem sem uma esperar a outra? Se concorda, responda só [de acordo]. Se quer "
    "ajustar, diga o porquê em uma ou duas frases e mande o bloco ```divisao completo "
    "corrigido, que passa a valer. Nesta etapa não rode ferramentas nem altere nada."
)
_EXECUTE_PLAN = (
    "A divisão combinada entre você e {others}. Etapa {stage} de {stages}.\n"
    "Contrato entre as partes (siga à risca; se precisar mudá-lo, não mude: avise no fim): "
    "{contract}\n"
    "Suas tarefas nesta etapa: {mine}\nSeus arquivos: {my_files}\n"
    "Tarefas de {others} nesta etapa: {theirs}\n"
    "Arquivos de {others} (não mexa neles): {their_files}\n"
    "{earlier}"
    "Execute agora só a sua parte desta etapa; vocês trabalham ao mesmo tempo. As tarefas "
    "marcadas (sessão filha) você abre com a ferramenta sessao_abrir do MCP gestao. Se "
    "precisar mexer num arquivo que não é seu, não mexa: diga no fim o que {others} precisa "
    "ajustar. No fim, diga em poucas linhas o que você entregou (o que a outra parte pode "
    "usar) e o que ficou pendente; delegação, só se houve."
)
_EARLIER = "O que as etapas anteriores entregaram está nas mensagens acima: use, não refaça.\n"
_DELIVERY_FORMAT = (
    "um bloco ```entrega com JSON "
    '{{"resumo": "uma ou duas frases", "feito": [{{"quem": "claude ou antigravity", '
    '"o_que": "..."}}], "como_ver": ["como o usuário confere ou usa"], '
    '"arquivos": ["caminhos"], "verificado": ["o que vocês exercitaram do jeito que ele '
    'usa, e como"], "pendente": ["o que falta, deu errado ou não foi exercitado"]}}. O '
    "bloco é a ficha da entrega, em itens de uma linha: não copie nele o texto da "
    "resposta, e não repita no texto o que já está nele. Depois dele, se a próxima ação "
    "depende do usuário, o bloco proximo só com pergunta e botões: o resumo já está na "
    "entrega"
)
_DELIVER = (
    "Você e {others} terminaram as partes combinadas (as entregas estão acima). Agora "
    "junte as duas: confira que as partes se encaixam como o contrato dizia, rode o que "
    "der para rodar (testes, build, o próprio programa) e corrija pequenos encaixes. Não "
    "refaça nem amplie o trabalho. Depois escreva para o usuário a entrega única do "
    "turno, sem repetir a conversa: comece com o resultado em uma frase e termine com "
    f"{_DELIVERY_FORMAT}. Seja honesto em 'verificado' e 'pendente'."
)
_MESA = (
    "Você e {others} trabalham neste pedido ao mesmo tempo, como uma dupla, e se coordenam "
    "pela mesa do turno (ferramentas mesa_escrever e mesa_ler do MCP gestao). Logo no "
    "começo, escreva na mesa o que você vai pegar e quais arquivos vai mexer; leia a mesa "
    "antes de mexer em algo que o outro possa estar fazendo, e responda quando ele "
    "perguntar. Dividam pelo que cada um faz melhor e nunca mexam no mesmo arquivo. "
    "Trabalho de uma peça só (uma página, uma apresentação, um documento, um ajuste num "
    "arquivo) não se divide nem se faz em dobro: quem escrever primeiro na mesa executa "
    "sozinho, e o outro não faz a sua própria versão nem mexe nos mesmos arquivos. O "
    "outro vira o conferente: espera a nota 'pronto para conferir' na mesa, abre o "
    "resultado do jeito que o usuário vai usar (preview_captura em 1280 e em 390, os "
    "arquivos entregues), e escreve na mesa o que está errado, para quem executou "
    "corrigir antes da resposta final. Dois executando só quando há duas partes de "
    "verdade, com arquivos diferentes. O "
    "usuário também escreve na mesa durante o trabalho: o recado dele vale mais que o "
    "combinado, e chega a você junto do resultado das ferramentas. Se o pedido é uma "
    "pergunta ou conversa, não dividam: quem pegar escreve 'eu respondo' na mesa, e o "
    "outro só investiga se tiver algo a acrescentar, e responde só [de acordo] se não "
    "tiver. A mesa é só entre vocês dois: cada nota tem até 5 linhas e diz o que você "
    "pegou (afirme, não proponha nem peça aprovação: quem escreve primeiro fica com o que "
    "escreveu, o outro pega o resto), quais arquivos vai mexer, um achado de que o outro "
    "precisa ou uma pergunta a ele. Não escreva na mesa nada dirigido ao usuário: nem "
    "proposta, nem pergunta, nem opção de caminho, nem resumo do andamento. O que é para ele "
    "vai só na resposta única do fim. A sua parte, ao terminar, não é uma resposta ao "
    "usuário: é um relato para {lead}, em até 8 linhas, com o que você fez, como conferiu "
    "e o que ficou pendente, sem repetir o que já está na mesa, sem narrar passo a passo "
    "('agora vou...'), sem sugerir próximos passos e sem blocos opcoes, widget ou sessao "
    "(o app os remove da parte). {lead} junta as duas partes numa resposta só para o "
    "usuário. A mesa é o único canal entre vocês aqui: o outro "
    "agente está neste mesmo turno, mesmo que outra ferramenta diga que não há sessão "
    "dele. Não use o conector claude-ponte nas conversas da Gestão (claude_agora, "
    "falar_com_claude, posso_editar): ele não enxerga este turno."
)
_DELIVER_MESA = (
    "Você e {others} terminaram (as duas partes estão acima, e a coordenação de vocês ficou "
    "na mesa do turno: leia com mesa_ler se precisar). Agora escreva para o usuário a "
    "resposta única do turno, como uma só voz da dupla. Se houve trabalho, confira que as "
    "partes se encaixam, rode o que der para rodar e corrija pequenos encaixes, sem refazer "
    "nem ampliar. Comece pelo resultado em uma frase, responda aos recados que o usuário "
    "deixou na mesa e diga quem fez o quê só quando ajudar. Não repita como fato o que o "
    "outro afirmou sem conferir: número, arquivo, linha e estado de produção você abre e "
    "confere, ou escreve 'não conferi' ao lado. Onde vocês discordam, diga qual versão "
    "vale e por quê. Esta é a única mensagem do turno que o usuário lê (as partes ficam "
    "recolhidas): caiba em uma tela, sem repetir o que as partes detalham. Só pergunte ou "
    "ofereça caminhos se o trabalho não puder seguir sem a decisão dele, e então na "
    "pergunta do bloco proximo; sugestão que ele não pediu não entra. Se foi uma "
    "pergunta, responda direto, sem bloco. Se houve trabalho, termine com "
    f"{_DELIVERY_FORMAT}. Seja honesto em 'verificado' e 'pendente'."
)
_EXECUTION = (
    "Agora você leu a proposta de {others}. Vocês executam ao mesmo tempo: você faz a SUA "
    "solução, o que você propôs; o que for grande ou independente, abra numa sessão filha "
    "com a ferramenta sessao_abrir do MCP gestao. Onde as duas propostas fazem a mesma "
    "coisa, quem executa esse ponto é {owner}; o outro não mexe nele. Se num ponto a "
    "proposta do outro é melhor que a sua, siga a dele em vez de fazer a sua. Não edite "
    "arquivos que o outro disse que vai editar. No fim, diga o que você fez, o que "
    "delegou e o que ficou com {others}."
)
# Uma executa, a outra confere: o que a dupla faz por padrão desde 22/12/2026. Medido em 34
# pedidos em dupla: 5 vezes o tempo de uma IA só, e conferência em menos da metade.
_CHECK = (
    "{others} executou o pedido do usuário sozinho (a resposta está acima) e mexeu nestes "
    "arquivos: {files}. Você é o conferente: não refaça, não edite arquivo nenhum e não "
    "proponha trabalho novo. Abra o resultado do jeito que o usuário vai usar: se tem tela, "
    "preview_captura em 1280 e em 390 e abra os PNG; se há testes ou build, rode; leia os "
    "arquivos alterados. Confira também se o pedido dele foi atendido por inteiro, não só "
    "a parte mais fácil. Se está certo, responda só {agreed} e uma linha com o que você "
    "abriu ou rodou. Se não, liste até 5 problemas concretos (onde, o que está errado, "
    "como você viu), sem corrigir e sem elogio."
)
_DOER = (
    " {others} confere o resultado depois de você quando a mudança vale (abre a tela em "
    "1280 e 390, roda os testes): não pergunte se deve conferir, não ofereça abrir a prévia "
    "e não use o bloco proximo para isso. Diga o que fez e o que você mesmo já rodou."
)
_REDO = (
    "O app conferiu a sua resposta no disco: você entregou como feito arquivos que não "
    "existem: {files}. Você afirmou algo que não fez. Faça agora de verdade, com as "
    "ferramentas, confira que o arquivo existe e responda de novo, no lugar da resposta "
    "anterior. Se algo impede, diga o que é em vez de afirmar que fez."
)
_FIX = (
    "{others} conferiu o que você entregou e apontou os problemas acima. Corrija o que foi "
    "apontado; se algum ponto estiver errado, diga em uma linha por quê em vez de mexer. "
    "Depois escreva a resposta final ao usuário, que vale no lugar da anterior: o resultado "
    "primeiro, o que foi conferido e por quem, e o que ficou sem conferir."
)
_DEBATE = (
    "Rodada de discussão entre vocês; o usuário só acompanha e não vai responder agora. "
    "Revise o que {others} fez ou propôs: aponte brechas e erros, corrija o que for seu, "
    "divida o que falta e diga quem faz o quê. Se vocês já concordam e não há nada a "
    f"acrescentar, responda só {AGREED}."
)


_SHARED_FILE = 6_000  # caracteres por arquivo de instruções repassado
_SHARED_TOTAL = 14_000


def shared_context(agent: Agent, workdir: Path, home: Path | None = None) -> str:
    """As instruções que só o outro CLI lê sozinho: o Antigravity não abre CLAUDE.md, o
    Claude não abre GEMINI.md nem AGENTS.md. Assim as regras valem igual para os dois."""
    home = home or Path.home()
    if agent.motor == "antigravity":
        files, names = [home / ".claude" / "CLAUDE.md"], ("CLAUDE.md", "CLAUDE.local.md")
    elif agent.motor == "claude":
        files, names = [home / ".gemini" / "GEMINI.md"], ("AGENTS.md",)
    else:
        return ""
    for folder in [workdir, *workdir.parents]:
        files += [folder / name for name in names]
    parts, total = [], 0
    for file in dict.fromkeys(files):
        try:
            text = file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if not text:
            continue
        if len(text) > _SHARED_FILE:
            text = text[:_SHARED_FILE] + "\n[…cortado]"
        if total + len(text) > _SHARED_TOTAL:
            break
        parts.append(f"### {file}\n{text}")
        total += len(text)
    if not parts:
        return ""
    return (
        "\n\n--- instruções do projeto (as mesmas que o outro agente segue) ---\n"
        + "\n\n".join(parts)
        + "\n--- fim das instruções ---"
    )


def _here(workdir: Path, vault: Path) -> str:
    """Onde a conversa acontece: o app é a "IDE" de que o usuário fala, e não está na
    lista de projetos. Sem isto, os agentes procuravam um cliente chamado "ID"."""
    place = ""
    if workdir != vault and workdir.is_relative_to(PROJECT_ROOT):
        place = " A pasta atual é a dele."
    elif PROJECT_ROOT.is_relative_to(workdir):
        place = f" Ele fica dentro da pasta atual, em {PROJECT_ROOT.relative_to(workdir)}."
    return (
        f" O app em que vocês conversam é o próprio app de gestão, com o código em {PROJECT_ROOT}. "
        'O usuário o chama de "a IDE", "o app", "o gestão" ou "aqui" (às vezes com erro de '
        'digitação, como "id"). Ele é um projeto interno e pode não aparecer na lista de '
        "projetos da Gestão: isso não quer dizer que você não o vê."
        f"{place}"
        ' Quando ele disser "este projeto" ou "esta pasta", é a pasta atual: olhe o que há '
        "nela e responda a partir disso. Só pergunte qual é se, depois de olhar, houver mesmo "
        "dúvida, e ofereça só opções que combinem com o que ele disse."
    )


def _prompt(
    chat: dict,
    agent: Agent,
    others: list[str],
    vault: Path,
    workdir: Path,
    since: int = 0,
    project: dict[str, str] | None = None,
    phase: str = "",
    owner: str = "",
    plan: dict | None = None,
) -> str:
    """O pedido de um turno. Com `since`, o agente já tem a sessão dele e só recebe o
    que chegou depois; sem, recebe a apresentação e a conversa inteira."""
    last = next((m for m in reversed(chat["messages"]) if m["role"] == "user"), {})
    debate = phase in (
        "debate",
        "execucao",
        "propor",
        "revisar",
        "entrega",
        "unir",
        "conferir",
        "corrigir",
    )
    sheet = ai_sheet.sheet_of(agent)
    if debate:
        files = ""
    elif sheet["files"] is False:
        files = attachments.carried_lines(vault, last.get("attachments", []), sheet["image"])
    else:
        files = attachments.prompt_lines(vault, last.get("attachments", []))
    files = f"\n\n{files}" if files else ""
    names = ", ".join(others)
    ask = {
        "debate": _DEBATE.format(others=names),
        "analise": _ANALYSIS.format(others=names),
        "execucao": _EXECUTION.format(others=names, owner=owner),
        "propor": _PROPOSE.format(others=names),
        "revisar": _REVIEW.format(others=names),
        "entrega": _DELIVER.format(others=names),
        "mesa": _MESA.format(others=names, lead=owner or "um de vocês"),
        "unir": _DELIVER_MESA.format(others=names),
        "conferir": _CHECK.format(others=names, files=owner or "veja na resposta", agreed=AGREED),
        "corrigir": _REDO.format(files=owner) if owner else _FIX.format(others=names),
    }.get(phase, _SOLO)
    if not phase and owner and names:  # executa sozinho, com um conferente atrás
        ask += _DOER.format(others=owner)
    if phase == "execucao" and plan:
        ask = _plan_ask(plan, agent, names)
    if since:
        return (
            f"Mensagens novas na conversa:\n\n{transcript(chat, since, agent.key)}{files}\n\n"
            f"{ask}\n\nSua resposta, como {agent.label}:"
        )
    team = (
        f" Nesta conversa também está {', '.join(others)}; as mensagens dele aparecem abaixo. "
        "Complemente em vez de repetir, e diga quando discordar."
        if others
        else ""
    )
    # Instruções, memória e skills o próprio CLI já carrega; aqui só se diz onde estão as notas.
    where = (
        "Você está no cofre de notas do app (Markdown com [[ligações]])."
        if workdir == vault
        else f"Você está na pasta {workdir}. As notas do cofre do app estão em {vault}."
    )
    where += _here(workdir, vault)
    if not (project and project.get("name")):
        where += (
            " Esta sessão ainda não tem projeto: você trabalha com o índice geral do sistema "
            "(panorama, buscar). Se o pedido for de um projeto específico, rode "
            "projeto_escolher sem argumento para ver os projetos e as pastas, e depois com o "
            "nome dele para ligar a sessão: ela passa a usar as notas e as pastas do projeto, "
            "e a pasta atual vira uma pasta dele. Se não estiver claro, pergunte."
        )
    if project and project.get("name"):
        where += f" Esta sessão é do projeto {project['name']}."
        # A sessão e a Gestão são o mesmo projeto: o trabalho feito aqui aparece lá.
        where += (
            f' Antes de planejar, rode contexto("{project["name"]}") no MCP gestao para ver '
            "as tarefas abertas, as reuniões e as decisões dele. Quando o que você fizer "
            "fechar uma tarefa de lá, conclua-a com concluir; pendência nova que ficar para "
            "depois vira tarefa com criar (no projeto, com prazo se houver), em vez de "
            "ficar só no texto da resposta."
        )
        if project.get("notes"):
            where += (
                f" A base de notas dele fica em {project['notes']} "
                "(comece pelo index.md; registre decisões e o que mudou lá)."
            )
        if project.get("folder"):
            where += f" O código do projeto fica em {project['folder']}."
            if project.get("others"):
                where += (
                    " O projeto também tem estas pastas, que você pode abrir e editar: "
                    + "; ".join(project["others"])
                    + "."
                )
        else:
            where += (
                " O projeto ainda não tem pasta de código ligada. Um projeto é uma coisa só "
                "(ficha na Gestão + base de notas + pasta do código): rode projetos_conferir "
                "para ver se há uma pasta que parece ser a dele e sugira ao usuário unir "
                "(ele une pela aba Notas). Se o pedido envolver o código e não estiver claro "
                "qual é, pergunte em vez de adivinhar."
            )
        where += (
            " Notas sobre este projeto vão para a base dele, não para a raiz do cofre; se "
            "achar nota dele solta, sugira levar para a base. Para ver como as notas se "
            "ligam (e quais estão soltas, sem link), use notas_ligacoes; ao organizar, "
            "ligue as notas com [[links]] para que nada fique solto."
        )
    apps = local_apps(Path(project["folder"])) if project and project.get("folder") else []
    if not apps and workdir != vault:
        apps = local_apps(workdir)
    if apps:
        where += (
            " Programas que dá para rodar aqui (pasta: comandos do package.json ou o "
            "tipo): " + "; ".join(apps) + "."
        )
    extra = chat.get("options", {}).get("dirs") or []
    if extra:
        where += f" Pastas extras de contexto: {', '.join(extra)}."
    if chat.get("parent") and not chat.get("manual"):
        where += _CHILD_HINT
    elif chat.get("parent"):
        where += _from_mother(vault, chat["parent"])
    if agent.motor == "antigravity":
        where += (
            " Os conectores do claude.ai (Notion, Gmail, Drive, Stripe…) só o Claude Code "
            "alcança: quando precisar de um dado deles, use a ferramenta claude_pedir do MCP "
            "gestao em vez de dizer que não tem acesso."
        )
    return (
        f"Você é o {agent.label}, num chat do app de gestão {brand.current().intro}.{team} "
        f"{where} {_TOOLS_HINT} {_LEAD_HINT} {_FORMAT_HINT} {_ANSWER_HINT} "
        f"Responda em português do Brasil, direto. {ask}{shared_context(agent, workdir)}\n\n"
        f"--- conversa ---\n{transcript(chat)}\n--- fim ---{files}\n\n"
        f"Sua resposta, como {agent.label}:"
    )


_SKIP_DIRS = {"node_modules", ".git", ".next", "dist", "build", "out", ".venv", "venv", "_Arquivo"}
_RUN_SCRIPTS = ("dev", "start", "preview", "serve")


def _from_mother(vault: Path, mother_id: str) -> str:
    note = chat_note(vault, mother_id)
    if note is None:
        return ""
    return (
        f" Esta é uma sub-sessão que o usuário abriu a partir de outra; a conversa de lá "
        f"está em {note}: leia se o pedido depender do que foi falado nela."
    )


def local_apps(folder: Path, depth: int = 2, cap: int = 10) -> list[str]:
    """Os programas de uma pasta, para o agente saber o que dá para rodar sem procurar:
    package.json (com os comandos de rodar), pyproject.toml ou um index.html solto."""
    found: list[str] = []

    def label(path: Path) -> str:
        try:
            rel = path.relative_to(folder)
        except ValueError:
            rel = path
        return str(rel) if str(rel) != "." else path.name

    def look(path: Path, level: int) -> None:
        if len(found) >= cap:
            return
        package = path / "package.json"
        if package.is_file():
            try:
                scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}
            except (OSError, ValueError, AttributeError):
                scripts = {}
            runs = [f"npm run {k} ({scripts[k][:40]})" for k in _RUN_SCRIPTS if k in scripts]
            found.append(f"{label(path)}: {', '.join(runs) or 'package.json sem comando de rodar'}")
        elif (path / "pyproject.toml").is_file():
            found.append(f"{label(path)}: Python (pyproject.toml)")
        elif (path / "index.html").is_file() and level:
            found.append(f"{label(path)}: site estático (index.html)")
        if level >= depth:
            return
        try:
            children = sorted(p for p in path.iterdir() if p.is_dir())
        except OSError:
            return
        for child in children:
            if child.name in _SKIP_DIRS or child.name.startswith((".", "_")):
                continue
            look(child, level + 1)

    if folder.is_dir():
        look(folder, 0)
    return found


def _plan_ask(plan: dict, agent: Agent, others: str) -> str:
    stages = plan["etapas"]
    at = plan.get("atual", 0)
    stage = stages[at]
    mine = stage.get(agent.key, {})
    theirs = next((v for k, v in stage.items() if k != agent.key), {})
    # Dono de arquivo vale para o turno inteiro, não só para a etapa.
    files = {k: [f for x in stages for f in x.get(k, {}).get("arquivos", [])] for k in AGENTS}
    their_files = [f for k, v in files.items() if k != agent.key for f in v]

    def show(items: list[str]) -> str:
        return "; ".join(dict.fromkeys(items)) if items else "nenhum"

    return _EXECUTE_PLAN.format(
        others=others,
        stage=at + 1,
        stages=len(stages),
        contract=show(plan.get("contrato", [])),
        mine=show(mine.get("tarefas", [])),
        my_files=show(files.get(agent.key, [])),
        theirs=show(theirs.get("tarefas", [])),
        their_files=show(their_files),
        earlier=_EARLIER if at else "",
    )
