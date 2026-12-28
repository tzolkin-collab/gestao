// Barras arrastáveis: a lateral, o painel da IA e o painel de detalhes (peek).
// A largura fica guardada por modo (Gestão e IA têm larguras próprias). Duplo clique
// volta ao padrão; setas movem.

// Quem lê, limita, aplica e guarda as larguras é layout.js (window.tzLayout); aqui
// ficam só as alças.
const layout = window.tzLayout;
const BARS = [
  { name: "sidebar", target: ".sidebar", side: "right" },
  { name: "panel", target: ".ai-panel", side: "left" },
  { name: "peek", target: ".peek", side: "left" },
];
// A largura que está na tela (pode ser menor que a guardada, se a janela encolheu).
const current = (bar) => document.querySelector(bar.target)?.getBoundingClientRect().width || layout.width(bar.name);

for (const bar of BARS) {
  if (!document.querySelector(bar.target)) continue;
  const handle = document.createElement("div");
  handle.className = `resizer resizer-${bar.name}`;
  handle.setAttribute("role", "separator");
  handle.setAttribute("aria-orientation", "vertical");
  handle.setAttribute("aria-label", `Redimensionar ${bar.name === "sidebar" ? "a barra lateral" : "o painel"}`);
  handle.tabIndex = 0;
  document.body.append(handle);

  handle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    const startX = event.clientX;
    const startWidth = current(bar);
    let width = startWidth;
    document.body.classList.add("resizing");
    const move = (e) => {
      const delta = bar.side === "right" ? e.clientX - startX : startX - e.clientX;
      width = layout.set(bar.name, startWidth + delta);
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      document.body.classList.remove("resizing");
      if (width !== startWidth) layout.save(bar.name, width);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up, { once: true });
    handle.addEventListener("pointercancel", up, { once: true });
  });

  handle.addEventListener("dblclick", () => layout.reset(bar.name));

  handle.addEventListener("keydown", (event) => {
    const step = event.shiftKey ? 48 : 16;
    const grow = bar.side === "right" ? "ArrowRight" : "ArrowLeft";
    const shrink = bar.side === "right" ? "ArrowLeft" : "ArrowRight";
    if (event.key !== grow && event.key !== shrink) return;
    event.preventDefault();
    layout.save(bar.name, current(bar) + (event.key === grow ? step : -step));
  });
}
