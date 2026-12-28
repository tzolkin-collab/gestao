// Linha do tempo: liga cada registro aos dias em que ele mudou (curvas em SVG),
// arrastar anda pela linha, Ctrl + roda muda o zoom, T volta para hoje.

import { api, toast } from "./core.js";

const SVG = "http://www.w3.org/2000/svg";

function page() {
  return document.querySelector("[data-timeline]");
}

// No celular os dias ficam um embaixo do outro (timeline.css) e a página é que rola.
const stacked = matchMedia("(width <= 820px)");

function wires(root) {
  const track = root.querySelector("[data-tl-track]");
  const svg = root.querySelector("[data-tl-wires]");
  if (!track || !svg) return;
  if (stacked.matches) return svg.replaceChildren();
  const zoom = Number(track.dataset.zoom || 1);
  const box = track.getBoundingClientRect();
  svg.setAttribute("width", track.scrollWidth);
  svg.setAttribute("height", track.scrollHeight);
  svg.replaceChildren();
  const point = (el, side) => {
    const r = el.getBoundingClientRect();
    const x = (r.left + r.width / 2 - box.left) / zoom;
    const y = ((side === "top" ? r.top : r.bottom) - box.top) / zoom;
    return [x, y];
  };
  // Mede tudo antes e desenha no fim: a cada curva posta, a medida seguinte refazia o
  // layout da página inteira (segundos de tela parada com muitos dias).
  const paths = [];
  const cards = new Map([...root.querySelectorAll("[data-tl-day]")].map((card) => [card.dataset.tlDay, point(card, "bottom")]));
  for (const node of root.querySelectorAll("[data-tl-node]")) {
    const [nx, ny] = point(node, "top");
    for (const day of node.dataset.tlNode.split(" ")) {
      if (!cards.has(day)) continue;
      const [dx, dy] = cards.get(day);
      const bend = Math.max(Math.abs(ny - dy) * 0.5, 24);
      const path = document.createElementNS(SVG, "path");
      path.setAttribute("d", `M${dx},${dy} C${dx},${dy + bend} ${nx},${ny - bend} ${nx},${ny}`);
      path.dataset.from = day;
      path.dataset.to = `${node.dataset.collection}:${node.dataset.id}`;
      paths.push(path);
    }
  }
  svg.append(...paths);
}

function toToday(root, smooth = true) {
  const scroll = root.querySelector("[data-tl-scroll]");
  const today = root.querySelector(".tl-col.today");
  if (!scroll || !today) return;
  if (stacked.matches) return today.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "auto" });
  const left = today.offsetLeft * Number(root.querySelector("[data-tl-track]").dataset.zoom || 1);
  scroll.scrollTo({ left: Math.max(left - scroll.clientWidth * 0.6, 0), behavior: smooth ? "smooth" : "auto" });
}

function setup() {
  const root = page();
  if (!root || root.dataset.ready) return;
  root.dataset.ready = "1";
  const scroll = root.querySelector("[data-tl-scroll]");
  const track = root.querySelector("[data-tl-track]");
  requestAnimationFrame(() => {
    wires(root);
    toToday(root, false);
  });

  // Arrastar para andar (sem atrapalhar o clique num registro).
  let drag = null;
  scroll.addEventListener("pointerdown", (event) => {
    if (stacked.matches || event.button !== 0 || event.target.closest("button, a")) return;
    drag = { x: event.clientX, y: event.clientY, left: scroll.scrollLeft, top: scroll.scrollTop };
    scroll.setPointerCapture(event.pointerId);
    scroll.classList.add("dragging");
  });
  scroll.addEventListener("pointermove", (event) => {
    if (!drag) return;
    scroll.scrollLeft = drag.left - (event.clientX - drag.x);
    scroll.scrollTop = drag.top - (event.clientY - drag.y);
  });
  const stop = () => {
    drag = null;
    scroll.classList.remove("dragging");
  };
  scroll.addEventListener("pointerup", stop);
  scroll.addEventListener("pointercancel", stop);

  // Ctrl + roda: zoom (a curva acompanha porque mora dentro da trilha).
  scroll.addEventListener(
    "wheel",
    (event) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      const zoom = Math.min(Math.max(Number(track.dataset.zoom || 1) * (event.deltaY < 0 ? 1.1 : 0.9), 0.4), 1.6);
      track.dataset.zoom = String(zoom);
      track.style.zoom = String(zoom);
      wires(root);
    },
    { passive: false },
  );

  // Passar o mouse num registro destaca as ligações dele.
  root.addEventListener("pointerover", (event) => {
    const node = event.target.closest("[data-tl-node]");
    const key = node ? `${node.dataset.collection}:${node.dataset.id}` : null;
    const day = event.target.closest("[data-tl-day]")?.dataset.tlDay;
    root.querySelectorAll("[data-tl-wires] path").forEach((path) => {
      path.classList.toggle("on", (key && path.dataset.to === key) || (day && path.dataset.from === day));
    });
  });
}

document.addEventListener("click", async (event) => {
  const root = page();
  if (!root) return;
  const more = event.target.closest("[data-tl-more]");
  if (more) {
    more.closest(".tl-day").querySelectorAll("li.more").forEach((li) => (li.hidden = false));
    more.remove();
    wires(root);
  }
  const undo = event.target.closest("[data-tl-undo]");
  if (undo) {
    undo.disabled = true;
    try {
      const done = await api("POST", `/api/changes/${undo.dataset.tlUndo}/undo`);
      toast(done.text);
      location.reload();
    } catch {
      undo.disabled = false; // o motivo já apareceu no aviso de `api`
    }
    return;
  }
  if (event.target.closest("[data-tl-today]")) toToday(root);
  if (event.target.closest("[data-tl-canvas]")) {
    const saved = await api("POST", "/api/timeline/canvas", {
      dias: Number(root.dataset.days),
      projeto: root.dataset.project,
    });
    toast(`Salvo no cofre: ${saved.path}`);
  }
});

document.addEventListener("keydown", (event) => {
  const root = page();
  if (!root || event.target.closest("input, textarea, select, [contenteditable]")) return;
  if (event.key.toLowerCase() === "t" && !event.ctrlKey && !event.metaKey) toToday(root);
});

window.addEventListener("resize", () => page() && wires(page()));
// A tela se redesenha sozinha quando um registro muda (ver database.js).
new MutationObserver(setup).observe(document.body, { childList: true, subtree: true });
setup();
