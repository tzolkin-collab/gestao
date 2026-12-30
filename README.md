<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leiame/capa-escuro.webp">
  <img src="docs/imagens/leiame/capa-claro.webp" alt="Atom: tarefas, projetos, financeiro e notas em um app no seu computador. Ao fundo, o financeiro no PC e a tela inicial no celular." width="100%">
</picture>
</h1>

O Atom é gratuito e de código aberto. As IAs que você já usa consultam e atualizam os dados junto com você, e cada mudança fica no histórico com o nome de quem fez e um botão de desfazer.

Os dados são seus: um banco SQLite e uma pasta de notas em Markdown, na sua máquina.

**[Instalar](#instalar)** · [Site](https://atom.tzolkin.cloud) · [Documentação](https://atom.tzolkin.cloud/docs) · [Contribuir](CONTRIBUTING.md) · [Read in English](README.en.md)

## O trabalho inteiro num lugar só

Tarefas, projetos, calendário, contatos, reuniões, metas e o caixa da empresa. A mesma lista vira tabela ou quadro, e você filtra por projeto, prazo ou responsável.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leiame/tarefas-escuro.webp">
  <img src="docs/imagens/leiame/tarefas-claro.webp" alt="Tarefas do Estúdio Aurora em quadro, separadas em a fazer, em andamento e concluída" width="100%">
</picture>

## As IAs que você já paga trabalham aqui dentro

Use o Claude Code e o Antigravity pela sua assinatura, qualquer serviço por chave de API ou um modelo rodando no próprio PC. Elas podem responder na mesma conversa: uma faz, outra confere. Você escolhe [quais ações esperam o seu sim](docs/permissoes-ia.md).

<img src="docs/imagens/leiame/conversa.webp" alt="Uma conversa em que o Claude Code monta um orçamento, o Antigravity confere no celular e o GPT responde sobre um pagamento em atraso" width="100%">

## Suas notas continuam sendo arquivos

São arquivos Markdown com `[[ligações]]`, busca e grafo, numa pasta comum. Abra a mesma pasta no Obsidian se quiser.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leiame/notas-escuro.webp">
  <img src="docs/imagens/leiame/notas-claro.webp" alt="Grafo das notas, com clientes, processos e ideias ligados entre si" width="100%">
</picture>

## Vai com você no celular

Com um servidor seu, o Atom fica na tela de início e continua funcionando com o PC desligado.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leiame/celular-escuro.webp">
  <img src="docs/imagens/leiame/celular-claro.webp" alt="Tarefas, financeiro e calendário do Atom em três celulares" width="100%">
</picture>

## Fica com a sua cara

Troque [nome, logo e cores](docs/personalizar.md). Falta alguma coisa? Descreva para uma IA, traga uma página HTML ou [faça você](docs/pacotes.md): o resultado vira um app no Marketplace.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/imagens/leiame/marketplace-escuro.webp">
  <img src="docs/imagens/leiame/marketplace-claro.webp" alt="Marketplace do Atom, com o app Jardim em destaque: cada tarefa concluída vira uma planta" width="100%">
</picture>

## E fala com você, se quiser

No Windows, um assistente de voz ouve o pedido, chama a sua IA e responde em voz alta. O áudio não sai do PC. Enquanto ele trabalha, o papel de parede mostra cada passo.

<img src="docs/imagens/leiame/assistente.webp" alt="Gravação do papel de parede do Atom enquanto o assistente trabalha: o grafo das notas gira no centro e os passos da IA aparecem à direita" width="100%">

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

Depois abra `http://127.0.0.1:8400` no navegador. A janela própria, os widgets, o papel de parede e o assistente de voz só existem no Windows.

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
| Voz e transcrição | ditado, áudios em texto e o assistente de voz | 2 GB de disco |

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

<details>
<summary>O instalador, a IA, o Google ou o celular não funcionou</summary>

| O que aconteceu | O que fazer |
|---|---|
| O Windows não deixa rodar o instalador | Use o comando completo, com `-ExecutionPolicy Bypass` |
| "Falta o Python" mesmo com ele instalado | Abra outro terminal. Se continuar, reinstale marcando **Add python.exe to PATH** |
| A IA não aparece ou não responde | Entre na conta pelo programa dela (`claude auth login`) e reabra o app |
| O Google parou de sincronizar | Com o app em teste no Google, a autorização vence em 7 dias. Conecte de novo ou publique o seu app no Google Cloud |
| O celular não abre o servidor | Rode `docker compose logs --tail 40` no servidor e veja o [guia](docs/nuvem-e-celular.md#se-algo-não-funcionar) |

</details>

## Para quem programa

[Guia técnico](docs/tecnico.md) · [Partes do sistema](docs/partes.md) · [Criar um app do Marketplace](docs/pacotes.md) · [Contribuir](CONTRIBUTING.md)

O app é Python (FastAPI e SQLite), com telas em JavaScript puro, sem etapa de build. O servidor é em Rust. As partes pesadas do app também estão passando para Rust, uma de cada vez ([rust/](rust/README.md)).

## Apoie o projeto

O Atom é gratuito. Quem faz uma doação ajuda o desenvolvimento a continuar e se torna membro apoiador. Veja como funciona em [atom.tzolkin.cloud/apoiadores](https://atom.tzolkin.cloud/apoiadores).

## Licença

[AGPL-3.0](LICENSE), com os termos de [NOTICE](NOTICE): pode usar, mudar, distribuir e cobrar por isso. Quem distribui ou oferece pela rede uma versão modificada publica o código dela.

Feito no Brasil pela [Tzolkin](https://tzolkin.cloud).
