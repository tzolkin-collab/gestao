// A caixa do chat fala a língua da Gestão: "@" cita um registro ou uma nota (vira
// [[Nome]], o mesmo das Notas) e "/" lista os comandos que rodam na hora, sem agente.
// A lista aparece acima da caixa; setas escolhem, Enter ou Tab confirmam, Esc fecha.

import { api, element, toast } from "./core.js";

const BOX = "[data-chat-form] textarea";
const MAX = 8;
const NOUN = { projetos: "projeto", tarefas: "tarefa", reunioes: "reunião", contatos: "contato", metas: "meta" };

let catalog = null; // registros e notas, carregados no primeiro "@"
let commands = null; // os comandos, carregados no primeiro "/"
let menu = null;
let items = [];
let index = 0;
let token = null; // { kind: "@" | "/", start, end }

const plain = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

async function loadCatalog() {
  if (catalog) return catalog;
  const data = await api("GET", "/api/vault/catalog");
  const records = data.records.map((r) => ({ title: r.title, hint: NOUN[r.collection] ?? r.singular, href: `/c/${r.collection}?open=${r.id}` }));
  const taken = new Set(records.map((r) => plain(r.title)));
  const notes = data.notes
    .filter((n) => !taken.has(plain(n.title)) && !n.path.startsWith("Chats/"))
    .map((n) => ({ title: n.title, hint: n.folder ? `nota · ${n.folder}` : "nota", href: `/ia/notas?nota=${encodeURIComponent(n.path)}` }));
  catalog = [...records, ...notes];
  setTimeout(() => (catalog = null), 60000); // registros novos aparecem sem recarregar a tela
  return catalog;
}

const loadCommands = async () => (commands ??= await api("GET", "/api/ai/commands"));

// O pedaço que está sendo escrito: "@texto" em qualquer lugar, ou "/comando" no começo.
function tokenAt(box) {
  const before = box.value.slice(0, box.selectionStart);
  const slash = /^\/([^\s/]*)$/.exec(before);
  if (slash) return { kind: "/", start: 0, end: before.length, query: slash[1] };
  const at = /(^|[\s(])@([^\s@\[\]]*(?: [^\s@\[\]]+){0,3})$/.exec(before);
  if (!at) return null;
  return { kind: "@", start: before.length - at[2].length - 1, end: before.length, query: at[2] };
}

function close() {
  menu?.remove();
  menu = null;
  items = [];
  token = null;
}

function paint(box) {
  if (!items.length) return close();
  menu ??= element("div", "compose-menu");
  menu.setAttribute("role", "listbox");
  menu.replaceChildren(
    ...items.map((item, at) => {
      const row = element("button", `compose-item${at === index ? " on" : ""}`);
      row.type = "button";
      row.setAttribute("role", "option");
      row.dataset.at = at;
      row.append(element("b", "", item.label), element("span", "", item.hint ?? ""));
      return row;
    }),
  );
  if (!menu.isConnected) box.closest("form").prepend(menu);
}

async function refresh(box) {
  const found = tokenAt(box);
  if (!found) return close();
  token = found;
  const query = plain(found.query);
  if (found.kind === "/") {
    const all = await loadCommands();
    items = all
      .filter((c) => c.name.startsWith(query))
      .map((c) => ({ label: `/${c.name}`, hint: [c.args, c.about].filter(Boolean).join(" · "), insert: `/${c.name} ` }));
  } else {
    const all = await loadCatalog();
    const starts = [];
    const contains = [];
    for (const item of all) {
      const title = plain(item.title);
      if (!query || title.startsWith(query)) starts.push(item);
      else if (title.includes(query)) contains.push(item);
      if (starts.length >= MAX) break;
    }
    items = [...starts, ...contains].slice(0, MAX).map((item) => ({ label: item.title, hint: item.hint, insert: `[[${item.title}]] ` }));
  }
  if (tokenAt(box)?.query !== found.query) return; // já digitou mais enquanto carregava
  index = Math.min(index, Math.max(items.length - 1, 0));
  paint(box);
}

function choose(box, at = index) {
  const item = items[at];
  if (!item || !token) return;
  box.setRangeText(item.insert, token.start, token.end, "end");
  close();
  box.dispatchEvent(new Event("input", { bubbles: true })); // a caixa cresce
  box.focus();
}

document.addEventListener("input", (event) => {
  if (!event.target.matches?.(BOX)) return;
  index = 0;
  refresh(event.target);
});

// Antes do Enter-envia da tela: com a lista aberta, as teclas são dela.
document.addEventListener(
  "keydown",
  (event) => {
    if (!menu || !event.target.matches?.(BOX)) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      index = (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      paint(event.target);
    } else if ((event.key === "Enter" && !event.shiftKey) || event.key === "Tab") choose(event.target);
    else if (event.key === "Escape") close();
    else return;
    event.preventDefault();
    event.stopPropagation();
  },
  true,
);

document.addEventListener("mousedown", (event) => {
  const row = event.target.closest?.(".compose-item");
  if (row) {
    event.preventDefault(); // a caixa não perde o foco
    return choose(document.querySelector(BOX), Number(row.dataset.at));
  }
  if (menu && !event.target.closest?.(BOX)) close();
});

// O registro ou a nota de um [[Nome]]. A lista guardada é a de quando a página abriu:
// o que o agente criou na conversa não está nela, então uma falta a recarrega. Tarefa
// concluída sem página fica fora da lista (não lota o @); para ela, a busca da Gestão.
async function findReference(title) {
  const name = plain(title.trim());
  const match = (items) => items.find((item) => plain(item.title) === name);
  let hit = match(await loadCatalog());
  if (hit) return hit;
  catalog = null;
  hit = match(await loadCatalog());
  if (hit) return hit;
  const found = await api("GET", `/api/search?q=${encodeURIComponent(title.trim())}`).catch(() => []);
  const record = match(found);
  return record ? { title: record.title, href: `/c/${record.collection}?open=${record.id}` } : null;
}

// Uma referência na conversa (sua ou do agente) abre o registro na Gestão ou a nota.
document.addEventListener(
  "click",
  async (event) => {
    const link = event.target.closest?.("[data-chat-log] a.wikilink, [data-chat-log] .msg-ref");
    if (!link) return;
    event.preventDefault();
    event.stopPropagation();
    const hit = await findReference((link.dataset.note ?? link.textContent).replace(/\.md$/, "").split("/").pop());
    if (!hit) return toast("Não achei esse registro nem essa nota.");
    if (event.ctrlKey || event.metaKey) window.open(hit.href, "_blank");
    else location.href = hit.href;
  },
  true,
);

export const isCommand = (text) => /^\/[^\s/]/.test(text.trim());

// Um link de fora (o briefing do Início) pode trazer o texto já escrito: /ia?escreva=/briefing
const prefill = new URLSearchParams(location.search).get("escreva");
if (prefill) {
  history.replaceState(null, "", location.pathname + location.hash);
  const box = document.querySelector(BOX);
  if (box) {
    box.value = prefill;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.focus();
  }
}
