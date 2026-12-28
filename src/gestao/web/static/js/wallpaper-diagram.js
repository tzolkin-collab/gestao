// A explicação visual do Atom no wallpaper: uma pergunta falada vira cartões de vidro
// ligados por setas (/api/atom/diagrama, montado pelo Claude Haiku).
//
// Em cima, a pílula com a pergunta, quem respondeu e quanto levou. Os cartões entram um a
// um: até 4 numa linha; mais que isso, em U (desce pela esquerda, sobe pela direita, como
// um processo que dá a volta). Com o mouse da área de trabalho (wallpaper.js repassa):
// arrastar move o cartão e as setas acompanham; clicar abre o que acontece dentro dele
// (outro diagrama, com volta pela pílula); soltar perto da borda, ou jogar com força,
// descarta o cartão; o X da pílula limpa tudo.
//
// Quando o assunto pede (ou o pedido é "me mostra vídeos/fotos de..."), o diagrama traz uma
// busca e chegam depois os cartões de mídia (/api/atom/midia): vídeo do YouTube, foto e
// site, cada um com a prévia de verdade (imagem de destaque, ícone e nome do site). Clicar
// no vídeo toca ali mesmo, grande; na foto, abre grande; no site, abre no navegador.

import { refit, render as renderVisual, spin } from "./wallpaper-visuals.js";

const layer = document.querySelector("[data-diagram]");
const pill = document.querySelector("[data-diagram-pill]");
const pillAsk = document.querySelector("[data-diagram-ask]");
const pillState = document.querySelector("[data-diagram-state]");
const pillBack = document.querySelector("[data-diagram-back]");
const board = document.querySelector("[data-diagram-board]");
const wires = document.querySelector("[data-diagram-wires]");

const CARD = { w: 232, h: 86 };
const VISUAL = { w: 300, h: 262 }; // cartão com gráfico, número, linha do tempo, 3D ou desenho
const MEDIA = { w: 264, h: 250 }; // cartão de mídia: a prévia 16:9 e duas linhas embaixo
const KIND_NAMES = { video: "vídeos", imagem: "fotos", site: "sites" };
const THROW_SPEED = 1.6; // px/ms: soltar mais rápido que isso joga o cartão fora
const EDGE = 36; // soltar a esta distância da borda também descarta

let request = 0; // a resposta de um pedido antigo não pisa na de um novo
let stack = []; // [{question, focus, data}] — o diagrama aberto e os de cima, para voltar
let links = [];
let drag = null;
let avoid = () => []; // retângulos (px) que o diagrama não cobre: o dock dos widgets

const svgNS = "http://www.w3.org/2000/svg";
const seconds = (ms) => `${(ms / 1000).toFixed(1).replace(".", ",")} s`;

export function setAvoid(fn) {
  avoid = fn;
}

export function shown() {
  return !layer.hidden;
}

// Pergunta nova (voz): limpa o que havia e pede o diagrama.
export function ask(question) {
  stack = [];
  return load({ question, focus: "" });
}

// -- a mesa de trabalho (painel_* do agente, api/panel.py) -------------------------------
//
// O agente monta, marca e abre cartões; o wallpaper acompanha pela versão. Os cartões que
// já estavam ficam onde o usuário deixou; só os novos entram animados.
const MARK_NAMES = { fazendo: "fazendo", feito: "feito", erro: "erro" };
const isBoard = () => Boolean(stack.at(-1)?.agent);

export function showBoard(snap) {
  const keep = {};
  if (isBoard()) {
    for (const card of board.querySelectorAll(".wp-dia-card")) keep[card.dataset.box] = { left: card.style.left, top: card.style.top };
  } else {
    request += 1;
    closeMedia();
  }
  const data = { ...snap, modelo: snap.quem || "Claude", ms: 0, busca: "" };
  stack = [{ question: snap.titulo, focus: "", data, agent: true }];
  layer.hidden = false;
  requestAnimationFrame(() => layer.classList.add("is-on"));
  const wasOpen = opened?.dataset.box;
  if (opened) closeMedia();
  draw(stack[0], keep);
  for (const card of board.querySelectorAll(".wp-dia-card")) {
    const mark = snap.marcas?.[card.dataset.box];
    card.classList.toggle("is-doing", mark?.estado === "fazendo");
    card.classList.toggle("is-done", mark?.estado === "feito");
    card.classList.toggle("is-error", mark?.estado === "erro");
    card.querySelector(".wp-dia-mark")?.remove();
    if (mark?.estado || mark?.nota) {
      const chip = document.createElement("span");
      chip.className = "wp-dia-mark";
      chip.textContent = [MARK_NAMES[mark.estado], mark.nota].filter(Boolean).join(" · ");
      card.append(chip);
    }
  }
  const doing = snap.caixas.find((b) => snap.marcas?.[b.id]?.estado === "fazendo");
  pillAsk.textContent = snap.titulo || "Mesa de trabalho";
  pillState.textContent = doing ? `${data.modelo} · fazendo: ${doing.titulo}` : `${data.modelo} · ${snap.caixas.length} cartões`;
  pill.classList.toggle("is-busy", Boolean(doing));
  const focus = snap.foco || (wasOpen && snap.caixas.some((b) => b.id === wasOpen) ? wasOpen : "");
  const card = focus && board.querySelector(`.wp-dia-card[data-box="${CSS.escape(focus)}"]`);
  if (card) openVisual(card);
}

// O que o usuário faz na mesa vai para o agente (painel_ler).
function tell(tipo, card) {
  if (!isBoard()) return;
  fetch("/api/atom/painel/evento", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tipo, caixa: card?.dataset.box || "", titulo: card?.dataset.title || "" }),
  }).catch(() => {});
}

export function boardShown() {
  return isBoard();
}

export function clear() {
  if (isBoard()) tell("limpou", null);
  request += 1;
  stack = [];
  opened = null;
  layer.classList.remove("is-on");
  setTimeout(() => {
    if (!stack.length) {
      layer.hidden = true;
      board.replaceChildren();
      wires.replaceChildren();
    }
  }, 260);
}

async function load(entry) {
  const id = ++request;
  layer.hidden = false;
  requestAnimationFrame(() => layer.classList.add("is-on"));
  pillAsk.textContent = entry.focus ? `${titleOf(stack.at(-1))} › ${entry.focus}` : `“${entry.question}”`;
  pillState.textContent = entry.focus ? "abrindo…" : "montando a explicação…";
  pill.classList.add("is-busy");
  pillBack.hidden = !entry.focus;
  if (entry.focus) board.querySelectorAll(".wp-dia-card").forEach((c) => c.classList.add("is-leaving"));
  let data;
  try {
    const response = await fetch("/api/atom/diagrama", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pergunta: entry.question, foco: entry.focus }),
    });
    data = await response.json();
    if (!response.ok) throw new Error(data.detail || "não consegui montar");
  } catch (error) {
    if (id !== request) return;
    pill.classList.remove("is-busy");
    pillState.textContent = String(error.message || error);
    if (!stack.length) setTimeout(() => id === request && clear(), 4000);
    else draw(stack.at(-1)); // voltar ao que estava
    return;
  }
  if (id !== request) return;
  pill.classList.remove("is-busy");
  if (!data.caixas?.length && !data.busca) {
    // Uma ordem ("cria uma tarefa"), não uma pergunta: a sessão cuida, sem diagrama.
    if (!stack.length) return clear();
    pillState.textContent = "não há mais detalhe aqui";
    draw(stack.at(-1));
    return;
  }
  stack.push({ ...entry, data });
  draw(stack.at(-1));
  if (data.busca) loadMedia(stack.at(-1), id);
}

const stateOf = (data) => `${data.modelo || "Claude"} · ${seconds(data.ms || 0)}`;

// A segunda etapa: vídeos, fotos e sites de verdade, que chegam depois do diagrama.
async function loadMedia(entry, id) {
  const { data } = entry;
  const kinds = (data.tipos?.length ? data.tipos : ["video", "imagem", "site"]).map((k) => KIND_NAMES[k]);
  pillState.textContent = `${stateOf(data)} · buscando ${kinds.join(" e ")}…`;
  pill.classList.add("is-busy");
  let found;
  try {
    const response = await fetch("/api/atom/midia", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ busca: data.busca, tipos: data.tipos }),
    });
    found = await response.json();
    if (!response.ok) throw new Error(found.detail || "a busca falhou");
  } catch (error) {
    if (id !== request) return;
    pill.classList.remove("is-busy");
    pillState.textContent = `${stateOf(data)} · ${String(error.message || error)}`;
    if (!data.caixas.length) setTimeout(() => id === request && clear(), 4000);
    return;
  }
  if (id !== request) return;
  pill.classList.remove("is-busy");
  data.midia = found.itens || [];
  data.midiaMs = found.ms || 0;
  pillState.textContent = `${stateOf(data)} · mídia ${seconds(data.midiaMs)}`;
  if (!data.midia.length) {
    pillState.textContent = `${stateOf(data)} · não achei ${kinds.join(" nem ")}`;
    if (!data.caixas.length) setTimeout(() => id === request && clear(), 4000);
    return;
  }
  showMedia(data.midia, data.caixas.length > 0);
}

const titleOf = (entry) => entry?.data?.titulo || entry?.question || "";

function draw(entry, keep = {}) {
  const { data } = entry;
  pillAsk.textContent = stack.length > 1 ? stack.map(titleOf).join(" › ") : `“${entry.question}”`;
  pillState.textContent = data.midia ? `${stateOf(data)} · mídia ${seconds(data.midiaMs)}` : stateOf(data);
  pillBack.hidden = stack.length < 2;
  if (!data.caixas.length) pillAsk.textContent = `“${entry.question}”`;
  const rich = data.caixas.some((b) => b.visual);
  const spots = place(data.caixas.length, Boolean(data.busca), rich);
  board.replaceChildren(
    ...data.caixas.map((box, i) => {
      const card = document.createElement("article");
      card.className = rich ? "wp-dia-card is-rich" : "wp-dia-card";
      card.dataset.box = box.id;
      card.dataset.title = box.titulo;
      card.style.left = keep[box.id]?.left || `${spots[i].x}px`;
      card.style.top = keep[box.id]?.top || `${spots[i].y}px`;
      if (keep[box.id]) card.style.animation = "none";
      else card.style.animationDelay = `${i * 110}ms`;
      const badge = document.createElementNS(svgNS, "svg");
      badge.setAttribute("viewBox", "0 0 24 24");
      badge.setAttribute("class", "wp-dia-icon");
      badge.innerHTML = box.svg || "";
      const text = document.createElement("div");
      const title = document.createElement("b");
      title.textContent = box.titulo;
      const detail = document.createElement("p");
      detail.textContent = box.texto;
      text.append(title, detail);
      if (box.visual) {
        card.classList.add("has-visual");
        const head = document.createElement("div");
        head.className = "wp-dia-head";
        head.append(badge, text);
        card.append(renderVisual(box.visual).node, head);
      } else {
        card.append(badge, text);
      }
      return card;
    }),
  );
  if (data.midia?.length) showMedia(data.midia, data.caixas.length > 0);
  links = data.ligacoes.map(([from, to], i) => ({ from, to, delay: 200 + Math.max(index(data, from), index(data, to)) * 110 + i * 20 }));
  wire(!Object.keys(keep).length);
}

// -- cartões de mídia ---------------------------------------------------------------------

const LOCAL = "/api/ai/attachments/file?path=";
const safeUrl = (url) => {
  const text = String(url || "");
  return /^https?:\/\//i.test(text) || text.startsWith(LOCAL) ? text : "";
};

// A gravação da tela que o agente fez (computador_gravar): o vídeo e o mosaico dos quadros,
// como cartões de mídia no meio do espaço livre.
export function showRecording(rec) {
  if (!rec?.video) return;
  request += 1;
  const file = (path) => `${LOCAL}${encodeURIComponent(path)}`;
  const midia = [
    ...(rec.narrado ? [{ tipo: "gravacao", titulo: "Vídeo narrado", site: "Com narração e legenda", imagem: file(rec.mosaico), local: file(rec.narrado), som: true }] : []),
    { tipo: "gravacao", titulo: "Gravação da tela", site: `Esta máquina · ${rec.segundos} s`, imagem: file(rec.mosaico), local: file(rec.video) },
    { tipo: "imagem", titulo: "Os quadros, em ordem", site: `Mosaico de ${rec.quadros} quadros`, imagem: file(rec.mosaico) },
  ];
  const data = { titulo: "Gravação da tela", caixas: [], ligacoes: [], midia, modelo: "Esta máquina", ms: 0, midiaMs: 0 };
  stack = [{ question: "Gravação da tela", focus: "", data }];
  layer.hidden = false;
  requestAnimationFrame(() => layer.classList.add("is-on"));
  draw(stack[0]);
  pillAsk.textContent = "Gravação da tela";
  pillState.textContent = `${rec.segundos} s · ${rec.quadros} quadros`;
}

function showMedia(items, withBoxes) {
  const spots = placeMedia(items.length, withBoxes);
  items.forEach((item, i) => board.append(mediaCard(item, spots[i], i)));
}

function mediaCard(item, spot, i) {
  const card = document.createElement("article");
  card.className = "wp-dia-card wp-media";
  card.dataset.box = `m${i}`;
  card.dataset.kind = item.tipo;
  card.dataset.url = safeUrl(item.url);
  if (item.video) card.dataset.video = item.video;
  if (safeUrl(item.local)) card.dataset.local = safeUrl(item.local);
  if (item.som) card.dataset.sound = "1";
  card.dataset.image = safeUrl(item.imagem);
  card.style.left = `${spot.x}px`;
  card.style.top = `${spot.y}px`;
  card.style.width = `${spot.w}px`;
  card.style.animationDelay = `${i * 90}ms`;
  const shot = document.createElement("figure");
  shot.className = "wp-media-shot";
  const image = safeUrl(item.imagem);
  if (image) {
    const img = document.createElement("img");
    img.src = image;
    img.alt = "";
    img.loading = "eager";
    img.referrerPolicy = "no-referrer";
    img.onerror = () => shot.classList.add("is-empty");
    shot.append(img);
  } else {
    shot.classList.add("is-empty");
  }
  if (item.tipo === "video" || item.tipo === "gravacao") {
    const play = document.createElement("span");
    play.className = "wp-media-play";
    play.innerHTML = '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>';
    shot.append(play);
  }
  const meta = document.createElement("div");
  meta.className = "wp-media-meta";
  const fav = safeUrl(item.favicon);
  if (fav) {
    const icon = document.createElement("img");
    icon.src = fav;
    icon.alt = "";
    icon.referrerPolicy = "no-referrer";
    icon.onerror = () => icon.remove();
    meta.append(icon);
  }
  const site = document.createElement("span");
  site.textContent = item.tipo === "video" && item.descricao ? `${item.site} · ${item.descricao}` : item.site;
  meta.append(site);
  const title = document.createElement("b");
  title.textContent = item.titulo;
  card.append(shot, meta, title);
  if (item.tipo === "site" && item.descricao) {
    const about = document.createElement("p");
    about.textContent = item.descricao;
    card.append(about);
  }
  return card;
}

// Onde ficam: numa faixa embaixo do diagrama; sem diagrama, numa grade no meio, maiores.
function placeMedia(count, withBoxes) {
  const { left, right, top, bottom } = area();
  const width = right - left;
  if (withBoxes) {
    const w = Math.min(MEDIA.w, (width - 20 * (count - 1)) / count);
    const step = w + 20;
    const start = left + (width - step * count + 20) / 2;
    return Array.from({ length: count }, (_, i) => ({ x: start + i * step, y: bottom - MEDIA.h, w }));
  }
  const cols = Math.min(3, count);
  const rows = Math.ceil(count / cols);
  const w = Math.min(340, (width - 28 * (cols - 1)) / cols);
  const h = w * 0.5625 + 104;
  const gridH = rows * h + (rows - 1) * 28;
  const y0 = top + Math.max(0, (bottom - top - gridH) / 2);
  const x0 = left + (width - cols * w - (cols - 1) * 28) / 2;
  return Array.from({ length: count }, (_, i) => ({ x: x0 + (i % cols) * (w + 28), y: y0 + Math.floor(i / cols) * (h + 28), w }));
}

// O vídeo e a foto abrem grandes no meio do espaço livre; o site abre no navegador.
let opened = null;

function openMedia(card) {
  if (card.dataset.kind === "site") return card.dataset.url ? { url: card.dataset.url } : true;
  const again = opened === card;
  closeMedia();
  if (again) return true;
  const { left, right, top, bottom } = area();
  const moving = card.dataset.kind === "video" || card.dataset.kind === "gravacao";
  const w = Math.min(moving ? 960 : 820, (right - left) * 0.72);
  card.dataset.back = JSON.stringify({ left: card.style.left, top: card.style.top, width: card.style.width });
  card.classList.add("is-open");
  card.style.animation = "none";
  card.style.width = `${w}px`;
  card.style.left = `${left + (right - left - w) / 2}px`;
  if (card.dataset.kind === "video" && card.dataset.video) {
    const frame = document.createElement("iframe");
    frame.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(card.dataset.video)}?autoplay=1&playsinline=1&rel=0&modestbranding=1`;
    frame.allow = "autoplay; encrypted-media; picture-in-picture";
    frame.referrerPolicy = "strict-origin-when-cross-origin";
    card.querySelector(".wp-media-shot").replaceChildren(frame);
  }
  if (card.dataset.kind === "gravacao" && card.dataset.local) {
    const video = document.createElement("video");
    Object.assign(video, { src: card.dataset.local, autoplay: true, loop: !card.dataset.sound, muted: !card.dataset.sound, playsInline: true });
    card.querySelector(".wp-media-shot").replaceChildren(video);
  }
  // A altura final, sem esperar a largura terminar de crescer: a imagem (16:9 no vídeo,
  // a proporção da foto) mais as linhas de texto embaixo.
  const img = card.querySelector(".wp-media-shot img");
  const ratio = moving || !img?.naturalWidth ? 9 / 16 : img.naturalHeight / img.naturalWidth;
  const h = Math.min(w * ratio, innerHeight * 0.68) + 96;
  card.style.top = `${Math.max(top - 60, top + (bottom - top - h) / 2)}px`;
  opened = card;
  return true;
}

function openVisual(card) {
  const again = opened === card;
  closeMedia();
  if (again) return true;
  const { left, right, top, bottom } = area();
  const w = Math.min(860, (right - left) * 0.7);
  const h = Math.min(bottom - top, w * 0.62 + 90);
  card.dataset.back = JSON.stringify({ left: card.style.left, top: card.style.top, width: card.style.width, height: card.style.height });
  card.classList.add("is-open");
  card.style.animation = "none";
  card.style.width = `${w}px`;
  card.style.height = `${h}px`;
  card.style.left = `${left + (right - left - w) / 2}px`;
  card.style.top = `${top + (bottom - top - h) / 2}px`;
  if (!card.querySelector("[data-dia-deeper]")) {
    const deeper = document.createElement("button");
    deeper.type = "button";
    deeper.className = "wp-dia-deeper";
    deeper.dataset.diaDeeper = "";
    deeper.textContent = "Detalhar esta etapa";
    card.querySelector(".wp-dia-head")?.append(deeper);
  }
  opened = card;
  setTimeout(() => refit(card.querySelector(".wp-vis")), 340); // depois de crescer
  return true;
}

// O valor de um ponto do gráfico, ao passar o mouse no cartão aberto.
const tip = document.createElement("div");
tip.className = "wp-dia-tip";
tip.hidden = true;
layer.append(tip);

function showTip(x, y) {
  const target = document.elementFromPoint(x, y)?.closest?.("[data-tip]");
  if (!target || !target.closest(".wp-dia-card.is-open")) {
    tip.hidden = true;
    return;
  }
  tip.textContent = target.getAttribute("data-tip");
  tip.hidden = false;
  tip.style.transform = `translate(${x + 14}px, ${y - 30}px)`;
}

function closeMedia() {
  if (!opened) return;
  const card = opened;
  opened = null;
  tip.hidden = true;
  card.classList.remove("is-open");
  card.querySelector("[data-dia-deeper]")?.remove();
  if (!card.dataset.kind) {
    card.style.height = "";
    setTimeout(() => refit(card.querySelector(".wp-vis")), 340);
  }
  Object.assign(card.style, JSON.parse(card.dataset.back || "{}"));
  if (card.dataset.kind === "video" || card.dataset.kind === "gravacao") {
    const shot = card.querySelector(".wp-media-shot");
    const img = document.createElement("img");
    img.src = card.dataset.kind === "gravacao" ? card.dataset.image : `https://i.ytimg.com/vi/${encodeURIComponent(card.dataset.video)}/hqdefault.jpg`;
    img.alt = "";
    const play = document.createElement("span");
    play.className = "wp-media-play";
    play.innerHTML = '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>';
    shot.replaceChildren(img, play);
  }
  wire();
}

// A área livre: sem a pílula em cima, sem o trilho dos widgets à direita.
function area() {
  const W = innerWidth;
  const H = innerHeight;
  let right = W * 0.95;
  for (const r of avoid()) {
    if (r.left > W / 2) right = Math.min(right, r.left - 28);
  }
  return { left: W * 0.05, right, top: 120, bottom: H - 90 };
}

const index = (data, id) => data.caixas.findIndex((b) => b.id === id);

// Onde cada cartão fica: a área livre (sem a pílula, sem o dock) e o desenho em linha ou em U.
function place(count, media = false, rich = false) {
  const free = area();
  const { left, right } = free;
  const top = 150;
  const bottom = free.bottom - 20 - (media ? MEDIA.h + 40 : 0); // a faixa da mídia embaixo
  const width = right - left;
  if (rich) {
    // Com visuais os cartões são maiores: uma grade de até 4 colunas, centrada na área.
    const cols = Math.min(4, count, Math.max(1, Math.floor((width + 40) / (VISUAL.w + 40))));
    const rows = Math.ceil(count / cols);
    const gapY = Math.max(28, Math.min(60, (bottom - top - rows * VISUAL.h) / Math.max(1, rows - 1)));
    const height = rows * VISUAL.h + (rows - 1) * gapY;
    const y0 = top + Math.max(0, (bottom - top - height) / 2);
    return Array.from({ length: count }, (_, i) => {
      const row = Math.floor(i / cols);
      const inRow = Math.min(cols, count - row * cols);
      const x0 = left + (width - inRow * VISUAL.w - (inRow - 1) * 40) / 2;
      return { x: x0 + (i % cols) * (VISUAL.w + 40), y: y0 + row * (VISUAL.h + gapY) };
    });
  }
  if (count <= 4) {
    const step = Math.min(CARD.w + 90, width / count);
    const start = left + (width - step * (count - 1) - CARD.w) / 2;
    return Array.from({ length: count }, (_, i) => ({ x: start + i * step, y: (top + bottom) / 2 - CARD.h / 2 - 40 }));
  }
  const down = Math.ceil(count / 2);
  const up = count - down;
  const rows = Math.max(down, up);
  const gapY = Math.min(CARD.h + 70, (bottom - top - CARD.h) / Math.max(1, rows - 1));
  const height = gapY * (rows - 1) + CARD.h;
  const y0 = top + (bottom - top - height) / 2;
  const colL = left + width * 0.24 - CARD.w / 2;
  const colR = left + width * 0.76 - CARD.w / 2;
  const spots = [];
  for (let i = 0; i < down; i++) spots.push({ x: colL, y: y0 + i * gapY });
  for (let i = 0; i < up; i++) spots.push({ x: colR, y: y0 + (rows - 1 - i) * gapY });
  return spots;
}

// As setas: da borda de um cartão à borda do outro, ao longo da linha entre os centros.
function edge(box, toward) {
  const cx = box.left + box.width / 2;
  const cy = box.top + box.height / 2;
  const dx = toward.x - cx;
  const dy = toward.y - cy;
  const scale = 1 / Math.max(Math.abs(dx) / (box.width / 2 + 6), Math.abs(dy) / (box.height / 2 + 6), 1e-6);
  return { x: cx + dx * scale, y: cy + dy * scale };
}

function wire(animate = false) {
  const cards = Object.fromEntries([...board.children].map((c) => [c.dataset.box, c]));
  wires.replaceChildren(
    ...links
      .filter((l) => cards[l.from] && cards[l.to])
      .map((l) => {
        const a = cards[l.from].getBoundingClientRect();
        const b = cards[l.to].getBoundingClientRect();
        const ca = { x: a.left + a.width / 2, y: a.top + a.height / 2 };
        const cb = { x: b.left + b.width / 2, y: b.top + b.height / 2 };
        const p = edge(a, cb);
        const q = edge(b, ca);
        const line = document.createElementNS(svgNS, "line");
        line.setAttribute("x1", p.x);
        line.setAttribute("y1", p.y);
        line.setAttribute("x2", q.x);
        line.setAttribute("y2", q.y);
        line.setAttribute("marker-end", "url(#wp-dia-arrow)");
        if (animate) {
          const length = Math.hypot(q.x - p.x, q.y - p.y);
          line.style.strokeDasharray = `${length}`;
          line.style.strokeDashoffset = `${length}`;
          line.style.animationDelay = `${l.delay}ms`;
          line.classList.add("is-drawing");
        }
        return line;
      }),
  );
}

// -- o mouse (coordenadas em px da tela, vindas do wallpaper.js) ------------------------

export function hit(x, y) {
  if (layer.hidden) return null;
  const el = document.elementFromPoint(x, y);
  return el?.closest("[data-diagram-pill] button, [data-dia-deeper], .wp-dia-card") || null;
}

export function down(x, y) {
  const el = hit(x, y);
  if (!el) return false;
  const scene = el.matches(".wp-dia-card.is-open") && document.elementFromPoint(x, y)?.closest(".wp-vis-cena3d");
  if (scene) {
    drag = { scene, x, y }; // no cartão aberto, arrastar a cena gira o 3D
    return true;
  }
  if (el.matches(".wp-dia-card")) {
    const box = el.getBoundingClientRect();
    drag = { card: el, dx: x - box.left, dy: y - box.top, x0: x, y0: y, moved: false, last: { x, y, t: performance.now() }, v: { x: 0, y: 0 } };
    el.classList.add("is-held");
  } else {
    drag = { button: el };
  }
  return true;
}

export function move(x, y) {
  if (!drag) {
    const el = hit(x, y);
    board.querySelectorAll(".is-hover").forEach((c) => c !== el && c.classList.remove("is-hover"));
    if (el?.matches(".wp-dia-card")) el.classList.add("is-hover");
    if (opened) showTip(x, y);
    return Boolean(el);
  }
  if (drag.scene) {
    spin(drag.scene, x - drag.x, y - drag.y);
    drag.x = x;
    drag.y = y;
    return true;
  }
  if (!drag.card) return true;
  const now = performance.now();
  const dt = Math.max(1, now - drag.last.t);
  drag.v = { x: (x - drag.last.x) / dt, y: (y - drag.last.y) / dt };
  drag.last = { x, y, t: now };
  if (Math.hypot(x - drag.x0, y - drag.y0) > 5) drag.moved = true;
  if (drag.moved) {
    drag.card.style.animation = "none";
    drag.card.style.left = `${x - drag.dx}px`;
    drag.card.style.top = `${y - drag.dy}px`;
    wire();
  }
  return true;
}

export function up(x, y) {
  const was = drag;
  drag = null;
  if (!was) return false;
  if (was.scene) return true;
  if (was.button?.matches("[data-dia-deeper]")) {
    const card = was.button.closest(".wp-dia-card");
    if (isBoard()) {
      tell("detalhou", card); // na mesa, quem detalha é o agente
      return true;
    }
    closeMedia();
    load({ question: stack.at(-1).question, focus: card.dataset.title });
    return true;
  }
  if (was.button) {
    if (was.button.matches("[data-diagram-close]")) clear();
    else if (was.button.matches("[data-diagram-back]") && stack.length > 1) {
      stack.pop();
      request += 1;
      draw(stack.at(-1));
    }
    return true;
  }
  const card = was.card;
  card.classList.remove("is-held");
  if (!was.moved) {
    if (card.dataset.kind) return openMedia(card);
    if (card.classList.contains("has-visual")) {
      if (opened !== card) tell("abriu", card);
      return openVisual(card);
    }
    if (isBoard()) {
      tell("abriu", card);
      return openVisual(card);
    }
    closeMedia();
    const current = stack.at(-1);
    load({ question: current.question, focus: card.dataset.title });
    return true;
  }
  const speed = Math.hypot(was.v.x, was.v.y);
  const nearEdge = x < EDGE || y < EDGE || x > innerWidth - EDGE || y > innerHeight - EDGE;
  if (speed > THROW_SPEED || nearEdge) {
    // Jogado fora: segue na direção do gesto, some, e as setas dele saem junto.
    const dir = speed > 0.01 ? { x: was.v.x / speed, y: was.v.y / speed } : { x: 0, y: -1 };
    card.style.transition = "transform 320ms cubic-bezier(0.3, 0.6, 0.4, 1), opacity 320ms";
    card.style.transform = `translate(${dir.x * 420}px, ${dir.y * 420}px) rotate(${dir.x * 14}deg)`;
    card.style.opacity = "0";
    const id = card.dataset.box;
    tell("descartou", card);
    if (opened === card) opened = null;
    links = links.filter((l) => l.from !== id && l.to !== id);
    setTimeout(() => {
      card.remove();
      wire();
      if (!board.children.length) clear();
    }, 330);
  }
  return true;
}

window.addEventListener("resize", () => {
  if (stack.length) draw(stack.at(-1));
});
