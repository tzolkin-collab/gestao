// O widget de sessão do Atom e o quadro livre, no wallpaper (services/atom_desk.py).
//
// O widget mostra em que conversa a voz está e em que projeto, deixa escolher onde o
// próximo pedido falado entra (outra conversa, ou uma nova), passar a conversa para outro
// projeto e reabrir o que o agente desenhou ou gerou nela. O quadro é a página que o agente
// escreve com painel_desenhar: abre grande, numa moldura isolada, e o mouse que o wallpaper
// recebe é repassado para dentro dela (a janela do wallpaper não recebe clique de verdade).

import "./quadro-video.js";

const widget = document.querySelector('[data-widget-panel="sessao"]');
const label = widget.querySelector("[data-session-label]");
const title = widget.querySelector("[data-session-title]");
const project = widget.querySelector("[data-session-project]");
const body = widget.querySelector("[data-session-body]");
const stages = document.querySelector("[data-stages]");
const stageTemplate = document.querySelector("[data-stage-template]");

let data = { atual: "", escolhida: null, alvo: "", sessoes: [], projetos: [], quadros: [], aberto: null, apps: [] };
let moving = false; // a lista de projetos no lugar das conversas
let key = "";
let wake = () => {};

const target = () => data.alvo || "";
const post = (path, payload) =>
  fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload || {}) })
    .then(refresh)
    .catch(() => {});

function when(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date().toDateString() === date.toDateString();
  return today
    ? date.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
}

function row(tag, attrs, parts) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
  for (const [cls, text] of parts) {
    const span = document.createElement("span");
    span.className = cls;
    span.textContent = text;
    el.append(span);
  }
  return el;
}

function section(label, items) {
  const box = document.createElement("div");
  box.className = "wp-session-section";
  const head = document.createElement("h3");
  head.textContent = label;
  const list = document.createElement("ul");
  list.append(...items);
  box.append(head, list);
  return box;
}

function render() {
  const now = data.sessoes.find((s) => s.id === target());
  const fresh = data.escolhida === "";
  title.textContent = fresh ? "Conversa nova no próximo pedido" : now?.titulo || "Nenhuma conversa ainda";
  project.textContent = fresh ? "Geral" : now?.projeto_nome || "Geral";
  // Três estados, ditos por extenso: onde a voz está, onde o próximo pedido entra (você
  // escolheu) ou só a última conversa (a voz ainda não falou desde que o app abriu).
  const picked = data.escolhida !== null && data.escolhida !== data.atual;
  const live = !picked && Boolean(data.atual);
  label.textContent = picked ? "Próximo pedido entra em" : live ? `${document.documentElement.dataset.assistant} está em` : "Última conversa falada";
  widget.classList.toggle("is-picked", picked);
  widget.classList.toggle("is-live", live);
  const parts = [];
  if (moving && now) {
    const options = [{ id: "", nome: "Geral" }, ...data.projetos].map((p) => {
      const li = row("li", { "data-session-to": p.id }, [["wp-session-name", p.nome]]);
      li.classList.toggle("is-current", p.id === (now.projeto || ""));
      return li;
    });
    parts.push(section("Passar esta conversa para", options));
  } else {
    if (data.quadros.length) {
      const boards = data.quadros.slice(0, 6).map((q) => {
        const li = row("li", { "data-board": q.id, class: "wp-session-file" }, [
          ["wp-session-kind", q.tipo === "quadro" ? "HTML" : String(q.ext).toUpperCase()],
          ["wp-session-name", q.titulo],
          ["wp-session-meta", `${q.tipo === "quadro" ? "Quadro" : "Documento"}${q.versoes > 1 ? ` · ${q.versoes} versões` : ""} · ${when(q.quando)}`],
        ]);
        li.classList.toggle("is-board", q.tipo === "quadro");
        li.classList.toggle("is-open", data.aberto?.id === q.id || (data.apps || []).some((a) => a.id === q.id && a.chat === target()));
        return li;
      });
      parts.push(section("Desenhado nesta conversa", boards));
    }
    const chats = data.sessoes.map((s) => {
      const li = row("li", { "data-session-pick": s.id }, [
        ["wp-session-name", s.titulo || "Sem título"],
        ["wp-session-meta", `${s.projeto_nome} · ${when(s.quando)}`],
      ]);
      li.classList.toggle("is-current", s.id === target());
      return li;
    });
    parts.push(section("Conversas faladas", chats));
  }
  body.replaceChildren(...parts);
}

// -- As janelas dos quadros ------------------------------------------------------------
// Cada quadro aberto é uma janela no fundo: o que está aberto agora e os que ele fixou na
// tela como apps (esses voltam sozinhos quando o app reinicia). A posição e o tamanho são
// frações da tela, guardados no servidor.

const wins = new Map(); // "conversa/id" -> janela
let top = 1;

function defaultBox() {
  const free = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--wp-free")) || 0;
  const w = Math.min(1240, innerWidth - free - 96);
  return { x: (innerWidth - free - w) / 2 / innerWidth, y: 0.06, w: w / innerWidth, h: (innerHeight * 0.94 - 150) / innerHeight };
}

// Abaixo desta largura a página não se reorganiza: encolhe inteira, como uma miniatura.
// É o que deixa um quadro grande virar um app pequeno na tela sem cortar nada.
const FULL_WIDTH = 960;

function place(win) {
  const { x, y, w, h } = win.box;
  Object.assign(win.el.style, { left: `${x * innerWidth}px`, top: `${y * innerHeight}px`, width: `${w * innerWidth}px`, height: `${h * innerHeight}px` });
  const view = win.view.getBoundingClientRect();
  win.scale = Math.min(1, view.width / FULL_WIDTH) || 1;
  Object.assign(win.frame.style, { width: `${view.width / win.scale}px`, height: `${view.height / win.scale}px`, transform: win.scale < 1 ? `scale(${win.scale})` : "" });
}

function create(id, item) {
  const el = stageTemplate.content.firstElementChild.cloneNode(true);
  const win = { key: id, chat: item.chat, id: item.id, el, frame: el.querySelector("[data-stage-frame]"), view: el.querySelector("[data-stage-view]"), scale: 1, title: el.querySelector("[data-stage-title]"), box: null, pinned: false, held: false };
  el.style.zIndex = String(++top);
  stages.append(el);
  wins.set(id, win);
  wake();
  // Só depois de a página carregar ela ouve as partes que o agente acrescenta ao vivo.
  win.frame.addEventListener("load", () => {
    win.loaded = true;
    win.parts = 0;
    win.caught = !(win.wanted > 0);
    syncParts(win, win.wanted || 0);
  });
  // A página entra como srcdoc: uma moldura isolada apontada para um endereço fica em
  // branco (o navegador a põe em outro processo); com o texto na mão, ela desenha.
  fetch(`/api/atom/quadro/${encodeURIComponent(item.chat)}/${encodeURIComponent(item.id)}`)
    .then((response) => (response.ok ? response.text() : ""))
    .then((html) => {
      win.frame.srcdoc = html || "<p style='color:#aaa;font:14px sans-serif;padding:24px'>Não consegui abrir este quadro.</p>";
    })
    .catch(() => {});
  return win;
}

// O agente está desenhando: a janela aberta busca as partes que ainda não mostrou e as
// entrega à página, que as encaixa animadas (quadro_runtime.js), sem recarregar.
function syncParts(win, total) {
  win.wanted = total;
  if (!win.loaded || win.fetching || total <= win.parts) return;
  win.fetching = true;
  fetch(`/api/atom/quadro/partes/${encodeURIComponent(win.chat)}/${encodeURIComponent(win.id)}?desde=${win.parts}`, { cache: "no-store" })
    .then((response) => (response.ok ? response.json() : { partes: [] }))
    .then(({ partes }) => {
      if (!partes.length) return;
      win.frame.contentWindow?.postMessage({ gestao: "partes", itens: partes }, "*");
      win.parts = partes.at(-1).n + 1;
      // A primeira busca depois de abrir só confere o que já veio na página.
      const live = win.caught;
      win.caught = true;
      if (!live) return;
      win.el.classList.add("is-drawing");
      clearTimeout(win.drawing);
      win.drawing = setTimeout(() => win.el.classList.remove("is-drawing"), 9000);
      wake();
    })
    .catch(() => {})
    .finally(() => {
      win.fetching = false;
      win.caught = true;
      if (win.wanted > win.parts) setTimeout(() => syncParts(win, win.wanted), 400);
    });
}

const boxOf = (item) => (["x", "y", "w", "h"].every((k) => typeof item[k] === "number") ? { x: item.x, y: item.y, w: item.w, h: item.h } : null);

function syncStage() {
  const want = new Map();
  for (const app of data.apps || []) want.set(`${app.chat}/${app.id}`, { ...app, pinned: true });
  const open = data.aberto;
  if (open && !want.has(`${open.chat}/${open.id}`)) want.set(`${open.chat}/${open.id}`, { ...open, pinned: false });
  for (const [id, win] of wins) {
    if (want.has(id)) continue;
    if (drag?.win === win) drag = null;
    if (capture === win) capture = null;
    if (inFrame === win) inFrame = null;
    win.el.remove();
    wins.delete(id);
  }
  for (const [id, item] of want) {
    const win = wins.get(id) ?? create(id, item);
    win.pinned = item.pinned;
    win.el.classList.toggle("is-app", item.pinned);
    win.title.textContent = item.titulo;
    syncParts(win, item.partes || 0);
    // As versões do quadro: "2/3" e as setas, só quando há mais de uma.
    const ids = item.versoes || [item.id];
    const at = ids.indexOf(item.id);
    win.versions = { ids, at };
    win.el.querySelector("[data-stage-versions]").hidden = ids.length < 2;
    win.el.querySelector("[data-stage-count]").textContent = `${at + 1}/${ids.length}`;
    win.el.querySelector("[data-stage-prev]").classList.toggle("is-off", at <= 0);
    win.el.querySelector("[data-stage-next]").classList.toggle("is-off", at >= ids.length - 1);
    if (drag?.win === win) continue;
    win.box = boxOf(item) ?? win.box ?? defaultBox();
    place(win);
  }
}

addEventListener("resize", () => wins.forEach(place));

export async function refresh() {
  if (document.hidden) return;
  try {
    const response = await fetch("/api/atom/sessao", { cache: "no-store" });
    if (!response.ok) return;
    const text = await response.text();
    if (text === key) return;
    key = text;
    data = JSON.parse(text);
    if (!data.sessoes.some((s) => s.id === target())) moving = false;
    render();
    syncStage();
  } catch {
    // o app reiniciando: tenta de novo na próxima volta
  }
}

// O mapa de notas que o fundo mostra com o agente parado: o do projeto da conversa
// selecionada (a que você escolheu, ou a em que a voz está). Sem seleção, com "Nova" ou
// com a conversa em Geral, "" — o mapa inteiro.
// Para o HUD: quantos quadros estão fixados na tela e se há um aberto.
export const windows = () => ({ apps: (data.apps || []).length, open: Boolean(data.aberto) });

export function mapFolder() {
  const selected = data.escolhida !== null ? data.escolhida : data.atual;
  const pasta = selected ? data.sessoes.find((s) => s.id === selected)?.pasta : "";
  return pasta ? `Projetos/${pasta}` : "";
}

// Escolher uma conversa ou trocar o projeto dela mostra o grafo por um tempo, mesmo com o
// agente parado: é assim que se vê o mapa do projeto selecionado.
let peekUntil = 0;
const peek = () => (peekUntil = performance.now() + 20000);
export const peeking = () => performance.now() < peekUntil;

export function start(onShow) {
  wake = onShow;
  refresh();
  setInterval(refresh, 2000);
}

// Um clique no widget. Devolve undefined quando o clique não é dele; senão, o que o
// wallpaper deve pedir ao app (abrir a conversa no gestão) ou null.
export function click(el) {
  if (!el?.closest('[data-widget-panel="sessao"]')) return undefined;
  if (el.closest("[data-session-open]")) return target() ? { open: `/ia#${target()}` } : null;
  // Clicar de novo no que já está escolhido desfaz a escolha (e o grafo volta ao inteiro).
  if (el.closest("[data-session-new]")) {
    moving = false;
    return peek(), post("/api/atom/sessao", { chat: data.escolhida === "" ? null : "" }), null;
  }
  if (el.closest("[data-session-move]")) {
    if (data.sessoes.some((s) => s.id === target())) moving = !moving;
    return render(), null;
  }
  const to = el.closest("[data-session-to]");
  if (to) {
    moving = false;
    return peek(), post("/api/atom/sessao/projeto", { chat: target(), projeto: to.dataset.sessionTo }), null;
  }
  const pick = el.closest("[data-session-pick]");
  if (pick) {
    const id = pick.dataset.sessionPick;
    return peek(), post("/api/atom/sessao", { chat: data.escolhida === id ? null : id }), null;
  }
  const board = el.closest("[data-board]");
  if (board) return post("/api/atom/quadro/abrir", { chat: target(), id: board.dataset.board }), null;
  return null;
}

// -- O mouse nas janelas -----------------------------------------------------------------
// A janela do wallpaper não recebe clique de verdade: o que chega é repassado. Na barra,
// arrasta a janela; no canto, muda o tamanho; nos botões, fixa, abre no navegador ou
// fecha; dentro da página, o mouse vai para ela.

let drag = null; // { win, size, x, y, box }
let capture = null; // a janela cuja página segura o mouse (apertou dentro dela)
let inFrame = null; // a janela cuja página está sob o cursor
let pressed = null; // o botão da barra apertado
let lit = null; // o que está aceso na barra

const inside = (box, x, y) => x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;

function hit(x, y) {
  const order = [...wins.values()].sort((a, b) => Number(b.el.style.zIndex) - Number(a.el.style.zIndex));
  for (const win of order) {
    if (!inside(win.el.getBoundingClientRect(), x, y)) continue;
    if (inside(win.el.querySelector("[data-stage-grip]").getBoundingClientRect(), x, y)) return { win, part: "grip" };
    return { win, part: inside(win.view.getBoundingClientRect(), x, y) ? "frame" : "head" };
  }
  return null;
}

function tell(win, kind, x = -1, y = -1, delta = 0) {
  const box = win.view.getBoundingClientRect();
  const at = { x: (x - box.left) / win.scale, y: (y - box.top) / win.scale };
  win.frame.contentWindow?.postMessage({ gestao: "pointer", kind, ...at, down: win.held, delta }, "*");
}

function light(el) {
  if (lit === el) return;
  lit?.classList.remove("is-hover");
  el?.classList.add("is-hover");
  lit = el;
}

function leaveFrame() {
  if (!inFrame) return;
  inFrame.held = false;
  tell(inFrame, "leave");
  inFrame = null;
}

function dragTo(x, y) {
  const { win, size, box } = drag;
  const dx = (x - drag.x) / innerWidth;
  const dy = (y - drag.y) / innerHeight;
  if (size) {
    win.box = { ...box, w: Math.min(1, Math.max(280 / innerWidth, box.w + dx)), h: Math.min(1, Math.max(200 / innerHeight, box.h + dy)) };
  } else {
    // A barra nunca sai da tela: dá para pegar a janela de volta.
    const nx = Math.min(1 - 80 / innerWidth, Math.max(80 / innerWidth - box.w, box.x + dx));
    const ny = Math.min(1 - 44 / innerHeight, Math.max(0, box.y + dy));
    win.box = { ...box, x: nx, y: ny };
  }
  place(win);
}

function act(win, button) {
  const where = { chat: win.chat, id: win.id, ...win.box };
  if (button.matches("[data-stage-close]")) return post(win.pinned ? "/api/atom/quadro/soltar" : "/api/atom/quadro/fechar", where), null;
  // O alfinete fixa a janela na tela como app; apertado de novo, ela volta a ser só o
  // quadro aberto (e some quando outro abrir).
  if (button.matches("[data-stage-pin]")) return post(win.pinned ? "/api/atom/quadro/soltar" : "/api/atom/quadro/fixar", { ...where, abrir: true }), null;
  if (button.matches("[data-stage-prev], [data-stage-next]")) {
    const para = win.versions.ids[win.versions.at + (button.matches("[data-stage-prev]") ? -1 : 1)];
    if (para) post("/api/atom/quadro/versao", { chat: win.chat, id: win.id, para });
    return null;
  }
  if (button.matches("[data-stage-browser]")) return { url: `${location.origin}/api/atom/quadro/${win.chat}/${win.id}` };
  return null;
}

// Um evento do mouse. Devolve undefined quando não é de nenhuma janela; senão, o que o
// wallpaper deve pedir ao app (abrir no navegador) ou null.
export function stageEvent(event, x, y) {
  const type = event.type;
  if (drag) {
    if (type === "move") dragTo(x, y);
    if (type === "up") {
      const { win } = drag;
      win.el.classList.remove("is-dragging");
      drag = null;
      post("/api/atom/quadro/mover", { chat: win.chat, id: win.id, ...win.box });
    }
    return null;
  }
  if (capture) {
    const win = capture;
    if (type === "up") {
      tell(win, "up", x, y);
      win.held = false;
      capture = null;
    } else tell(win, type, x, y, event.delta || 0);
    return null;
  }
  const found = hit(x, y);
  if (!found) {
    leaveFrame();
    light(null);
    pressed = null;
    return undefined;
  }
  const { win, part } = found;
  if (type === "down") win.el.style.zIndex = String(++top);
  if (part === "frame") {
    if (inFrame !== win) leaveFrame();
    inFrame = win;
    light(null);
    if (type === "down") {
      win.held = true;
      capture = win;
    }
    tell(win, type, x, y, event.delta || 0);
    return null;
  }
  leaveFrame();
  const button = document.elementFromPoint(x, y)?.closest?.("button") ?? null;
  if (type === "move") light(button ?? (part === "grip" ? win.el.querySelector("[data-stage-grip]") : null));
  else if (type === "down") {
    if (button) pressed = button;
    else {
      drag = { win, size: part === "grip", x, y, box: { ...win.box } };
      win.el.classList.add("is-dragging");
    }
  } else if (type === "up") {
    const was = pressed;
    pressed = null;
    if (was && was === button) return act(win, button);
  }
  return null;
}
