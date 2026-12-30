// A barra lateral: seções que recolhem e a janela Organizar a barra (services/sidebar.py).

import { api } from "./core.js";

// -- recolher ------------------------------------------------------------------------------

// Num cookie, e não no navegador: o servidor já desenha a barra certa, sem piscar.
function remember(group, open) {
  const kept = document.cookie.match(/(?:^|; )barra=([^;]*)/)?.[1] ?? "";
  const turned = new Set(kept.split(".").filter(Boolean));
  const usual = group !== "mais"; // só "Mais" nasce recolhido
  if (open === usual) turned.delete(group);
  else turned.add(group);
  document.cookie = `barra=${[...turned].join(".")}; path=/; max-age=31536000; samesite=lax`;
}

document.addEventListener("click", ({ target }) => {
  const summary = target.closest("[data-nav-group] > summary");
  if (summary) remember(summary.parentElement.dataset.navGroup, !summary.parentElement.open);
});

// -- organizar -----------------------------------------------------------------------------

const rowsOf = (dialog) => [...dialog.querySelectorAll("[data-arrange-key]")];

function label(row) {
  const { hide } = row.closest("[data-arrange-group]").dataset;
  row.querySelector("[data-arrange-hide]").textContent = hide;
}

// Uma posição para cima ou para baixo; na ponta da seção, passa para a vizinha.
function step(row, up) {
  const near = up ? row.previousElementSibling : row.nextElementSibling;
  if (near?.matches("[data-arrange-key]")) near[up ? "before" : "after"](row);
  else {
    const section = row.closest("[data-arrange-group]");
    const other = up ? section.previousElementSibling : section.nextElementSibling;
    if (!other) return;
    if (up) other.append(row);
    else other.querySelector("h3").after(row);
  }
  label(row);
}

// Põe a linha onde o dedo está: antes da primeira linha cujo meio ainda está abaixo dele.
function follow(dialog, row, y) {
  const sections = [...dialog.querySelectorAll("[data-arrange-group]")];
  const section = sections.findLast((s) => s.getBoundingClientRect().top <= y) ?? sections[0];
  const next = [...section.querySelectorAll("[data-arrange-key]")].find((other) => {
    const box = other.getBoundingClientRect();
    return other !== row && y < box.top + box.height / 2;
  });
  if (next) next.before(row);
  else section.append(row);
  label(row);
}

function drag(dialog, row, start) {
  const list = dialog.querySelector(".arrange-list");
  let y = start.clientY;
  let frame = 0;
  row.classList.add("moving");
  // Na janela, e não na alça: a alça muda de lugar na página, e isso soltaria a captura.
  dialog.setPointerCapture(start.pointerId);
  const tick = () => {
    const box = list.getBoundingClientRect();
    if (y < box.top + 36) list.scrollTop -= 8;
    else if (y > box.bottom - 36) list.scrollTop += 8;
    follow(dialog, row, y);
    frame = requestAnimationFrame(tick);
  };
  const move = (event) => { y = event.clientY; };
  const end = () => {
    cancelAnimationFrame(frame);
    row.classList.remove("moving");
    dialog.removeEventListener("pointermove", move);
  };
  dialog.addEventListener("pointermove", move);
  dialog.addEventListener("lostpointercapture", end, { once: true });
  frame = requestAnimationFrame(tick);
}

async function save(layout) {
  if (await api("PATCH", "/api/preferencias", { barra: layout }).catch(() => null)) location.reload();
}

async function arrange() {
  const answer = await fetch("/barra/organizar").catch(() => null);
  if (!answer?.ok) return;
  document.body.insertAdjacentHTML("beforeend", await answer.text());
  const dialog = document.body.lastElementChild;
  const homes = new Map(rowsOf(dialog).map((row) => [row, row.closest("[data-arrange-group]")]));

  let dropped = 0;

  dialog.addEventListener("pointerdown", (event) => {
    const grip = event.target.closest(".arrange-grip");
    if (!grip || event.button) return;
    event.preventDefault();
    grip.focus();
    drag(dialog, grip.closest("[data-arrange-key]"), event);
    dialog.addEventListener("lostpointercapture", () => { dropped = Date.now(); }, { once: true });
  });
  dialog.addEventListener("keydown", (event) => {
    const grip = event.target.closest(".arrange-grip");
    if (!grip || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    step(grip.closest("[data-arrange-key]"), event.key === "ArrowUp");
    grip.focus();
  });
  dialog.addEventListener("click", ({ target }) => {
    if (Date.now() - dropped < 300) return; // o clique que fecha um arrasto não é um clique
    if (target === dialog || target.closest("[data-arrange-close]")) return dialog.close();
    if (target.closest("[data-arrange-reset]")) return save({});
    const hide = target.closest("[data-arrange-hide]");
    if (hide) {
      const row = hide.closest("[data-arrange-key]");
      const more = dialog.querySelector('[data-arrange-group="mais"]');
      const home = homes.get(row) === more ? dialog.querySelector(`[data-arrange-group="${row.dataset.home}"]`) : homes.get(row);
      (row.closest("[data-arrange-group]") === more ? home : more).append(row);
      return label(row);
    }
    if (target.closest("[data-arrange-save]")) {
      const sections = [...dialog.querySelectorAll("[data-arrange-group]")];
      return save(Object.fromEntries(sections.map((s) => [
        s.dataset.arrangeGroup,
        [...s.querySelectorAll("[data-arrange-key]")].map((row) => row.dataset.arrangeKey),
      ])));
    }
  });
  dialog.addEventListener("close", () => dialog.remove());
  dialog.showModal();
}

document.addEventListener("click", ({ target }) => {
  if (target.closest("[data-nav-arrange]")) arrange();
});
