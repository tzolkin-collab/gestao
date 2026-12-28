// Automações da conta oficial do WhatsApp: a lista fica na coluna da esquerda (aba
// Automações) e o cadastro, com o ensaio, na área principal. O motor que responde
// sozinho mora no servidor (services/whatsapp_automations.py).

import { api, ask, element, toast } from "./core.js";

const root = document.querySelector('[data-wa][data-account="oficial"]');
const base = "/api/whatsapp/oficial/automations";
const state = { items: [], triggers: {}, open: null, query: "" };

const form = root?.querySelector("[data-auto-form]");
const list = root?.querySelector("[data-wa-chats]");

function when(iso) {
  return new Date(iso).toLocaleString("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

function summary(item) {
  if (item.trigger === "keyword") return `Contém: ${item.words}`;
  if (item.trigger === "hours") return `Fora de ${item.start}–${item.end}`;
  return item.trigger_label;
}

function draw() {
  if (root.dataset.tab !== "auto") return;
  const needle = state.query.toLowerCase();
  const shown = state.items.filter((item) => !needle || `${item.name} ${item.words} ${item.reply}`.toLowerCase().includes(needle));
  const add = element("button", "wa-row wa-auto-new" + (state.open === "new" ? " active" : ""));
  add.type = "button";
  add.dataset.auto = "new";
  add.append(element("span", "wa-avatar", "+"), element("b", "", "Nova automação"));
  const rows = shown.map((item) => {
    const row = element("button", "wa-row" + (state.open === item.id ? " active" : ""));
    row.type = "button";
    row.dataset.auto = item.id;
    const dot = element("span", "wa-auto-dot" + (item.active ? " on" : ""));
    dot.title = item.active ? "Ligada" : "Desligada";
    const body = element("span", "wa-row-body");
    const top = element("span", "wa-row-top");
    top.append(element("b", "", item.name), element("time", "", item.active ? "Ligada" : "Desligada"));
    const bottom = element("span", "wa-row-bottom");
    bottom.append(element("span", "", summary(item)));
    body.append(top, bottom);
    row.append(dot, body);
    return row;
  });
  const empty = state.items.length ? (shown.length ? [] : [element("p", "hint", `Nenhuma automação com "${state.query}".`)]) : [element("p", "hint", "Nenhuma automação cadastrada. Crie a primeira acima.")];
  list.replaceChildren(add, ...empty, ...rows);
}

function showFields() {
  const trigger = form.elements.trigger.value;
  form.querySelectorAll("[data-auto-when]").forEach((field) => (field.hidden = field.dataset.autoWhen !== trigger));
}

async function open(id) {
  state.open = id;
  const item = state.items.find((a) => a.id === id) || { name: "", trigger: "keyword", words: "", start: "09:00", end: "18:00", reply: "", cooldown_minutes: 60, active: false };
  form.hidden = false;
  form.querySelector("[data-auto-title]").textContent = id === "new" ? "Nova automação" : item.name;
  for (const name of ["name", "trigger", "words", "start", "end", "reply", "cooldown_minutes"]) form.elements[name].value = item[name];
  form.elements.active.checked = Boolean(item.active);
  form.querySelector("[data-auto-delete]").hidden = id === "new";
  form.querySelector("[data-auto-stats]").textContent = id === "new" ? "" : item.runs ? `Respondeu ${item.runs} ${item.runs === 1 ? "vez" : "vezes"}; a última em ${when(item.last_run_at)}.` : "Ainda não respondeu ninguém.";
  const runs = form.querySelector("[data-auto-runs]");
  runs.replaceChildren();
  showFields();
  draw();
  if (id === "new") return form.elements.name.focus();
  const data = await fetch(`${base}/${id}/runs`).then((r) => (r.ok ? r.json() : null), () => null);
  if (!data || state.open !== id) return;
  runs.replaceChildren(...data.runs.map((run) => element("li", run.ok ? "" : "failed", `${when(run.at)} · ${run.phone || "sem número à vista"}${run.ok ? "" : " · não enviou: " + run.detail}`)));
}

async function load() {
  const data = await fetch(base).then((r) => (r.ok ? r.json() : null), () => null);
  if (!data) return;
  state.items = data.automations;
  if (!Object.keys(state.triggers).length) {
    state.triggers = data.triggers;
    form.elements.trigger.replaceChildren(...Object.entries(data.triggers).map(([value, label]) => new Option(label, value)));
  }
  draw();
}

async function save(event) {
  event.preventDefault();
  const body = Object.fromEntries(["name", "trigger", "words", "start", "end", "reply"].map((name) => [name, form.elements[name].value]));
  body.cooldown_minutes = Number(form.elements.cooldown_minutes.value || 0);
  body.active = form.elements.active.checked;
  const fresh = state.open === "new";
  const saved = await api(fresh ? "POST" : "PUT", fresh ? base : `${base}/${state.open}`, body).catch(() => null);
  if (!saved) return;
  toast(saved.active ? "Automação salva e ligada." : "Automação salva, desligada.");
  await load();
  open(saved.id);
}

async function remove() {
  const item = state.items.find((a) => a.id === state.open);
  if (!item || !(await ask(`Excluir a automação "${item.name}"?`, { ok: "Excluir", danger: true }))) return;
  if (!(await api("DELETE", `${base}/${item.id}`).catch(() => null))) return;
  state.open = null;
  form.hidden = true;
  load();
}

async function rehearse(event) {
  event.preventDefault();
  const fields = event.target.elements;
  const data = await api("POST", `${base}/try`, { text: fields.text.value, first: fields.first.checked }).catch(() => null);
  if (!data) return;
  const box = root.querySelector("[data-auto-result]");
  box.hidden = false;
  if (!data.automation) return box.replaceChildren(element("p", "hint", "Nenhuma automação ligada responderia a esta mensagem."));
  box.replaceChildren(element("p", "hint", `Responderia: ${data.automation.name}`), element("p", "wa-msg mine", data.reply));
}

if (root) {
  root.addEventListener("wa:auto", (event) => {
    state.query = event.detail.query;
    if (!state.items.length) list.replaceChildren(element("p", "hint", "Carregando…"));
    load();
  });
  list.addEventListener("click", (event) => {
    const row = event.target.closest("[data-auto]");
    if (row) open(row.dataset.auto === "new" ? "new" : Number(row.dataset.auto));
  });
  form.addEventListener("submit", save);
  form.elements.trigger.addEventListener("change", showFields);
  form.querySelector("[data-auto-delete]").addEventListener("click", remove);
  root.querySelector("[data-auto-try]").addEventListener("submit", rehearse);
}
