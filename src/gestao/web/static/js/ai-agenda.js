// Abas Tarefas e Calendário do painel da sessão. O miolo vem pronto do servidor; abrir a
// ficha, concluir e criar num dia são os mesmos gestos do resto do app (database.js e
// calendar.js, pelos atributos data-*).

import { api, element } from "./core.js";
import { refresh } from "./database.js";

const PATHS = { tasks: "tarefas", calendar: "calendario" };
const ALL = "ai-agenda-todas"; // ver tudo, e não só o projeto da sessão
const box = (name) => document.querySelector(`[data-agenda="${PATHS[name]}"]`);
const project = () => document.querySelector("[data-chat-form] [name=project]")?.value ?? "";

let day = ""; // o dia escolhido no calendário; vazio é hoje
const runs = { tasks: 0, calendar: 0 };

export async function loadAgenda(name) {
  const host = box(name);
  if (!host) return;
  const run = ++runs[name];
  const params = new URLSearchParams({ projeto: project(), todas: localStorage.getItem(ALL) === "1" });
  if (name === "calendar" && day) params.set("dia", day);
  let html;
  try {
    const response = await fetch(`/ia/painel/${PATHS[name]}?${params}`, { cache: "no-store" });
    if (!response.ok) throw new Error();
    html = await response.text();
  } catch {
    if (run === runs[name] && !host.querySelector("[data-agenda-body]")) host.replaceChildren(element("p", "hint", "Não consegui carregar. Tente atualizar."));
    return;
  }
  if (run !== runs[name]) return; // outro pedido saiu depois deste
  // O que a pessoa está escrevendo, a rolagem e o grupo aberto continuam onde estavam.
  const typing = host.querySelector("[data-agenda-new] input");
  const kept = { text: typing?.value ?? "", focus: typing && typing === document.activeElement, open: host.querySelector("details")?.open };
  const top = host.querySelector("[data-agenda-body]")?.scrollTop ?? 0;
  host.innerHTML = html;
  const input = host.querySelector("[data-agenda-new] input");
  if (input) input.value = kept.text;
  if (kept.focus) input?.focus();
  const more = host.querySelector("details");
  if (more && kept.open !== undefined) more.open = kept.open;
  const body = host.querySelector("[data-agenda-body]");
  if (body) body.scrollTop = top;
}

const both = () => ["tasks", "calendar"].forEach(loadAgenda);

document.addEventListener("click", (event) => {
  const on = (selector) => event.target.closest?.(selector);
  const scope = on("[data-agenda-all]");
  if (scope) {
    localStorage.setItem(ALL, scope.dataset.agendaAll);
    return both();
  }
  const pick = on("[data-agenda-day]");
  if (pick) {
    day = pick.dataset.agendaDay;
    return loadAgenda("calendar");
  }
});

document.addEventListener("change", (event) => {
  if (event.target.matches?.("[data-chat-form] [name=project]")) both();
});

document.addEventListener("submit", async (event) => {
  const form = event.target.closest?.("[data-agenda-new]");
  if (!form) return;
  event.preventDefault();
  const input = form.elements.title;
  const title = input.value.trim();
  if (!title || form.dataset.busy) return;
  form.dataset.busy = "1";
  try {
    await api("POST", "/api/c/tarefas", { title, due_on: form.dataset.day, ...(form.dataset.project ? { project_id: form.dataset.project } : {}) });
    input.value = "";
    await refresh();
  } catch {
    // o aviso do erro já apareceu, e o texto continua na caixa
  } finally {
    delete form.dataset.busy;
  }
});
