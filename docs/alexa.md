# Ligar o PC pela Alexa, com a sua própria skill

[English](alexa.en.md)

Com isto você diz **"Alexa, ligar Computador"**, ou toca em **Ligar o PC** no celular, e a Echo acorda
o PC pela rede de casa. Quem conversa com a Alexa é a sua nuvem, sem app de terceiros e sem limite
de pedidos por mês.

> **Antes de começar:** a lista da Amazon não inclui o português do Brasil na função que acorda
> o PC. Há skills no Brasil que dizem fazer isso, mas ainda não confirmamos numa Echo em português.
> Siga até o passo 6 e teste a voz. Se não ligar, use o outro caminho, com RemoteRelay e Voice
> Monkey, na mesma tela do app.

## O que você precisa

- A nuvem do Gestão no ar ([guia](nuvem-e-celular.md)).
- Uma Echo na mesma rede do PC, e o PC ligado no **cabo** de rede, com o despertar pela rede
  (Wake-on-LAN) ligado na BIOS e na placa de rede.
- Uma [conta de desenvolvedor da Amazon](https://developer.amazon.com), gratuita, **com o mesmo login
  da sua Echo**.
- Uma [conta da AWS](https://aws.amazon.com). O uso daqui cabe no plano grátis, mas o cadastro pede
  cartão.

Os nomes das telas abaixo estão em inglês, como nos sites da Amazon, e podem mudar.

## 1. Crie a skill

1. No [console da Alexa](https://developer.amazon.com/alexa/console/ask), crie uma skill. Nome:
   **Gestão**. Idioma: **Portuguese (BR)**. Tipo: **Smart Home**. Hospedagem: **Provision your own**.
2. Na página **Smart Home**, deixe **Payload version** em **v3** e copie o **Skill ID**.
3. Em **Permissions**, ligue **Send Alexa Events**. Em **Alexa Skill Messaging**, clique em **Show** e
   copie o **Alexa Client Id**, que começa com `amzn1.application-oa2-client`, e o **Alexa Client
   Secret**. O Skill ID do item anterior é outro número: ele só entra no passo 3.

   ![A página Permissions da skill](../src/gestao/web/static/img/alexa/permissions.webp)

## 2. Gere o código no app

No PC, abra **Integrações › Ambientes › Ligar o PC › Com a sua própria skill**. Confira o nome e o
endereço da placa, cole os dois códigos do passo 1 e toque em **Gerar código**. Depois, em **Copiar o
código do Lambda**.

O código leva uma chave só sua. Não o publique.

## 3. Crie a função Lambda

1. No [console da AWS](https://console.aws.amazon.com/lambda), escolha no alto a região **US East (N.
   Virginia)**. É a que atende o português do Brasil.
2. **Create function › Author from scratch**. Nome: `gestao-alexa`. Runtime: **Node.js**, a versão mais
   nova.
3. Em **Code**, abra `index.mjs`, apague tudo, cole o código e clique em **Deploy**.

   ![O editor de código da função na AWS](../src/gestao/web/static/img/alexa/codigo.webp)

4. Em **Configuration › General configuration**, mude o **Timeout** para **8 segundos**.

   ![O tempo limite da função na AWS](../src/gestao/web/static/img/alexa/tempo.webp)

5. **Add trigger › Alexa**, tipo **Smart Home**, e cole o **Skill ID**.

   ![A tela Adicionar gatilho na AWS](../src/gestao/web/static/img/alexa/gatilho.webp)

6. Copie o **Function ARN**, volte à página **Smart Home** da skill, cole em **Default endpoint** e
   salve.

   ![O botão Copiar ARN na página da função](../src/gestao/web/static/img/alexa/arn.webp)

## 4. Ligue a conta

A Alexa exige um login em toda skill de casa inteligente. Use o da própria Amazon:

1. Em [Login with Amazon](https://developer.amazon.com/loginwithamazon/console/site/lwa/overview.html),
   crie um **Security Profile** e copie o **Client ID** e o **Client Secret** dele. São outros, não os do
   passo 1.
2. Na skill, abra **Account Linking** e preencha:

   | Campo | Valor |
   |---|---|
   | Authorization URI | `https://www.amazon.com/ap/oa` |
   | Access Token URI | `https://api.amazon.com/auth/o2/token` |
   | Client ID e Client Secret | os do Security Profile |
   | Scope | `profile:user_id` |

3. Copie as **Redirect URLs** que a página mostra. No Security Profile, em **Web Settings**, cole todas
   em **Allowed Return URLs** e salve.

   ![A página Account Linking da skill](../src/gestao/web/static/img/alexa/linking.webp)

## 5. Ative no app da Alexa

No celular, em **Mais › Skills e jogos › Suas skills › Dev**, abra **Gestão**, toque em **Ativar** e entre
com a sua conta. Mande procurar dispositivos: aparecem **Computador** e **Botão do celular**.

No PC, a linha **Ligar o PC** passa a mostrar **Pronto**. A skill fica só na sua conta; não é preciso
publicá-la.

## 6. Teste a voz

Desligue o PC e diga **"Alexa, ligar Computador"**. Só siga se ele ligar.

## 7. O botão do celular

O botão toca uma campainha de mentira, e uma rotina sua liga o PC:

1. No app da Alexa, crie uma rotina.
2. **Quando:** Casa inteligente › **Botão do celular** › pressionado.
3. **Ação:** Casa inteligente › **Computador** › Ligar.

A Amazon pede 30 segundos entre dois toques.

## Se algo não funcionar

| O que acontece | O que olhar |
|---|---|
| A skill não ativa | **Send Alexa Events** está ligado? Os códigos colados no app são os de **Permissions**? |
| Volta à tela de login com erro | Faltou uma das **Redirect URLs** no Security Profile |
| Não acha dispositivos | O **ARN** e o **Skill ID** estão certos? A região é N. Virginia? |
| A Alexa diz que ligou e o PC não liga | O PC está no cabo? O Wake-on-LAN está ligado na BIOS? A Echo está na mesma rede? |
| Gerou outro código | O anterior parou de valer: cole o novo no Lambda |

Para desfazer: **Apagar a skill** no app, e apague a skill e a função nos consoles da Amazon.
