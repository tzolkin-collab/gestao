// Calendário: esconder ou mostrar cada tipo de item (lembrado nesta máquina)
// e atalhos de teclado: ← e → trocam o período, T volta para hoje.

// Tarefas, reuniões e lançamentos podem ser arrastados para outro dia. Na visão de
// dia, uma reunião também pode ir para outra hora (de 15 em 15 minutos) ou para
// "Dia todo"; tarefas e contas não têm hora, então só vão para "Dia todo".

import { api, element, toast } from "./core.js";
import { closeMenu, openPeek, placeMenu, refresh } from "./database.js";

// "+" de um dia: escolhe o que criar, já com a data dele. O registro novo abre no
// painel para completar (descrição, valor, hora).
const CREATE = [
  ["tarefas", "Tarefa", (day) => ({ due_on: day })],
  ["reunioes", "Reunião", (day) => ({ day })],
  ["lancamentos", "Despesa", (day) => ({ kind: "despesa", status: "pendente", due_on: day })],
  ["lancamentos", "Receita", (day) => ({ kind: "receita", status: "pendente", due_on: day })],
];

document.addEventListener("click", (event) => {
  const add = event.target.closest?.("[data-cal-add]");
  if (!add) return;
  event.stopPropagation();
  const menu = document.getElementById("menu");
  const day = add.dataset.calAdd;
  closeMenu();
  menu.replaceChildren(element("p", "menu-title", "Criar neste dia"));
  // As listas com data dos apps do Marketplace entram depois das do gestão.
  const apps = JSON.parse(document.querySelector("[data-app-lists]")?.dataset.appLists ?? "[]").map(
    ([slug, name, field]) => [slug, name.charAt(0).toUpperCase() + name.slice(1), (date) => ({ [field]: date })],
  );
  for (const [collection, label, defaults] of [...CREATE, ...apps]) {
    const item = element("button", "menu-item", label);
    item.type = "button";
    item.addEventListener("click", async () => {
      closeMenu();
      try {
        const created = await api("POST", `/api/c/${collection}`, defaults(day));
        await refresh();
        await openPeek({ collection, id: created.id });
      } catch (error) {
        toast(error.message || "Não consegui criar.");
      }
    });
    menu.append(item);
  }
  placeMenu(add);
  menu.querySelector("button")?.focus();
}, true);

// O campo de data de cada coleção que aparece no calendário.
const DATE_FIELD = { tarefas: "due_on", reunioes: "day", lancamentos: "due_on" };
// O que pode ir para a grade de horas, e o campo da hora de cada um.
const TIME_FIELD = { reunioes: "time", tarefas: "due_time" };
const NOUN = { reunioes: "Reunião", tarefas: "Tarefa" };
// Um item de app traz os nomes dos campos dele.
const dateField = ({ dataset }) => dataset.dateField || DATE_FIELD[dataset.collection];
const timeFieldOf = ({ dataset }) => dataset.timeField || TIME_FIELD[dataset.collection];
const noun = (item) => NOUN[item.dataset.collection] ?? item.querySelector("span").textContent;
const STEP = 15; // minutos
let dragged = null;
let grab = 0; // distância (px) entre o ponteiro e o topo do item, para ele não "pular"

const clearDrop = (keep) => document.querySelectorAll(".cal-day.drop").forEach((d) => d !== keep && d.classList.remove("drop"));
const clock = (minutes) => `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;

// A hora sob o ponteiro na grade do dia, arredondada para o passo.
function minutesAt(grid, event) {
  const hour = parseFloat(getComputedStyle(grid).getPropertyValue("--hour")) || 48;
  const y = event.clientY - grid.getBoundingClientRect().top - grab;
  const minutes = Math.round(((y / hour) * 60) / STEP) * STEP;
  return Math.min(Math.max(minutes, 0), 24 * 60 - STEP);
}

function marker(grid) {
  let line = grid.querySelector(".dv-drop");
  if (!line) {
    line = document.createElement("div");
    line.className = "dv-drop";
    grid.querySelector(".dv-events").append(line);
  }
  return line;
}
const clearMarker = () => document.querySelectorAll(".dv-drop").forEach((line) => line.remove());

document.addEventListener("dragstart", (event) => {
  const item = event.target.closest?.("[data-calendar] .cal-item[data-id]");
  if (!item || !dateField(item)) return;
  dragged = item;
  const timed = item.closest(".dv-event");
  grab = timed ? event.clientY - timed.getBoundingClientRect().top : 0;
  item.classList.add("dragging");
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData("text/plain", item.dataset.id);
});

document.addEventListener("dragend", () => {
  dragged?.classList.remove("dragging");
  dragged = null;
  clearDrop();
  clearMarker();
});

document.addEventListener("dragover", (event) => {
  if (!dragged) return;
  const grid = event.target.closest?.("[data-calendar] .dv-grid");
  if (grid) {
    clearDrop();
    if (!timeFieldOf(dragged)) return clearMarker(); // sem hora: não pode soltar aqui
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const minutes = minutesAt(grid, event);
    const line = marker(grid);
    line.style.top = `calc(var(--hour) * ${minutes} / 60)`;
    line.dataset.time = clock(minutes);
    return;
  }
  clearMarker();
  const day = event.target.closest?.("[data-calendar] .cal-day[data-day]");
  if (!day) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  clearDrop(day);
  day.classList.add("drop");
});

async function save(item, changes, done) {
  const { collection, id } = item.dataset;
  try {
    await api("PATCH", `/api/c/${collection}/${id}`, changes);
  } catch {
    return refresh(); // o aviso do erro já apareceu; a tela volta ao que está salvo
  }
  toast(done);
  refresh(); // posição, atraso, cores e contagens voltam a valer
}

const dayLabel = (iso) => new Date(`${iso}T12:00`).toLocaleDateString("pt-BR", { day: "numeric", month: "long" });

document.addEventListener("drop", (event) => {
  if (!dragged) return;
  const item = dragged;
  const grid = event.target.closest?.("[data-calendar] .dv-grid");
  const timeField = timeFieldOf(item);
  if (grid && timeField) {
    event.preventDefault();
    const time = clock(minutesAt(grid, event));
    clearMarker();
    const day = grid.closest("[data-day]").dataset.day;
    const changes = { [dateField(item)]: day, [timeField]: time };
    return save(item, changes, `${noun(item)} às ${time}.`);
  }
  const day = event.target.closest?.("[data-calendar] .cal-day[data-day]");
  if (!day) return;
  event.preventDefault();
  clearDrop();
  const from = item.closest(".cal-day");
  const timed = item.closest(".dv-event");
  const changes = { [dateField(item)]: day.dataset.day };
  // Um item com hora solto em "Dia todo" perde a hora.
  if (timed && timeField && day.matches(".dv-allday")) {
    changes[timeField] = "";
    (day.querySelector(".dv-loose") || day).append(item);
    return save(item, changes, `${noun(item)} sem hora, no dia todo.`);
  }
  if (from === day) return;
  (day.querySelector(".dv-loose") || day).append(item); // já aparece no lugar novo; o servidor confirma
  save(item, changes, `Movido para ${dayLabel(day.dataset.day)}.`);
});

const KEY = "calendar-hidden-kinds";
const hidden = () => new Set(JSON.parse(localStorage.getItem(KEY) || "[]"));

function apply() {
  const page = document.querySelector("[data-calendar]");
  if (!page) return;
  const off = hidden();
  page.dataset.hide = [...off].join(" ");
  page.querySelectorAll("[data-kind-toggle]").forEach((button) => {
    button.setAttribute("aria-pressed", String(!off.has(button.dataset.kindToggle)));
  });
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-kind-toggle]");
  if (!button) return;
  const off = hidden();
  const kind = button.dataset.kindToggle;
  off.has(kind) ? off.delete(kind) : off.add(kind);
  localStorage.setItem(KEY, JSON.stringify([...off]));
  apply();
});

document.addEventListener("keydown", (event) => {
  if (!document.querySelector("[data-calendar]")) return;
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target.closest("input, textarea, select, [contenteditable], dialog")) return;
  if (document.getElementById("peek").classList.contains("open")) return;
  const target = { ArrowLeft: "[data-cal-prev]", ArrowRight: "[data-cal-next]", t: "[data-cal-today]", T: "[data-cal-today]" }[event.key];
  const link = target && document.querySelector(target);
  if (link) {
    event.preventDefault();
    location.href = link.href;
  }
});

new MutationObserver(apply).observe(document.querySelector("main"), { childList: true, subtree: true });
apply();

// Visão de dia: abre na hora atual (hoje) ou às 7h, e a linha de agora anda sozinha.
// Quando a tela é redesenhada no mesmo dia (depois de arrastar, por exemplo), fica
// onde estava, para o item que mudou não sumir da vista.
const kept = { day: "", top: 0 };
function scrollDay() {
  const box = document.querySelector("[data-dv-scroll]");
  if (!box || box.dataset.ready) return;
  box.dataset.ready = "1";
  const day = box.closest("[data-day]")?.dataset.day ?? location.search;
  box.addEventListener("scroll", () => Object.assign(kept, { day, top: box.scrollTop }), { passive: true });
  if (kept.day === day) {
    box.scrollTop = kept.top;
    return;
  }
  const hour = parseFloat(getComputedStyle(box.querySelector(".dv-grid")).getPropertyValue("--hour")) || 48;
  const now = box.querySelector("[data-dv-now]");
  const minutes = now ? new Date().getHours() * 60 + new Date().getMinutes() - 90 : 7 * 60;
  box.scrollTop = Math.max(0, (minutes / 60) * hour);
  Object.assign(kept, { day, top: box.scrollTop });
}
setInterval(() => {
  const line = document.querySelector("[data-dv-now]");
  if (line) line.style.top = `calc(var(--hour) * ${new Date().getHours() * 60 + new Date().getMinutes()} / 60)`;
}, 60000);
new MutationObserver(scrollDay).observe(document.querySelector("main"), { childList: true, subtree: true });
scrollDay();

// Celular: o mês vira uma lista de dias e abre já no de hoje, não no dia 1. Só na
// primeira vez em cada endereço: redesenhar depois de editar não pula de volta.
let todayShownFor = "";
function scrollToday() {
  if (todayShownFor === location.href || !matchMedia("(max-width: 820px)").matches) return;
  const today = document.querySelector(".cal .cal-day.today");
  if (!today) return;
  todayShownFor = location.href;
  today.scrollIntoView({ block: "start" });
}
new MutationObserver(scrollToday).observe(document.querySelector("main"), { childList: true, subtree: true });
scrollToday();
