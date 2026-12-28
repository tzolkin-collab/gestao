# Widgets: como ligar e usar

[English](widgets.en.md)

São dois: o **Hoje**, na área de trabalho do Windows, e o do **iPhone**, na tela inicial e na tela
de bloqueio. As fotos usam dados de exemplo.

## No PC: o widget Hoje

<img src="imagens/widgets/hoje.png" width="300" alt="Widget Hoje com a agenda, as tarefas e os próximos dias">

### Ligar

No app, abra **Marketplace › Partes do app** e ligue **Widget Hoje**. Também dá pelo ícone do app
perto do relógio do Windows: clique com o botão direito e marque **Widget Hoje**.

![Partes do app com o Widget Hoje ligado](imagens/widgets/ligar.png)

### Usar

| Para | Faça |
|---|---|
| Concluir uma tarefa | Clique no círculo ao lado dela |
| Criar uma tarefa para hoje | Escreva em **Nova tarefa para hoje** e aperte Enter |
| Abrir uma tarefa ou reunião no app | Clique no nome dela |
| Abrir o app | Clique na seta, no canto de cima |
| Mudar de lugar | Arraste pela data. O lugar e o tamanho ficam guardados |
| Mudar o tamanho | Puxe pela borda |
| Fechar | Desligue no mesmo lugar em que ligou |

Ele se atualiza sozinho quando algo muda no app.

### Com o wallpaper 3D ligado

O Hoje passa para dentro do wallpaper, atrás dos ícones. Ali não dá para digitar, então a tarefa
nova abre nesta caixinha, perto do mouse:

<img src="imagens/widgets/nova-tarefa.png" width="380" alt="Caixinha para escrever a tarefa nova">

## No iPhone

Precisa da nuvem ligada ([guia](nuvem-e-celular.md)) e do **Scriptable**, um app gratuito da App
Store. O Android ainda não tem widget; nele, use os avisos.

![Os tamanhos do widget no iPhone](imagens/widgets/iphone.png)

*Desenho feito com o próprio script do widget. No iPhone, a letra é a da Apple.*

### Instalar

<img src="imagens/widgets/instalar.png" width="300" alt="Página do widget no celular, com o botão de copiar o script">

1. Instale o **Scriptable** pela App Store.
2. Abra o Gestão no iPhone e vá à página do widget. Com o PC ligado, ela fica em **Integrações ›
   Ambientes › Widget na tela do iPhone**. Com o PC desligado, em **menu › Configurações › Widget na
   tela inicial**.
3. Toque em **Copiar o script do widget**.
4. No Scriptable, toque em **+**, cole e dê o nome **Gestão**.
5. Na tela inicial, segure num espaço vazio, toque em **Editar › Adicionar Widget** e escolha
   **Scriptable** e o tamanho.
6. Segure o widget novo, toque em **Editar Widget** e, em **Script**, escolha **Gestão**.

Na tela de bloqueio: segure a tela, toque em **Personalizar**, adicione um widget do Scriptable e
escolha o mesmo script.

### Mostrar uma coisa só

Em **Editar Widget**, escreva uma destas palavras em **Parameter**:

| Palavra | Mostra |
|---|---|
| (vazio) | O resumo do dia |
| `tarefas` | Só as tarefas |
| `reunioes` | Só as reuniões |
| `financeiro` | Só o dinheiro |

Dá para ter vários, cada um com uma palavra.

### Se algo não funcionar

| O que aparece | O que fazer |
|---|---|
| **Chave desligada** | Copie o script de novo na página do widget e cole por cima. Copiar outra vez desliga a chave anterior |
| **sem conexão** | O iPhone está sem internet; ele mostra o último resumo do dia |
| **script novo no Gestão** | Saiu uma versão nova: copie de novo e cole por cima |
| Demora para atualizar | O iPhone decide a hora; costuma levar uns 15 minutos |

A chave do script só lê o resumo do dia: não abre o app nem muda nada.
