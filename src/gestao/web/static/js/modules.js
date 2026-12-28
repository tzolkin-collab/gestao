// Marketplace: liga e desliga os módulos do app. Quem obedece é o app da área de trabalho;
// a página pergunta de tempos em tempos, porque a bandeja muda as mesmas chaves.
import { api } from "./core.js";

const EVERY = 2000;
const page = document.querySelector("[data-modules]");
const waiting = new Set(); // o que foi pedido e ainda não tem resposta

function show({ app, on }) {
  page.querySelector("[data-modules-off]").hidden = app;
  for (const box of page.querySelectorAll("[data-module]")) {
    const key = box.dataset.module;
    if (waiting.has(key)) continue;
    box.checked = on[key];
    box.disabled = !app;
  }
}

async function look() {
  if (document.hidden) return;
  const response = await fetch("/api/modules").catch(() => null);
  if (response?.ok) show(await response.json());
}

page?.addEventListener("change", async (event) => {
  const box = event.target.closest("[data-module]");
  if (!box) return;
  const key = box.dataset.module;
  waiting.add(key);
  box.disabled = true;
  box.closest(".module").setAttribute("aria-busy", "true");
  // O erro já vira aviso no api(); a chave volta ao que o app diz.
  await api("POST", `/api/modules/${key}`, { on: box.checked }).catch(() => null);
  waiting.delete(key);
  box.closest(".module").removeAttribute("aria-busy");
  box.disabled = false;
  await look();
});

if (page) {
  setInterval(look, EVERY);
  document.addEventListener("visibilitychange", look);
}
