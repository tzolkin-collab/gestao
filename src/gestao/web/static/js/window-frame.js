// Faixa de título da janela do app no Windows (só com .win-frame, ver base.html).
// A faixa do Windows saiu (title_bar.py); aqui a página faz o papel dela: arrastar
// o topo move a janela (com o Snap do Windows), duplo clique maximiza, o botão
// direito abre o menu da janela, os botões minimizam, maximizam e fecham, e a borda
// de cima redimensiona. Tudo é pedido à janela por window.pywebview.api.

const root = document.documentElement;
const STRIP = 44; // altura da faixa (--win-strip em window-frame.css)
const MOVE_TO_DRAG = 4; // px: abaixo disso é clique (e o duplo clique continua valendo)
// No topo, isto continua sendo da página; o resto da faixa arrasta a janela.
const OWN =
  "a, button, input, select, textarea, label, summary, iframe, dialog, [contenteditable], " +
  "[tabindex], [draggable='true'], [role='button'], [role='tab'], [role='menuitem'], " +
  ".resizer, .dock-resize, .win-controls, .win-edge";

let api = null;

function inStrip(event) {
  if (event.clientY >= STRIP) {
    // Em tela estreita o topo da página cresce (small.css): a faixa vai até o fim dele.
    const bar = document.querySelector(".topbar")?.getBoundingClientRect();
    if (!bar || bar.top > 0 || event.clientY >= bar.bottom) return false;
  }
  return !event.target.closest(OWN);
}

function onMouseDown(event) {
  if (!api || event.button !== 0) return;
  const edge = event.target.closest?.("[data-win-edge]");
  if (edge) {
    event.preventDefault();
    api.janela_arrastar(edge.dataset.winEdge);
    return;
  }
  if (!inStrip(event)) return;
  event.preventDefault(); // nada de selecionar texto ao arrastar a faixa
  if (event.detail === 2) {
    api.janela("maximizar");
    return;
  }
  // O arrasto só começa quando o ponteiro anda: assim o clique e o duplo clique chegam.
  const startX = event.screenX;
  const startY = event.screenY;
  const stop = () => {
    removeEventListener("mousemove", move, true);
    removeEventListener("mouseup", stop, true);
  };
  const move = (step) => {
    if (Math.abs(step.screenX - startX) + Math.abs(step.screenY - startY) < MOVE_TO_DRAG) return;
    stop();
    api.janela_arrastar("titulo");
  };
  addEventListener("mousemove", move, true);
  addEventListener("mouseup", stop, true);
}

function onContextMenu(event) {
  if (!api || !inStrip(event)) return;
  event.preventDefault();
  api.janela_menu();
}

function onClick(event) {
  const button = event.target.closest?.("[data-win]");
  if (button && api) api.janela(button.dataset.win);
}

async function sync() {
  const state = await api.janela_estado().catch(() => null);
  if (!state?.propria) return standDown();
  root.classList.toggle("win-max", state.maximizada);
  const maximize = document.querySelector("[data-win='maximizar']");
  const label = state.maximizada ? "Restaurar" : "Maximizar";
  maximize?.setAttribute("aria-label", label);
  maximize?.setAttribute("title", label);
}

// A janela ficou com a faixa do Windows (ou a página está num outro WebView2): some daqui.
function standDown() {
  api = null;
  root.classList.remove("win-frame", "win-max");
}

function start() {
  if (!window.pywebview?.api?.janela_estado) return standDown();
  api = window.pywebview.api;
  document.addEventListener("mousedown", onMouseDown, true);
  document.addEventListener("contextmenu", onContextMenu, true);
  document.addEventListener("click", onClick);
  let timer;
  addEventListener("resize", () => {
    clearTimeout(timer);
    timer = setTimeout(sync, 60); // maximizar, restaurar e o Snap mudam o tamanho
  });
  sync();
}

if (root.classList.contains("win-frame")) {
  if (window.pywebview?.api?.janela_estado) start();
  else {
    // O pywebview liga a ponte depois que a página carrega.
    const giveUp = setTimeout(standDown, 15000);
    addEventListener("pywebviewready", () => {
      clearTimeout(giveUp);
      start();
    }, { once: true });
  }
}
