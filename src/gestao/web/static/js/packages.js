// Marketplace: abrir um app para experimentar, instalar, desligar, remover e exportar.
// Instalar e remover mudam a barra lateral, então a página recarrega inteira depois.
import { api, ask, toast } from "./core.js";
import { sample } from "./package-sample.js";

const reload = (message, to) => {
  toast(message);
  setTimeout(() => (to ? location.assign(to) : location.reload()), 900);
};

// -- experimentar -----------------------------------------------------------------------

const sheet = (key) => document.querySelector(`[data-store-app="${CSS.escape(key)}"]`);
const theme = () => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
let stop = null; // a ponte do app aberto

function shut(dialog) {
  stop?.();
  stop = null;
  dialog.querySelector("[data-store-frame]")?.removeAttribute("src");
}

async function open(key) {
  const dialog = sheet(key);
  if (!dialog) return;
  const before = document.querySelector("[data-store-app][open]");
  if (before === dialog) return;
  before?.close();
  dialog.showModal();
  dialog.querySelector("aside").scrollTop = 0;
  history.replaceState(null, "", `#${key}`);
  const frame = dialog.querySelector("[data-store-frame]");
  if (!frame) return;
  const lists = await fetch(`/marketplace/${key}/exemplos`).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
  if (!dialog.open) return;
  stop?.();
  stop = sample(frame, lists);
  frame.src = `/marketplace/${key}/tela?tema=${theme()}`;
}

for (const dialog of document.querySelectorAll("[data-store-app]")) {
  dialog.addEventListener("close", () => {
    shut(dialog);
    if (location.hash === `#${dialog.dataset.storeApp}`) history.replaceState(null, "", location.pathname + location.search);
  });
}
if (document.querySelector("[data-store-app]") && location.hash.length > 1) open(decodeURIComponent(location.hash.slice(1)));

document.addEventListener("click", async (event) => {
  const { target } = event;
  const card = target.closest("[data-store-open]");
  if (card) {
    event.preventDefault();
    return open(card.dataset.storeOpen);
  }
  if (target.closest("[data-store-close]") || target.matches(".store-app, .store-new")) return target.closest("dialog").close();
  if (target.closest("[data-store-new]")) return document.querySelector("[data-store-create]").showModal();

  const button = target.closest("[data-package-do]");
  if (!button) return;
  const { packageDo, key, sure, goto } = button.dataset;
  if (sure && !(await ask(sure, { ok: button.textContent.trim(), danger: true }))) return;
  button.disabled = true;
  const said = await api("POST", `/api/packages/${key}/${packageDo}`).catch(() => null);
  if (!said) {
    button.disabled = false;
    return;
  }
  if (packageDo === "remove") localStorage.removeItem(`tela:${key}`);
  if (packageDo !== "install") history.replaceState(null, "", location.pathname + location.search);
  reload(said.message, goto);
});

// -- levar para fora ---------------------------------------------------------------------

document.addEventListener("click", async ({ target }) => {
  const button = target.closest("[data-store-copy]");
  if (!button) return;
  try {
    await navigator.clipboard.writeText(button.dataset.storeCopy);
    toast("Pedido copiado.");
  } catch {
    toast("Não deu para copiar. Tente de novo.");
  }
});

// -- ligar e desligar -------------------------------------------------------------------

document.addEventListener("change", async ({ target }) => {
  if (target.matches("[data-package]")) {
    target.disabled = true;
    const said = await api("POST", `/api/packages/${target.dataset.package}/switch`, { on: target.checked }).catch(() => null);
    if (said) return reload(said.message);
    target.checked = !target.checked;
    target.disabled = false;
  }
});
