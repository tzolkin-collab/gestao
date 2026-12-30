# Pacotes: listas e telas novas sem mexer no código

**Pacote de terceiro nunca roda código dentro do gestão.** Ele descreve o que quer (listas,
visões, instruções para a IA) ou abre uma página isolada, com permissões. Instale pelo
Marketplace, ou peça à IA do app para montar um.

## O modelo de pacote

Um pacote é uma pasta com um arquivo de descrição: nome, versão, ícone, o que acrescenta e
quais permissões pede. Há três tipos:

| Tipo | Quem pode fazer | O que acrescenta | Risco |
|---|---|---|---|
| **Módulo** | quem mexe no código | partes do próprio app com chave de ligar: Atom, wallpaper, voz | nenhum novo |
| **Declarativo** | qualquer pessoa | coleções, visões, item no menu, automações e instruções para a IA | baixo: são dados |
| **Página** | qualquer pessoa, com permissões | uma tela própria, isolada, que conversa com o gestão | médio: ela só fala com o gestão por mensagem, e o servidor confere cada pedido |

Regras do contrato:

- Se não dá para remover sem deixar resto, não é pacote.
- O pacote usa as cores, fontes e componentes do gestão. É isso que mantém a mesma cara.
- A parte de IA do pacote (instruções e ferramentas) usa o formato de plugin do Claude Code,
  que já temos em `agents/plugins` e na tela Plugins, em vez de inventar um terceiro.
- As seis coleções atuais ficam como estão. Pacotes usam uma tabela genérica nova.
- O contrato só é fechado depois de dois pacotes de verdade funcionarem.

### O pacote declarativo, por dentro

É um arquivo JSON; as listas são só dados, sem código. Os que vêm com o app ficam em
`src/gestao/packages/` (`conteudo.json`, `propostas.json` e `foco.json`) e servem de exemplo. `domain/packages.py` é o contrato:
confere o arquivo e recusa, com a frase do motivo, o que não entende.

- **Onde os registros ficam:** todos na tabela `package_records`, com os campos em JSON. Cada
  lista vira uma coleção comum, então tabela, quadro, painel, busca, histórico e desfazer são
  os mesmos do resto do gestão.
- **Desligar** tira do menu e da IA e guarda os registros. **Remover** apaga os registros e o
  histórico deles, depois de uma confirmação que diz quantos são.
- **Atualizar:** a mesma chave de pacote troca a definição. Um campo é o mesmo enquanto a
  `chave` dele for a mesma.
- **IA:** as ferramentas `listar`, `criar` e `editar` passam a aceitar as listas do pacote, e
  as `instrucoes` vão junto delas. `pacotes` lê (e, com `guia: tela`, ensina a fazer uma
  tela) e `pacote_propor` propõe; nenhuma instala. O Claude Code corta em 2 mil letras a
  descrição de uma ferramenta e as instruções do servidor: um teste segura os dois tamanhos.
- **Calendário:** uma lista com campo de data aparece no Calendário, com a hora se tiver uma, e
  se arrasta para outro dia. As listas de um app com tela própria ficam fora.
- **Ligações prontas** (`services/app_links.py`): os hábitos de hoje no Início, o botão "Criar
  proposta" num preço guardado e o "Lançar a receber" numa proposta aceita. Só um toque da
  pessoa cria algo, e repetir abre o que já existe.
- **Só neste PC:** a nuvem não conhece essas listas. No celular elas aparecem com o PC ligado.

Ainda não tem: automações dentro do pacote e instalação a partir de um repositório.

### O pacote com tela própria, por dentro

O mesmo arquivo, com uma parte a mais: `"pagina": {"nome", "icone", "html", "ler": [],
"escrever": []}`. Um pacote pode ter listas, tela ou os dois. O `foco` é o exemplo: a tela
mora em `packages/foco.html`, ao lado do JSON, e entra nele na hora de carregar.

- **Isolada:** a tela roda numa moldura com origem vazia. A API recusa o que ela pedir
  sozinha, ela não lê o resto do app nem guarda nada no navegador, e não alcança a internet:
  o que ela lê não tem para onde ir. As travas estão em `services/package_page.py`.
- **Permissões:** as listas do pacote são dela. As do gestão, só as que ela declara em `ler`
  e `escrever`, que aparecem no Marketplace antes do botão Instalar; numa atualização, o que
  é novo vem marcado. Quem confere é o servidor, a cada pedido. Excluir não existe.
- **A ponte:** dentro da tela, `gestao.listar`, `criar`, `editar`, `abrir`, `avisar` e
  `aoMudar` (`static/pacote/tela.js`). Campos aceitam o nome como aparece na tela, igual à IA.
- **Aparência:** cores, fontes, botões e ícones do gestão já vêm prontos
  (`static/pacote/tela.css`), no claro e no escuro.
- **Histórico:** o que a tela grava fica com o nome do pacote na linha do tempo e se desfaz
  como o resto. Remover o pacote tira a tela; o que ela mudou nas listas do gestão fica.
- **No celular:** a tela funciona com o PC ligado. Instalar é só no PC.

Limite conhecido: o navegador não oferece trava para conexões WebRTC dentro da moldura. Antes
de aceitar pacotes de desconhecidos, a tela precisa passar por revisão.

O contrato (`pacote: 1`) só fecha depois do segundo pacote de verdade com tela.

**Site com servidor próprio** entra por endereço: `"pagina": {"nome", "icone", "endereco":
"https://…"}`. O gestão abre o site numa moldura, na origem dele. Não há ponte: ele não lê nem
muda nada do gestão, a moldura só vai àquele site, e o Marketplace mostra qual é antes de
instalar. O site precisa aceitar o gestão no `frame-ancestors` e mandar o cookie de sessão com
`SameSite=None`; login do Google não abre em moldura nenhuma, então vale e-mail e senha.

**App que usa uma API** declara as próprias chaves, e elas são pedidas em Integrações › Apps
depois de instalar:

```json
"chaves": [{"chave": "token", "nome": "Token", "ajuda": "No painel, em API.", "onde": "https://…"}],
"passos": [{"texto": "Crie a conta de desenvolvedor.", "link": "https://…", "botao": "Abrir o painel"}],
"api": {
  "endereco": "https://api.exemplo.com/v1",
  "envio": {"onde": "cabecalho", "nome": "Authorization", "valor": "Bearer {token}"},
  "escrever": false
}
```

A tela chama `await gestao.chamar("clientes", {parametros: {pagina: 1}})` e recebe
`{status, dados}`. Quem faz o pedido é o servidor: a tela nunca vê a chave, só alcança aquele
endereço e só envia dados com `escrever: true`. Mudar o endereço numa atualização apaga a chave,
para ela não ir parar em outro serviço. Nunca escreva uma chave no pacote.

### Experimentar antes de instalar

No Marketplace, cada app abre funcionando com dados de exemplo. Nada do que se faz ali é gravado.

- `exemplos`: `{"lista": [{"chave do campo": "valor"}]}`, até 40 registros por lista. Datas podem ser
  relativas a hoje (`"+2"`, `"-5"`). Vale para as listas do pacote e para as do gestão que ele lê.
- `localStorage` funciona na tela do pacote: fica só naquele aparelho e some ao remover o pacote.
- `escondidos`, em `packages/vitrine/vitrine.json`, tira um app da vitrine. Quem já o tem continua
  usando.
- Os apps que vêm com o gestão se arrumam em `packages/vitrine/vitrine.json`, e a capa de cada um é
  `web/static/vitrine/<chave>.webp`. Sem capa, a vitrine usa uma cor e o ícone.
- Uma página `.html` pronta também vira pacote, por "Criar app". Ela precisa ser um arquivo só:
  a tela não usa a internet, então biblioteca de fora é recusada.

### As telas do gestão que são apps

Contatos, Comunicações e Drive já vêm instalados (`"pagina": {"tela": "drive"}`, aceito só nos
pacotes do gestão; as telas estão em `SCREENS`, em `domain/packages.py`). Remover ou desligar um
só o tira da barra e da busca: os dados ficam, o WhatsApp conectado continua recebendo e um
contato ainda abre pelo projeto dele. O endereço da tela leva ao Marketplace, onde ela volta.

### A barra lateral

`services/sidebar.py` monta as seções. Um app novo entra em Apps. Em Mais › Organizar a barra a
pessoa muda a ordem e a seção de cada item e esconde o que não usa em Mais; a arrumação fica na
preferência `barra` e vale no PC e no celular. Quais seções estão recolhidas é de cada aparelho.

### Trazer uma página pronta

Em `/marketplace/importar`, uma página HTML (um artefato do Claude, por exemplo) vira uma
proposta de pacote. `services/page_import.py` guarda dentro dela as bibliotecas e fontes de
CDNs conhecidos, e só deles; o resto da internet sai, e a tela diz o que mudou. O pacote leva
`"completa": true`: a tela abre com o estilo dela, sem as cores do gestão, nas mesmas travas.
Componente React, módulos da internet e o endereço de um artefato são recusados com o motivo.

## Parceiros

O programa (taxas, níveis, análise, termos) é o arquivo `src/gestao/partner/programa.json`, e
as telas só mostram o que está nele. Mudar `versao` pede um novo aceite a quem já é parceiro.
O cadastro fica no cofre, em `.gestao/criador.json`, com a versão e a hora do aceite.

As taxas de 20%, 15% e 10% foram definidas em 28/12/2026. O texto dos termos ainda precisa de
revisão jurídica.

As telas estão guardadas: `"visivel": false` no mesmo arquivo. Com `true`, elas voltam.

Ainda não existe: servidor de vendas, conta no Stripe, envio para análise e perfil público.
Enquanto `rascunho` for `true`, as telas avisam que as vendas não estão abertas.
