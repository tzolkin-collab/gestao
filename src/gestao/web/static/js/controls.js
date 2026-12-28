// Controles das visões: seleção de várias linhas com ações em massa e
// propriedades escondidas (lembradas por coleção, nesta máquina).

import { api, ask, element, toast } from "./core.js";
import { closeMenu, placeMenu, refresh } from "./database.js";

const menu = document.getElementById("menu");
const page = () => document.querySelector("#view [data-collection]");
const selectedRows = () => [...document.querySelectorAll("#view [data-select-row]:checked")];

function syncBulk() {
  const bar = document.querySelector("#view [data-bulk]");
  if (!bar) return;
  const count = selectedRows().length;
  bar.hidden = count === 0;
  bar.querySelector("[data-bulk-count]").textContent =
    count === 1 ? "1 selecionado" : `${count} selecionados`;
  document.querySelectorAll("#view tr[data-id]").forEach((row) => {
    row.classList.toggle("selected", row.querySelector("[data-select-row]")?.checked ?? false);
  });
  const all = document.querySelector("#view [data-select-all]");
  const boxes = document.querySelectorAll("#view [data-select-row]");
  if (all) {
    all.checked = count > 0 && count === boxes.length;
    all.indeterminate = count > 0 && count < boxes.length;
  }
}

document.addEventListener("change", (event) => {
  if (event.target.matches("[data-select-all]")) {
    document.querySelectorAll("#view [data-select-row]").forEach((box) => (box.checked = event.target.checked));
  }
  if (event.target.matches("[data-select-all], [data-select-row]")) syncBulk();
});

document.addEventListener("click", async (event) => {
  const action = event.target.closest("[data-bulk-action]");
  if (action) {
    const ids = selectedRows().map((box) => box.closest("[data-id]").dataset.id);
    const kind = action.dataset.bulkAction;
    if (kind === "delete" && !(await ask(`Excluir ${ids.length} registro(s)?`, { ok: "Excluir", danger: true }))) return;
    await api("POST", `/api/c/${page().dataset.collection}/bulk`, { ids, action: kind });
    document.querySelectorAll("#view [data-select-row]").forEach((box) => (box.checked = false));
    await refresh();
    applyColumns();
    return toast({ done: "Feito.", duplicate: "Cópias criadas.", delete: "Excluídos." }[kind]);
  }
  if (event.target.closest("[data-bulk-clear]")) {
    document.querySelectorAll("#view [data-select-row]").forEach((box) => (box.checked = false));
    return syncBulk();
  }
  const columns = event.target.closest("[data-columns]");
  if (columns) return openColumns(columns);
});

// -- propriedades visíveis ----------------------------------------------------

const storageKey = () => `hidden-columns:${page()?.dataset.collection}`;
// Sem escolha guardada, valem as colunas que a tabela marca como escondidas
// (o "Dentro de" quando a tabela já mostra a árvore).
const hiddenColumns = () => {
  const saved = localStorage.getItem(storageKey());
  if (saved !== null) return new Set(JSON.parse(saved));
  const marked = document.querySelectorAll("#view .db-table th[data-default-hidden]");
  return new Set([...marked].map((th) => th.dataset.prop));
};

export function applyColumns() {
  const table = document.querySelector("#view .db-table");
  if (!table) return;
  const hidden = hiddenColumns();
  table.querySelectorAll("[data-prop]").forEach((el) => {
    el.classList.toggle("col-hidden", hidden.has(el.dataset.prop));
  });
  const visible = [...table.querySelectorAll("col[data-prop]")].filter((col) => !hidden.has(col.dataset.prop));
  table.style.minWidth = `${visible.reduce((sum, col) => sum + parseInt(col.style.width, 10), 40)}px`;
  const button = document.querySelector("#view [data-columns]");
  button?.classList.toggle("on", hidden.size > 0);
}

function openColumns(button) {
  closeMenu();
  const hidden = hiddenColumns();
  const heads = [...document.querySelectorAll("#view .db-table th[data-prop]")];
  menu.replaceChildren(element("p", "menu-title", "Propriedades na tabela"));
  heads.forEach((head, index) => {
    const name = head.dataset.prop;
    const row = element("label", "menu-item check-item");
    const box = element("input");
    box.type = "checkbox";
    box.checked = !hidden.has(name);
    box.disabled = index === 0; // o título sempre aparece
    box.addEventListener("change", () => {
      box.checked ? hidden.delete(name) : hidden.add(name);
      localStorage.setItem(storageKey(), JSON.stringify([...hidden]));
      applyColumns();
    });
    row.append(box, element("span", "", head.textContent.trim()));
    menu.append(row);
  });
  placeMenu(button);
}

// -- ordem das colunas: arrastar o cabeçalho ----------------------------------
// A ordem fica num cookie por base, e o servidor já desenha a tabela nela.

const COLUMN = "application/x-gestao-column";
const headOf = (event) => event.target.closest?.("#view .db-table th[draggable][data-prop]");

document.addEventListener("dragstart", (event) => {
  const head = headOf(event);
  if (!head) return;
  event.dataTransfer.setData(COLUMN, head.dataset.prop);
  event.dataTransfer.effectAllowed = "move";
  head.classList.add("dragging");
});

document.addEventListener("dragover", (event) => {
  const head = headOf(event);
  if (!head || !event.dataTransfer?.types.includes(COLUMN)) return;
  event.preventDefault();
  const box = head.getBoundingClientRect();
  const after = event.clientX > box.left + box.width / 2;
  document.querySelectorAll(".drop-before, .drop-after").forEach((el) => el.classList.remove("drop-before", "drop-after"));
  head.classList.add(after ? "drop-after" : "drop-before");
});

document.addEventListener("dragend", () => {
  document.querySelectorAll("th.dragging, .drop-before, .drop-after").forEach((el) => el.classList.remove("dragging", "drop-before", "drop-after"));
});

document.addEventListener("drop", async (event) => {
  const head = headOf(event);
  const moved = event.dataTransfer?.getData(COLUMN);
  if (!head || !moved) return;
  event.preventDefault();
  const after = head.classList.contains("drop-after");
  const names = [...document.querySelectorAll("#view .db-table th[draggable][data-prop]")].map((th) => th.dataset.prop);
  const order = names.filter((name) => name !== moved);
  if (moved !== head.dataset.prop) order.splice(order.indexOf(head.dataset.prop) + (after ? 1 : 0), 0, moved);
  else return;
  document.cookie = `colunas_${page().dataset.collection}=${order.join(",")}; path=/; max-age=31536000; samesite=lax`;
  await refresh();
});

// A visão é redesenhada a cada escrita; as colunas escondidas voltam a valer.
new MutationObserver(() => {
  applyColumns();
  syncBulk();
}).observe(document.querySelector("main"), { childList: true, subtree: false });
applyColumns();

// Foto de contato que não abre mais (o endereço do Google vence): as iniciais no lugar,
// como em quem não tem foto, em vez de um buraco.
function photoToInitials(img) {
  const rel = img.closest?.(".tags .rel.with-glyph");
  if (!rel || !img.matches("img.glyph")) return;
  const mark = document.createElement("b");
  mark.className = "rel-initials";
  mark.textContent = (rel.title || rel.textContent).trim().split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  img.replaceWith(mark);
}
document.addEventListener("error", (event) => event.target instanceof HTMLImageElement && photoToInitials(event.target), true);
// As que falharam antes deste módulo carregar.
for (const img of document.querySelectorAll(".tags img.glyph")) if (img.complete && !img.naturalWidth) photoToInitials(img);
