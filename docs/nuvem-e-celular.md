# Nuvem e celular

[English](cloud-and-phone.en.md)

Com um servidor seu, o gestão fica na tela de início do celular e os dados continuam à mão com o
PC desligado. Reserve uns 20 minutos na primeira vez.

## O que muda com o PC ligado ou desligado

| No celular | PC ligado | PC desligado |
|---|---|---|
| Telas | o app inteiro, igual ao do PC | tarefas, projetos e financeiro |
| Notas | sim | sim, as já sincronizadas |
| IA | as do seu PC, pela sua assinatura | o Gemini, com a sua chave de API |
| Avisos | sim | sim |

O PC nunca recebe conexão de fora: é ele que pergunta ao servidor se há pedidos do celular.

## 1. Tenha um servidor e um domínio

- **Servidor:** qualquer Linux com 2 GB de memória, com o
  [Docker instalado](https://docs.docker.com/engine/install/) e as portas 80 e 443 livres.
- **Domínio:** um subdomínio serve, como `gestao.seusite.com`. No painel do domínio, crie um
  registro do tipo **A** com o IP do servidor. Sem domínio não há https, e sem https o celular não
  instala o app nem mostra avisos.

## 2. Rode o comando no servidor

1. No PC, abra **Integrações › Ver o que falta configurar › Seu servidor na nuvem**.
2. Escreva o domínio e toque em **Gerar comando**.
3. Entre no servidor por SSH, cole o comando e espere a palavra **Pronto**.

O comando leva só um código público deste PC. As senhas do banco e a chave que protege os segredos
são criadas no servidor, no arquivo `.env` da pasta: **guarde uma cópia dele**.

## 3. Ligue o PC

De volta à mesma tela, toque em **Testar e ligar**. O app confere se o servidor aceita este PC e só
então grava o endereço. Seus dados começam a subir em seguida.

## 4. Conecte o celular

1. No PC, em **Integrações › Ambientes**, toque em **Conectar aparelho**. Aparece um código de 8
   letras, que vale 10 minutos e serve uma vez.
2. No celular, abra o endereço do servidor e digite o código.
3. **iPhone:** no Safari, Compartilhar › **Adicionar à Tela de Início**. **Android:** no Chrome,
   menu › **Instalar app**.
4. Abra pelo ícone novo e ligue os avisos em **Integrações › Ambientes › Avisos no celular**. No
   iPhone os avisos só funcionam pelo ícone, e não pelo Safari.

## 5. IA com o PC desligado (opcional)

Em **Integrações › Inteligência artificial**, cadastre uma chave do
[Google AI Studio](https://aistudio.google.com/apikey). Ela é cifrada antes de ir para o banco do
seu servidor.

## Cuidar do servidor

Na pasta `gestao-servidor` do servidor:

| Para | Rode |
|---|---|
| Atualizar | `git pull && ./instalar.sh` |
| Copiar o banco | `./copia.sh` |
| Desligar sem perder nada | `docker compose down` |

Perdeu um celular? Num aparelho que continue conectado, com o PC desligado, abra o menu ›
**Configurações** › **Aparelhos conectados** e toque em **Desconectar** ao lado do que se perdeu.

## Se algo não funcionar

- **O comando termina dizendo que o endereço não respondeu:** o domínio ainda não aponta para o
  servidor (pode levar algumas horas), ou as portas 80 e 443 estão fechadas ou ocupadas.
- **"O servidor não aceitou este PC":** o comando foi gerado em outra instalação do app. Gere de
  novo neste PC e rode no servidor; os outros aparelhos continuam valendo.
- **O código do celular não funciona:** ele vence em 10 minutos. Gere outro.
- **Nada disso:** `docker compose logs --tail 40` mostra o que o servidor está reclamando.
