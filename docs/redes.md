# YouTube e Instagram

Dois apps que usam só a API oficial, com a sua conta. Por enquanto estão fora da vitrine
(`escondidos` em `packages/vitrine/vitrine.json`); quem já os tem continua usando. O passo a
passo fica em Integrações › Apps, com o link de cada página.

| | YouTube | Instagram |
|---|---|---|
| Números | inscritos, visualizações, quanto assistem | seguidores, visualizações, quem pediu o link |
| Comentários | responder um a um | responder no comentário e por mensagem privada |
| Automação | resposta pública por palavra | mensagem privada, resposta pública e link só a quem segue |
| Agenda | envia o arquivo; o YouTube publica na hora | precisa de um link público da mídia e do PC ligado |
| Vídeos | mudar título, descrição, quem vê e a capa (canal com telefone confirmado) | |

## Várias contas

**Adicionar conta** (ou **Adicionar canal**) fica no alto da tela do app, no PC. No YouTube,
escolha o outro canal na página do Google. No Instagram, gere o token da outra conta no mesmo app da
Meta e cole. Cada conta tem os seus números, comentários, regras e agenda, e uma com erro não para as
outras. **Desconectar** tira só o acesso; **Remover conta** apaga tudo dela.

## Os números do YouTube

**Agora no canal** é o que o YouTube conta na hora. **Últimos 7 ou 28 dias** vem do relatório do canal
(YouTube Analytics), que chega com uns 3 dias de atraso: visualizações por dia, tempo assistido,
inscritos, de onde vem o público e quanto do vídeo as pessoas assistem.

## A aba Automação

- Cada automação se lê de cima para baixo: **Quando alguém comentar**, o que é respondido e o que
  acontece depois, com quantas pessoas chegaram a cada passo em 30 dias. **Mudar** edita o passo.
- **Antes de enviar** diz se a resposta espera o seu sim ou sai sozinha.
- **Teste sem enviar** diz qual regra responderia a um comentário e com que texto.
- **Quem pediu** lista as últimas pessoas e em que ponto cada uma está.
- **YouTube, contato pelo Instagram:** peça o @ na resposta. Quando a pessoa responde embaixo, o
  gestão avisa e guarda o @ em Comentários › **Mandaram o Instagram**, com o link do perfil. Quem
  chama é você: o Instagram não deixa um app começar a conversa. São lidas as respostas dos 100
  comentários mais recentes do canal. O YouTube não diz ao app quem curtiu ou se inscreveu.
- **Copiar para** leva a regra a outra conta, desligada, para você conferir antes.

## O que sai e quando

- Com mais de uma resposta esperando, **Aprovar as N respostas** manda todas de uma vez, cada uma com
  o texto que está na tela. No Resumo, o número de comentários de um vídeo abre só os dele.
- Uma regra nasce desligada e pedindo aprovação. **Responder sozinha** é uma escolha por regra.
- Nenhuma publicação sai sem você tocar em Aprovar. Uma IA pode fazer tudo desta tela pela
  ferramenta `agir`, e **publicar** e **responder** esperam o seu sim em **Pedidos da IA**. Você
  muda isso por ação em **IA › Configurações › Permissões** (ver [permissoes-ia.md](permissoes-ia.md)).
- Ligar uma regra não responde ao passado: vale do momento em que foi ligada.
- Cada pessoa recebe uma vez por vídeo. Se a rede não confirma o envio, o app não repete:
  marca **Confira na rede**.

## Limites das plataformas

- **Instagram:** uma mensagem privada por comentário, em até 7 dias; o resto só em até 24 horas
  depois que a pessoa responde. O token vale 60 dias e é renovado toda semana.
- **Instagram, acesso:** a Meta exige acesso avançado para o aviso automático de comentários.
  Este app lê os comentários a cada 3 minutos em vez disso. A documentação não diz se, no acesso
  padrão, a leitura traz comentários de quem não faz parte do app da Meta. Teste com uma segunda
  conta antes de divulgar.
- **YouTube:** não há mensagem privada, e link em Shorts não abre. A cota gratuita é de 10 mil
  unidades por dia; cada resposta gasta 50. Com o projeto do Google em teste, a conexão vence em
  7 dias.

## Privacidade

Tokens e comentários ficam neste computador e não vão para a nuvem. Depois de 90 dias o nome, o
texto e o código da pessoa são apagados. Remover o app apaga tudo dele.

No código: `services/social.py` (motor), `services/social_store.py` (contas),
`services/social_rules.py` (aba Automação), `integrations/youtube.py`, `integrations/instagram.py`,
`api/social.py`. `tests/fake_social.py` imita as duas redes.
