// Página de cadastros: renomear, recolorir, arquivar e criar opções.

import { api, element, toast } from "./core.js";
import { closeMenu, placeMenu } from "./database.js";

const menu = document.getElementById("menu");
const NAMES = { blue: "Azul", purple: "Roxo", pink: "Rosa", orange: "Laranja", yellow: "Amarelo", green: "Verde", brown: "Marrom", red: "Vermelho", gray: "Cinza" };

async function reload() {
  const html = await (await fetch(location.href)).text();
  const next = new DOMParser().parseFromString(html, "text/html").getElementById("view");
  if (next) document.getElementById("view").replaceWith(next);
}

const choiceId = (el) => el.closest("[data-choice]")?.dataset.choice;

document.addEventListener("change", async (event) => {
  const label = event.target.closest("[data-choice-label]");
  if (!label) return;
  await api("PATCH", `/api/choices/${choiceId(label)}`, { label: label.value });
  await reload();
  toast("Opção renomeada.");
});

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-choice-new]");
  if (!form) return;
  event.preventDefault();
  const catalog = form.closest("[data-catalog]").dataset.catalog;
  const label = form.elements.label.value.trim();
  if (!label) return;
  await api("POST", `/api/catalogs/${catalog}`, { label });
  await reload();
  document.querySelector(`[data-catalog="${catalog}"] [data-choice-new] input`)?.focus();
});

document.addEventListener("click", async (event) => {
  const archive = event.target.closest("[data-archive]");
  if (archive) {
    await api("PATCH", `/api/choices/${choiceId(archive)}`, { archived: archive.dataset.archive === "true" });
    return reload();
  }
  const swatch = event.target.closest(".swatch[data-color]");
  if (!swatch) return;
  event.stopPropagation();
  closeMenu();
  const colors = JSON.parse(document.getElementById("colors").textContent);
  menu.replaceChildren(
    ...colors.map((color) => {
      const item = element("button", "menu-item");
      item.type = "button";
      const tag = element("span", `tag tag-${color}`, NAMES[color] ?? color);
      item.append(tag);
      item.addEventListener("click", async () => {
        closeMenu();
        await api("PATCH", `/api/choices/${choiceId(swatch)}`, { color });
        reload();
      });
      return item;
    }),
  );
  placeMenu(swatch);
});
