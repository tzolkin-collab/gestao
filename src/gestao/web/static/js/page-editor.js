// O editor das Notas em qualquer lugar: monta, num elemento, o mesmo editor (CodeMirror
// com pré-visualização ao vivo, [[ligações]], `- [ ]` que vira tarefa e blocos ```gestao```)
// para uma nota do cofre, com a mesma gravação das Notas. Usado na ficha do registro
// ("Editar aqui"); a tela de Notas monta o dela em ai.js, com as mesmas rotas.

import { api, toast } from "./core.js";

let editorModule = null;
let catalog = null; // { notes, records }: o que o [[ sugere

const noteUrl = (path) => `/ia/notas?nota=${encodeURIComponent(path)}`;

async function loadCatalog() {
  catalog = await api("GET", "/api/vault/catalog");
  return catalog;
}

const recordByPage = (path) => catalog.records.find((r) => r.path === path);
const findByTitle = (name) => {
  const lower = name.trim().toLowerCase();
  return catalog.notes.find((n) => n.title.toLowerCase() === lower || n.path.toLowerCase() === lower);
};

function entries() {
  const notes = catalog.notes.map((n) => {
    const record = recordByPage(n.path);
    return { title: n.title, path: n.path, hint: record ? record.singular : n.folder, record };
  });
  const loose = catalog.records
    .filter((r) => !r.path)
    .map((r) => ({ title: r.title, path: null, hint: r.singular, record: r }));
  return [...notes, ...loose];
}

function chipFor(name) {
  const note = findByTitle(name);
  const lower = name.trim().toLowerCase();
  const record = note
    ? recordByPage(note.path)
    : catalog.records.find((r) => !r.path && r.title.toLowerCase() === lower);
  return record ? { icon: record.icon, status: record.status } : null;
}

async function createPage(record) {
  const { path } = await api("POST", "/api/vault/page", { collection: record.collection, id: record.id });
  await loadCatalog();
  return path;
}

/**
 * Monta o editor da nota `path` dentro de `parent`. `onStatus(texto)` recebe "Editando…",
 * "Salvando…", "Salvo" ou "Não salvou"; `onOpenTask(id, evento)` abre uma tarefa citada
 * (sem ele, vai para a tela de Tarefas). Devolve { flush, destroy, focus, view }.
 */
export async function mountPageEditor({ parent, path, onStatus = () => {}, onOpenTask }) {
  const [module, note] = await Promise.all([
    (editorModule ??= await import("./note-editor.js")),
    api("GET", `/api/vault/note?path=${encodeURIComponent(path)}`),
    loadCatalog(),
  ]);
  let current = note.path ?? path;
  let text = note.text;
  let dirty = false;
  let timer = null;
  let saving = Promise.resolve();
  let view = null;

  const save = () => {
    clearTimeout(timer);
    if (!dirty) return saving;
    dirty = false;
    const sent = text;
    // A linha do cursor ainda está sendo escrita: a caixa dela só vira tarefa depois.
    const editing = view?.hasFocus ? view.state.doc.lineAt(view.state.selection.main.head).number - 1 : null;
    onStatus("Salvando…");
    saving = saving
      .then(() => api("PUT", "/api/vault/note", { path: current, text: sent, editing }))
      .then((result) => {
        current = result.path ?? current;
        if (result.markers?.length && view) {
          module.applyMarkers(view, result.markers);
          toast(result.markers.length === 1 ? "Tarefa criada na Gestão." : `${result.markers.length} tarefas criadas na Gestão.`);
        }
        onStatus(dirty ? "Editando…" : "Salvo");
      })
      .catch(() => {
        dirty = true; // tenta de novo na próxima edição ou ao concluir
        onStatus("Não salvou");
      });
    return saving;
  };

  const leave = async (url, newTab) => {
    if (newTab) return window.open(url, "_blank");
    await save();
    location.href = url;
  };

  view = module.createEditor({
    parent,
    doc: text,
    notes: () => catalog.notes,
    entries,
    chipFor,
    createPage,
    onChange: (value, { remote } = {}) => {
      text = value;
      if (remote) return; // marcas de tarefa que o servidor pôs: já estão salvas
      dirty = true;
      onStatus("Editando…");
      clearTimeout(timer);
      timer = setTimeout(save, 600);
    },
    onOpen: async (target, { newTab } = {}) => {
      const entry = entries().find((e) => e.title.toLowerCase() === target.trim().toLowerCase());
      const found = findByTitle(target)?.path ?? (entry?.record ? await createPage(entry.record) : null);
      if (!found) return toast("Essa nota ainda não existe: crie pelas Notas.");
      leave(noteUrl(found), newTab);
    },
    onSave: save,
    // Saiu da linha de uma caixa nova: salva já, para a tarefa nascer na Gestão.
    onTaskLine: () => {
      dirty = true;
      save();
    },
    onOpenTask: (id, event) => {
      if (onOpenTask) return save().then(() => onOpenTask(id, event));
      leave(`/c/tarefas?open=${id}`, event?.ctrlKey || event?.metaKey);
    },
    blockFor: async (query, host) => {
      host.dataset.gestaoQuery = query;
      const block = document.createElement("div");
      try {
        const { html } = await api("POST", "/api/vault/block", { query, path: current });
        block.innerHTML = html;
        host.querySelector(".gestao-block")?.replaceWith(block.firstElementChild);
      } catch (error) {
        block.className = "gestao-block gb-error";
        block.textContent = error.message;
        host.querySelector(".gestao-block")?.replaceWith(block);
      }
    },
  });

  return {
    view,
    focus: () => view.focus(),
    flush: save,
    destroy: () => {
      clearTimeout(timer);
      view.destroy();
    },
  };
}
