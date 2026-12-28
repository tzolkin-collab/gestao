"""O padrão visual dos quadros que os agentes desenham: o mesmo do sistema.

Todo quadro recebe esta folha antes do estilo dele (`atom_desk.framed`). Ela traz as
cores do gestão no escuro (cinza neutro; o azul da marca só no que importa), a tipografia
e um conjunto pequeno de peças prontas (`q-*`). O agente monta a página com elas e escreve
CSS próprio só para o desenho do assunto. `GUIDE` é o que ele lê na descrição da
ferramenta; `EXAMPLE` é um quadro mínimo no padrão.
"""
# ruff: noqa: E501

from __future__ import annotations

from pathlib import Path

# Um quadro inteiro no padrão, para o agente ler antes de desenhar o primeiro.
REFERENCE = Path(__file__).with_name("quadro_referencia.html")

# As cores são as de tokens.css no tema escuro. Os nomes em português já existiam nos
# quadros antigos (--marca, --fundo, --painel, --linha, --texto, --texto-2) e continuam.
KIT_CSS = """
:root{
  --marca:#0a6cff;--marca-clara:#6ea8ff;--marca-suave:rgba(10,108,255,.14);
  --fundo:#191919;--painel:rgba(255,255,255,.035);--painel-2:rgba(255,255,255,.06);
  --linha:rgba(255,255,255,.09);--linha-forte:rgba(255,255,255,.16);
  --texto:#ececec;--texto-2:#ababab;--texto-3:#858585;
  --verde:#4cb782;--amarelo:#d9a441;--vermelho:#f0646e;--laranja:#e08a4a;
  --raio:12px;--raio-p:8px;
  --mono:ui-monospace,"Cascadia Mono",Consolas,monospace;
  --fonte:"Segoe UI Variable Display","Segoe UI",ui-sans-serif,Helvetica,Arial,sans-serif;
}
*,*::before,*::after{box-sizing:border-box}
html{background:var(--fundo);color:var(--texto);color-scheme:dark;scrollbar-width:thin;
  scrollbar-color:rgba(255,255,255,.2) transparent}
html.na-moldura{background:transparent}
body{margin:0;padding:24px;font:14px/1.5 var(--fonte);color:var(--texto);
  -webkit-font-smoothing:antialiased}
h1,h2,h3,h4,p{margin:0}
h1{font-size:22px;font-weight:600;letter-spacing:-.015em;line-height:1.2}
h2{font-size:16px;font-weight:600;letter-spacing:-.01em}
h3{font-size:13px;font-weight:600}
small,.q-dim{color:var(--texto-2)} .q-faint{color:var(--texto-3)}
a{color:var(--marca-clara);text-decoration:none}
code,pre,.q-mono{font-family:var(--mono);font-size:12.5px}
button,input,select{font:inherit;color:inherit}
svg text{font-family:var(--fonte);fill:var(--texto-2);font-size:12px}

/* Estrutura */
.q-page{display:flex;flex-direction:column;gap:16px;min-height:calc(100vh - 48px)}
.q-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
.q-head p{margin-top:4px;color:var(--texto-2);font-size:13px}
.q-row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.q-grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(240px,1fr))}
.q-grow{flex:1;min-width:0;min-height:0}
.q-stack{display:flex;flex-direction:column;gap:10px}

/* Cartão: a superfície padrão. Sem sombra e sem borda colorida. */
.q-card{padding:16px;border:1px solid var(--linha);border-radius:var(--raio);
  background:var(--painel)}
.q-card>h3{margin-bottom:10px;color:var(--texto-2);font-weight:500}
.q-card.is-on{border-color:var(--marca);background:var(--marca-suave)}

/* Número em destaque */
.q-stat{display:flex;flex-direction:column;gap:2px;min-width:96px;padding:12px 14px;
  border:1px solid var(--linha);border-radius:var(--raio);background:var(--painel)}
.q-stat b{font-size:22px;font-weight:600;letter-spacing:-.02em;line-height:1.15;
  font-variant-numeric:tabular-nums}
.q-stat span{color:var(--texto-3);font-size:12px}
.q-stat.is-on b{color:var(--marca-clara)}

/* Etiqueta. Cores só quando a cor diz alguma coisa. */
.q-tag{display:inline-flex;align-items:center;gap:5px;height:20px;padding:0 7px;
  border-radius:5px;background:#4f4f4f;color:#ffffffcf;font-size:11.5px;font-weight:500;
  white-space:nowrap}
.q-tag.azul{background:#28456c}.q-tag.verde{background:#2b593f}
.q-tag.amarelo{background:#89632a}.q-tag.laranja{background:#854c1d}
.q-tag.vermelho{background:#6e3630}.q-tag.roxo{background:#492f64}
.q-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--texto-3)}
.q-dot.azul{background:var(--marca)}.q-dot.verde{background:var(--verde)}
.q-dot.amarelo{background:var(--amarelo)}.q-dot.vermelho{background:var(--vermelho)}

/* Botão e abas. O principal é claro sobre escuro, como no sistema; o azul fica para o
   que está ligado ou escolhido. */
.q-btn{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 12px;
  border:1px solid var(--linha-forte);border-radius:var(--raio-p);background:transparent;
  color:var(--texto);font-size:13px;cursor:pointer;transition:background .15s,border-color .15s}
.q-btn.is-hover{background:var(--painel-2)}
.q-btn.primario{border-color:transparent;background:var(--texto);color:#1f1f1f;font-weight:500}
.q-btn.primario.is-hover{background:#fff}
.q-btn.is-on{border-color:var(--marca);background:var(--marca-suave);color:#fff}
.q-tabs{display:inline-flex;align-self:flex-start;max-width:100%;gap:2px;padding:3px;border-radius:10px;background:var(--painel-2)}
.q-tabs button{height:28px;padding:0 12px;border:0;border-radius:7px;background:transparent;
  color:var(--texto-2);font-size:13px;white-space:nowrap;cursor:pointer}
.q-tabs button.is-hover{color:var(--texto)}
.q-tabs button.is-on{background:rgba(255,255,255,.12);color:var(--texto)}

/* Tabela */
.q-table{width:100%;border-collapse:collapse;font-size:13px}
.q-table th{padding:6px 10px;border-bottom:1px solid var(--linha);color:var(--texto-3);
  font-size:11.5px;font-weight:500;text-align:left}
.q-table td{padding:8px 10px;border-bottom:1px solid var(--linha);
  font-variant-numeric:tabular-nums}
.q-table tr:last-child td{border-bottom:0}
.q-table tbody tr.is-hover,.q-table tbody tr:has(.is-hover){background:var(--painel-2)}
.q-table tr.is-on{background:var(--marca-suave)}
.q-num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}

/* Código, nota e barra */
.q-code{margin:0;padding:12px 14px;border:1px solid var(--linha);border-radius:var(--raio-p);
  background:rgba(0,0,0,.25);font-family:var(--mono);font-size:12.5px;line-height:1.55;
  white-space:pre-wrap;color:var(--texto)}
.q-code b{color:var(--marca-clara);font-weight:500}
.q-note{padding:10px 12px;border-left:2px solid var(--linha-forte);color:var(--texto-2);
  font-size:13px}
.q-note.is-on{border-color:var(--marca)}
.q-bar{height:6px;border-radius:3px;background:var(--painel-2);overflow:hidden}
.q-bar>i{display:block;height:100%;border-radius:3px;background:var(--marca)}
.q-legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--texto-3);font-size:12px}
.q-legend span{display:inline-flex;align-items:center;gap:6px}

/* Uma parte que o agente acabou de acrescentar ao vivo (painel_acrescentar). */
@keyframes q-entra{from{opacity:0;transform:translateY(14px) scale(.98)}to{opacity:1;transform:none}}
.q-entra{animation:q-entra .55s cubic-bezier(.16,1,.3,1) both}
/* O modelo 3D (q3d): em cima os modos de vista e as camadas, no meio o palco com o painel
   da peça escolhida, embaixo a linha de estado. */
.q-3d{display:flex;flex-direction:column;gap:8px;min-width:0}
.q-3d-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.q-3d-bar .q-btn{height:28px;padding:0 10px;font-size:12px}
.q-3d-camadas{display:flex;gap:6px;flex-wrap:wrap}
.q-3d-camadas:empty{display:none}
.q-3d [hidden]{display:none}
.q-3d-camadas .q-tag{cursor:pointer;opacity:.55}
.q-3d-camadas .q-tag.is-on{opacity:1}
.q-3d-palco{position:relative;min-width:0;border:1px solid var(--linha);border-radius:var(--raio);
  background:radial-gradient(120% 90% at 50% 100%,rgba(10,108,255,.10),transparent 60%),rgba(0,0,0,.28);
  overflow:hidden}
.q-3d-palco::before,.q-3d-palco::after{content:"";position:absolute;width:14px;height:14px;
  border:0 solid var(--linha-forte);pointer-events:none}
.q-3d-palco::before{top:8px;left:8px;border-top-width:1px;border-left-width:1px}
.q-3d-palco::after{right:8px;bottom:8px;border-right-width:1px;border-bottom-width:1px}
.q-3d canvas{display:block;width:100%;touch-action:none;cursor:grab}
.q-3d-info{min-width:0;overflow:hidden;color:var(--texto-3);font-size:11.5px;letter-spacing:.02em;
  text-overflow:ellipsis;white-space:nowrap}
.q-3d-peca{position:absolute;top:10px;right:10px;display:flex;flex-direction:column;gap:8px;
  width:min(240px,46%);max-height:calc(100% - 20px);padding:10px 12px;overflow:auto;
  border:1px solid var(--linha-forte);border-radius:var(--raio);background:rgba(22,22,24,.86);
  backdrop-filter:blur(14px);font-size:12.5px;animation:q-entra .3s cubic-bezier(.16,1,.3,1) both}
.q-3d-peca[hidden]{display:none}
.q-3d-peca header{display:flex;align-items:center;gap:6px}
.q-3d-peca header b{flex:1;min-width:0;color:var(--texto);font-size:13.5px}
.q-3d-peca p{margin:0;color:var(--texto-2);line-height:1.45}
.q-3d-peca img{width:100%;max-height:130px;object-fit:cover;border-radius:6px}
.q-3d-peca dl{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;margin:0}
.q-3d-peca dt{color:var(--texto-3)}
.q-3d-peca dd{margin:0;color:var(--texto);font-variant-numeric:tabular-nums;text-align:right}
.q-3d-acoes{display:flex;gap:6px;flex-wrap:wrap}
.q-3d-acoes .q-btn{height:26px;padding:0 9px;font-size:11.5px}
.q-3d-x{width:22px;height:22px;border:0;border-radius:6px;background:none;color:var(--texto-3);
  font-size:16px;line-height:1;cursor:pointer}
.q-3d-x.is-hover{background:var(--painel-2);color:var(--texto)}
/* Foto de referência (painel_imagem): a peça de verdade ao lado do desenho. */
.q-foto{margin:0;display:flex;flex-direction:column;gap:5px}
.q-foto img{width:100%;border-radius:var(--raio);border:1px solid var(--linha);object-fit:cover}
.q-foto figcaption{color:var(--texto-3);font-size:11.5px}
.q-video{margin:0;display:flex;flex-direction:column;gap:8px;min-width:0}
.q-video video{width:100%;max-height:70vh;border-radius:var(--raio);border:1px solid var(--linha);background:#000;cursor:pointer}
.q-video figcaption{color:var(--texto-3);font-size:11.5px}
.q-video-bar{display:flex;align-items:center;gap:10px}
.q-video-trilho{flex:1;height:14px;display:flex;align-items:center;cursor:pointer}
.q-video-trilho i{display:block;width:100%;height:4px;border-radius:2px;background:var(--painel-2);overflow:hidden}
.q-video-trilho.is-hover i{height:6px}
.q-video-trilho b{display:block;height:100%;width:0;background:var(--marca)}
.q-video-tempo{color:var(--texto-3);font-size:11.5px;font-variant-numeric:tabular-nums;white-space:nowrap}
"""

GUIDE = (
    "PADRÃO VISUAL (o do sistema; a página já recebe esta folha, não a reescreva): fundo "
    "cinza-escuro neutro, texto claro, superfícies quase transparentes com borda fina, "
    "nenhum degradê, sombra, brilho, roxo ou azul-marinho de fundo. O azul da marca "
    "(var(--marca), #0a6cff) marca só o que está escolhido, ligado ou é o ponto da "
    "explicação; o botão principal é claro (.q-btn.primario). Variáveis: --marca, "
    "--marca-clara, --marca-suave, --fundo, --painel, --painel-2, --linha, --linha-forte, "
    "--texto, --texto-2, --texto-3, --verde, --amarelo, --vermelho, --raio, --mono. "
    "Peças prontas (use-as em vez de criar as suas): .q-page (coluna com espaço), .q-head "
    "(título h1 + parágrafo à esquerda, números à direita), .q-grid (colunas que se "
    "ajustam), .q-row, .q-stack, .q-card (h3 como rótulo), .q-stat (b = número, span = "
    "rótulo), .q-tag (+ .azul .verde .amarelo .laranja .vermelho .roxo), .q-dot, .q-btn "
    "(+ .primario), .q-tabs (botões dentro), .q-table (+ td.q-num), .q-code (b = "
    "destaque), .q-note, .q-bar (i com width), .q-legend, .q-dim, .q-faint, .q-mono. "
    "Estado: ponha a classe .is-on no que está escolhido e trate .is-hover (o :hover não "
    "acende). Escreva CSS seu só para o desenho do assunto (SVG, canvas, animação), com as "
    "mesmas variáveis. Tipografia: h1 22px, h2 16px, texto 14px, rótulos 12px; números "
    "com font-variant-numeric: tabular-nums. A janela muda de tamanho (ele arrasta, "
    "redimensiona e fixa o quadro na tela como um app): layout fluido, nada de largura "
    "fixa, e o essencial deve caber também em 420 x 320. No wallpaper a janela é de "
    "vidro: não pinte fundo opaco em html ou body. LIBERDADE: as peças são a base, não o "
    "limite. A página pode rolar (a roda do mouse funciona), ter várias telas, simulação "
    "com estado, linha do tempo, gráfico, diagrama animado, canvas; pode ter milhares de "
    "linhas se o assunto pedir. Prefira uma explicação funda e manipulável a uma tela "
    "bonita e rasa. Chamar de novo com o MESMO título guarda uma versão nova na mesma "
    "janela e mantém as anteriores: é assim que se melhora um quadro. AO VIVO: ele quer "
    "ver você desenhando. Para um assunto com partes, abra o quadro só com o esqueleto e "
    "acrescente uma parte por vez com painel_acrescentar (mesmo título): cada uma entra "
    "animada na janela aberta. Para MELHORAR o que já está na tela, continue no mesmo "
    "quadro: painel_acrescentar com modo 'trocar' refaz um trecho, e um <script> numa "
    "parte muda o modelo (modelo.peca com o mesmo id troca a peça; modelo.ajustar muda "
    "com transição). Só redesenhe do zero se ele pedir outro quadro. "
    "DESENHE MAIS DO QUE ESCREVE: o quadro é o desenho; texto é legenda. No máximo duas "
    "linhas por parte na página, com números; o detalhe de cada peça vai em nota/dados "
    "dela (aparece quando ele clica) e o resto você fala. "
    "FOTOS: traga a foto real de cada componente importante com painel_imagem e ponha "
    "na peça (foto:) ou num <figure class='q-foto'><img src='q-img:nome'><figcaption>"
    "legenda e fonte</figcaption></figure>. "
    "3D: a página já tem q3d, um modelo montável por peças, sem biblioteca. "
    "`window.modelo = q3d('#alvo', {altura: 420})` cria o modelo com os controles dele "
    "(modos Sólido, Raio-X e Corte, camadas, separar, girar; a roda aproxima). "
    "`modelo.peca({id, nome, nota, forma, pos:[x,y,z], rot:[x,y,z] graus, cor:'#rrggbb', "
    "camada:'Propulsão', dentro:true, opaco:0..1, nivel:0..1, fluido:'#cor', "
    "foto:'q-img:nome', dados:{Empuxo:'845 kN'}})` acrescenta uma peça, que entra "
    "desenhada em fio e ganha corpo. Formas: 'cilindro' (raio, altura, raio2 para "
    "tronco), 'cone', 'tubo' (cilindro sem tampas), 'caixa' (tam:[l,a,p]), 'esfera', "
    "'cupula' (meia esfera), 'anel' (raio, espessura). Y é para cima, unidades suas (o "
    "modelo se enquadra). `dentro:true` marca peça interna: aparece no Raio-X e no "
    "Corte. `nivel` enche a peça de líquido (parede vira vidro). Clicar numa peça abre "
    "o painel dela sobre o modelo (foto, nota, dados, isolar, ocultar, translúcida). "
    "MODELE POR DENTRO: um objeto real pede de 20 a 50 peças: casca, tanques com "
    "nível, anteparas, tubulação (tubos finos), bombas, câmara, bocais, estrutura, "
    "eletrônica; cada uma com camada, nota e dados. "
    "ANIMAÇÃO: `modelo.efeito({id, tipo, em:'idDaPeca', desvio:[x,y,z], dir:[x,y,z], "
    "cor, forca:0..1, tamanho})` com tipo 'chama' (jato do motor), 'vapor' (respiro, "
    "ebulição saindo), 'bolhas' (fervura dentro de uma peça com nivel) ou 'fluxo' "
    "(caminho:[[x,y,z],...] com pontos correndo: combustível na tubulação); "
    "`modelo.semEfeito(id)` tira. `modelo.ajustar(id, {nivel, pos, rot, opaco, cor}, ms)` "
    "muda com transição (tanque esvaziando, estágio se soltando, bocal girando). "
    "`modelo.cada((t, dt) => {...})` roda a cada quadro para a sua animação; "
    "`modelo.modo('corte')`, `modelo.camada(nome, false)`, `modelo.destacar(id)`, "
    "`modelo.explodir(0..1)`, `modelo.olhar({yaw, pitch, zoom})` e `modelo.aoEscolher = "
    "(peca) => {...}` ligam o modelo ao resto. Para processo com FASES (voo, ciclo, "
    "etapas), faça uma linha do tempo com botões e tocar/pausar em que cada fase "
    "configura o modelo: efeitos ligados, níveis, peças que se movem e a câmera, com "
    "os números daquela fase ao lado. Cores sóbrias (metal, cinzas) e cor só no que "
    "importa: fluido, chama, peça em foco."
)

EXAMPLE = """<div class="q-page">
  <header class="q-head">
    <div><h1>Título do assunto</h1><p>Uma frase dizendo o que se vê e o que dá para mexer.</p></div>
    <div class="q-row">
      <div class="q-stat"><b>12</b><span>itens</span></div>
      <div class="q-stat is-on"><b>R$ 2.190</b><span>total</span></div>
    </div>
  </header>
  <div class="q-tabs" id="abas"><button class="is-on">Visão</button><button>Detalhe</button></div>
  <section class="q-grid q-grow">
    <article class="q-card"><h3>Desenho</h3><svg viewBox="0 0 320 160" width="100%"></svg></article>
    <article class="q-card"><h3>Dados</h3>
      <table class="q-table"><thead><tr><th>Nome</th><th class="q-num">Valor</th></tr></thead>
      <tbody><tr><td>Exemplo <span class="q-tag verde">ok</span></td><td class="q-num">450</td></tr></tbody></table>
    </article>
  </section>
  <footer class="q-legend"><span><i class="q-dot azul"></i>escolhido</span></footer>
</div>
<script>
  document.querySelectorAll("#abas button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#abas button").forEach((o) => o.classList.toggle("is-on", o === b));
  }));
</script>"""
