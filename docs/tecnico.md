# Guia técnico

Para quem vai mexer no código. Instalação e uso estão no [README](../README.md); as partes do
sistema, em [partes.md](partes.md).

## Rodar para programar

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop]"
.\.venv\Scripts\python.exe -m gestao.seed    # dados de exemplo, só num banco vazio
.\.venv\Scripts\gestao-desktop.exe          # o app em janela própria
.\.venv\Scripts\python.exe -m gestao         # ou só o servidor, em http://127.0.0.1:8400
```

O aplicativo de desktop (`gestao/desktop.py`) sobe o servidor dentro do próprio processo, abre uma janela nativa (WebView2) e encerra tudo ao fechar. A tela é redesenhada quando os dados mudam por outro caminho (`web/static/js/live.js`, a cada 3 s). Com `GESTAO_DEV_RELOAD=true` (desligado por padrão, porque reiniciar mata os turnos dos agentes em andamento) o servidor reinicia quando um `.py` muda e a janela recarrega quando qualquer arquivo do app muda; o log do servidor fica em `data/server.log`.

### Área de trabalho: bandeja e widgets

O app de desktop fica no ícone da bandeja: fechar a janela só a esconde, e abrir o app de
novo mostra a mesma janela. Sair de verdade é pelo menu da bandeja (clique direito), onde
também ficam **Iniciar com o Windows** (abre só a bandeja e os widgets, com `--fundo`) e
os widgets, que se ligam e desligam ali.

- **Hoje** (`/widgets/hoje`): tarefas que vencem hoje e as atrasadas. Concluir com um
  clique; o título abre a tarefa no gestão. Arraste pelo cabeçalho; posição e tamanho
  ficam em `data/desktop.json`.

O código fica em `gestao/desktop_shell.py`; as páginas dos widgets são do próprio servidor,
com os mesmos tokens do app (`static/css/widgets.css`).

Antes de entregar uma mudança:

```powershell
.\.venv\Scripts\python.exe -m ruff format src tests
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m pytest
```

O servidor escuta só em `127.0.0.1` e não tem login. Não exponha a porta na rede.

## Configuração

`config.py` lê as variáveis `GESTAO_*` do arquivo `.env`, e o `.env.example` explica cada uma (um
teste confere que nenhuma ficou de fora). Parte nova que dependa de chave ou de programa entra em
`services/setup.py`: a tela Configurar e o comando `python -m gestao.verificar` mostram o que está
naquela lista, e `services/env_file.py` é o único lugar que grava o arquivo.

## IA

O seletor no topo da barra lateral troca entre Gestão e IA (`/ia`):

- **Chat**: uma mensagem, e o Claude Code e o Antigravity respondem em sequência, cada um
  lendo a conversa inteira. Rodam pelos CLIs da máquina (`GESTAO_AI_CLAUDE_COMMAND`,
  `GESTAO_AI_ANTIGRAVITY_COMMAND`), com a pasta do cofre como diretório de trabalho e as
  permissões padrão de cada CLI. As conversas ficam em `data/cofre/Chats/`.
- **Cofre**: notas em Markdown em `data/cofre`, com `[[ligações]]`, ligações de volta,
  `#etiquetas`, busca e grafo. É uma pasta comum: dá para abrir no Obsidian.
- **Plugins** e **Configurações**: plugins, conectores, skills, instruções e memória do
  Claude Code e do Antigravity, lidos dos arquivos originais (nada é copiado).

### Servidor MCP (os agentes usam a Gestão)

`gestao/mcp_server.py` dá ao Claude Code e ao Antigravity acesso à empresa. Para ler:
`panorama`, `contexto` (projeto ou pessoa), `buscar` (registros, anotações e notas, sem
acento), `listar`, `ver` e `ver_nota`. Roda pela entrada padrão, sem porta de rede, e usa
o mesmo banco e cofre do app, mesmo com o app fechado. A busca usa um índice FTS5 em
`data/indice.db`, refeito sozinho quando algo muda (pode ser apagado sem perda).

Para escrever: `criar`, `editar` e `concluir` (`services/writes.py`), que aceitam o
rótulo dos campos e das opções e passam pelo `RecordService`, como a tela. Cada mudança
entra no log com o autor (`changes.author`: vazio é a pessoa na tela; `claude`,
`antigravity`, ou o nome da integração), tirado do cliente MCP ou de `GESTAO_AUTOR`.
`desfazer` volta a última mudança de um registro; o agente só desfaz as dele. Na Linha
do tempo cada mudança mostra quem fez e tem o botão Desfazer
(`POST /api/changes/{seq}/undo`). Os agentes não excluem registros.

Reunião que vira ata (`services/minutes.py`): a transcrição do Meet já fica na página
da reunião; `reuniao_ata` (MCP) ou o botão "Gerar ata" no painel da reunião
(`POST /api/meetings/{id}/minutes`, uma pergunta só ao Claude Code) gravam o resumo no
campo Ata, a seção "Ata" no topo da página, a ligação com o projeto, as tarefas
combinadas e as decisões no `log.md` da base do projeto. `reunioes_sem_ata` lista o
que falta.

```powershell
claude mcp add --scope user gestao -- "$PWD\.venv\Scripts\python.exe" -I -m gestao.mcp_server
```

No Antigravity, a mesma linha entra em `~/.gemini/config/mcp_config.json`.

## Estrutura

```
src/gestao/
  config.py          variáveis de ambiente (GESTAO_*)
  db.py              conexão; trocar de SQLite para outro banco é mudar a URL
  app.py             monta o FastAPI, a sincronização periódica e a página de recuperação
  desktop.py         janela nativa; reinicia o servidor quando o código muda
  seed.py            dados de exemplo
  models/            tabelas; todo registro tem id UUID, carimbos e exclusão lógica
  domain/            propriedades tipadas, coleções e formatos (R$, datas)
  services/
    records.py       escrita validada + log de mudanças (toda gravação passa aqui)
    finance.py       números do financeiro: caixa, período, previsão, pendências, metas
    tasks.py         resumo das tarefas
    calendar.py      grade do mês com tarefas, lançamentos e eventos
  integrations/      conectores de API: Google (Agenda e Drive) e Stripe
  sync/              fila de mudanças e contrato do banco em nuvem
  api/               API JSON: registros, Google (OAuth), versão e busca
  web/
    pages.py         rotas das páginas
    viewmodels.py    tabela, quadro e lista prontos para o template
    charts.py        geometria dos gráficos, calculada no servidor
    templates/       uma página por arquivo; pedaços reutilizados em partials/
    static/css/      app.css importa, em ordem: tokens, base, controls, blocks,
                     database, finance, calendar, responsive
    static/js/       módulos sem build: shell, database, charts, live
tests/               um arquivo por assunto; conftest.py sobe o app com banco em memória
```

## Como estender

- **Coluna nova:** campo no modelo em `models/` e uma `Property` em `domain/collections.py`. Tabela, quadro, painel, busca e API passam a usá-la. Não há migrações ainda: em banco já criado, adicione a coluna à mão ou apague `data/gestao.db`.
- **Lista nova sem código:** um pacote do Marketplace (JSON), com tela própria se precisar. Formato e exemplos em `docs/pacotes.md`.
- **Visualização nova:** um `View` na coleção (filtros, ordenação, agrupamento; layout `table`, `board` ou `list`).
- **Estilo novo:** no arquivo da área em `web/static/css/`; cores e medidas vêm de `tokens.css`. Ajustes para telas pequenas ficam em `responsive.css`.
- **API nova:** uma classe com o contrato de `integrations/base.py`, registrada em `integrations/__init__.py`. Grave pelo `RecordService` para que a importação entre no log.
- **Nuvem:** com `GESTAO_REMOTE_URL` e `GESTAO_REMOTE_TOKEN` no `.env`, o app manda a fila de mudanças (`changes`) para o gestao-servidor a cada `GESTAO_REMOTE_SYNC_SECONDS` (`sync/http.py`, `app._remote_forever`). `python -m gestao.sync token <endereço>` cria o token deste aparelho e mostra o SHA-256 que vai na variável `DEVICES` do servidor; `python -m gestao.sync push` manda a fila na hora. Só marca como sincronizado o que a nuvem aceitou. Receber mudanças de outros aparelhos ainda não existe. Coluna nova num modelo sincronizado pede a mesma coluna em `schema.rs` e uma migração no servidor, senão ela não sobe.
