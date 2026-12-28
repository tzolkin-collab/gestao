// Bancada da sessão, no painel da direita: abas de Ambiente, Arquivos, Alterações,
// Terminal e Navegador. Tudo olha para a pasta da sessão aberta (o chip da pasta).

import { mount, peers, shown, visible } from "./ai-dock.js";
import { api, element, toast } from "./core.js";
import { clearTerminal, restartTerminal, setTerminalHooks, showTerminal } from "./ai-term.js";
import { highlight, knows } from "./code-colors.js";
import { renderMarkdown } from "./markdown.js";
import { mountPc, onAgentReveal } from "./pc.js";
import { loadAgenda } from "./ai-agenda.js";

// Pelo celular o PC barra arquivos, terminal e navegador (services/remote_control.py).
const REMOTE = "remote" in document.documentElement.dataset;
const PC_ONLY = ["files", "changes", "terminal", "browser"];
const PANES = ["env", "notes", "tasks", "calendar", "files", "changes", "terminal", "browser", "pc"].filter((name) => !REMOTE || !PC_ONLY.includes(name));
const q = (selector) => document.querySelector(selector);
const enc = encodeURIComponent;
const sessionFolder = () => q("[data-chat-form] [data-folder-value]")?.value ?? "";

let pane = "env";
let stale = new Set(PANES); // abas que precisam recarregar ao aparecer

// -- abas --------------------------------------------------------------------------

export function showPane(name, { reveal = false } = {}) {
  if (REMOTE && PC_ONLY.includes(name)) name = "env"; // a aba guardada de outra visita
  if (!PANES.includes(name) || !q("[data-work-tabs], .work-tabs")) return;
  // Com o painel dividido, cada área tem a sua aba à mostra: só as vizinhas desta mudam.
  const mates = peers(name);
  shown(name);
  pane = name;
  localStorage.setItem("ai-pane", name);
  const open = visible().length ? visible() : [name];
  const main = open.find((other) => other !== "env") ?? "env";
  document.body.dataset.pane = main;
  document.querySelectorAll("[data-work-tab]").forEach((tab) => mates.includes(tab.dataset.workTab) && tab.setAttribute("aria-selected", String(tab.dataset.workTab === name)));
  document.querySelectorAll("[data-work-pane]").forEach((box) => mates.includes(box.dataset.workPane) && (box.hidden = box.dataset.workPane !== name));
  // A aba Ambiente e as de trabalho têm larguras próprias: layout.js aplica a desta.
  window.tzLayout.apply();
  if (reveal) window.tzLayout.hidden.set(false);
  open.forEach(load);
}

function load(name) {
  if (!stale.has(name)) return;
  stale.delete(name);
  if (name === "files") loadFiles();
  if (name === "changes") loadChanges();
  if (name === "terminal") showTerminal(sessionFolder());
  if (name === "notes") document.dispatchEvent(new CustomEvent("work-notes"));
  if (name === "tasks" || name === "calendar") loadAgenda(name);
  if (name === "pc") mountPc(q("[data-pc-pane]"));
}

// O agente começou a mexer no PC: a aba PC aparece, para ver e poder intervir.
onAgentReveal(() => showPane("pc", { reveal: true }));

// A pasta da sessão mudou (outra sessão, outro projeto): tudo recarrega quando aparecer.
export function refreshWork() {
  stale = new Set(PANES);
  (visible().length ? visible() : [pane]).forEach(load);
}

// Um registro mudou (aqui, em outra tela ou por um agente): as abas de Tarefas e Calendário
// se atualizam na hora se estão à mostra, ou quando aparecerem.
document.addEventListener("records-changed", () => {
  for (const name of ["tasks", "calendar"]) {
    stale.add(name);
    if (visible().includes(name)) load(name);
  }
});

// O agente terminou um turno: arquivos e alterações podem ter mudado.
export function workChanged() {
  if (!REMOTE) stale.add("files").add("changes");
  stale.add("notes");
  for (const name of ["files", "changes", "notes"]) if (visible().includes(name)) load(name);
}

// -- arquivos ----------------------------------------------------------------------

// Ícones da árvore, no mesmo traço dos do resto do app (16 px, linha de 1,3).
const GLYPHS = {
  chevron: "M6 4l4 4-4 4",
  folder: "M2 4.5a1 1 0 0 1 1-1h3l1.5 1.5H13a1 1 0 0 1 1 1V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z",
  file: "M4 2.5h5l3 3V13a.5.5 0 0 1-.5.5H4a.5.5 0 0 1-.5-.5V3a.5.5 0 0 1 .5-.5zM9 2.5v3h3",
  text: "M4 2.5h5l3 3V13a.5.5 0 0 1-.5.5H4a.5.5 0 0 1-.5-.5V3a.5.5 0 0 1 .5-.5zM9 2.5v3h3M5.8 8.5h4.4M5.8 10.8h4.4",
  code: "M6 5 3 8l3 3M10 5l3 3-3 3",
  image: "M2.5 3.5h11v9h-11zM2.5 10.8l3-3 2.5 2.5 2-2 3.5 3.5M10.6 6.3h.01",
  lock: "M4 7.5h8v6H4zM5.5 7.5V5.5a2.5 2.5 0 0 1 5 0v2",
};
const TEXT_EXT = /\.(md|txt|pdf|docx?|canvas|log|csv)$/i;
const IMAGE_EXT = /\.(png|jpe?g|gif|webp|svg|ico|avif)$/i;
const CODE_EXT = /\.(js|mjs|cjs|ts|tsx|jsx|py|go|rs|java|rb|php|c|h|cpp|cs|html?|css|scss|json|ya?ml|toml|sh|ps1|bat|sql|xml)$/i;

function glyph(name) {
  const box = element("span", `tree-glyph glyph-${name}`);
  box.innerHTML = `<svg class="icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${GLYPHS[name]}"/></svg>`;
  return box;
}

const glyphOf = (name, locked) => (locked ? "lock" : IMAGE_EXT.test(name) ? "image" : TEXT_EXT.test(name) ? "text" : CODE_EXT.test(name) ? "code" : "file");
// Arquivos e pastas de configuração (.git, .gitignore) aparecem mais apagados.
const quiet = (name) => (name.startsWith(".") ? " quiet" : "");

function fileButton(entry) {
  const b = element("button", `work-file${entry.locked ? " locked" : ""}${quiet(entry.name)}`);
  b.type = "button";
  b.title = entry.locked ? "Arquivo com segredos: não é aberto aqui" : entry.path;
  if (!entry.locked) b.dataset.workOpen = entry.path;
  b.append(glyph(glyphOf(entry.name, entry.locked)), element("span", "", entry.name));
  return b;
}

async function fillFolder(host, path) {
  const data = await api("GET", `/api/ai/work/tree?path=${enc(path)}`);
  const nodes = data.entries.map((entry) => {
    if (!entry.dir) return fileButton(entry);
    const box = element("details", `work-dir${quiet(entry.name)}`);
    const head = element("summary", "");
    head.append(glyph("chevron"), glyph("folder"), element("span", "", entry.name));
    box.append(head, element("div", "work-children"));
    box.addEventListener("toggle", () => box.open && !box.dataset.loaded && ((box.dataset.loaded = "1"), fillFolder(box.lastElementChild, entry.path).catch((error) => toast(error.message))), { once: false });
    return box;
  });
  host.replaceChildren(...(nodes.length ? nodes : [element("p", "hint", "Pasta vazia.")]));
  return data;
}

// Busca por nome em toda a pasta da sessão. Vazia, a árvore volta.
let findTimer = 0;
let findRun = 0;

function showFound(on) {
  q("[data-files-tree]").hidden = on;
  q("[data-files-found]").hidden = !on;
}

async function findFiles(text) {
  const host = q("[data-files-found]");
  const run = ++findRun;
  if (!text.trim()) return showFound(false);
  showFound(true);
  let data;
  try {
    data = await api("GET", `/api/ai/work/find?path=${enc(sessionFolder())}&q=${enc(text)}`);
  } catch (error) {
    return run === findRun && host.replaceChildren(element("p", "hint", error.message));
  }
  if (run !== findRun) return; // já digitaram outra coisa
  const rows = data.entries.map((entry) => {
    const b = fileButton(entry);
    b.classList.add("work-hit");
    if (entry.where) b.lastElementChild.append(element("i", "change-where", entry.where));
    return b;
  });
  const note = data.partial ? "Pasta grande: a busca parou antes do fim. Refine o nome." : data.more ? "Há mais resultados. Refine o nome." : "";
  host.replaceChildren(...(rows.length ? rows : [element("p", "hint", `Nenhum arquivo com "${text.trim()}".`)]));
  if (note && rows.length) host.append(element("p", "hint", note));
}

async function loadFiles() {
  const tree = q("[data-files-tree]");
  if (!tree) return;
  const find = q("[data-files-find]");
  if (find?.value.trim()) findFiles(find.value);
  try {
    const data = await fillFolder(tree, sessionFolder());
    q("[data-files-root]").textContent = data.name;
    q("[data-files-root]").title = data.path;
  } catch (error) {
    tree.replaceChildren(element("p", "hint", error.message));
  }
}

const shortPath = (path) => path.replace(/\\/g, "/").split("/").slice(-3).join("/");

// Caminho relativo (como os agentes escrevem na entrega) conta a partir da pasta da sessão.
const wholePath = (path) => (/^([A-Za-z]:[\\/]|[\\/])/.test(path) || !sessionFolder() ? path : `${sessionFolder().replace(/[\\/]+$/, "")}/${path}`);

// O arquivo aberto no leitor fica guardado: um editor com algo por salvar grava antes de
// outro arquivo entrar no lugar.
let leaveFile = null;

// Editor de arquivo de texto (código, HTML, .txt): o CodeMirror do app, com desfazer,
// busca (Ctrl+F) e Ctrl+S para salvar.
async function editFile(data, host, head, body) {
  const cm = await import("/static/vendor/codemirror.js");
  const box = element("div", "work-editor");
  const save = element("button", "btn-primary work-copy", "Salvar");
  const cancel = element("button", "text-btn work-copy", "Cancelar");
  save.type = cancel.type = "button";
  save.disabled = true;
  head.querySelectorAll("button:not(.work-back)").forEach((b) => b.remove());
  head.append(cancel, save);
  body.replaceWith(box);
  const store = async () => {
    if (save.disabled) return;
    save.disabled = true;
    try {
      await api("PUT", "/api/ai/work/file", { path: data.path, text: view.state.doc.toString() });
      toast("Arquivo salvo.");
      workChanged();
    } catch (error) {
      save.disabled = false;
      toast(error.message);
    }
  };
  const view = new cm.EditorView({
    parent: box,
    state: cm.EditorState.create({
      doc: data.text,
      extensions: [
        cm.history(),
        cm.drawSelection(),
        cm.search({ top: true }),
        cm.highlightSelectionMatches(),
        cm.EditorView.lineWrapping,
        cm.keymap.of([{ key: "Mod-s", preventDefault: true, run: () => (store(), true) }, cm.indentWithTab, ...cm.searchKeymap, ...cm.historyKeymap, ...cm.defaultKeymap]),
        cm.EditorView.updateListener.of((update) => update.docChanged && (save.disabled = false)),
      ],
    }),
  });
  view.focus();
  leaveFile = store;
  save.addEventListener("click", store);
  cancel.addEventListener("click", () => ((leaveFile = null), openFile(data.path, host).catch((error) => toast(error.message))));
}

// Nota do cofre: o mesmo editor das Notas (ao vivo, [[ligações]], caixas que viram tarefa),
// que grava sozinho. Não há modo "ler" separado nem botão de salvar.
async function noteEditor(data, head) {
  const { mountPageEditor } = await import("./page-editor.js");
  const body = element("div", "note-live work-note");
  const status = element("span", "hint work-status", "");
  head.querySelector(".work-copy").before(status);
  const editor = await mountPageEditor({ parent: body, path: data.note, onStatus: (text) => (status.textContent = text) });
  leaveFile = () => editor?.flush?.();
  return body;
}

// Abre um arquivo no leitor a partir de fora da árvore (um link na conversa, a ficha da
// entrega, uma nota da sessão): a aba Arquivos aparece só com o arquivo, sem a árvore.
export function openInReader(path) {
  showPane("files", { reveal: true });
  q("[data-work-pane='files']")?.classList.add("reading");
  return openFile(wholePath(path));
}

async function openFile(path, host = q("[data-files-view]")) {
  await leaveFile?.();
  leaveFile = null;
  const data = await api("GET", `/api/ai/work/file?path=${enc(path)}`);
  const head = element("header", "work-view-head");
  const back = element("button", "text-btn work-copy work-back", "‹ Arquivos");
  back.type = "button";
  back.title = "Voltar à lista de arquivos";
  back.addEventListener("click", () => q("[data-work-pane='files']")?.classList.remove("reading"));
  const copy = element("button", "text-btn work-copy", "Copiar caminho");
  copy.type = "button";
  copy.addEventListener("click", () => navigator.clipboard.writeText(data.path).then(() => toast("Caminho copiado."), () => toast("Não consegui copiar.")));
  head.append(back, glyph(glyphOf(data.name, false)), element("b", "", data.name), element("span", "hint", shortPath(data.path)), copy);
  head.title = data.path;
  if (host.matches("[data-files-view]")) {
    document.querySelectorAll("[data-work-open].active").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll("[data-work-open]").forEach((b) => b.dataset.workOpen === path && b.classList.add("active"));
  }
  let body;
  if (data.kind === "image") {
    body = element("img", "work-image");
    body.src = `/api/ai/work/raw?path=${enc(data.path)}`;
    body.alt = data.name;
  } else if (data.kind === "binary") {
    body = element("p", "hint", "Arquivo binário: não dá para mostrar aqui.");
  } else if (data.note && !data.truncated) {
    body = await noteEditor(data, head).catch(() => null);
  }
  if (!body && data.lang === "md") {
    body = element("article", "markdown");
    body.innerHTML = renderMarkdown(data.text);
  } else if (!body) {
    // Código com as cores da linguagem e os números das linhas ao lado.
    body = element("div", "work-source");
    const lines = data.text.replace(/\n$/, "").split("\n").length;
    const code = element("code", "");
    if (knows(data.lang)) code.innerHTML = highlight(data.text, data.lang);
    else code.textContent = data.text;
    const pre = element("pre", "work-code");
    pre.append(code);
    body.append(element("pre", "work-gutter", Array.from({ length: lines }, (_, i) => i + 1).join("\n")), pre);
  }
  if (data.kind === "text" && !data.truncated && !body.matches(".work-note")) {
    const edit = element("button", "text-btn work-copy", "Editar");
    edit.type = "button";
    edit.addEventListener("click", () => editFile(data, host, head, body).catch((error) => toast(error.message)));
    head.append(edit);
  }
  host.replaceChildren(head, body);
  if (data.truncated) host.append(element("p", "hint", "Arquivo grande: só o começo aparece."));
  host.scrollTop = 0;
}

// -- alterações ----------------------------------------------------------------------

function diffView(text) {
  const pre = element("pre", "work-code work-diff");
  for (const line of text.split("\n")) {
    const kind = line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") || line.startsWith("index ") ? "meta" : line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
    pre.append(element("span", kind ? `diff-${kind}` : "", `${line}\n`));
  }
  return pre;
}

async function loadChanges() {
  const list = q("[data-changes-list]");
  if (!list) return;
  let data;
  try {
    data = await api("GET", `/api/ai/work/changes?cwd=${enc(sessionFolder())}`);
  } catch (error) {
    return list.replaceChildren(element("p", "hint", error.message));
  }
  q("[data-changes-title]").textContent = data.git ? `Alterações${data.branch ? ` · ${data.branch}` : ""}` : "Mexidos nas últimas 24 horas";
  const rows = data.files.map((file) => {
    const b = element("button", "work-file work-change");
    b.type = "button";
    b.title = file.full;
    b.dataset.changeFile = file.path;
    b.dataset.changeFull = file.full;
    if (data.git) b.dataset.changeGit = "1";
    const name = file.path.split("/").pop();
    const where = file.path.slice(0, -name.length).replace(/\/$/, "");
    const label = element("span", "", name);
    if (where) label.append(element("i", "change-where", where));
    b.append(glyph(glyphOf(name, false)), label, element("small", `change-${file.status}`, file.status));
    return b;
  });
  const empty = data.git ? "Nada mudou desde o último commit." : "Esta pasta não usa git; nenhum arquivo foi mexido nas últimas 24 horas.";
  list.replaceChildren(...(rows.length ? rows : [element("p", "hint", empty)]));
  if (!data.git && rows.length) list.prepend(element("p", "hint", "Esta pasta não usa git: aparecem os arquivos mexidos, sem a comparação linha a linha."));
}

async function openChange(button) {
  const host = q("[data-changes-view]");
  if (!button.dataset.changeGit) return openFile(button.dataset.changeFull, host);
  const data = await api("GET", `/api/ai/work/diff?cwd=${enc(sessionFolder())}&file=${enc(button.dataset.changeFile)}`);
  const head = element("header", "work-view-head");
  head.append(glyph("code"), element("b", "", button.dataset.changeFile));
  document.querySelectorAll("[data-change-file].active").forEach((b) => b.classList.remove("active"));
  button.classList.add("active");
  host.replaceChildren(head, data.diff ? diffView(data.diff) : element("p", "hint", "Sem diferença para mostrar (arquivo binário ou apagado)."));
  host.scrollTop = 0;
}

// -- terminal ------------------------------------------------------------------------
// Um shell de verdade, vivo (ai-term.js): o que se digita vai para ele tecla por tecla.

setTerminalHooks({ folder: sessionFolder, changed: workChanged });

// -- navegador -----------------------------------------------------------------------

function go(raw) {
  let url = String(raw || "").trim();
  if (!url) return;
  if (!/^https?:\/\//i.test(url)) url = `${/^(localhost|127\.|\[::1\])/.test(url) ? "http" : "https"}://${url}`;
  const form = q("[data-web-form]");
  form.elements.url.value = url;
  q("[data-web-out]").href = url;
  localStorage.setItem("ai-web-url", url);
  // Site de fora (não é localhost): abre numa janela própria do app. No quadro, o Google
  // recusa o login (403) e o site não guarda a sessão; na janela, os dois funcionam.
  const local = /^https?:\/\/(localhost|127\.|\[::1\]|[^/]*\.localhost)/i.test(url);
  const native = window.pywebview?.api?.abrir_site;
  const empty = q("[data-web-empty]");
  if (!local && native) {
    q("[data-web-frame]").src = "about:blank";
    empty.hidden = false;
    empty.textContent = `${new URL(url).host} abriu numa janela própria do app: lá o login (inclusive com o Google) funciona e fica guardado. Enter de novo traz a janela para a frente.`;
    native(url);
    return;
  }
  empty.hidden = true;
  q("[data-web-frame]").src = reachable(url);
  q("[data-web-out]").href = reachable(url);
}

// Fora do PC (o celular, pelo túnel) "localhost" é o próprio aparelho: a prévia do projeto
// chega por /previa/<porta>/, que o app do PC serve. No PC o endereço fica como é.
function reachable(url) {
  const here = /^(localhost|127\.|\[::1\])/.test(location.hostname);
  const local = /^https?:\/\/(localhost|127\.\d+\.\d+\.\d+|\[::1\]):(\d+)(\/.*)?$/i.exec(url);
  if (here || !local) return url;
  return `/previa/${local[2]}${local[3] || "/"}`;
}

// -- prévias que os agentes subiram ------------------------------------------------
// O status em segundo plano traz as prévias de cada sessão. Uma nova na sessão aberta abre
// a aba Navegador nela; a faixa no topo troca entre elas e para cada uma.

const seenPreviews = new Set();
let previewChat = "";

export function paintPreviews(chat, items = []) {
  const bar = q("[data-web-previews]");
  if (!bar) return;
  if (chat !== previewChat) {
    // Trocou de sessão: as que já existiam não abrem a aba sozinhas.
    previewChat = chat;
    items.forEach((p) => seenPreviews.add(`${chat}|${p.name}|${p.url}|${p.started}`));
  }
  for (const item of items) {
    const key = `${chat}|${item.name}|${item.url}|${item.started}`;
    if (item.url && !seenPreviews.has(key)) {
      seenPreviews.add(key);
      showPane("browser", { reveal: true });
      go(item.url);
    }
  }
  bar.hidden = !items.length;
  const current = q("[data-web-form]")?.elements.url.value ?? "";
  bar.replaceChildren(
    ...items.map((item) => {
      const chip = element("span", `web-preview${item.url && current.startsWith(item.url) ? " active" : ""}`);
      const open = element("button", "web-preview-open");
      open.type = "button";
      open.dataset.webGo = item.url;
      open.disabled = !item.url;
      open.title = [item.command, item.cwd].filter(Boolean).join(" · ") || item.url;
      const dot = element("span", `web-preview-dot${item.state === "rodando" || item.state === "aberta" ? " on" : ""}`);
      open.append(dot, element("b", "", item.name), element("small", "", item.url ? item.url.replace(/^https?:\/\//, "") : item.state));
      const stop = element("button", "icon-btn web-preview-stop", "×");
      stop.type = "button";
      stop.dataset.previewStop = item.name;
      stop.title = "Parar esta prévia";
      chip.append(open, stop);
      return chip;
    }),
  );
}

// -- extensão do navegador -----------------------------------------------------------

async function loadExtension(always = false) {
  const box = q("[data-ext]");
  if (!box || (document.hidden && always !== true)) return;
  let state;
  try {
    state = await (await fetch("/api/browser/status")).json();
  } catch {
    return;
  }
  const text = state.connected ? `conectada${state.version ? ` · v${state.version}` : ""}` : state.paired ? "navegador fechado" : "não instalada";
  box.querySelector("[data-ext-status]").textContent = text;
  box.querySelector("[data-ext-help]").hidden = state.connected || state.paired;
  box.querySelector("[data-ext-folder]").textContent = state.folder;
  box.querySelector("[data-ext-unpair]").hidden = !state.paired;
}

if (q("[data-ext]") && !REMOTE) {
  loadExtension(true);
  setInterval(loadExtension, 10000);
}

// -- controle do computador -----------------------------------------------------------

function paintDesk(state) {
  const box = q("[data-desk]");
  if (!box) return;
  const toggle = box.querySelector("[data-desk-toggle]");
  toggle.disabled = !state.supported;
  toggle.setAttribute("aria-pressed", String(state.enabled));
  box.querySelector("[data-desk-status]").textContent = !state.supported ? "só no Windows" : state.enabled ? "ligado" : "desligado";
  const apps = box.querySelector("[data-desk-apps]");
  apps.replaceChildren();
  const rows = [...state.apps.map((app) => [app, "sempre"]), ...state.session.filter((app) => !state.apps.includes(app)).map((app) => [app, "até fechar"])];
  for (const [app, how] of rows) {
    const row = element("button", "panel-row panel-link");
    row.type = "button";
    row.dataset.deskForget = app;
    row.title = "Tirar a liberação deste programa";
    row.append(element("span", "", app), element("span", "panel-meta", `${how} · tirar`));
    apps.append(row);
  }
}

async function loadDesk() {
  if (!q("[data-desk]")) return;
  try {
    paintDesk(await (await fetch("/api/computer/status")).json());
  } catch {
    // app reiniciando
  }
}

if (q("[data-desk]") && !REMOTE) {
  loadDesk();
  setInterval(() => document.hidden || loadDesk(), 10000);
}

// -- eventos -------------------------------------------------------------------------

document.addEventListener("click", (event) => {
  const on = (selector) => event.target.closest(selector);
  const tab = on("[data-work-tab]");
  if (tab) return showPane(tab.dataset.workTab);
  const file = on("[data-work-open]");
  if (file) {
    event.preventDefault();
    // Link num texto da conversa (ou na ficha da entrega): a aba Arquivos aparece só com ele.
    const open = file.closest("[data-work-pane]") ? openFile(file.dataset.workOpen) : openInReader(file.dataset.workOpen);
    return open.catch((error) => toast(error.message));
  }
  const change = on("[data-change-file]");
  if (change) return openChange(change).catch((error) => toast(error.message));
  if (on("[data-files-refresh]")) return loadFiles();
  const desk = on("[data-desk-toggle]");
  if (desk) return api("POST", "/api/computer/enable", { enabled: desk.getAttribute("aria-pressed") !== "true" }).then(paintDesk);
  const forget = on("[data-desk-forget]");
  if (forget) return api("POST", "/api/computer/forget", { app: forget.dataset.deskForget }).then(paintDesk);
  if (on("[data-ext-copy]")) return navigator.clipboard.writeText(q("[data-ext-folder]").textContent).then(() => toast("Caminho copiado."));
  if (on("[data-ext-unpair]")) return api("POST", "/api/browser/unpair").then(() => loadExtension(true));
  if (on("[data-changes-refresh]")) return loadChanges();
  if (on("[data-term-clear]")) return clearTerminal();
  if (on("[data-term-restart]")) return restartTerminal(sessionFolder());
  if (on("[data-web-reload]")) return go(q("[data-web-form]").elements.url.value);
  const stopper = on("[data-preview-stop]");
  if (stopper && previewChat) {
    return api("POST", `/api/ai/chats/${previewChat}/previews/stop`, { name: stopper.dataset.previewStop })
      .then(() => stopper.closest(".web-preview")?.remove())
      .catch((error) => toast(error.message));
  }
  const link = on("[data-web-go]");
  if (link) {
    showPane("browser", { reveal: true });
    return go(link.dataset.webGo);
  }
});

document.addEventListener("submit", (event) => {
  if (event.target.matches("[data-web-form]")) {
    event.preventDefault();
    go(event.target.elements.url.value);
  }
});

document.addEventListener("change", (event) => {
  if (!event.target.matches?.("[data-term-shell]")) return;
  localStorage.setItem("ai-term-shell", event.target.value);
  restartTerminal(sessionFolder()); // outro shell: abre de novo, na pasta da sessão
});

document.addEventListener("input", (event) => {
  if (!event.target.matches("[data-files-find]")) return;
  clearTimeout(findTimer);
  const text = event.target.value;
  findTimer = setTimeout(() => findFiles(text), 180);
});

document.addEventListener("keydown", (event) => {
  if (event.target.matches?.("[data-files-find]")) {
    if (event.key === "Enter") q("[data-files-found] [data-work-open]")?.click();
    if (event.key === "Escape" && event.target.value) {
      event.target.value = "";
      findFiles("");
      event.stopPropagation();
    }
    return;
  }
});

if (q(".work-tabs")) {
  const shellPick = q("[data-term-shell]");
  if (shellPick && localStorage.getItem("ai-term-shell") === "cmd") shellPick.value = "cmd";
  const last = localStorage.getItem("ai-web-url");
  if (last) {
    q("[data-web-form]").elements.url.value = last;
    q("[data-web-out]").href = last;
  }
  // O arranjo guardado diz o que cada área mostra; sem ele, vale a última aba aberta.
  if (!mount(showPane)) showPane(localStorage.getItem("ai-pane") || "env");
}
