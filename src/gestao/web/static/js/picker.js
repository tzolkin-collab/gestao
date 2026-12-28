// Seletor de ícone de um registro: biblioteca Lucide, logo enviado do computador
// ou escolhido na galeria de logos do svgl.app. O valor guardado é o nome do ícone ou o endereço da imagem.

import { api, element, toast } from "./core.js";
import { recordOf, refresh, save } from "./database.js";

const picker = element("div", "picker");
picker.hidden = true;
picker.setAttribute("role", "dialog");
picker.setAttribute("aria-label", "Escolher ícone");
document.body.append(picker);

let icons = null; // { nome: [desenho, palavras em inglês] }, carregado na primeira abertura
let wordsPt = {}; // { nome: palavras em português } (services/icon_words.py)
const loadIcons = async () => {
  if (icons) return icons;
  const [all, pt] = await Promise.all([
    fetch(document.querySelector("link[rel=stylesheet]").href.replace(/css\/app\.css$/, "vendor/lucide.json")).then((r) => r.json()),
    fetch("/api/icones/palavras").then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
  ]);
  wordsPt = pt;
  return (icons = all);
};
const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

const svg = (shape) =>
  `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${shape}</svg>`;

// Ícones sugeridos antes de qualquer busca: trabalho, dinheiro, vida.
const SUGGESTED = (
  "rocket target flag star heart briefcase code laptop phone mail calendar clock video users user " +
  "file-text folder book-open graduation-cap pen-tool palette camera mic music megaphone " +
  "chart-line chart-pie wallet banknote credit-card receipt piggy-bank landmark coins " +
  "dumbbell bike apple coffee utensils plane car house tree-pine sun moon sparkles brain " +
  "lightbulb bug wrench settings shield lock globe link bot message-circle handshake gift trophy"
).split(" ");

function close() {
  picker.hidden = true;
  picker.replaceChildren();
}

function place(anchor) {
  picker.hidden = false;
  const box = anchor.getBoundingClientRect();
  const width = picker.offsetWidth;
  const height = picker.offsetHeight;
  picker.style.left = `${Math.max(8, Math.min(box.left, innerWidth - width - 8))}px`;
  const below = box.bottom + 4;
  picker.style.top = `${below + height > innerHeight - 8 ? Math.max(8, box.top - height - 4) : below}px`;
}

async function open(button) {
  const field = button.dataset.iconPick;
  const bulk = "bulkIcon" in button.dataset; // barra de seleção: vale para todas as linhas marcadas
  const url = button.dataset.iconUrl; // registro fora das tabelas (projeto no acordeão do chat)
  const record = bulk || url ? null : recordOf(button);
  const choose = async (value) => {
    close();
    if (url) {
      await api("PATCH", url, { [field]: value }).catch((error) => toast(error.message));
      return button.dispatchEvent(new CustomEvent("icon-picked", { bubbles: true, detail: value }));
    }
    if (!bulk) return save(record, { [field]: value });
    const slug = button.closest("[data-collection]").dataset.collection;
    const ids = [...document.querySelectorAll("#view [data-select-row]:checked")].map((box) => box.closest("[data-id]").dataset.id);
    await Promise.all(ids.map((id) => api("PATCH", `/api/c/${slug}/${id}`, { [field]: value })));
    await refresh();
    toast(value ? `Ícone trocado em ${ids.length}.` : `Ícone automático de volta em ${ids.length}.`);
  };

  const tabs = element("nav", "picker-tabs");
  const body = element("div", "picker-body");
  const pages = { Ícones: () => iconsPage(body, choose) };
  if ("images" in button.dataset) {
    pages["Galeria"] = () => galleryPage(body, choose, button.dataset.value);
    pages["Logos"] = () => logosPage(body, choose);
    pages["Enviar foto"] = () => uploadPage(body, choose, bulk ? "" : button.dataset.value ?? "");
  }
  for (const [label, render] of Object.entries(pages)) {
    const tab = element("button", "tab", label);
    tab.type = "button";
    tab.addEventListener("click", () => {
      tabs.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
      render();
    });
    tabs.append(tab);
  }
  if (button.dataset.value || bulk) {
    const remove = element("button", "text-btn danger", bulk ? "Voltar ao automático" : "Remover");
    remove.type = "button";
    remove.addEventListener("click", () => choose(null));
    tabs.append(remove);
  }
  picker.replaceChildren(tabs, body);
  tabs.querySelector(".tab").click();
  place(button);
}

async function iconsPage(body, choose) {
  const search = element("input", "menu-search");
  search.placeholder = "Buscar ícone: reunião, site, dinheiro, rocket…";
  const grid = element("div", "picker-grid");
  body.replaceChildren(search, grid);
  search.focus();
  const all = await loadIcons();
  const draw = () => {
    const query = plain(search.value.trim());
    // Primeiro os que têm a palavra em português; depois nome e palavras em inglês.
    const names = query
      ? [
          ...Object.keys(wordsPt)
            .filter((name) => name in all && wordsPt[name].includes(query))
            // "site" acha primeiro o ícone de site, não o de "sitemap"
            .sort((a, b) => !` ${wordsPt[a]} `.includes(` ${query} `) - !` ${wordsPt[b]} `.includes(` ${query} `)),
          ...Object.keys(all)
            .filter((name) => !wordsPt[name]?.includes(query) && (name.includes(query) || all[name][1].includes(query)))
            // o nome exato, depois os que começam por ele, depois o resto
            .sort((a, b) => (a !== query) - (b !== query) || !a.startsWith(query) - !b.startsWith(query)),
        ]
      : SUGGESTED.filter((name) => name in all);
    grid.replaceChildren(
      ...names.slice(0, 240).map((name) => {
        const cell = element("button", "picker-cell");
        cell.type = "button";
        cell.title = name;
        cell.innerHTML = svg(all[name][0]);
        cell.addEventListener("click", () => choose(name));
        return cell;
      }),
    );
    if (!names.length) grid.append(element("p", "menu-empty", "Nenhum ícone com esse nome."));
  };
  search.addEventListener("input", draw);
  draw();
}

// As imagens que já estão no app: enviadas, logos baixados e fotos.
async function galleryPage(body, choose, current) {
  const search = element("input", "menu-search");
  search.placeholder = "Filtrar imagens ou pessoas pelo nome…";
  const grid = element("div", "picker-grid logos gallery");
  body.replaceChildren(search, grid);
  search.focus();
  grid.append(element("p", "menu-empty", "Carregando…"));
  const images = await api("GET", "/api/media").catch(() => []);
  const draw = () => {
    const query = search.value.trim().toLowerCase();
    const shown = images.filter((image) => !query || image.name.toLowerCase().includes(query));
    grid.replaceChildren(
      ...shown.map((image) => {
        const person = image.kind === "pessoa"; // foto de um contato ou participante
        const cell = element("button", `picker-cell logo${person ? " person" : ""}${image.url === current ? " on" : ""}`);
        cell.type = "button";
        cell.title = person ? `Foto de ${image.name}` : image.name;
        const img = element("img");
        img.loading = "lazy";
        img.referrerPolicy = "no-referrer";
        img.src = image.url;
        img.alt = image.name;
        cell.append(img);
        cell.addEventListener("click", () => choose(image.url));
        return cell;
      }),
    );
    if (!shown.length) {
      const empty = images.length ? "Nenhuma imagem com esse nome." : "Nenhuma imagem ainda. Envie uma em “Logo ou foto”.";
      grid.append(element("p", "menu-empty", empty));
    }
  };
  search.addEventListener("input", draw);
  draw();
}

function uploadPage(body, choose, current = "") {
  const upload = element("label", "btn picker-upload", "Enviar imagem do computador");
  const file = element("input");
  file.type = "file";
  file.accept = "image/svg+xml,image/png,image/jpeg,image/webp,image/gif,.svg";
  upload.append(file);
  file.addEventListener("change", async () => {
    if (!file.files.length) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    const response = await fetch("/api/media", { method: "POST", body: form });
    const result = await response.json();
    if (!response.ok) return toast(result.detail ?? "Não consegui enviar a imagem.");
    choose(result.url);
  });
  const hint = element("p", "hint", "SVG, PNG, JPG, WebP ou GIF. A imagem fica salva no app e aparece na Galeria.");
  body.replaceChildren(upload, hint);
  if (current.startsWith("/media/")) body.append(themesBlock(current));
}

// Versões do logo atual para cada tema: a do escuro costuma ser clara, e vice-versa.
function themesBlock(current) {
  const box = element("div", "picker-themes");
  box.append(element("p", "picker-themes-title", "Versões deste logo por tema"));
  const rows = element("div", "picker-themes-rows");
  box.append(rows);
  const draw = async () => {
    const found = await api("GET", `/api/media/variant?of=${encodeURIComponent(current)}`).catch(() => ({}));
    rows.replaceChildren(
      ...[["dark", "Tema escuro", "#0c0c0e"], ["light", "Tema claro", "#ffffff"]].map(([theme, label, bg]) => {
        const row = element("div", "picker-theme");
        const preview = element("span", "picker-theme-preview");
        preview.style.background = bg;
        const img = element("img");
        img.src = `${found[theme] ?? current}?v=${Date.now()}`;
        img.alt = label;
        preview.append(img);
        const send = element("label", "text-btn", found[theme] ? "Trocar" : "Enviar versão");
        const file = element("input");
        file.type = "file";
        file.accept = "image/svg+xml,image/png,image/jpeg,image/webp,image/gif,.svg";
        send.append(file);
        file.addEventListener("change", async () => {
          if (!file.files.length) return;
          const form = new FormData();
          form.append("file", file.files[0]);
          form.append("of", current);
          form.append("theme", theme);
          const response = await fetch("/api/media/variant", { method: "POST", body: form });
          const result = await response.json();
          if (!response.ok) return toast(result.detail ?? "Não consegui enviar a imagem.");
          await refresh();
          draw();
        });
        row.append(preview, element("span", "picker-theme-label", label + (found[theme] ? "" : " · usa o original")), send);
        if (found[theme]) {
          const drop = element("button", "text-btn", "Tirar");
          drop.type = "button";
          drop.addEventListener("click", async () => {
            await api("DELETE", `/api/media/variant?of=${encodeURIComponent(current)}&theme=${theme}`);
            await refresh();
            draw();
          });
          row.append(drop);
        }
        return row;
      }),
    );
  };
  draw();
  return box;
}

// Galeria de logos do svgl.app: o catálogo inteiro (guardado no app), por categoria,
// com filtro na hora. Escolher um logo guarda uma cópia dele no app.
let catalog = null;
const PAGE = 90;

async function logosPage(body, choose) {
  const search = element("input", "menu-search");
  search.placeholder = "Filtrar logos do svgl.app e da Simple Icons (ex.: notion, elevenlabs)…";
  const chips = element("div", "picker-chips");
  const grid = element("div", "picker-grid logos svgl");
  const more = element("button", "text-btn picker-more", "Mostrar mais");
  more.type = "button";
  body.replaceChildren(search, chips, grid, more);
  search.focus();
  grid.append(element("p", "menu-empty", "Carregando a galeria do svgl…"));
  catalog ??= await api("GET", "/api/logos/catalog").catch(() => null);
  if (!catalog?.logos?.length) {
    grid.replaceChildren(element("p", "menu-empty", "A galeria do svgl não carregou. Confira a internet e abra de novo."));
    more.hidden = true;
    return;
  }
  let kind = "";
  let shown = PAGE;
  const dark = document.documentElement.dataset.theme === "dark";
  const fold = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const draw = () => {
    const query = fold(search.value.trim());
    const found = catalog.logos.filter(
      (logo) => (!kind || logo.category.includes(kind)) && (!query || fold(logo.title).includes(query)),
    );
    grid.replaceChildren(
      ...found.slice(0, shown).map((logo) => {
        const cell = element("button", "picker-cell logo");
        cell.type = "button";
        cell.title = logo.title;
        const img = element("img");
        img.loading = "lazy";
        img.src = dark ? logo.dark : logo.light;
        img.alt = logo.title;
        cell.append(img);
        cell.addEventListener("click", async () => {
          // Guarda as duas versões: a escura aparece no tema escuro, a clara no claro.
          const saved = await api("POST", "/api/media/fetch", { url: logo.light, dark: logo.dark, name: logo.title });
          choose(saved.url);
        });
        return cell;
      }),
    );
    if (!found.length) grid.append(element("p", "menu-empty", "Nenhum logo com esse nome."));
    more.hidden = found.length <= shown;
    more.textContent = `Mostrar mais (${found.length - shown})`;
  };
  const chip = (label, value) => {
    const button = element("button", `picker-chip${value === kind ? " on" : ""}`, label);
    button.type = "button";
    button.addEventListener("click", () => {
      kind = value;
      shown = PAGE;
      chips.querySelectorAll(".picker-chip").forEach((c) => c.classList.toggle("on", c === button));
      draw();
    });
    return button;
  };
  chips.replaceChildren(chip(`Todos (${catalog.logos.length})`, ""), ...catalog.categories.map((c) => chip(c, c)));
  search.addEventListener("input", () => {
    shown = PAGE;
    draw();
  });
  more.addEventListener("click", () => {
    shown += PAGE;
    draw();
  });
  draw();
}

document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-icon-pick]");
  if (button) {
    event.stopPropagation();
    return picker.hidden ? open(button) : close();
  }
  if (!picker.hidden && event.target.isConnected && !picker.contains(event.target)) close();
}, true);

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !picker.hidden) {
    event.stopPropagation();
    close();
  }
}, true);
