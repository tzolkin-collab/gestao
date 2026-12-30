# Tzolkin Gestão

**Tarefas, projetos, financeiro, notas e as IAs que você já usa, num app aberto que roda no seu computador.**

![Tela inicial do Tzolkin Gestão](docs/imagens/inicio.png)

Os dados são seus: um banco SQLite e uma pasta de notas em Markdown, na sua máquina. As IAs leem e gravam neles, e cada mudança fica no histórico com o nome de quem fez e um botão de desfazer.

> **English:** read the [README in English](README.en.md). The app opens in English when your browser or Windows is not in Portuguese.

## O que ele faz

- **Organiza o trabalho.** Tarefas, projetos, calendário, contatos, reuniões, metas e o caixa da empresa, com tabelas, quadros e filtros.
- **Conversa com as suas IAs.** Claude Code e Antigravity pela sua assinatura, ou qualquer serviço por chave de API, ou um modelo rodando no próprio PC.
- **Guarda suas notas.** Markdown com `[[ligações]]`, busca e grafo. É uma pasta comum: abra no Obsidian se quiser.
- **Vai no celular.** Com um servidor seu, o app fica na tela de início e continua funcionando com o PC desligado.
- **Fica com a sua cara.** [Nome, logo e cores próprios](docs/personalizar.md), e [apps novos no Marketplace](docs/pacotes.md) feitos por você, por uma IA ou trazidos de uma página HTML.
- **Fala com você, se quiser.** O Atom é um assistente de voz para Windows que ouve e responde sem mandar o áudio para fora.

| IA | Marketplace |
|---|---|
| ![Conversa com as IAs](docs/imagens/ia.png) | ![Marketplace](docs/imagens/marketplace.png) |

## Instalar

Você precisa do [Python 3.12 ou mais novo](https://www.python.org/downloads/) e do [Git](https://git-scm.com/downloads).

**Windows**, no PowerShell:

```powershell
git clone https://github.com/tzolkin-collab/gestao.git
cd gestao
powershell -ExecutionPolicy Bypass -File .\instalar.ps1
```

O app abre sozinho e fica na área de trabalho e no menu Iniciar. Para ver tudo preenchido com dados fictícios, acrescente `-Exemplos` ao último comando.

**macOS e Linux:**

```sh
git clone https://github.com/tzolkin-collab/gestao.git
cd gestao
./instalar.sh
.venv/bin/python -m gestao
```

Depois abra `http://127.0.0.1:8400` no navegador. A janela própria, os widgets, o wallpaper e o Atom só existem no Windows.

**Atualizar:** rode `git pull` e o instalador de novo. Seus dados e suas chaves ficam como estão.

## Configurar

O app funciona assim que abre, em português ou em inglês, conforme o idioma do seu Windows ou navegador (dá para trocar em **Configurações › Geral**). O resto você liga quando precisar, na tela **Integrações › Ver o que falta configurar**, que explica cada passo e guarda as chaves para você:

![Tela Configurar](docs/imagens/configurar.png)

| Parte | O que você ganha | O que precisa ter |
|---|---|---|
| Suas IAs | chat, agentes e agendamentos | uma assinatura ou uma chave de API |
| Servidor na nuvem | dados no celular com o PC desligado | servidor Linux e um domínio |
| App no celular | tela de início e avisos | o servidor na nuvem |
| Google | agenda, arquivos e contatos | conta do Google |
| WhatsApp | conversas dentro do app | uma Evolution API |
| Stripe | cobranças no financeiro | conta no Stripe |
| Voz e transcrição | ditado, áudios em texto e o Atom | 2 GB de disco |

Prefere o terminal? `python -m gestao.verificar`, com o Python da pasta `.venv`, diz o que está pronto e o que falta.

## No celular e na nuvem

O servidor é um [repositório separado](https://github.com/tzolkin-collab/gestao-servidor) e sobe com um comando, que o próprio app monta para você. O [guia da nuvem e do celular](docs/nuvem-e-celular.md) mostra do domínio ao ícone na tela de início.

- **[Widgets](docs/widgets.md):** o Hoje, na área de trabalho, e o do iPhone, com fotos de cada passo.
- **[Permissões das IAs](docs/permissoes-ia.md):** as IAs têm todas as ações do app, e você escolhe quais esperam o seu sim.
- **[Ligar o PC pela Alexa](docs/alexa.md):** por voz ou pelo celular, com a sua própria skill.

## Segurança e privacidade

- O app só atende o seu computador e não tem login. Não abra a porta dele na rede: para usar de fora, use o servidor.
- As chaves ficam no arquivo `.env`, na pasta do app. A tela nunca mostra uma chave guardada.
- O que você escreve para uma IA vai para a empresa dela. Para nada sair do PC, use um modelo local.
- As IAs não apagam registros, e só você envia mensagens no WhatsApp.
- Achou uma falha? Veja [SECURITY.md](SECURITY.md).

## Problemas comuns

| O que aconteceu | O que fazer |
|---|---|
| O Windows não deixa rodar o instalador | Use o comando completo, com `-ExecutionPolicy Bypass` |
| "Falta o Python" mesmo com ele instalado | Abra outro terminal. Se continuar, reinstale marcando **Add python.exe to PATH** |
| A IA não aparece ou não responde | Entre na conta pelo programa dela (`claude auth login`) e reabra o app |
| O Google parou de sincronizar | Com o app em teste no Google, a autorização vence em 7 dias. Conecte de novo ou publique o seu app no Google Cloud |
| O celular não abre o servidor | Rode `docker compose logs --tail 40` no servidor e veja o [guia](docs/nuvem-e-celular.md#se-algo-não-funcionar) |

## Para quem programa

[Guia técnico](docs/tecnico.md) · [Partes do sistema](docs/partes.md) · [Criar um app do Marketplace](docs/pacotes.md) · [Contribuir](CONTRIBUTING.md)

O app é Python (FastAPI e SQLite), com telas em JavaScript puro, sem etapa de build. O servidor é em Rust. As partes pesadas do app também estão passando para Rust, uma de cada vez ([rust/](rust/README.md)).

## Licença

[AGPL-3.0](LICENSE), com os termos de [NOTICE](NOTICE): pode usar, mudar, distribuir e cobrar por isso. Quem distribui ou oferece pela rede uma versão modificada publica o código dela.
