// Só no celular (o app do PC visto pela nuvem). Quando o PC desliga, esta página fica sem
// ninguém do outro lado; a nuvem tem a versão dela, com o Gemini, no mesmo endereço. Na
// conversa, a troca é sozinha e leva o que estava escrito; nas outras telas, um aviso
// oferece, para não tirar a pessoa do meio de uma leitura.

import { element } from "./core.js";

const EVERY = 10_000;
let notice = null;

async function pcOnline() {
  try {
    const response = await fetch("/api/v1/pc/status", { cache: "no-store" });
    return response.ok ? (await response.json()).online !== false : true;
  } catch {
    return true; // sem internet no celular: não é o PC
  }
}

function toCloud() {
  const page = document.querySelector('[data-ai="chat"]');
  const text = page?.querySelector("[data-chat-form] [name=text]")?.value.trim() || page?.dataset.sending || "";
  if (text) sessionStorage.setItem("tzg.draft", text);
  history.replaceState(null, "", location.pathname); // o #conversa daqui não existe lá
  location.reload();
}

function offer() {
  if (notice) return;
  notice = element("div", "notice notice-stop");
  notice.setAttribute("role", "status");
  const go = element("button", "notice-action", "Continuar pela nuvem");
  go.type = "button";
  go.addEventListener("click", toCloud);
  notice.append(element("span", "notice-text", "O computador desligou."), go);
  document.querySelector("[data-notices]")?.before(notice);
}

let checking = false;
async function check() {
  if (document.hidden || checking) return;
  checking = true;
  const online = await pcOnline();
  checking = false;
  if (online) {
    notice?.remove();
    notice = null;
  } else if (document.querySelector('[data-ai="chat"]')) toCloud();
  else offer();
}

setInterval(check, EVERY);
document.addEventListener("visibilitychange", check);
window.addEventListener("focus", check);
window.addEventListener("online", check);
