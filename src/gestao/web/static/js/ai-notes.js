// Notas do cofre: abrir e editar, as abas, a barra da direita, as tarefas e listas
// vivas dentro da nota e a paleta (Ctrl+O notas, Ctrl+P comandos).

import { api, ask as askUser, element, toast } from "./core.js";
import { renderMarkdown } from "./markdown.js";
import { openGraph } from "./ai-graph.js";
import { fetchCached, noteCache } from "./note-cache.js";

const page = document.querySelector("[data-ai]");


// -- notas -------------------------------------------------------------------------
// Como o Obsidian: editor ao vivo, abas, Ctrl+O (abrir nota), Ctrl+P (comandos),
// Ctrl+E (ler/editar) e Ctrl+N (nova nota).

let notePath = null;
let noteText = "";
let noteDirty = false;
let saveTimer = null;
let searchTimer = null;
let editorView = null;
let editorModule = null;
let noteList = [];
let recordList = []; // registros da Gestão: projetos, contatos, reuniões, metas, tarefas
let openSeq = 0;
const noteUrl = (path) => `/ia/notas?nota=${encodeURIComponent(path)}`;
const TABS_KEY = "note-tabs";
const readMode = () => localStorage.getItem("note-mode") === "ler";

async function loadNoteList() {
  const cached = noteCache.getCatalog();
  if (cached?.data && !noteList.length) {
    noteList = cached.data.notes ?? [];
    recordList = cached.data.records ?? [];
  }
  const res = await fetchCached("/api/vault/catalog", cached?.etag ?? null);
  if (res.status === 200 && res.data) {
    noteCache.setCatalog(res.data, res.etag);
    noteList = res.data.notes;
    recordList = res.data.records;
  }
  return noteList;
}

const recordByPage = (path) => recordList.find((r) => r.path === path);

// O que o [[ e o Ctrl+O oferecem: notas (as páginas de registro com o tipo ao lado) e
// os registros que ainda não têm página.
function linkEntries() {
  const notes = noteList.map((n) => {
    const record = recordByPage(n.path);
    return { title: n.title, path: n.path, hint: record ? record.singular : n.folder, record };
  });
  const loose = recordList.filter((r) => !r.path).map((r) => ({ title: r.title, path: null, hint: r.singular, record: r }));
  return [...notes, ...loose];
}

function chipFor(name) {
  const note = findByTitle(name);
  const lower = name.trim().toLowerCase();
  const record = note ? recordByPage(note.path) : recordList.find((r) => !r.path && r.title.toLowerCase() === lower);
  return record ? { icon: record.icon, status: record.status } : null;
}

async function createPage(record) {
  const { path } = await api("POST", "/api/vault/page", { collection: record.collection, id: record.id });
  await loadNoteList();
  return path;
}

async function openRecordPage(record, options = {}) {
  return openNote(record.path ?? (await createPage(record)), options);
}

const findByTitle = (name) => noteList.find((n) => n.title.toLowerCase() === name.trim().toLowerCase() || n.path.toLowerCase() === name.trim().toLowerCase());

// Abas: caminhos abertos e a ativa, guardados no navegador.
function readTabs() {
  try {
    const saved = JSON.parse(localStorage.getItem(TABS_KEY));
    return { paths: saved.paths.filter(Boolean), active: saved.active };
  } catch {
    return { paths: [], active: null };
  }
}
const writeTabs = (tabs) => localStorage.setItem(TABS_KEY, JSON.stringify(tabs));

function placeTab(path, { newTab = false } = {}) {
  const tabs = readTabs();
  if (!tabs.paths.includes(path)) {
    const at = tabs.paths.indexOf(tabs.active);
    if (newTab || at < 0) tabs.paths.splice(at + 1, 0, path);
    else tabs.paths[at] = path; // como no Obsidian: a ligação abre na aba atual
  }
  tabs.active = path;
  writeTabs(tabs);
  renderTabs();
}

function renderTabs() {
  const strip = document.querySelector("[data-note-tabs]");
  if (!strip) return;
  const tabs = readTabs();
  strip.replaceChildren(
    ...tabs.paths.map((path) => {
      const tab = element("div", `note-tab${path === tabs.active ? " active" : ""}`);
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-selected", String(path === tabs.active));
      tab.dataset.noteTab = path;
      tab.title = path;
      const name = element("span", "", path.split("/").pop().replace(/\.md$/, ""));
      const close = element("button", "note-tab-close", "×");
      close.type = "button";
      close.dataset.noteTabClose = path;
      close.setAttribute("aria-label", "Fechar aba");
      tab.append(name, close);
      return tab;
    }),
  );
  const add = element("button", "note-tab-add icon-btn", "+");
  add.type = "button";
  add.title = "Abrir nota (Ctrl O)";
  add.dataset.paletteOpen = "notes";
  strip.append(add);
}

async function closeTab(path) {
  const tabs = readTabs();
  const at = tabs.paths.indexOf(path);
  if (at < 0) return;
  tabs.paths.splice(at, 1);
  if (tabs.active === path) tabs.active = tabs.paths[Math.min(at, tabs.paths.length - 1)] ?? null;
  writeTabs(tabs);
  if (tabs.active) return openNote(tabs.active, { tab: false });
  await flushSave();
  notePath = null;
  editorView?.destroy();
  editorView = null;
  renderTabs();
  document.querySelector("[data-note-view]").replaceChildren(emptyNotes());
  history.replaceState(null, "", "/ia/notas");
}

function emptyNotes() {
  const box = element("div", "chat-empty");
  box.append(element("h2", "", "Notas"));
  const p = element("p", "", "Ctrl O abre uma nota, Ctrl N cria outra e Ctrl P mostra os comandos.");
  box.append(p);
  return box;
}

async function paintNote(view, note, { edit = false, push = true, tab = true, newTab = false } = {}) {
  notePath = note.path;
  noteText = note.text;
  placeTab(note.path, { newTab: newTab || !tab });

  const name = note.path.replace(/\.md$/, "");
  const title = element("input", "note-title");
  title.value = name.split("/").pop();
  title.setAttribute("aria-label", "Nome da nota");
  title.dataset.folder = name.includes("/") ? name.slice(0, name.lastIndexOf("/")) : "";
  const bar = element("div", "note-bar");
  const where = element("span", "hint note-where", name.includes("/") ? name.slice(0, name.lastIndexOf("/")) : "Cofre");
  const toggle = element("button", "text-btn", "");
  toggle.type = "button";
  toggle.dataset.noteToggle = "";
  toggle.title = "Alternar leitura e edição (Ctrl E)";
  const trash = element("button", "text-btn danger", "Lixeira");
  trash.type = "button";
  trash.dataset.noteTrash = "";
  trash.title = "Mover para a lixeira do cofre";
  bar.append(where, toggle, trash);

  const props = note.record ? recordHeader(note.record) : null;
  const read = element("article", "markdown note-read");
  read.innerHTML = note.html;
  read.dataset.noteRead = "";
  const live = element("div", "note-live");
  live.dataset.noteLive = "";
  const back = element("section", "backlinks");
  back.append(element("h3", "", `Ligações para esta nota (${note.backlinks.length})`));
  back.append(...note.backlinks.map((b) => {
    const a = element("a", "wikilink", b.title);
    a.dataset.note = b.path;
    return a;
  }));
  if (!note.backlinks.length) back.append(element("p", "hint", "Nenhuma nota liga para cá ainda."));
  const sheet = element("div", "note-sheet");
  sheet.append(title, bar, ...(props ? [props] : []), read, live, back);
  view.replaceChildren(sheet);

  editorModule ??= await import("./note-editor.js");
  editorView?.destroy();
  editorView = editorModule.createEditor({
    parent: live,
    doc: note.text,
    notes: () => noteList,
    entries: linkEntries,
    chipFor,
    createPage,
    onChange: (text, { remote } = {}) => {
      noteText = text;
      if (remote) return; // marcas de tarefa que o servidor pôs: já estão salvas
      noteDirty = true;
      clearTimeout(saveTimer);
      saveTimer = setTimeout(saveNote, 600);
    },
    onOpen: (target, options) => openTarget(target, options),
    onSave: () => saveNote(),
    // Saiu da linha de uma caixa nova: salva já, para a tarefa nascer na Gestão.
    onTaskLine: () => {
      noteDirty = true;
      saveNote();
    },
    onOpenTask: (id, event) => openTask(id, event),
    blockFor: (query, host) => fillBlock(host, query),
  });
  enhanceRead(read);
  setMode(!edit && readMode());
  if (edit || !readMode()) editorView.focus();

  loadSide(note.path);
  document.querySelectorAll("[data-note-link]").forEach((a) => a.classList.toggle("active", a.dataset.noteLink === note.path));
  if (push) history.replaceState(null, "", noteUrl(note.path));
}

async function openNote(path, options = {}) {
  const view = document.querySelector("[data-note-view]");
  if (!view) return (location.href = noteUrl(path));
  await flushSave();
  const seq = ++openSeq;
  const url = `/api/vault/note?path=${encodeURIComponent(path)}`;
  const cached = noteCache.getNote(path);
  if (cached?.data) {
    await paintNote(view, cached.data, options);
    fetchCached(url, cached.etag)
      .then((res) => {
        if (res.status !== 200 || !res.data) return;
        noteCache.setNote(res.data.path, res.data, res.etag);
        if (seq !== openSeq || noteDirty) return;
        if (res.data.text !== cached.data.text || res.data.html !== cached.data.html) {
          paintNote(view, res.data, { ...options, push: false, tab: false, newTab: false });
        }
      })
      .catch((error) => {
        if (seq !== openSeq) return;
        if (/não encontrada/i.test(error.message)) {
          noteCache.dropNote(path);
          if (readTabs().paths.includes(path)) closeTab(path);
        }
      });
    return;
  }
  let res;
  try {
    res = await fetchCached(url, null);
  } catch (error) {
    toast(error.message);
    // Aba de uma nota que sumiu (renomeada ou apagada fora do app): fecha a aba.
    // Outro erro (servidor reiniciando) não mexe nas abas.
    if (/não encontrada/i.test(error.message) && readTabs().paths.includes(path)) return closeTab(path);
    return renderTabs();
  }
  if (seq !== openSeq || !res.data) return;
  noteCache.setNote(res.data.path, res.data, res.etag);
  await paintNote(view, res.data, options);
}

// -- barra da direita: autoria, estrutura, Na Gestão e ligações -----------------

let sideTimer = null;
async function loadSide(path) {
  const panel = document.querySelector("[data-backlinks]");
  if (!panel) return;
  let side;
  try {
    side = await api("GET", `/api/vault/side?path=${encodeURIComponent(path)}`);
  } catch {
    return;
  }
  if (path !== notePath) return; // outra nota abriu enquanto isto carregava
  const show = (name, on) => {
    const box = document.querySelector(`[data-side-${name}]`);
    if (box) box.hidden = !on;
    return document.querySelector(`[data-side-${name}-body]`);
  };

  const author = show("author", side.authorship.who);
  if (author) {
    const row = element("p", `side-author ${side.authorship.kind || ""}`);
    row.append(element("b", "", side.authorship.who), element("span", "hint", side.authorship.when));
    author.replaceChildren(row);
  }

  const outline = show("outline", side.outline.length > 1);
  if (outline) {
    outline.replaceChildren(...side.outline.map((h) => {
      const button = element("button", `side-heading level-${h.level}`, h.text);
      button.type = "button";
      button.dataset.sideLine = h.line;
      return button;
    }));
  }

  const gestao = show("gestao", side.gestao.length > 0);
  if (gestao) {
    gestao.replaceChildren(...side.gestao.map((r) => {
      const row = element("button", "panel-row panel-link side-record");
      row.type = "button";
      row.dataset.sideRecord = `${r.collection}:${r.id}`;
      const text = element("span", "", r.title);
      const meta = element("span", "panel-meta", r.status ? r.status.label : r.singular.toLowerCase());
      if (r.status) meta.className = `panel-meta tag tag-${r.status.color}`;
      row.title = `${r.singular} · ${r.why}`;
      row.append(element("small", "side-why", r.why), text, meta);
      return row;
    }));
  }

  const link = (item) => {
    const a = element("a", "wikilink", item.title);
    a.dataset.note = item.path;
    return a;
  };
  const parts = [];
  parts.push(element("p", "panel-sub", `Para cá (${side.backlinks.length})`));
  parts.push(...(side.backlinks.length ? side.backlinks.map(link) : [element("p", "hint", "Nenhuma nota liga para cá ainda.")]));
  parts.push(element("p", "panel-sub", `Daqui para (${side.outgoing.length + side.missing.length})`));
  parts.push(...side.outgoing.map(link));
  parts.push(...side.missing.map((title) => {
    const a = element("a", "wikilink missing", title);
    a.dataset.note = title;
    a.title = "Ainda não existe: clique para criar";
    return a;
  }));
  if (!side.outgoing.length && !side.missing.length) parts.push(element("p", "hint", "Esta nota não liga para outras."));
  panel.replaceChildren(...parts);
}

// Depois de salvar, a barra acompanha (sem pedir a cada tecla).
function refreshSide() {
  clearTimeout(sideTimer);
  sideTimer = setTimeout(() => notePath && loadSide(notePath), 1500);
}

function goToLine(line) {
  const reading = !document.querySelector("[data-note-read]")?.hidden;
  if (reading) {
    const headings = [...document.querySelectorAll("[data-note-read] :is(h1,h2,h3,h4,h5,h6)")];
    const index = [...document.querySelectorAll("[data-side-line]")].findIndex((b) => Number(b.dataset.sideLine) === line);
    headings[index]?.scrollIntoView({ block: "start", behavior: "smooth" });
    return;
  }
  if (!editorView) return;
  const pos = editorView.state.doc.line(Math.min(line + 1, editorView.state.doc.lines)).from;
  editorView.dispatch({ selection: { anchor: pos }, scrollIntoView: true });
  editorView.focus();
}

document.addEventListener("click", (event) => {
  const heading = event.target.closest("[data-side-line]");
  if (heading) return goToLine(Number(heading.dataset.sideLine));
  const record = event.target.closest("[data-side-record]");
  if (record) {
    const [collection, id] = record.dataset.sideRecord.split(":");
    import("./database.js").then(({ openPeek }) => openPeek({ collection, id }));
  }
});

// Topo de uma página de registro: os campos do banco, editáveis como no painel da Gestão
// (os controles e a gravação são os do database.js).
function recordHeader(record) {
  const box = element("section", "note-props");
  const head = element("div", "note-props-head");
  const kind = element("span", "note-props-kind");
  kind.innerHTML = record.icon;
  kind.append(element("span", "", record.singular));
  const open = element("a", "text-btn", "Abrir na Gestão");
  open.href = record.url;
  head.append(kind, open);
  const fields = element("div", "note-props-fields hint", "Carregando campos…");
  box.append(head, fields);
  fetch(`/c/${record.collection}/${record.id}/props`)
    .then((r) => (r.ok ? r.text() : Promise.reject()))
    .then((html) => (fields.outerHTML = html))
    .catch(() => (fields.textContent = "Não foi possível carregar os campos."));
  if (record.notes) {
    const notes = element("details", "note-props-notes");
    notes.append(element("summary", "", "Anotações que ainda estão no campo da Gestão"));
    const body = element("div", "markdown");
    body.innerHTML = renderMarkdown(record.notes);
    notes.append(body);
    box.append(notes);
  }
  return box;
}

function setMode(reading) {
  const read = document.querySelector("[data-note-read]");
  const live = document.querySelector("[data-note-live]");
  const toggle = document.querySelector("[data-note-toggle]");
  if (!read || !live) return;
  read.hidden = !reading;
  live.hidden = reading;
  toggle.textContent = reading ? "Editar" : "Ler";
  localStorage.setItem("note-mode", reading ? "ler" : "editar");
}

async function toggleMode() {
  const reading = !document.querySelector("[data-note-read]")?.hidden;
  if (!reading) await flushSave();
  setMode(!reading);
  if (reading) editorView?.focus();
}

// Ligação no editor: abre a nota com esse nome ou cria uma nova.
async function openTarget(target, { newTab = false } = {}) {
  const found = findByTitle(target);
  if (found) return openNote(found.path, { newTab });
  const record = recordList.find((r) => r.title.toLowerCase() === target.trim().toLowerCase());
  if (record) return openRecordPage(record, { newTab });
  const created = await api("POST", "/api/vault/note", { folder: "", title: target });
  await loadNoteList();
  return openNote(created.path, { newTab, edit: true });
}

async function saveNote() {
  clearTimeout(saveTimer);
  if (!notePath || !noteDirty) return;
  noteDirty = false;
  // A linha do cursor ainda está sendo escrita: a caixa dela só vira tarefa depois.
  const editing = editorView?.hasFocus ? editorView.state.doc.lineAt(editorView.state.selection.main.head).number - 1 : null;
  const result = await api("PUT", "/api/vault/note", { path: notePath, text: noteText, editing });
  if (result.markers?.length && editorView) {
    editorModule.applyMarkers(editorView, result.markers);
    toast(result.markers.length === 1 ? "Tarefa criada na Gestão." : `${result.markers.length} tarefas criadas na Gestão.`);
  }
  const read = document.querySelector("[data-note-read]");
  if (read) {
    read.innerHTML = result.html;
    enhanceRead(read);
  }
  const prev = noteCache.getNote(notePath)?.data;
  if (prev) noteCache.setNote(notePath, { ...prev, text: noteText, html: result.html }, null);
  refreshSide();
}

// -- tarefas e listas vivas da Gestão dentro da nota ----------------------------------

// Bloco com uma consulta pronta; na página de um projeto, já filtra por ele.
function insertBlock() {
  if (!editorView) return;
  setMode(false);
  const onProject = editorView && document.querySelector(".record-props[data-collection]")?.dataset.collection === "projetos";
  const query = onProject ? "tarefas abertas projeto:este" : "tarefas abertas";
  const { state } = editorView;
  const line = state.doc.lineAt(state.selection.main.head);
  const lead = line.text.trim() ? "\n\n" : "";
  const at = line.text.trim() ? line.to : line.from;
  const insert = `${lead}\`\`\`gestao\n${query}\n\`\`\`\n`;
  const cursor = at + lead.length + "```gestao\n".length + query.length;
  editorView.dispatch({ changes: { from: at, insert }, selection: { anchor: cursor } });
  editorView.focus();
}

function openTask(id, event) {
  const url = `/c/tarefas?open=${id}`;
  if (event?.ctrlKey || event?.metaKey) return window.open(url, "_blank");
  flushSave().then(() => (location.href = url));
}

async function fillBlock(host, query) {
  host.dataset.gestaoQuery = query;
  let html;
  try {
    ({ html } = await api("POST", "/api/vault/block", { query, path: notePath }));
  } catch (error) {
    host.querySelector(".gestao-block")?.replaceWith(Object.assign(document.createElement("div"), { className: "gestao-block gb-error", textContent: error.message }));
    return;
  }
  const box = document.createElement("div");
  box.innerHTML = html;
  const block = box.firstElementChild;
  host.querySelector(".gestao-block")?.replaceWith(block);
  block.querySelectorAll("video.meet-video").forEach(explainVideo);
}

// Gravação do Meet que não toca: pergunta o motivo ao servidor e mostra o que fazer,
// em geral reconectar o Google aceitando ver os arquivos do Drive.
function explainVideo(video) {
  video.addEventListener("error", async () => {
    const answer = await fetch(video.src, { headers: { Range: "bytes=0-0" } })
      .then((r) => (r.ok ? { message: "O vídeo não abriu neste player. Use o link do Drive." } : r.json()))
      .catch(() => ({ message: "Não deu para buscar a gravação agora." }));
    const note = document.createElement("div");
    note.className = "meet-problem";
    note.append(Object.assign(document.createElement("p"), { textContent: answer.message }));
    if (answer.kind === "scope") {
      const button = Object.assign(document.createElement("button"), { type: "button", className: "btn-primary", textContent: "Reconectar o Google" });
      button.dataset.run = "/api/google/connect";
      note.append(button);
    }
    video.replaceWith(note);
  });
}

const refreshBlocks = () =>
  Promise.all([...document.querySelectorAll("[data-gestao-query]")].map((host) => fillBlock(host, host.dataset.gestaoQuery)));

// Leitura: as caixas `[ ]` viram checkbox de verdade (marcar edita o texto da nota, que
// leva a mudança para a tarefa) e os blocos ```gestao``` viram a lista viva.
function enhanceRead(read) {
  let index = 0;
  for (const li of read.querySelectorAll("li")) {
    const first = li.firstChild;
    const match = first?.nodeType === Node.TEXT_NODE && /^\s*\[([ xX])\]\s+/.exec(first.textContent);
    if (!match) continue;
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "read-task";
    box.checked = match[1] !== " ";
    box.dataset.taskIndex = String(index++);
    first.textContent = first.textContent.slice(match[0].length);
    li.classList.add("task-item");
    li.classList.toggle("done", box.checked);
    li.prepend(box);
  }
  for (const code of read.querySelectorAll("pre > code.language-gestao")) {
    const host = document.createElement("div");
    host.className = "gestao-block-host";
    host.innerHTML = '<div class="gestao-block gb-loading">Carregando a lista…</div>';
    code.parentElement.replaceWith(host);
    fillBlock(host, code.textContent.trim());
  }
}

// Marca a N-ésima caixa do texto (fora de blocos de código), como no editor.
function toggleTaskLine(index, checked) {
  if (!editorView) return;
  const { doc } = editorView.state;
  let seen = -1;
  let fenced = false;
  for (let n = 1; n <= doc.lines; n++) {
    const line = doc.line(n);
    if (/^\s*(```|~~~)/.test(line.text)) fenced = !fenced;
    if (fenced) continue;
    const m = /^(\s*[-*+]\s+\[)([ xX])\]/.exec(line.text);
    if (!m || ++seen !== index) continue;
    const at = line.from + m[1].length;
    editorView.dispatch({ changes: { from: at, to: at + 1, insert: checked ? "x" : " " } });
    return;
  }
}

document.addEventListener("change", async (event) => {
  const readBox = event.target.closest?.(".read-task");
  if (readBox) {
    readBox.closest("li")?.classList.toggle("done", readBox.checked);
    toggleTaskLine(Number(readBox.dataset.taskIndex), readBox.checked);
    return saveNote();
  }
  const blockBox = event.target.closest?.("[data-gb-toggle]");
  if (!blockBox) return;
  const row = blockBox.closest("[data-id]");
  try {
    await api("PATCH", `/api/c/${row.dataset.collection}/${row.dataset.id}`, { status: blockBox.checked ? "concluida" : "a_fazer" });
  } catch (error) {
    blockBox.checked = !blockBox.checked;
    return toast(error.message);
  }
  await refreshBlocks();
  // A caixa da própria nota (se a tarefa nasceu aqui) acompanha a mudança.
  if (notePath && noteText.includes(`^t-${row.dataset.id}`)) {
    await flushSave();
    const fresh = await api("GET", `/api/vault/note?path=${encodeURIComponent(notePath)}`);
    if (fresh.text !== noteText && editorView) {
      editorModule.replaceFromServer(editorView, fresh.text);
      const read = document.querySelector("[data-note-read]");
      if (read) {
        read.innerHTML = fresh.html;
        enhanceRead(read);
      }
    }
  }
});

document.addEventListener("click", (event) => {
  const open = event.target.closest?.("[data-gb-open]");
  if (!open || !document.querySelector("[data-note-view]")) return;
  event.preventDefault();
  const row = open.closest("[data-id]");
  if (row.dataset.collection === "tarefas") return openTask(row.dataset.id, event);
  const record = recordList.find((r) => r.id === row.dataset.id);
  if (record) return openRecordPage(record, { newTab: event.ctrlKey || event.metaKey });
  location.href = open.href;
});
const flushSave = () => (noteDirty ? saveNote() : Promise.resolve());

// A nota nova já vem com o título escrito: o texto continua embaixo dele, não antes.
function caretToEnd() {
  if (!editorView) return;
  editorView.dispatch({ selection: { anchor: editorView.state.doc.length }, scrollIntoView: true });
  editorView.focus();
}

async function newNote(folder, title = "") {
  const created = await api("POST", "/api/vault/note", { folder, title });
  await loadNoteList();
  if (document.querySelector("[data-note-view]")) {
    await openNote(created.path, { edit: true, newTab: true });
    return caretToEnd();
  }
  location.href = `${noteUrl(created.path)}&editar=1`;
}

// -- paleta: Ctrl+O (notas) e Ctrl+P (comandos) -------------------------------------

function fuzzy(query, text) {
  const q = query.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
  const t = text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
  if (!q) return 1;
  if (t.includes(q)) return 100 - t.indexOf(q);
  let at = 0;
  for (const ch of q) {
    at = t.indexOf(ch, at);
    if (at < 0) return 0;
    at++;
  }
  return 1;
}

// Pasta do projeto da nota aberta (`Projetos/Aurora`): é a base daquele projeto.
function projectFolder() {
  const parts = (notePath ?? "").split("/");
  return parts.length >= 3 && parts[0] === "Projetos" ? `${parts[0]}/${parts[1]}` : "";
}

function commands() {
  const inNote = Boolean(notePath);
  const base = projectFolder();
  const project = base.split("/").pop();
  return [
    { label: "Abrir nota", hint: "Ctrl O", run: () => openPalette("notes") },
    { label: "Nova nota", hint: "Ctrl N", run: () => newNote("") },
    base && { label: `Nova nota em ${project}`, hint: "base do projeto", run: () => newNote(base) },
    base && { label: `Grafo de ${project}`, hint: "só este projeto", run: () => openGraph(base) },
    inNote && { label: "Alternar leitura e edição", hint: "Ctrl E", run: toggleMode },
    inNote && { label: "Fechar aba", run: () => closeTab(notePath) },
    inNote && { label: "Inserir lista da Gestão", hint: "bloco gestao", run: insertBlock },
    inNote && { label: "Renomear nota", run: () => document.querySelector(".note-title")?.select() },
    { label: "Buscar em todas as notas", run: () => document.querySelector("[data-vault-search]")?.focus() },
    { label: "Abrir o grafo", run: () => document.querySelector("[data-graph]")?.click() },
    { label: "Ir para o Início", run: () => openTarget("Início") },
    inNote && { label: "Mover nota para a lixeira", run: () => document.querySelector("[data-note-trash]")?.click() },
  ].filter(Boolean);
}

let paletteItems = [];
let paletteIndex = 0;
let paletteKind = "notes";

function openPalette(kind) {
  const dialog = document.querySelector("[data-palette]");
  if (!dialog) return;
  paletteKind = kind;
  const input = dialog.querySelector("[data-palette-input]");
  input.value = "";
  input.placeholder = kind === "notes" ? "Abrir nota… (Enter abre, Ctrl Enter em aba nova)" : "Comando…";
  if (!dialog.open) dialog.showModal();
  if (kind === "notes" && !noteList.length) loadNoteList().then(fillPalette);
  fillPalette();
  input.focus();
}

function fillPalette() {
  const dialog = document.querySelector("[data-palette]");
  const query = dialog.querySelector("[data-palette-input]").value.trim();
  if (paletteKind === "notes") {
    const recent = readTabs().paths;
    paletteItems = linkEntries()
      .map((e) => ({ entry: e, score: fuzzy(query, e.title) * 2 + (e.path && fuzzy(query, e.path) ? 1 : 0) + (query ? 0 : recent.includes(e.path) ? 50 : 0) }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score || a.entry.title.localeCompare(b.entry.title))
      .slice(0, 50)
      .map(({ entry }) => ({
        label: entry.title,
        hint: entry.hint || "",
        run: (newTab) => (entry.path ? openNote(entry.path, { newTab }) : openRecordPage(entry.record, { newTab })),
      }));
    if (query && !findByTitle(query)) paletteItems.push({ label: `Criar “${query}”`, hint: "nova nota", run: () => newNote("", query) });
  } else {
    paletteItems = commands().map((c) => ({ ...c, score: fuzzy(query, c.label) })).filter((c) => c.score > 0).sort((a, b) => b.score - a.score);
  }
  paletteIndex = 0;
  const list = dialog.querySelector("[data-palette-list]");
  list.replaceChildren(
    ...paletteItems.map((item, i) => {
      const li = element("li", `palette-item${i === 0 ? " on" : ""}`);
      li.dataset.paletteIndex = i;
      li.setAttribute("role", "option");
      li.append(element("span", "", item.label), element("kbd", "", item.hint || ""));
      return li;
    }),
  );
  if (!paletteItems.length) list.append(element("li", "hint", "Nada encontrado."));
}

function movePalette(step) {
  const items = document.querySelectorAll("[data-palette-list] .palette-item");
  if (!items.length) return;
  paletteIndex = (paletteIndex + step + items.length) % items.length;
  items.forEach((li, i) => li.classList.toggle("on", i === paletteIndex));
  items[paletteIndex].scrollIntoView({ block: "nearest" });
}

function runPalette(index = paletteIndex, newTab = false) {
  const item = paletteItems[index];
  if (!item) return;
  document.querySelector("[data-palette]").close();
  item.run(newTab);
}

// Notas do cofre: ligações, abas, paleta, grafo.
document.addEventListener("click", async (event) => {
  if (!page) return;
  const on = (s) => event.target.closest(s);
  // As notas da sessão (aba Notas do chat) abrem como arquivo, pelo chat.
  if (on("[data-notes-list] [data-session-note], [data-notes-graph] .graph-node")) return;

  const wikilink = on("a[data-note], .graph-node");
  if (wikilink) {
    event.preventDefault();
    const target = wikilink.dataset.note;
    const newTab = event.ctrlKey || event.metaKey;
    document.querySelector("[data-graph-dialog]")?.close();
    if (wikilink.classList.contains("missing") || !target.endsWith(".md")) return openTarget(target.replace(/\.md$/, ""), { newTab });
    return openNote(target, { newTab });
  }
  const tabClose = on("[data-note-tab-close]");
  if (tabClose) return closeTab(tabClose.dataset.noteTabClose);
  const tab = on("[data-note-tab]");
  if (tab) return openNote(tab.dataset.noteTab, { tab: false });
  const paletteOpener = on("[data-palette-open]");
  if (paletteOpener) return openPalette(paletteOpener.dataset.paletteOpen);
  const paletteItem = on("[data-palette-index]");
  if (paletteItem) return runPalette(Number(paletteItem.dataset.paletteIndex), event.ctrlKey || event.metaKey);
  if (event.target.matches("[data-palette]")) return event.target.close(); // clique fora da caixa
  const link = on("[data-note-link]");
  if (link) {
    event.preventDefault();
    return openNote(link.dataset.noteLink);
  }
  const creator = on("[data-note-new]");
  if (creator) {
    event.preventDefault();
    return newNote(creator.dataset.noteNew);
  }
  if (on("[data-note-toggle]")) return toggleMode();
  if (on("[data-note-trash]") && notePath) {
    if (!(await askUser("Mover esta nota para a lixeira do cofre?", { ok: "Mover", danger: true }))) return;
    const gone = notePath;
    noteDirty = false;
    await api("DELETE", `/api/vault/note?path=${encodeURIComponent(gone)}`);
    noteCache.dropNote(gone);
    await loadNoteList();
    toast("Nota movida para a lixeira do cofre.");
    return closeTab(gone);
  }
  if (on("[data-graph]")) {
    return openGraph();
  }
  if (on("[data-graph-close]")) return document.querySelector("[data-graph-dialog]").close();
});

document.addEventListener("keydown", (event) => {
  if (event.target.matches?.("[data-palette-input]")) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      return movePalette(event.key === "ArrowDown" ? 1 : -1);
    }
    if (event.key === "Enter") {
      event.preventDefault();
      return runPalette(paletteIndex, event.ctrlKey || event.metaKey);
    }
  }
  if (page?.dataset.ai === "cofre" && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey) {
    const key = event.key.toLowerCase();
    const action = { o: () => openPalette("notes"), p: () => openPalette("commands"), n: () => newNote(""), e: () => notePath && toggleMode() }[key];
    if (action) {
      event.preventDefault();
      return action();
    }
  }
});

document.addEventListener("input", (event) => {
  if (event.target.matches("[data-palette-input]")) return fillPalette();
  if (event.target.matches("[data-vault-search]")) {
    clearTimeout(searchTimer);
    const query = event.target.value.trim();
    const box = document.querySelector("[data-vault-results]");
    searchTimer = setTimeout(async () => {
      if (query !== event.target.value.trim()) return;
      if (!query) return (box.hidden = true);
      const hits = await api("GET", `/api/vault/search?q=${encodeURIComponent(query)}`);
      box.hidden = false;
      box.replaceChildren(
        ...hits.map((h) => {
          const a = element("a", "vault-hit");
          a.dataset.note = h.path;
          a.append(element("b", "", h.title), element("span", "", h.snippet));
          return a;
        }),
      );
      if (!hits.length) box.append(element("p", "hint", "Nada encontrado."));
    }, 200);
  }
});

// Renomear a nota pelo título.
document.addEventListener("change", async (event) => {
  const title = event.target.closest(".note-title");
  if (!title || !notePath) return;
  const folder = title.dataset.folder;
  const to = folder ? `${folder}/${title.value}` : title.value;
  await flushSave();
  const result = await api("POST", "/api/vault/rename", { path: notePath, to });
  noteCache.dropNote(notePath);
  const tabs = readTabs();
  tabs.paths = tabs.paths.map((p) => (p === notePath ? result.path : p));
  tabs.active = result.path;
  writeTabs(tabs);
  location.href = noteUrl(result.path); // a árvore da barra lateral vem do servidor
});
const vault = document.querySelector("[data-vault]");
if (vault) {
  // Sem nota no endereço, volta para a aba ativa da última vez (ou para o Início).
  const params = new URLSearchParams(location.search);
  loadNoteList().finally(() => {
    const start = params.get("nota") || readTabs().active || vault.dataset.note;
    const line = Number(params.get("linha")) || 0; // veio da busca: abre na linha achada
    if (start) {
      openNote(start, { edit: params.has("editar") || line > 0, push: !params.get("nota") }).then(() => {
        if (!line && params.has("editar")) return caretToEnd();
        if (!line || !editorView) return;
        const target = editorView.state.doc.line(Math.min(line, editorView.state.doc.lines));
        // Marca só a palavra achada; sem ela (ou se a linha mudou), a linha inteira.
        const word = (params.get("marca") || "").toLowerCase();
        const at = word ? target.text.toLowerCase().indexOf(word) : -1;
        const range = at >= 0 ? { anchor: target.from + at, head: target.from + at + word.length } : { anchor: target.from, head: target.to };
        editorView.dispatch({ selection: range, scrollIntoView: true });
        editorView.focus();
      });
    }
    else renderTabs();
  });
}
