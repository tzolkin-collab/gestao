# Brandbook do Atom: o painel de explicação

O painel escurece a área de trabalho e mostra cartões de vidro ligados por setas. O brandbook manda na aparência e o assunto manda no conteúdo. Uma pergunta como "como a NASA foi para a Lua" pode e deve render gráficos, uma linha do tempo, uma cena 3D da Terra com a Lua e um desenho do foguete. A regra serve para que tudo pareça uma peça só, não para encolher a explicação.

## Superfície
- O fundo é escuro e o cartão é de vidro: `--surface` rgba(17,17,17,.74) com borda de 1 px `--line` rgba(255,255,255,.08).
- Os cantos têm 12 px. Não se põe cartão dentro de cartão.
- Texto: `--text` #ececec, o secundário `--text-2` #ababab e o terciário `--text-3` #858585.
- Fonte: Segoe UI Variable, no peso 600 para títulos e 400 para o corpo. Sem fonte "tecnológica" quadrada.

## Cores
Há uma cor de destaque, `--accent` #8c96ff (índigo). As séries de um gráfico seguem, nesta ordem:
1. `--c1` #8c96ff (índigo)
2. `--c2` #5fd0b4 (verde-água)
3. `--c3` #f2b45c (âmbar)
4. `--c4` #6ba6f2 (azul)
5. `--c5` #f0646e (vermelho: só para alerta, perda ou atraso)

Nomes aceitos em `cor`: indigo, verde, ambar, azul, vermelho, branco, cinza. Para as cenas 3D há ainda terra (azul com verde), lua (cinza claro) e sol (âmbar quente).

Sem neon, brilho pulsando, bolhas decorativas ou degradê arco-íris.

## Quando usar cada visual
Cada caixa pode trazer um `visual`, mas só quando ele explica algo que o texto não explica.

| Visual | Quando usar |
|---|---|
| `numero` | Uma grandeza que impressiona ou decide ("384 mil km", "R$ 12,4 mil") |
| `grafico` | Uma comparação ou uma evolução entre números reais |
| `tempo` | Uma sequência de datas ou fases |
| `cena3d` | Espaço, órbita, peças de uma máquina, camadas, a forma de algo |
| `desenho` | Um esquema próprio em HTML+CSS: um foguete em estágios, um funil, uma pilha de camadas, um painel de exemplo |

## Regras dos visuais
- **numero**: `valor` curto (até 14 caracteres) e `legenda` de até 8 palavras.
- **grafico**: `forma` é barras, linha, area ou pizza. Até 12 rótulos, até 3 séries e uma `unidade`. Use números reais e conhecidos. Se não souber o número, não invente: use outro visual.
- **tempo**: de 3 a 6 itens, cada um com `quando` (curto) e `texto` (até 8 palavras).
- **cena3d**: até 12 objetos.
  - Formas: esfera, cubo, cilindro, cone, anel, toro.
  - Campos de cada objeto: `cor`, `tamanho` (0.1 a 3), `pos` [x,y,z] (de -5 a 5), `gira` (true para girar no próprio eixo), `orbita` {"centro": índice do objeto, "raio", "segundos"} e `rotulo` (até 3 palavras).
  - A câmera olha para o centro.
- **desenho**: `html` mais `css`, com no máximo 3000 caracteres no total. Regras:
  - Desenhe numa área de 280×160 px.
  - Use as variáveis acima (`var(--accent)`, `var(--c2)`...).
  - Animações de CSS com `@keyframes` podem ser usadas, mas com calma: duração de 2 s ou mais e só onde mostram um processo (combustível descendo, um estágio se soltando).
  - Sem script, sem imagem de fora e sem fonte de fora.
  - Formas com div, border-radius, clip-path, gradientes lineares discretos e SVG embutido.

## Tom
Use português do Brasil, frases curtas e substantivos concretos. Dê números com fonte conhecida e não invente métricas.
