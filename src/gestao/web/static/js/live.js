// Mantém a tela em dia sem ninguém pedir: recarrega a página quando o código
// do app muda e redesenha a visão quando os dados mudam por outro caminho
// (integração, API, outra janela).

import { refresh } from "./database.js";

const INTERVAL = "remote" in document.documentElement.dataset ? 8000 : 3000; // pelo túnel cada ida custa
let seen = null;

const busy = () =>
  document.activeElement?.matches?.("input, textarea") ||
  !document.getElementById("menu").hidden ||
  document.querySelector("dialog[open]") !== null ||
  document.querySelector(".picker:not([hidden]), [data-select-row]:checked, [data-busy]") !== null;

let checking = false; // uma por vez: numa rede lenta elas se empilhavam
async function check() {
  if (document.hidden || checking) return;
  checking = true;
  try {
    await look();
  } finally {
    checking = false;
  }
}

async function look() {
  let now;
  try {
    const response = await fetch("/api/version", { cache: "no-store" });
    if (!response.ok) return;
    now = await response.json();
  } catch {
    return; // servidor reiniciando; a próxima checagem resolve
  }

  if (seen === null) seen = now;
  if (busy()) return; // não interrompe quem está digitando; tenta de novo depois
  if (now.code !== seen.code) {
    // Só troca de página quando a nova versão já responde; senão tenta de novo.
    const ready = await fetch(location.href, { cache: "no-store" }).then((r) => r.ok, () => false);
    if (ready) location.reload();
    return;
  }
  if (now.data !== seen.data) {
    seen = now;
    await refresh();
  }
}

setInterval(check, INTERVAL);
document.addEventListener("visibilitychange", check);
window.addEventListener("focus", check);
check();
