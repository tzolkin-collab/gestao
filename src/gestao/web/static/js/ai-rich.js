// O que o chat desenha além do texto: a trilha de trabalho de cada resposta (o que o
// agente pensou e cada ferramenta que usou), os quadros visuais (```widget) e os
// convites para abrir outra sessão (```sessao).

import { element } from "./core.js";
import { renderBlocks } from "./markdown.js";
import { groupLabel, toolStep, usedChips } from "./ai-tools.js";
import { AGENT_NAMES, thousands } from "./ai-shared.js";

const AGREED = "[de acordo]";

// -- resposta --------------------------------------------------------------------

/**
 * A resposta do agente. Com `steps` que dizem onde começaram no texto (`at`), o
 * trabalho entra no meio do texto, na ordem em que aconteceu, como no chat do Claude:
 * um trecho, a linha "Executou 3 comandos ›", o trecho seguinte. `cut` é quanto do
 * começo do texto não veio (a tela ao vivo recebe só o fim de textos longos).
 */
const NO_ANSWER = /^\[(interrompido|.{1,40} não respondeu)\]$/;

export function paintAnswer(body, text, live = false, steps = [], cut = 0) {
  body._source = text; // o que o botão Copiar leva
  // Texto selecionado numa resposta que ainda chega: não redesenha por cima da seleção
  // (o próximo pedaço, ou o fim da resposta, traz o texto inteiro).
  const picked = live && getSelection();
  if (picked && !picked.isCollapsed && body.contains(picked.anchorNode)) return;
  const agreed = text.trim().toLowerCase().startsWith(AGREED) && text.trim().length < 60;
  body.classList.toggle("agreed", agreed);
  // "[interrompido]" e "[Fulano não respondeu]" são marcas do servidor, não resposta: viram
  // uma linha de estado, sem os colchetes.
  const empty = live ? null : NO_ANSWER.exec(text.trim());
  body.classList.toggle("void", Boolean(empty));
  const parts = agreed || empty ? null : withMedia(interleave(text, steps, cut));
  body.classList.toggle("interleaved", Boolean(parts));
  // O desenho é incremental: o que já está na tela e não mudou fica como está (o bloco
  // de código rolado, o grupo aberto, o quadro carregado). Só quando a resposta muda de
  // formato (ganhou o primeiro passo no meio do texto, por exemplo) começa do zero.
  const mode = agreed ? "agreed" : empty ? "void" : parts ? "parts" : "flat";
  // Texto solto no corpo ("(sem resposta)", posto por fora) também recomeça do zero.
  if (body._mode !== mode || [...body.childNodes].some((n) => n.nodeType === 3)) {
    body.replaceChildren();
    body._mode = mode;
    body._blocks = body._managed = body._parts = body._tasks = body._problem = body._moved = null;
  }
  if (agreed) {
    body.textContent = "De acordo, nada a acrescentar.";
    return;
  }
  if (empty) {
    body.textContent = empty[1] === "interrompido" ? "Interrompido antes de responder" : `${empty[1][0].toUpperCase()}${empty[1].slice(1)}`;
    return;
  }
  body._moved?.remove(); // a caixa de próximo passo do desenho anterior: é refeita abaixo
  body._moved = null;
  if (!parts) {
    fillMarkdown(body, text, live);
  } else {
    const old = body._parts ?? [];
    body._parts = parts.map((part, index) => {
      const had = old[index]?.node.parentNode === body ? old[index] : null;
      if (part.media) {
        // O mesmo player continua na tela enquanto a resposta chega: redesenhar pararia o áudio.
        const key = JSON.stringify(part.media);
        return had?.key === key ? had : { media: true, key, node: mediaStrip(part.media) };
      }
      if (part.steps) {
        const current = live && index === parts.length - 1 - (parts.at(-1).media ? 1 : 0);
        const key = JSON.stringify([part.steps, current]);
        if (had?.key === key) {
          // Os mesmos passos: só o "há 2 min" do que está rodando anda.
          const running = current ? [...part.steps].reverse().find((s) => s.state === "run") : null;
          const clock = had.node.querySelector(":scope > summary > .work-elapsed");
          if (clock && running?.started) clock.textContent = elapsed(running.started);
          return had;
        }
        // Quem abriu o grupo continua com ele aberto quando chega mais um passo.
        const opened = new Set(had?.steps && had.node.open ? [part.steps[0].id ?? ""] : []);
        return { steps: true, key, node: workGroup(part.steps, current, opened) };
      }
      const node = had && !had.steps && !had.media ? had.node : element("div", "msg-part");
      fillMarkdown(node, part.text, live);
      return { node };
    });
    syncChildren(body, body._parts.map((p) => p.node));
  }
  // A lista de etapas do agente (TodoWrite ou plano), como a última chamada a deixou.
  const plan = [...steps].reverse().find((s) => !s.sub && Array.isArray(s.plan) && s.plan.length);
  const planKey = plan ? JSON.stringify([plan.plan, live]) : "";
  if (body._tasks?.key !== planKey) {
    body._tasks?.node.remove();
    body._tasks = plan ? { key: planKey, node: taskList(plan.plan, live) } : null;
  }
  if (body._tasks) body.append(body._tasks.node);
  // A caixa de próximo passo vai sempre por último, mesmo que o agente escreva depois dela.
  const next = body.querySelector(".next-card");
  if (next) {
    body.append(next);
    body._moved = next;
  }
  body._problem?.remove();
  body._problem = live ? null : problemCard(text);
  if (body._problem) body.append(body._problem);
}

/** Põe `nodes` no começo de `host`, nesta ordem, sem tocar nos que já estão no lugar;
 * tira os que este mesmo desenho tinha posto antes e não usa mais. O que outros
 * puseram depois (lista de etapas, caixa de próximo passo) fica onde está. */
function syncChildren(host, nodes) {
  const keep = new Set(nodes);
  for (const old of host._managed ?? []) if (!keep.has(old) && old.parentNode === host) old.remove();
  nodes.forEach((node, at) => {
    if (host.children[at] !== node) host.insertBefore(node, host.children[at] ?? null);
  });
  host._managed = nodes;
}

// -- revisão guiada, como no chat do Claude ---------------------------------------------
// A lista de etapas que o agente mantém (TodoWrite no Claude Code, a ferramenta plano no
// Antigravity) e a caixa de próximo passo (bloco ```proximo): o que ficou pronto, o que
// falta conferir e a decisão do usuário, com botões que respondem por ele.

const TASK_MARK = { feito: "✓", andamento: "", pendente: "" };

function taskList(items, live) {
  const done = items.filter((i) => i.estado === "feito").length;
  const box = element("details", "task-list");
  // Aberta enquanto o turno anda ou enquanto falta etapa; com tudo feito, vira uma linha.
  box.open = live || done < items.length;
  const head = element("summary", "task-head");
  head.append(element("span", "", done === items.length ? `${items.length} etapas feitas` : `Etapas · ${done} de ${items.length} feitas`));
  const list = element("ol", "task-items");
  for (const item of items) {
    const row = element("li", `task-item ${item.estado}`);
    row.append(element("span", "task-mark", TASK_MARK[item.estado] ?? ""));
    const text = item.estado === "andamento" && live && item.agora ? item.agora : item.texto;
    row.append(element("span", "task-text", text));
    list.append(row);
  }
  box.append(head, list);
  return box;
}

function nextCard(source) {
  let data;
  try {
    data = JSON.parse(source);
  } catch {
    return null;
  }
  const recap = String(data?.resumo ?? "").trim();
  const question = String(data?.pergunta ?? "").trim();
  const labels = (Array.isArray(data?.botoes) ? data.botoes : []).map((b) => String(b ?? "").trim()).filter(Boolean).slice(0, 3);
  if (!recap && !question) return null;
  const card = element("div", "next-card");
  if (recap) card.append(element("p", "next-recap", recap));
  if (question) {
    const ask = element("div", "next-ask");
    const line = element("button", "next-question", question);
    line.type = "button";
    line.dataset.nextToggle = "";
    ask.append(line);
    if (labels.length) {
      const actions = element("div", "next-actions");
      labels.forEach((label, index) => {
        const button = element("button", index === 0 ? "btn-primary" : "btn", label);
        button.type = "button";
        button.dataset.chatReply = label;
        actions.append(button);
      });
      ask.append(actions);
    }
    card.append(ask);
  }
  return card;
}

const blockMold = document.createElement("template");

// Um bloco do Markdown por filho de `host`. O bloco cujo HTML não mudou desde o último
// desenho fica como está; numa resposta que chega, isso é tudo menos o último.
function fillMarkdown(host, text, live) {
  const BLOCKS = { widget: [widgetFrame, "Desenhando o quadro…"], sessao: [sessionCard, "Preparando a sessão…"], opcoes: [choiceCard, "Montando as opções…"], divisao: [planFromBlock, "Dividindo as tarefas…"], entrega: [deliveryFromBlock, "Montando a entrega…"], proximo: [nextCard, "Fechando o turno…"] };
  const old = host._blocks ?? [];
  host._blocks = renderBlocks(text).map((html, at) => {
    const block = BLOCKS[/^<pre data-lang="([^"]*)"/.exec(html)?.[1]];
    // Bloco que vira cartão (quadro, opções…): ao vivo é só um aviso; no fim, o cartão.
    const key = block ? `${live ? "vivo" : "pronto"}${html}` : html;
    const had = old[at];
    if (had?.key === key && had.node.parentNode === host) return had;
    blockMold.innerHTML = html;
    let node = blockMold.content.firstElementChild;
    if (block) node = live ? element("p", "widget-wait", block[1]) : (block[0](node.querySelector("code").textContent) ?? node);
    return { key, node };
  });
  syncChildren(host, host._blocks.map((b) => b.node));
}

/** Os passos com posição, na ordem: `[{text}, {steps}, {text}…]`, ou null se não há. */
export function interleave(text, steps = [], cut = 0) {
  const placed = steps.filter((s) => typeof s.at === "number");
  if (!placed.length || placed.length !== steps.length) return null;
  const sorted = placed.map((step, order) => ({ step, order, at: Math.min(Math.max(step.at - cut, 0), text.length) })).sort((a, b) => a.at - b.at || a.order - b.order);
  const parts = [];
  let cursor = 0;
  let group = null;
  for (const { step, at } of sorted) {
    const between = text.slice(cursor, at);
    if (between.trim()) {
      if (group) parts.push(group);
      group = null;
      parts.push({ text: between });
    }
    cursor = Math.max(cursor, at);
    (group ??= { steps: [] }).steps.push(step);
  }
  if (group) parts.push(group);
  const rest = text.slice(cursor);
  if (rest.trim()) parts.push({ text: rest });
  return parts;
}

/** Depois de cada grupo de passos, a mídia que eles devolveram (áudio, vídeo, imagem). */
function withMedia(parts) {
  if (!parts) return parts;
  return parts.flatMap((part) => {
    const media = part.steps?.flatMap((s) => (Array.isArray(s.media) ? s.media : [])) ?? [];
    return media.length ? [part, { media }] : [part];
  });
}

const MEDIA_NAME = { audio: "Áudio", video: "Vídeo", image: "Imagem" };

/** Player de cada mídia que um conector devolveu, com o nome do arquivo e o link de abrir. */
function mediaStrip(items) {
  const box = element("div", "msg-media");
  for (const item of items) {
    if (!/^https:\/\//.test(item.url ?? "")) continue;
    const card = element("figure", `media-item ${item.kind}`);
    let file = "";
    try {
      file = decodeURIComponent(new URL(item.url).pathname.split("/").pop() ?? "");
    } catch {
      file = "";
    }
    const player = document.createElement(item.kind === "image" ? "img" : item.kind);
    player.referrerPolicy = "no-referrer";
    if (item.kind === "image") {
      player.loading = "lazy";
      player.alt = file;
    } else {
      player.controls = true;
      player.preload = item.kind === "video" ? "metadata" : "none";
      if (item.kind === "video") player.playsInline = true;
    }
    // Endereço assinado de conector vence: em vez de um player mudo, diz o que houve.
    player.addEventListener("error", () => player.replaceWith(element("p", "media-gone", "Este arquivo não abre mais: o endereço do conector venceu.")), { once: true });
    player.src = item.url;
    const open = element("a", "", "Abrir");
    open.href = item.url;
    open.target = "_blank";
    open.rel = "noreferrer noopener";
    const caption = element("figcaption");
    caption.append(element("b", "", MEDIA_NAME[item.kind] ?? "Arquivo"), element("span", "", file), open);
    card.append(caption, player);
    box.append(card);
  }
  return box;
}

// Conversa que chegou leve: cada passo sabe buscar a versão completa dele.
const lean = new WeakMap(); // passo -> { load, at }
export function leanSteps(steps, load) {
  let asked = null;
  const once = () => (asked ??= load().catch((error) => ((asked = null), Promise.reject(error))));
  steps.forEach((step, at) => step.leve && lean.set(step, { load: once, at }));
}

/** A lista dos passos de `box` (um <details>), montada na primeira vez que ele abre: são
 * milhares de elementos escondidos numa conversa longa, e o celular travava ao abri-la. */
function stepList(box, steps) {
  const list = element("ol", "work-steps");
  let filled = false;
  box._fill = async () => {
    if (filled) return;
    filled = true;
    if (!steps.some((step) => lean.has(step))) return list.append(...steps.map(toolStep));
    list.append(element("li", "hint", "Carregando…"));
    const full = await Promise.all(
      steps.map(async (step) => {
        const more = lean.get(step);
        const found = more && (await more.load().catch(() => null))?.[more.at];
        return found?.name === step.name ? { ...found, at: step.at } : step;
      }),
    );
    list.replaceChildren(...full.map(toolStep));
  };
  if (!box._lazy) {
    box._lazy = true;
    box.addEventListener("toggle", () => box.open && box._fill());
  }
  if (box.open) box._fill();
  return list;
}

/** Uma linha recolhida com os passos seguidos; abre na lista de cada um. */
function workGroup(steps, current, opened) {
  const group = element("details", "msg-work work-group");
  group.dataset.first = steps[0].id ?? "";
  if (opened.has(group.dataset.first)) group.open = true;
  const running = current ? [...steps].reverse().find((s) => s.state === "run") : null;
  const summary = element("summary", running ? "running" : "");
  const failed = steps.filter((s) => s.state === "error").length;
  const label = running ? running.label || `${running.name}: ${running.detail}` : groupLabel(steps);
  const text = element("span", "work-label", label);
  // A falha vai na mesma linha do resumo, não num rótulo que quebra sozinho no celular.
  if (failed && !running) text.append(element("span", "work-failed", ` · ${failed} com erro`));
  summary.append(text);
  if (running?.started) summary.append(element("small", "work-elapsed", elapsed(running.started)));
  group.append(summary, stepList(group, steps));
  return group;
}

// -- quadro visual ---------------------------------------------------------------
// HTML ou SVG do agente, isolado: roda num iframe sem origem, sem rede e sem acesso
// ao app. Volta para cá só a altura e, quando o usuário clica num botão do quadro, o
// texto que esse botão quer mandar (sendPrompt), que vai para a caixa de mensagem.

const WIDGET_KIT = [
  ".card{padding:12px 14px;border-radius:10px;background:var(--bg-soft);margin:0 0 8px}",
  ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:0 0 8px}",
  ".row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}",
  ".stat{padding:10px 12px;border-radius:10px;background:var(--bg-soft)}.stat b{display:block;font-size:22px;font-weight:600;line-height:1.2}.stat small{color:var(--text-2)}",
  ".muted{color:var(--text-2)}.small{font-size:12px}h1,h2,h3{margin:4px 0 8px;font-weight:600}h1{font-size:18px}h2{font-size:16px}h3{font-size:14px}",
  ".badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:var(--bg-soft);color:var(--text-2)}",
  ".good{color:#2ea043}.warn{color:#c77c02}.bad{color:#d1453b}.badge.good{background:#2ea04322}.badge.warn{background:#d2992222}.badge.bad{background:#d1453b22}",
  ".bar{height:8px;border-radius:4px;background:var(--line);overflow:hidden}.bar>i{display:block;height:100%;border-radius:4px;background:var(--accent)}",
  "button,.btn{height:30px;padding:0 12px;border:1px solid var(--line);border-radius:8px;background:transparent;color:var(--text);font:inherit;font-size:13px;cursor:pointer}button:hover{background:var(--bg-soft)}button.primary{border-color:var(--text);background:var(--text);color:var(--bg)}",
  "input,select{height:30px;padding:0 8px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--text);font:inherit}",
].join("");

function widgetFrame(source) {
  const frame = element("iframe", "chat-widget");
  frame.setAttribute("sandbox", "allow-scripts");
  frame.title = "Quadro desenhado pelo agente";
  const css = getComputedStyle(document.documentElement);
  const pick = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const dark = document.documentElement.dataset.theme === "dark";
  const head = [
    '<!doctype html><meta charset="utf-8">',
    "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:\">",
    `<style>:root{color-scheme:${dark ? "dark" : "light"};--text:${pick("--text", "#222")};--text-2:${pick("--text-2", "#666")};--text-3:${pick("--text-3", "#999")};--line:${pick("--line", "#ddd")};--bg:${pick("--bg", "#fff")};--bg-soft:${pick("--bg-hover", "#f3f3f3")};--accent:${pick("--accent", "#2383e2")}}`,
    "html,body{margin:0;background:transparent;color:var(--text);font:14px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif}",
    "body{padding:2px}svg{max-width:100%;height:auto}table{border-collapse:collapse;width:100%}th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left}th{color:var(--text-2);font-weight:600}",
    `${WIDGET_KIT}</style>`,
  ].join("");
  // sendPrompt antes do conteúdo (os scripts do quadro já podem usar); a altura, depois.
  const bridge = "<script>window.sendPrompt=(t)=>parent.postMessage({widgetPrompt:String(t)},'*')</" + "script>";
  const report = "<script>new ResizeObserver(()=>parent.postMessage({widgetHeight:document.documentElement.scrollHeight},'*')).observe(document.body)</" + "script>";
  frame.srcdoc = `${head}${bridge}<body>${source}${report}`;
  return frame;
}

window.addEventListener("message", (event) => {
  const frame = [...document.querySelectorAll("iframe.chat-widget")].find((f) => f.contentWindow === event.source);
  if (!frame) return;
  const height = event.data?.widgetHeight;
  if (typeof height === "number") frame.style.height = `${Math.min(Math.max(height, 24) + 4, 1200)}px`;
  const prompt = event.data?.widgetPrompt;
  if (typeof prompt === "string" && prompt.trim()) {
    // Vai para a caixa de mensagem, não direto para o agente: o usuário confere e envia.
    document.dispatchEvent(new CustomEvent("chat-draft", { detail: { text: prompt.slice(0, 4000) } }));
  }
});

// -- opções para escolher ----------------------------------------------------------
// ```opcoes com {"pergunta", "opcoes": ["A", "B"] ou [{"rotulo", "descricao"}]}: o
// clique responde ao agente com a opção escolhida.

function choiceCard(source) {
  let data;
  try {
    data = JSON.parse(source);
  } catch {
    return null;
  }
  const items = Array.isArray(data?.opcoes) ? data.opcoes.slice(0, 8) : [];
  if (!items.length) return null;
  const card = element("div", "choice-card");
  if (data.pergunta) card.append(element("p", "choice-question", String(data.pergunta)));
  const list = element("div", "choice-list");
  for (const item of items) {
    const label = String(typeof item === "string" ? item : (item?.rotulo ?? "")).trim();
    if (!label) continue;
    const button = element("button", "choice");
    button.type = "button";
    button.dataset.chatReply = label;
    button.append(element("b", "", label));
    if (item?.descricao) button.append(element("small", "", String(item.descricao)));
    list.append(button);
  }
  card.append(list);
  return card;
}

// -- divisão do trabalho entre os dois agentes ---------------------------------------
// ```divisao com {"claude": {"tarefas", "arquivos"}, "antigravity": {...}}: quem faz o
// quê e quem é dono de cada arquivo, lado a lado.


function planFromBlock(source) {
  try {
    return planCard(JSON.parse(source));
  } catch {
    return null;
  }
}


// Aceita a forma nova ({contrato, etapas: [{claude, antigravity}]}) e a antiga (os
// agentes direto no topo), e o JSON cru que o agente escreve no bloco.
function stagesOf(plan) {
  if (Array.isArray(plan?.etapas)) return plan.etapas.filter((x) => x && typeof x === "object");
  return plan && typeof plan === "object" ? [plan] : [];
}

function planSide(key, part) {
  const col = element("div", "plan-side");
  const head = element("div", "plan-who");
  head.append(element("span", `agent-dot agent-${key}`), element("b", "", AGENT_NAMES[key]));
  col.append(head);
  const tasks = Array.isArray(part?.tarefas) ? part.tarefas : [];
  const list = element("ul", "plan-tasks");
  if (!tasks.length) list.append(element("li", "muted", "espera esta etapa"));
  for (const task of tasks) {
    const text = String(task);
    const li = element("li", "", text.replace(/\s*\(sessão filha\)\s*$/i, ""));
    if (/\(sessão filha\)\s*$/i.test(text)) li.append(element("span", "plan-child", "sessão filha"));
    list.append(li);
  }
  col.append(list);
  const files = Array.isArray(part?.arquivos) ? part.arquivos : [];
  if (files.length) {
    const chips = element("div", "plan-files");
    files.forEach((f) => {
      const code = element("code", "file-chip", shortPath(String(f)));
      code.title = String(f);
      code.dataset.workOpen = String(f); // o clique abre o arquivo na aba Arquivos
      chips.append(code);
    });
    col.append(chips);
  }
  return col;
}

// Caminho longo vira só as duas últimas partes; o inteiro fica no title.
function shortPath(path) {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : path;
}

export function planCard(plan, title = "") {
  const stages = stagesOf(plan)
    .map((stage) => Object.entries(stage).filter(([key]) => key in AGENT_NAMES))
    .filter((sides) => sides.length);
  if (!stages.length) return null;
  const card = element("div", "plan-card");
  if (title) card.append(element("p", "plan-title", title));
  const contract = Array.isArray(plan?.contrato) ? plan.contrato.filter(Boolean) : [];
  if (contract.length) {
    const box = element("div", "plan-contract");
    box.append(element("b", "", "Contrato entre as partes"));
    const list = element("ul", "plan-tasks");
    contract.forEach((c) => list.append(element("li", "", String(c))));
    box.append(list);
    card.append(box);
  }
  stages.forEach((sides, at) => {
    if (stages.length > 1) card.append(element("p", "plan-stage", at ? `Etapa ${at + 1} · depois da etapa ${at}` : "Etapa 1 · ao mesmo tempo"));
    const grid = element("div", "plan-grid");
    for (const key of Object.keys(AGENT_NAMES)) grid.append(planSide(key, sides.find(([k]) => k === key)?.[1]));
    card.append(grid);
  });
  return card;
}

// -- entrega final do turno ------------------------------------------------------------
// ```entrega com {"resumo", "feito": [{"quem", "o_que"}], "como_ver", "arquivos",
// "verificado", "pendente"}: o que o usuário precisa ver, num lugar só.

function deliveryFromBlock(source) {
  try {
    return deliveryCard(JSON.parse(source));
  } catch {
    return null;
  }
}

function deliveryCard(data) {
  if (!data || typeof data !== "object") return null;
  const list = (items) => (Array.isArray(items) ? items.map(String).filter((x) => x.trim()) : []);
  const card = element("div", "delivery-card");
  card.append(element("p", "plan-title", "Entrega"));
  if (data.resumo) card.append(element("p", "delivery-summary", String(data.resumo)));
  const done = Array.isArray(data.feito) ? data.feito.filter((x) => x?.o_que) : [];
  if (done.length) {
    const ul = element("ul", "delivery-done");
    for (const item of done) {
      const li = element("li");
      const key = String(item.quem || "").toLowerCase().includes("anti") ? "antigravity" : String(item.quem || "").toLowerCase().includes("claude") ? "claude" : "";
      if (key) li.append(element("span", `agent-dot agent-${key}`));
      li.append(element("span", "", String(item.o_que)));
      ul.append(li);
    }
    card.append(ul);
  }
  const sections = [
    ["como_ver", "Como ver", ""],
    ["verificado", "Verificado", "good"],
    ["pendente", "Pendente", "warn"],
  ];
  for (const [field, label, tone] of sections) {
    const items = list(data[field]);
    if (!items.length) continue;
    const box = element("div", `delivery-part ${tone}`);
    box.append(element("b", "", label));
    const ul = element("ul", "plan-tasks");
    items.forEach((x) => ul.append(element("li", "", x)));
    box.append(ul);
    card.append(box);
  }
  const files = list(data.arquivos);
  if (files.length) {
    const chips = element("div", "plan-files");
    files.forEach((f) => {
      const code = element("code", "file-chip", shortPath(f));
      code.title = f;
      code.dataset.workOpen = f;
      chips.append(code);
    });
    card.append(chips);
  }
  return card;
}

// -- quando a resposta é um erro conhecido ----------------------------------------
// Em vez do texto cru do programa, o que aconteceu e o botão que resolve.

const PROBLEMS = [
  {
    test: /^(failed to authenticate|oauth session expired|please run \/login|not logged in|invalid api key)/i,
    title: "O Claude Code saiu da conta",
    text: "Abra um terminal, rode claude e faça o login. Depois é só repetir.",
    actions: [["Repetir", "retry"]],
  },
  {
    test: /^(jetski: no output produced — a tool required|.{0,80}(headless mode cannot prompt|was auto-denied))/i,
    title: "Uma ferramenta foi bloqueada",
    text: "Sem tela para perguntar, o agente não pode usar ferramentas que pedem aprovação. No modo Automático ele pode.",
    actions: [["Repetir no Automático", "auto"], ["Repetir", "retry"]],
  },
  {
    test: /^(\[.+ não respondeu\]$|jetski: no output produced)/i,
    title: "O agente não respondeu",
    text: "O programa terminou sem resposta. Pode ter sido uma falha passageira.",
    actions: [["Repetir", "retry"]],
  },
  {
    test: /^(api error: (429|529)|.{0,40}(rate limit|usage limit|overloaded|quota exceeded))/i,
    title: "Limite de uso ou servidor cheio",
    text: "O serviço do agente recusou agora. Espere um pouco ou use o outro agente.",
    actions: [["Repetir", "retry"]],
  },
];

function problemCard(text) {
  const head = text.trim();
  if (head.length > 500) return null; // resposta longa: o agente explicou, não é erro cru
  const known = PROBLEMS.find((p) => p.test.test(head));
  if (!known) return null;
  const card = element("div", "problem-card");
  const words = element("div", "problem-text");
  words.append(element("b", "", known.title), element("p", "", known.text));
  const buttons = element("div", "problem-actions");
  for (const [label, action] of known.actions) {
    const button = element("button", "btn", label);
    button.type = "button";
    button.dataset.chatRetry = action;
    buttons.append(button);
  }
  card.append(words, buttons);
  return card;
}

// -- convite para outra sessão ----------------------------------------------------

function sessionCard(source) {
  let data;
  try {
    data = JSON.parse(source);
  } catch {
    return null;
  }
  if (!data || typeof data !== "object" || !data.pedido) return null;
  const agent = AGENT_NAMES[data.agente] ? data.agente : "claude";
  const card = element("div", "session-card");
  const text = element("div", "session-card-text");
  text.append(
    element("b", "", String(data.titulo || "Outra sessão")),
    element("small", "", [AGENT_NAMES[agent], data.modelo].filter(Boolean).join(" · ")),
    element("p", "", String(data.pedido)),
  );
  const button = element("button", "btn", "Abrir sessão");
  button.type = "button";
  button.dataset.sessionOpen = JSON.stringify({ title: String(data.titulo || "").slice(0, 80), agent, model: String(data.modelo || ""), prompt: String(data.pedido) });
  card.append(text, button);
  return card;
}

// -- trilha de trabalho ------------------------------------------------------------

const STEP_STATE = { run: "rodando", done: "feito", error: "falhou" };

function elapsed(started) {
  const seconds = Math.max(0, Math.round(Date.now() / 1000 - started));
  if (seconds < 60) return `há ${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `há ${minutes} min` : `há ${Math.floor(minutes / 60)}h${String(minutes % 60).padStart(2, "0")}`;
}

export function paintWork(box, state, live = false) {
  // Passos que entram no meio da resposta (paintAnswer) não se repetem aqui: a trilha
  // de cima fica só com o raciocínio.
  const steps = interleave("", state.steps ?? []) ? [] : (state.steps ?? []);
  if (!steps.length && !state.think && !state.thought) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const running = live ? [...steps].reverse().find((s) => s.state === "run") : null;
  const facts = [];
  if (steps.length) facts.push(`${steps.length} ${steps.length === 1 ? "passo" : "passos"}`);
  const failed = steps.filter((s) => s.state === "error").length;
  if (failed) facts.push(`${failed} com erro`);
  if (state.think) facts.push(`pensou ~${thousands(state.think)} tokens`);
  if (state.ran) facts.push(`${state.ran.model}, esforço ${state.ran.effort}`);
  const summary = element("summary", running ? "running" : "");
  const label = running ? `${running.name}: ${running.detail}` : live && state.thought && !steps.length ? "pensando…" : facts.join(" · ");
  summary.append(element("span", "work-label", label));
  // Há quanto tempo o passo atual roda: um comando lento não parece travado.
  if (running?.started) summary.append(element("small", "work-elapsed", elapsed(running.started)));
  if (steps.length) summary.append(usedChips(steps)); // o que foi usado, com o ícone de cada conector
  const parts = [summary];
  if (state.thought) {
    const thought = element("div", "work-thought");
    thought.append(element("b", "", "Raciocínio"), element("p", "", state.thought));
    parts.push(thought);
  } else if (state.think) {
    parts.push(element("p", "work-note", "O programa do agente entrega só o tamanho do raciocínio, não o texto."));
  }
  if (steps.length) {
    parts.push(stepList(box, steps));
  }
  box.replaceChildren(...parts);
}
