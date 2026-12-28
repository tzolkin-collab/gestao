// Arranjo do painel da sessão: o painel fica à direita, à esquerda ou embaixo, e pode se
// dividir em duas áreas, cada uma com as suas abas. Arrastar uma aba muda a área dela;
// o mesmo se faz pelo menu de arranjo (para teclado). Tudo fica guardado no navegador.

import { element } from "./core.js";

const KEY = "ai-dock";
const NAMES = ["env", "notes", "tasks", "calendar", "files", "changes", "terminal", "browser", "pc"];
const DEFAULT = { side: "right", split: null, b: [], ratio: 0.5, active: { a: "env", b: null } };
const q = (selector) => document.querySelector(selector);

let panel = null;
let groups = {}; // a e b: { box, tabs }
let state = structuredClone(DEFAULT);
let show = () => {}; // showPane, de ai-work.js (registrado no mount para não importar em círculo)
let menu = null;

function read() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || "{}");
    const b = (saved.b || []).filter((name) => NAMES.includes(name));
    const split = ["row", "col"].includes(saved.split) && b.length && b.length < NAMES.length ? saved.split : null;
    return {
      side: ["right", "left", "bottom"].includes(saved.side) ? saved.side : "right",
      split,
      b: split ? b : [],
      ratio: Math.min(0.8, Math.max(0.2, Number(saved.ratio) || 0.5)),
      active: { a: saved.active?.a ?? "env", b: saved.active?.b ?? null },
    };
  } catch {
    return structuredClone(DEFAULT);
  }
}

const save = () => localStorage.setItem(KEY, JSON.stringify(state));

// -- quem está onde -----------------------------------------------------------------

export const groupOf = (name) => (state.b.includes(name) ? "b" : "a");
export const peers = (name) => NAMES.filter((other) => groupOf(other) === groupOf(name));
export const visible = () => [state.active.a, state.split ? state.active.b : null].filter(Boolean);
export const docked = () => Boolean(panel);

// ai-work.js avisa qual aba ficou à mostra; aqui só se anota.
export function shown(name) {
  state.active[groupOf(name)] = name;
  save();
}

// -- desenho ------------------------------------------------------------------------

function layout() {
  const wide = innerWidth > measures.WIDE;
  const side = wide ? state.side : "right";
  document.body.dataset.dock = side;
  const home = side === "bottom" ? q(".shell") : document.body;
  if (panel.parentElement !== home) home.append(panel);

  panel.dataset.split = state.split || "";
  groups.b.box.hidden = !state.split;
  panel.querySelector(".dock-divider").hidden = !state.split;
  groups.a.box.style.flexGrow = state.split ? String(state.ratio) : "1";
  groups.b.box.style.flexGrow = String(1 - state.ratio);

  for (const name of NAMES) {
    const group = groups[groupOf(name)];
    const tab = panel.querySelector(`[data-work-tab="${name}"]`);
    const pane = panel.querySelector(`[data-work-pane="${name}"]`);
    if (tab.parentElement !== group.tabs) group.tabs.insertBefore(tab, group.tabs.querySelector("[data-dock-menu]"));
    if (pane.parentElement !== group.box) group.box.append(pane);
  }
  // As abas voltam à ordem de sempre dentro de cada área.
  for (const key of ["a", "b"]) {
    const anchor = groups[key].tabs.querySelector("[data-dock-menu]");
    for (const name of NAMES) if (groupOf(name) === key) groups[key].tabs.insertBefore(panel.querySelector(`[data-work-tab="${name}"]`), anchor);
  }
  for (const key of ["a", "b"]) {
    const mine = NAMES.filter((name) => groupOf(name) === key);
    if (!mine.length) continue;
    if (!mine.includes(state.active[key])) state.active[key] = mine[0];
    show(state.active[key]);
  }
  save();
}

// Leva uma aba para uma área. `split` diz como dividir se ainda não está dividido.
export function move(name, target, split = state.split || (state.side === "bottom" ? "row" : "col")) {
  if (!NAMES.includes(name)) return;
  let b = state.b.filter((other) => other !== name);
  if (target === "b") b.push(name);
  if (b.length === NAMES.length) b = b.filter((other) => other !== name); // a área A nunca fica vazia
  state.b = b;
  state.split = b.length ? split : null;
  if (!b.length) state.active.b = null;
  state.active[b.includes(name) ? "b" : "a"] = name; // a aba movida fica à mostra onde caiu
  layout();
}

export function reset() {
  state = structuredClone(DEFAULT);
  for (const key of ["ui-panel-width-ai", "ui-panel-width-ai-work"]) localStorage.removeItem(key);
  measures.height.reset();
  layout();
  measures.apply();
}

function setSide(side) {
  state.side = side;
  layout();
}

// -- alças: tamanho do painel e divisão entre as áreas ------------------------------------

function drag(handle, onMove, onEnd) {
  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add("resizing");
    const move = (e) => onMove(e);
    const up = () => {
      handle.removeEventListener("pointermove", move);
      document.body.classList.remove("resizing");
      onEnd?.();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up, { once: true });
    handle.addEventListener("pointercancel", up, { once: true });
  });
}

// As medidas do painel são de layout.js (window.tzLayout): aqui só se diz para onde a
// alça foi.
const measures = window.tzLayout;
let dragged = null; // a medida do arrasto em andamento, guardada ao soltar

function resizePanel(event) {
  const box = panel.getBoundingClientRect();
  if (state.side === "bottom") {
    dragged = measures.height.set(box.bottom - event.clientY);
    return;
  }
  dragged = measures.set("panel", state.side === "left" ? event.clientX - box.left : box.right - event.clientX);
}

function savePanelSize() {
  if (dragged === null) return;
  if (state.side === "bottom") measures.height.save(dragged);
  else measures.save("panel", dragged);
  dragged = null;
}

function resizeSplit(event) {
  const box = panel.getBoundingClientRect();
  const part = state.split === "row" ? (event.clientX - box.left) / box.width : (event.clientY - box.top) / box.height;
  state.ratio = Math.min(0.8, Math.max(0.2, part));
  groups.a.box.style.flexGrow = String(state.ratio);
  groups.b.box.style.flexGrow = String(1 - state.ratio);
}

// -- arrastar abas -------------------------------------------------------------------

let dragging = null;

// Onde a aba cairia: numa das duas áreas, ou (sem divisão) na metade de baixo ou da direita.
function dropTarget(event) {
  const box = panel.getBoundingClientRect();
  const x = (event.clientX - box.left) / box.width;
  const y = (event.clientY - box.top) / box.height;
  if (x < 0 || x > 1 || y < 0 || y > 1) return null;
  if (state.split) {
    const first = state.split === "row" ? x < state.ratio : y < state.ratio;
    return { group: first ? "a" : "b", split: state.split };
  }
  if (x > 0.6 && x >= y) return { group: "b", split: "row" };
  if (y > 0.6) return { group: "b", split: "col" };
  return { group: "a", split: null };
}

function paintDrop(target) {
  const mark = panel.querySelector(".dock-drop");
  mark.hidden = !target;
  if (!target) return;
  const half = (first, split) => {
    const share = state.split ? (first ? state.ratio : 1 - state.ratio) : first ? 1 : 0.5;
    const start = state.split ? (first ? 0 : state.ratio) : first ? 0 : 0.5;
    return split === "row" ? { left: start, top: 0, width: share, height: 1 } : { left: 0, top: start, width: 1, height: share };
  };
  const area = !state.split && target.group === "a" ? { left: 0, top: 0, width: 1, height: 1 } : half(target.group === "a", target.split);
  for (const [prop, value] of Object.entries(area)) mark.style[prop] = `${value * 100}%`;
}

function wireDrag() {
  panel.addEventListener("dragstart", (event) => {
    const tab = event.target.closest?.("[data-work-tab]");
    if (!tab) return;
    dragging = tab.dataset.workTab;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", dragging);
    panel.classList.add("dock-dragging");
  });
  panel.addEventListener("dragover", (event) => {
    if (!dragging) return;
    event.preventDefault();
    paintDrop(dropTarget(event));
  });
  panel.addEventListener("drop", (event) => {
    if (!dragging) return;
    event.preventDefault();
    const target = dropTarget(event);
    if (target) move(dragging, target.group, target.split || undefined);
  });
  const end = () => {
    dragging = null;
    panel.classList.remove("dock-dragging");
    paintDrop(null);
  };
  panel.addEventListener("dragend", end);
  panel.addEventListener("drop", end);
}

// -- menu de arranjo ------------------------------------------------------------------

function openMenu(button) {
  closeMenu();
  const group = button.closest("[data-dock-group]").dataset.dockGroup;
  const name = state.active[group];
  const label = panel.querySelector(`[data-work-tab="${name}"] span`)?.textContent ?? "aba";
  const items = [];
  const alone = peers(name).length === 1;
  if (!state.split && !alone) {
    items.push([`Dividir: ${label} embaixo`, () => move(name, "b", "col")]);
    items.push([`Dividir: ${label} ao lado`, () => move(name, "b", "row")]);
  }
  if (state.split) {
    if (!(group === "a" && alone)) items.push([`Mover ${label} para a outra área`, () => move(name, group === "a" ? "b" : "a")]);
    items.push([state.split === "row" ? "Empilhar as áreas" : "Pôr as áreas lado a lado", () => ((state.split = state.split === "row" ? "col" : "row"), layout())]);
    items.push(["Juntar as áreas", () => ((state.b = []), (state.split = null), layout())]);
  }
  items.push(null);
  for (const [side, text] of [["right", "Painel à direita"], ["left", "Painel à esquerda"], ["bottom", "Painel embaixo"]]) {
    items.push([`${state.side === side ? "✓ " : ""}${text}`, () => setSide(side)]);
  }
  items.push(null, ["Voltar ao arranjo padrão", reset]);

  menu = element("div", "menu dock-menu");
  menu.setAttribute("role", "menu");
  for (const item of items) {
    if (!item) {
      menu.append(element("hr", "dock-menu-line"));
      continue;
    }
    const row = element("button", "menu-item", item[0]);
    row.type = "button";
    row.setAttribute("role", "menuitem");
    row.addEventListener("click", () => {
      closeMenu();
      item[1]();
    });
    menu.append(row);
  }
  document.body.append(menu);
  const at = button.getBoundingClientRect();
  menu.style.top = `${Math.min(at.bottom + 4, innerHeight - menu.offsetHeight - 8)}px`;
  menu.style.left = `${Math.max(8, Math.min(at.right - menu.offsetWidth, innerWidth - menu.offsetWidth - 8))}px`;
  menu.querySelector("button")?.focus();
}

function closeMenu() {
  menu?.remove();
  menu = null;
}

// -- montagem ------------------------------------------------------------------------

export function mount(showPane) {
  const tabs = q(".ai-panel .work-tabs");
  if (!tabs) return false;
  panel = tabs.closest(".ai-panel");
  show = showPane;
  state = read();

  const box = (key, bar) => {
    const group = element("div", "dock-group");
    group.dataset.dockGroup = key;
    group.append(bar);
    return { box: group, tabs: bar };
  };
  const second = element("div", "work-tabs");
  second.setAttribute("role", "tablist");
  second.setAttribute("aria-label", "Painéis da segunda área");
  const menuButton = tabs.querySelector("[data-dock-menu]");
  second.append(menuButton.cloneNode(true));
  groups = { a: box("a", tabs), b: box("b", second) };
  const divider = element("div", "dock-divider");
  divider.setAttribute("role", "separator");
  const grip = element("div", "dock-resize");
  grip.setAttribute("role", "separator");
  grip.setAttribute("aria-label", "Redimensionar o painel");
  const mark = element("div", "dock-drop");
  mark.hidden = true;
  panel.prepend(groups.a.box, divider, groups.b.box, grip, mark);
  panel.classList.add("docked");
  document.body.classList.add("has-dock");
  panel.querySelectorAll("[data-work-tab]").forEach((tab) => (tab.draggable = true));

  drag(grip, resizePanel, savePanelSize);
  grip.addEventListener("dblclick", () => (state.side === "bottom" ? measures.height.reset() : measures.reset("panel")));
  drag(divider, resizeSplit, save);
  wireDrag();

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-dock-menu]");
    if (button) return menu ? closeMenu() : openMenu(button);
    if (menu && !event.target.closest(".dock-menu")) closeMenu();
  });
  document.addEventListener("keydown", (event) => event.key === "Escape" && closeMenu());
  matchMedia("(width > 1180px)").addEventListener("change", layout);
  layout();
  return true;
}
