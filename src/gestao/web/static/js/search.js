// A busca (Ctrl K). O que é fixo ou recente vem pronto do servidor e se filtra aqui, na hora;
// os registros da gestão e o texto das notas são perguntados enquanto a pessoa escreve.
import { api, element, toast } from "./core.js";

const dialog = document.getElementById("search");
const input = dialog.querySelector("input");
const list = dialog.querySelector("[data-search-list]");
const tabs = [...dialog.querySelectorAll("[data-search-kind]")];
const source = element("div"); // as linhas que vieram do servidor, fora da página
const plain = (text) => text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
// Aba -> a lista da gestão que ela procura no servidor.
const COLLECTION = { tarefa: "tarefas", projeto: "projetos", contato: "contatos" };
const GROUPS = { tela: "Telas", conversa: "Conversas", nota: "Notas", app: "Apps", agendado: "Agendados", tarefa: "Tarefas", projeto: "Projetos", contato: "Contatos" };

let kind = "";
let found = { query: "", kind: "", records: [], lines: [] };
let timer;
let active = 0;

const rows = () => [...list.querySelectorAll('[role="option"]')];
const all = (selector) => [...source.querySelectorAll(selector)];

function point(index, scroll = true) {
  const options = rows();
  active = options.length ? (index + options.length) % options.length : 0;
  options.forEach((row, i) => {
    row.id = `busca-${i}`;
    row.setAttribute("aria-selected", String(i === active));
  });
  if (options.length) input.setAttribute("aria-activedescendant", `busca-${active}`);
  else input.removeAttribute("aria-activedescendant");
  if (scroll) options[active]?.scrollIntoView({ block: "nearest" });
}

function recordRow(hit) {
  const row = element("a");
  row.setAttribute("role", "option");
  row.href = `/c/${hit.collection}?open=${hit.id}`;
  const mark = element("span", "search-icon");
  const icon = source.querySelector(`[data-icon-of="${CSS.escape(hit.collection)}"]`);
  if (icon) mark.append(icon.content.cloneNode(true));
  const title = element("span", "search-title", hit.title);
  if (!kind) title.append(element("small", "", hit.label));
  row.append(mark, title);
  return row;
}

// Cada linha achada dentro de uma nota, com a palavra marcada.
function lineRow(hit) {
  const row = element("a", "search-line");
  row.setAttribute("role", "option");
  const word = hit.pieces.find(([, on]) => on)?.[0] ?? "";
  row.href = `/ia/notas?nota=${encodeURIComponent(hit.path)}&linha=${hit.line}&marca=${encodeURIComponent(word)}`;
  const mark = element("span", "search-icon");
  mark.append(source.querySelector('[data-icon-of="nota"]').content.cloneNode(true));
  const text = element("small");
  for (const [piece, on] of hit.pieces) text.append(on ? element("mark", "", piece) : piece);
  const title = element("span", "search-title", hit.title);
  title.append(text);
  row.append(mark, title);
  return row;
}

function draw(keep = false) {
  const query = input.value.trim();
  const words = plain(query).split(/\s+/).filter(Boolean);
  const parts = [];
  const add = (name, items) => {
    if (!items.length) return;
    const group = element("div");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", name);
    group.append(element("p", "search-group", name), ...items.map((row) => (row.isConnected || source.contains(row) ? row.cloneNode(true) : row)));
    parts.push(group);
  };

  if (!query && !kind) {
    const urgent = all('[data-group="atencao"]').slice(0, 5);
    add("Precisam de atenção", urgent);
    add("Recentes", all('[data-kind="conversa"], [data-kind="nota"], [data-kind="app"]').filter((row) => !urgent.includes(row)).slice(0, 6));
    add("Ações", all('[data-group="acao"]'));
  } else if (!query) {
    add(kind === "tarefa" ? "Abertas" : kind === "conversa" || kind === "nota" ? "Recentes" : GROUPS[kind], all(`[data-kind="${kind}"]`).slice(0, 40));
  } else {
    const fits = (row) => words.every((word) => plain(row.textContent).includes(word));
    const starts = (row) => (plain(row.querySelector(".search-title").textContent).startsWith(words[0]) ? 0 : 1);
    const local = (type) => all(`[data-kind="${type}"]`).filter(fits).sort((a, b) => starts(a) - starts(b));
    const fresh = found.query === query && found.kind === kind;
    if (kind) {
      // Tarefa, projeto e contato saem do servidor, que conhece todos; os outros já estão aqui.
      add(GROUPS[kind], COLLECTION[kind] ? (fresh ? found.records.map(recordRow) : local(kind)) : local(kind).slice(0, 40));
    } else {
      add("Telas e ações", [...local("tela"), ...local("acao")].slice(0, 4));
      add("Na gestão", fresh ? found.records.map(recordRow) : []);
      for (const type of ["conversa", "nota", "app", "agendado"]) add(GROUPS[type], local(type).slice(0, 5));
    }
    if (fresh && (!kind || kind === "nota")) add("Dentro das notas", found.lines.map(lineRow));
    if (!parts.length && fresh) parts.push(element("p", "search-none", "Nada encontrado."));
    if (!kind && !/^\/.+\/$/.test(query)) {
      add("Fazer com o que você escreveu", all('[data-kind="pedido"]').map((row) => {
        const copy = row.cloneNode(true);
        copy.querySelector(".search-title").append(element("small", "", `“${query}”`));
        return copy;
      }));
    }
  }
  if (!parts.length && !query) parts.push(element("p", "search-none", source.childElementCount ? "Nada por aqui ainda." : "Carregando…"));
  const before = keep ? rows()[active]?.href : null;
  const top = list.scrollTop;
  list.replaceChildren(...parts);
  // O resultado que chega depois não pode trocar a linha que a pessoa já escolheu.
  const same = before && active > 0 ? rows().findIndex((row) => row.href === before) : -1;
  list.scrollTop = keep ? top : 0;
  point(Math.max(same, 0), same > 0);
}

async function ask() {
  const query = input.value.trim();
  const asked = kind;
  if (!query) return;
  const regex = /^\/.+\/$/.test(query); // entre barras: só o texto das notas
  const wantsRecords = !regex && (!asked || COLLECTION[asked]);
  const wantsLines = !asked || asked === "nota";
  const [records, lines] = await Promise.all([
    wantsRecords ? api("GET", `/api/search?q=${encodeURIComponent(query)}&lista=${COLLECTION[asked] ?? ""}`).catch(() => []) : [],
    wantsLines ? api("GET", `/api/vault/text?q=${encodeURIComponent(query)}`).catch(() => []) : [],
  ]);
  if (query !== input.value.trim() || asked !== kind) return;
  found = { query, kind: asked, records, lines };
  draw(true);
}

function changed() {
  draw();
  clearTimeout(timer);
  timer = setTimeout(ask, 150);
}

function choose(next) {
  kind = next;
  for (const tab of tabs) {
    const on = tab.dataset.searchKind === kind;
    tab.setAttribute("aria-selected", String(on));
    if (on && dialog.open) tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  changed();
}

export async function openSearch() {
  if (dialog.open) return input.select();
  input.value = "";
  dialog.showModal();
  choose("");
  const html = await fetch("/buscar").then((r) => (r.ok ? r.text() : "")).catch(() => "");
  if (!html) return source.childElementCount || toast("A busca não carregou: o app do PC não respondeu.");
  source.innerHTML = html;
  if (dialog.open) draw(true);
}

async function run(row, event) {
  const text = input.value.trim();
  const task = row.dataset.searchDo;
  if (task) event.preventDefault();
  if (task === "tema") return document.querySelector("[data-theme-toggle]").click();
  if (task === "config") {
    const button = document.querySelector("[data-config-open]");
    dialog.close();
    return button ? button.click() : (location.href = "/ia#config");
  }
  if (task === "ia") return (location.href = `/ia?escreva=${encodeURIComponent(text)}#nova`);
  if (task === "tarefa") {
    dialog.close();
    const made = await api("POST", "/api/c/tarefas", row.dataset.kind === "pedido" ? { title: text } : {}).catch(() => null);
    if (made) location.href = `/c/tarefas?open=${made.id}`;
    return;
  }
  dialog.close();
}

list.addEventListener("click", (event) => {
  const row = event.target.closest('[role="option"]');
  if (!row) return;
  // Na página do chat a conversa abre ali mesmo, sem recarregar (js/ai.js ouve o clique).
  if (row.dataset.chat && !event.ctrlKey && !event.metaKey && document.querySelector('[data-ai="chat"]')) {
    event.preventDefault();
    row.dataset.chatOpen = row.dataset.chat;
  }
  run(row, event);
});
list.addEventListener("pointermove", ({ target }) => {
  const index = rows().indexOf(target.closest('[role="option"]'));
  if (index >= 0 && index !== active) point(index, false);
});

input.addEventListener("input", changed);
dialog.addEventListener("click", ({ target }) => {
  const tab = target.closest("[data-search-kind]");
  if (tab) {
    choose(tab.dataset.searchKind);
    return input.focus();
  }
  if (target === dialog || target.closest("[data-search-close]")) dialog.close();
});
input.addEventListener("keydown", (event) => {
  if (event.isComposing) return;
  const { key } = event;
  if (key === "Escape") {
    event.preventDefault(); // num campo de busca, o primeiro Esc só apagaria o texto
    dialog.close();
  } else if (key === "ArrowDown" || key === "ArrowUp") {
    event.preventDefault();
    point(active + (key === "ArrowDown" ? 1 : -1));
  } else if (key === "Enter") {
    event.preventDefault();
    rows()[active]?.click();
  } else if ((key === "ArrowRight" || key === "ArrowLeft") && !event.shiftKey && !event.ctrlKey) {
    // As setas laterais trocam de aba só quando não há mais texto para andar naquele lado.
    const step = key === "ArrowRight" ? 1 : -1;
    const edge = step > 0 ? input.value.length : 0;
    if (input.selectionStart !== edge || input.selectionEnd !== edge) return;
    event.preventDefault();
    const at = tabs.findIndex((tab) => tab.dataset.searchKind === kind);
    choose(tabs[(at + step + tabs.length) % tabs.length].dataset.searchKind);
  }
});

document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openSearch();
  }
});
document.addEventListener("click", ({ target }) => {
  if (target.closest("[data-search]")) openSearch();
});
if (location.hash === "#config") addEventListener("load", () => document.querySelector("[data-config-open]")?.click());
