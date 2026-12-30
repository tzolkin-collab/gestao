// Registros: edição no lugar, menus de opção, quadro com arrastar e painel lateral.
// O servidor é a fonte da verdade: cada escrita vai para a API e a tela é
// redesenhada com o HTML que o servidor devolve.

import { api, ask, element, toast } from "./core.js";

const peek = document.getElementById("peek");
const menu = document.getElementById("menu");
const small = matchMedia("(max-width: 820px)");

// Linhas marcadas na tabela (a caixinha à esquerda).
const checkedIds = () =>
  [...document.querySelectorAll("#view [data-select-row]:checked")].map((box) => box.closest("[data-id]").dataset.id);

// Como no Notion: editar uma célula de uma linha marcada, com outras marcadas junto,
// copia o valor para todas elas. `ids` leva as marcadas.
export const recordOf = (el) => {
  const row = el.closest("[data-id]");
  const record = { id: row.dataset.id, collection: el.closest("[data-collection]").dataset.collection };
  const ids = checkedIds();
  if (row.querySelector("[data-select-row]")?.checked && ids.length > 1) record.ids = ids;
  return record;
};
const recordUrl = ({ collection, id }) => `/api/c/${collection}/${id}`;

// Grava num registro ou, com várias linhas marcadas, em todas de uma vez.
async function write(record, patch) {
  if (!record.ids) return api("PATCH", recordUrl(record), patch);
  await api("POST", `/api/c/${record.collection}/bulk`, { ids: record.ids, action: "set", set: patch });
  return { aviso: `Aplicado às ${record.ids.length} linhas marcadas.` };
}

// -- redesenho ---------------------------------------------------------------

function focusKey() {
  const active = document.activeElement;
  const row = active?.closest?.("[data-id]");
  const field = active?.dataset?.field ?? active?.dataset?.select;
  const props = active?.closest?.("[data-props-url]");
  return row && field ? { id: row.dataset.id, field, inPeek: peek.contains(active), props: Boolean(props) } : null;
}

function restoreFocus(key) {
  if (!key) return;
  const scope = key.inPeek ? peek : key.props ? document.querySelector(".note-props") : document.getElementById("view");
  const row = scope?.querySelector(`[data-id="${key.id}"]`);
  row?.querySelector(`[data-field="${key.field}"], [data-select="${key.field}"]`)?.focus();
}

export async function refresh() {
  const key = focusKey();
  const marked = checkedIds(); // a seleção continua depois de redesenhar
  // Nas Notas e nas Sessões o conteúdo é montado pelo JS: recarregar #view apagaria a
  // nota aberta ou a conversa (e o projeto e a pasta escolhidos). A tela de um pacote é
  // avisada pelo `records-changed` e se redesenha sozinha.
  if (document.getElementById("view") && !document.querySelector('[data-note-view], [data-ai="chat"], [data-package-page]')) {
    const html = await (await fetch(location.href)).text();
    const next = new DOMParser().parseFromString(html, "text/html").getElementById("view");
    if (next) document.getElementById("view").replaceWith(next);
    for (const id of marked) {
      const box = document.querySelector(`#view [data-id="${CSS.escape(id)}"] [data-select-row]`);
      if (box) box.checked = true;
    }
    document.querySelector("#view [data-select-row]")?.dispatchEvent(new Event("change", { bubbles: true }));
  }
  // Campos no topo de uma página de registro (Notas).
  for (const box of document.querySelectorAll("[data-props-url]")) {
    const response = await fetch(box.dataset.propsUrl);
    if (response.ok) box.outerHTML = await response.text();
  }
  if (peek.dataset.url) await loadPeek(peek.dataset.url);
  restoreFocus(key);
  document.dispatchEvent(new CustomEvent("records-changed"));
}

export async function save(record, patch) {
  try {
    const saved = await write(record, patch);
    if (saved?.aviso) toast(saved.aviso);
    return saved;
  } finally {
    await refresh();
  }
}

// -- painel lateral -----------------------------------------------------------

async function loadPeek(url) {
  const response = await fetch(url);
  if (!response.ok) return closePeek();
  if (pageEditor) {
    // A ficha vai ser redesenhada: o que estava no editor é gravado antes de ele sair.
    await pageEditor.flush();
    pageEditor.destroy();
    pageEditor = null;
  }
  peek.innerHTML = await response.text();
  peek.dataset.url = url;
  peek.classList.add("open");
  fillPageBlocks();
}

// Os blocos ```gestao da página (player da gravação, listas) aparecem prontos, como nas Notas.
function fillPageBlocks() {
  const body = peek.querySelector(".peek-page-body");
  for (const code of body?.querySelectorAll("pre > code.language-gestao") ?? []) {
    const pre = code.parentElement;
    api("POST", "/api/vault/block", { query: code.textContent.trim(), path: body.dataset.pagePath ?? "" })
      .then(({ html }) => {
        const box = element("div");
        box.innerHTML = html;
        if (box.firstElementChild) pre.replaceWith(box.firstElementChild);
      })
      .catch(() => {});
  }
}

// Fichas abertas uma por cima da outra (o contato criado de dentro do projeto): a de
// baixo fica guardada e o botão Voltar do topo a traz de volta.
const peekBack = [];

export const openPeek = (record) => {
  peekBack.length = 0;
  return loadPeek(`/c/${record.collection}/${record.id}/peek`);
};

// Abre a ficha de outro registro sem perder a que está aberta.
async function openPeekOver(record) {
  if (peek.classList.contains("open") && peek.dataset.url) peekBack.push(peek.dataset.url);
  await loadPeek(`/c/${record.collection}/${record.id}/peek`);
  showBack();
}

function showBack() {
  const bar = peek.querySelector(".peek-bar");
  if (!bar || !peekBack.length || bar.querySelector("[data-peek-back]")) return;
  const back = element("button", "text-btn peek-back");
  back.type = "button";
  back.dataset.peekBack = "";
  back.title = "Voltar para a ficha anterior";
  back.append(glyphOf("back"), "Voltar");
  bar.querySelector("[data-peek-close]")?.after(back);
}

function closePeek() {
  peekBack.length = 0;
  peek.classList.remove("open");
  delete peek.dataset.url;
}

const GLYPHS = {
  pencil: "M21.17 6.81a1 1 0 0 0-3.99-3.98L3.84 16.17a2 2 0 0 0-.5.83l-1.32 4.35a.5.5 0 0 0 .62.62l4.35-1.32a2 2 0 0 0 .83-.5zM15 5l4 4",
  plus: "M5 12h14M12 5v14",
  back: "M19 12H5M12 19l-7-7 7-7",
};
function glyphOf(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.75");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", GLYPHS[name]);
  svg.append(path);
  return svg;
}

const COLOR_NAMES = { blue: "Azul", purple: "Roxo", pink: "Rosa", orange: "Laranja", yellow: "Amarelo", green: "Verde", brown: "Marrom", red: "Vermelho", gray: "Cinza" };

// -- menu de opções -----------------------------------------------------------

export function closeMenu() {
  const wasMulti = menu.dataset.multi === "1" && !menu.hidden;
  menu.hidden = true;
  menu.replaceChildren();
  menu.dataset.multi = "";
  if (wasMulti) refresh();
}

function optionLabel(option) {
  if (!option.color) return element("span", "rel", option.label);
  const tag = element("span", `tag tag-${option.color}${option.pill ? " pill" : ""}`);
  if (option.pill) tag.append(element("i"));
  tag.append(option.label);
  return tag;
}

export function placeMenu(anchorEl) {
  menu.hidden = false;
  const anchor = anchorEl.getBoundingClientRect();
  const box = menu.getBoundingClientRect();
  const below = anchor.bottom + 2;
  menu.style.left = `${Math.max(8, Math.min(anchor.left, innerWidth - box.width - 8))}px`;
  menu.style.top = `${below + box.height > innerHeight - 8 ? Math.max(8, anchor.top - box.height - 2) : below}px`;
}

function openMenu(button) {
  const field = button.dataset.select;
  const record = recordOf(button);
  // O painel lateral traz as opções da sua coleção; a tabela usa as da página.
  const source = button.closest("#peek, [data-props-url]")?.querySelector("[data-options]") ?? document.getElementById("options");
  const options = JSON.parse(source?.textContent ?? "{}")[field] ?? [];
  const catalog = options.find((o) => o.catalog)?.catalog ?? button.dataset.catalog;
  const multi = options.some((o) => o.multi) || "multi" in button.dataset;
  // Relação: o seletor também cria o registro do outro lado e abre a ficha dele.
  const target = button.dataset.target;
  const targetLabel = button.dataset.targetLabel || "registro";
  const selected = new Set((button.dataset.value || "").split(",").filter(Boolean));

  const choose = (value) => {
    closeMenu();
    button.focus();
    save(record, { [field]: value });
  };
  const toggle = (value) => {
    selected.has(value) ? selected.delete(value) : selected.add(value);
    button.dataset.value = [...selected].join(",");
    draw(search?.value ?? "");
    write(record, { [field]: [...selected] }).catch(() => {});
  };
  const item = (content, value, className = "menu-item") => {
    const el = element("button", className);
    el.type = "button";
    el.setAttribute("role", "menuitem");
    el.append(content);
    el.addEventListener("click", () => (multi && value !== null ? toggle(value) : choose(value)));
    return el;
  };

  // Cadastro ou relação: digitar filtra; Enter escolhe a primeira ou cria uma nova.
  const search = catalog || target ? element("input", "menu-search") : null;
  const list = element("div", "menu-list");
  async function create(label) {
    const created = await api("POST", `/api/catalogs/${catalog}`, { label });
    if (!options.some((o) => o.value === created.value)) {
      options.push({ ...created, catalog, multi });
      document.querySelectorAll("[data-options], #options").forEach((script) => {
        const all = JSON.parse(script.textContent || "{}");
        for (const key of Object.keys(all)) {
          if (all[key].some((o) => o.catalog === catalog)) all[key].push({ ...created, catalog, multi: all[key][0]?.multi });
        }
        script.textContent = JSON.stringify(all);
      });
    }
    multi ? toggle(created.value) : choose(created.value);
    if (search) search.value = "";
  }
  // Cria o registro do outro lado (contato, projeto…), liga a este campo e abre a ficha
  // dele por cima, para completar o resto; Voltar traz a ficha de antes.
  async function createRelated(label) {
    const created = await api("POST", `/api/c/${target}`, label ? { [button.dataset.targetTitle]: label } : {});
    const value = multi ? [...selected, created.id] : created.id;
    menu.dataset.multi = "";
    closeMenu();
    await save(record, { [field]: value });
    await reopen();
    await openPeekOver({ collection: target, id: created.id });
    peek.querySelector("[data-field]")?.focus();
    toast(`${targetLabel[0].toUpperCase()}${targetLabel.slice(1)} criado e ligado.`);
  }
  // A ficha de onde o seletor foi aberto é redesenhada para mostrar a ligação nova.
  async function reopen() {
    if (peek.classList.contains("open") && peek.dataset.url) await loadPeek(peek.dataset.url);
  }
  const pencil = (title, action) => {
    const edit = element("button", "menu-edit");
    edit.type = "button";
    edit.title = title;
    edit.setAttribute("aria-label", title);
    edit.append(glyphOf("pencil"));
    edit.addEventListener("click", (event) => {
      event.stopPropagation();
      action();
    });
    return edit;
  };
  // Opção de cadastro (status, categoria, etiqueta…): nome e cor trocados aqui mesmo,
  // pela mesma rota da página Cadastros.
  async function editOption(option, row) {
    const all = await api("GET", "/api/catalogs");
    const found = all.find((c) => c.name === catalog)?.options.find((o) => o.value === option.value);
    if (!found) return toast("Essa opção é fixa do sistema e não pode ser editada.");
    const form = element("form", "menu-option-edit");
    const name = element("input", "menu-search");
    name.value = option.label;
    name.setAttribute("aria-label", "Nome da opção");
    const colors = element("div", "menu-colors");
    let color = option.color;
    const paint = () => colors.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tone === color));
    for (const key of Object.keys(COLOR_NAMES)) {
      const dot = element("button", `menu-swatch tag-${key}`);
      dot.type = "button";
      dot.dataset.tone = key;
      dot.title = COLOR_NAMES[key];
      dot.setAttribute("aria-label", COLOR_NAMES[key]);
      dot.append(element("i"));
      dot.addEventListener("click", () => {
        color = key;
        paint();
      });
      colors.append(dot);
    }
    const done = element("button", "btn btn-primary", "Salvar");
    done.type = "submit";
    const cancel = element("button", "btn", "Cancelar");
    cancel.type = "button";
    cancel.addEventListener("click", () => draw(search?.value ?? ""));
    const actions = element("div", "menu-option-actions");
    actions.append(cancel, done);
    form.append(name, colors, actions);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const label = name.value.trim();
      if (!label) return name.focus();
      await api("PATCH", `/api/choices/${found.id}`, { label, color });
      menu.dataset.multi = "";
      closeMenu();
      await refresh();
      await reopen();
      toast("Opção atualizada.");
    });
    row.replaceWith(form);
    paint();
    name.focus();
    name.select();
  }
  function draw(filter) {
    const query = filter.trim().toLowerCase();
    const shown = options.filter((o) => !query || o.label.toLowerCase().includes(query));
    list.replaceChildren(
      ...shown.map((option) => {
        const el = item(optionLabel(option), option.value);
        if (selected.has(option.value)) el.classList.add("on");
        if (!target && !catalog) return el;
        const row = element("div", "menu-row");
        const edit = target
          ? pencil(`Editar ${option.label}`, async () => {
              menu.dataset.multi = "";
              closeMenu();
              await openPeekOver({ collection: target, id: option.value });
            })
          : pencil(`Editar a opção ${option.label}`, () => editOption(option, row));
        row.append(el, edit);
        return row;
      }),
    );
    if (target) {
      const name = filter.trim();
      const exists = name && options.some((o) => o.label.toLowerCase() === query);
      if (!exists) {
        const add = element("button", "menu-item create");
        add.type = "button";
        add.append(glyphOf("plus"), element("span", "", name ? `Criar ${targetLabel} ` : `Criar ${targetLabel}`));
        if (name) add.append(element("b", "", name));
        add.addEventListener("click", () => createRelated(name));
        list.append(add);
      }
    }
    if (catalog && query && !options.some((o) => o.label.toLowerCase() === query)) {
      const add = element("button", "menu-item create");
      add.type = "button";
      add.append(element("span", "", "Criar "), optionLabel({ label: filter.trim(), color: "gray" }));
      add.addEventListener("click", () => create(filter.trim()));
      list.append(add);
    }
    if (!list.children.length) list.append(element("p", "menu-empty", "Nenhuma opção ainda."));
  }

  menu.replaceChildren();
  if (search) {
    search.placeholder = target ? `Buscar ou criar ${targetLabel}…` : multi ? "Buscar ou criar etiqueta…" : "Buscar ou criar opção…";
    search.addEventListener("input", () => draw(search.value));
    search.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      // Com texto digitado e nada igual na lista, Enter cria; senão escolhe a primeira.
      const first = list.querySelector(".menu-row .menu-item, .menu-item");
      first?.click();
    });
    menu.append(search);
  }
  menu.append(list);
  draw("");
  if (button.dataset.value && !("required" in button.dataset)) {
    menu.append(item(multi ? "Limpar tudo" : "Limpar", null, "menu-item clear"));
  }
  if (catalog) {
    const manage = element("a", "menu-item manage", "Editar opções…");
    manage.href = `/cadastros#${catalog}`;
    menu.append(manage);
  }
  menu.dataset.multi = multi ? "1" : "";
  placeMenu(button);
  (search ?? menu.querySelector("button"))?.focus();
}

// -- eventos ------------------------------------------------------------------

document.addEventListener("change", (event) => {
  const field = event.target.closest("[data-field]");
  // O título do painel quebra em linhas para caber, mas é uma linha só no registro.
  const value = field?.matches(".title-field") ? field.value.replace(/\s*\n\s*/g, " ") : field?.value;
  if (field) save(recordOf(field), { [field.dataset.field]: value });
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    if (!menu.hidden) closeMenu();
    else if (peek.classList.contains("open") && !document.querySelector("dialog[open]")) closePeek();
    return;
  }
  if (event.key !== "Enter") return;
  if (event.target.matches("input[data-field], .title-field")) {
    event.preventDefault();
    event.target.blur();
  }
  else if (event.target.matches(".card")) openPeek(recordOf(event.target));
});

document.addEventListener("click", async (event) => {
  const on = (selector) => event.target.closest(selector);

  // Um item do menu já tratou o próprio clique (e saiu da página ao fechar).
  if (!event.target.isConnected || on("#menu") || on(".picker")) return;
  if (!menu.hidden) closeMenu();

  const select = on("[data-select]");
  if (select) return openMenu(select);

  // Celular: o "…" do item abre o mesmo menu do botão direito.
  const itemMenu = on("[data-item-menu]");
  if (itemMenu) return relatedMenu(itemMenu.closest("li[data-id]"), event);

  const quick = on("[data-set]");
  if (quick) {
    const saved = await save(recordOf(quick), JSON.parse(quick.dataset.set));
    // O círculo tira a linha da lista na hora: um toque sem querer tem volta.
    if (quick.matches(".check") && saved?.mudanca && !saved.aviso) {
      toast("Concluído.", {
        label: "Desfazer",
        run: async () => {
          await api("POST", `/api/changes/${saved.mudanca}/undo`);
          await refresh();
        },
      });
    }
    return;
  }

  const habit = on("[data-habit]"); // Início: o hábito de hoje
  if (habit) {
    habit.disabled = true;
    await api("POST", `/api/ligacoes/habitos/${habit.dataset.habit}`, { feito: habit.getAttribute("aria-pressed") !== "true" }).catch(() => null);
    return refresh();
  }

  const step = on("[data-next-step]"); // o preço vira proposta, a proposta aceita vira lançamento
  if (step) {
    const { collection, id } = recordOf(step);
    step.disabled = true;
    const made = await api("POST", `/api/ligacoes/${collection}/${id}/passo`).catch(() => null);
    if (!made) return refresh();
    await refresh();
    if (made.aviso) toast(made.aviso);
    return openPeek(made);
  }

  const copier = on("[data-duplicate]");
  if (copier) {
    const record = recordOf(copier);
    const created = await api("POST", `${recordUrl(record)}/duplicate`);
    await refresh();
    toast("Cópia criada.");
    return openPeek({ collection: record.collection, id: created.id });
  }

  const creator = on("[data-new]");
  if (creator) {
    const collection = creator.closest("[data-collection]").dataset.collection;
    const created = await api("POST", `/api/c/${collection}`, JSON.parse(creator.dataset.defaults || "{}"));
    await refresh();
    const row = document.querySelector(`#view tr[data-id="${created.id}"]`);
    // No celular a linha não se edita no lugar (tocar nela abre a ficha): o novo abre direto.
    if (row && !("openAfter" in creator.dataset) && !small.matches) {
      row.querySelector("[data-field]")?.focus();
      return;
    }
    await openPeek({ collection, id: created.id });
    peek.querySelector(".title-field")?.focus();
    return;
  }

  const remover = on("[data-delete]");
  if (remover) {
    const name = peek.querySelector(".title-field")?.value.trim() || "Sem título";
    if (!(await ask(`Excluir “${name}”? Ele vai para a lixeira.`))) return;
    await api("DELETE", recordUrl(recordOf(remover)));
    closePeek();
    await refresh();
    return toast("Registro excluído.");
  }

  if (on("[data-peek-back]")) {
    const url = peekBack.pop();
    if (!url) return closePeek();
    await loadPeek(url);
    return showBack();
  }

  if (on("[data-peek-close]")) return closePeek();

  // Ligação [[nota]] na página do registro: abre a nota nas Notas (Ctrl: em outra aba).
  const noteLink = on(".peek-page-body a[data-note]");
  if (noteLink) {
    event.preventDefault();
    if (noteLink.classList.contains("missing")) return toast("Essa nota ainda não existe.");
    const url = `/ia/notas?nota=${encodeURIComponent(noteLink.dataset.note)}`;
    return event.ctrlKey || event.metaKey ? window.open(url, "_blank") : (location.href = url);
  }

  const pageEdit = on("[data-page-edit]");
  if (pageEdit) return editPageHere();

  const pageButton = on("[data-record-page]");
  if (pageButton) {
    const { path } = await api("POST", "/api/vault/page", recordOf(pageButton));
    return (location.href = `/ia/notas?nota=${encodeURIComponent(path)}`);
  }

  const minutes = on("[data-minutes]");
  if (minutes) {
    const record = recordOf(minutes);
    minutes.disabled = true;
    minutes.lastChild.textContent = "Escrevendo a ata…";
    toast("O agente está lendo a transcrição. Pode levar alguns minutos.");
    const done = await api("POST", `/api/meetings/${record.id}/minutes`).catch(() => null);
    if (done) toast(done.message);
    await refresh();
    return openPeek(record);
  }

  const aiContext = on("[data-ai-context]");
  if (aiContext) return showAiContext(aiContext);

  const runner = on("[data-run]");
  if (runner) {
    if (runner.dataset.sure && !(await ask(runner.dataset.sure, { ok: runner.dataset.ok || "Apagar", danger: true }))) return;
    runner.disabled = true;
    const result = await api("POST", runner.dataset.run).catch(() => null);
    if (result) toast(result.message);
    return refresh();
  }

  const opener = on("[data-open]");
  if (opener) return openPeek(recordOf(opener));

  if (peek.classList.contains("open") && !on("#peek")) closePeek();
});

// -- página do registro editada na própria ficha --------------------------------

// Troca o texto pronto pelo editor das Notas (o mesmo: pré-visualização ao vivo,
// [[ligações]], caixas que viram tarefas, blocos ```gestao```). Grava sozinho e ao sair.
let pageEditor = null;
async function editPageHere() {
  const section = peek.querySelector(".peek-page");
  if (!section || section.querySelector(".peek-page-editor")) return;
  const inner = peek.querySelector(".peek-inner");
  const record = { collection: inner.dataset.collection, id: inner.dataset.id };
  const { path } = await api("POST", "/api/vault/page", record);
  const { mountPageEditor } = await import("./page-editor.js");
  const host = element("div", "note-live peek-page-editor");
  const status = element("span", "peek-page-status", "Salvo");
  const done = element("button", "text-btn", "Concluir");
  done.type = "button";
  section.querySelector(".peek-page-body, .peek-page-empty")?.remove();
  section.querySelector("[data-page-edit]")?.replaceWith(status);
  section.querySelector("header").append(done);
  section.append(host);
  pageEditor?.destroy();
  const editor = await mountPageEditor({
    parent: host,
    path,
    onStatus: (text) => (status.textContent = text),
    onOpenTask: (id, event) =>
      event?.ctrlKey || event?.metaKey
        ? window.open(`/c/tarefas?open=${id}`, "_blank")
        : openPeek({ collection: "tarefas", id }),
  });
  pageEditor = editor;
  editor.focus();
  host.addEventListener("keydown", (event) => {
    // Esc fecha primeiro o que o editor abriu (sugestões do [[, busca); depois, o editor.
    if (event.key !== "Escape" || host.querySelector(".cm-tooltip-autocomplete, .cm-search")) return;
    event.stopPropagation();
    done.click();
  });
  host.addEventListener("focusout", () => editor.flush());
  done.addEventListener("click", async () => {
    await editor.flush();
    editor.destroy();
    if (pageEditor === editor) pageEditor = null;
    if (peek.dataset.url) await loadPeek(peek.dataset.url); // mostra o texto pronto de novo
  });
}

peek?.addEventListener("dblclick", (event) => {
  if (event.target.closest(".peek-page-body") && !event.target.closest("a, button, audio, video")) {
    editPageHere();
  }
});

// -- botão direito numa relação da ficha -----------------------------------------

async function relatedMenu(item, event) {
  const section = item.closest(".related");
  const record = { collection: item.dataset.collection, id: item.dataset.id };
  const titleField = section.dataset.titleField || "title";
  const link = JSON.parse(section.dataset.link || "{}");
  const current = item.querySelector(".row-title")?.textContent.trim() ?? "";
  const entry = (label, run, className = "menu-item") => {
    const el = element("button", className, label);
    el.type = "button";
    el.setAttribute("role", "menuitem");
    el.addEventListener("click", async () => {
      closeMenu();
      try {
        await run();
      } catch (error) {
        toast(error.message || "Não deu certo.");
      }
    });
    return el;
  };
  const list = element("div", "menu-list");
  list.append(
    entry("Abrir ficha", () => openPeek(record)),
    entry("Renomear…", async () => {
      const { askForm } = await import("./core.js");
      const values = await askForm("Renomear", [
        { name: "title", label: "Nome", value: current, required: true },
      ]);
      if (!values) return;
      await api("PATCH", recordUrl(record), { [titleField]: values.title });
      await refresh();
    }),
    entry("Tirar daqui", async () => {
      // O campo que liga este item à ficha aberta volta a ficar vazio (ou, numa
      // lista de vários, perde só esta ficha).
      const patch = {};
      for (const [field, value] of Object.entries(link)) {
        if (Array.isArray(value)) {
          const rows = await api("GET", `/api/c/${record.collection}`);
          const row = rows.find((r) => r.id === record.id);
          patch[field] = (row?.[field] ?? []).filter((id) => !value.includes(id));
        } else {
          patch[field] = null;
        }
      }
      await api("PATCH", recordUrl(record), patch);
      await refresh();
      toast("Tirado desta ficha.");
    }),
    entry(
      "Excluir",
      async () => {
        if (!(await ask(`Excluir “${current || "Sem título"}”? Ele vai para a lixeira.`))) return;
        await api("DELETE", recordUrl(record));
        await refresh();
        toast("Registro excluído.");
      },
      "menu-item danger",
    ),
  );
  menu.replaceChildren(list);
  menu.hidden = false;
  const box = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(event.clientX, innerWidth - box.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(event.clientY, innerHeight - box.height - 8))}px`;
}

document.addEventListener("contextmenu", (event) => {
  const item = event.target.closest?.("#peek .related li[data-id]");
  if (item) {
    event.preventDefault();
    return relatedMenu(item, event);
  }
  // Campo de relação na ficha (Projeto, Contatos, Subtarefa de): abre a escolha.
  const field = event.target.closest?.("#peek .props [data-select]");
  if (field) {
    event.preventDefault();
    field.click();
  }
});

// Quadro: arrastar um cartão para outra coluna muda a propriedade do agrupamento.
document.addEventListener("dragstart", (event) => {
  const card = event.target.closest?.(".card");
  if (!card) return;
  event.dataTransfer.setData("text/plain", card.dataset.id);
  event.dataTransfer.effectAllowed = "move";
  card.classList.add("dragging");
});

document.addEventListener("dragend", () => {
  document.querySelectorAll(".dragging, .over").forEach((el) => el.classList.remove("dragging", "over"));
});

document.addEventListener("dragover", (event) => {
  const column = event.target.closest?.("[data-drop]");
  if (!column) return;
  event.preventDefault();
  document.querySelectorAll(".over").forEach((el) => el !== column && el.classList.remove("over"));
  column.classList.add("over");
});

document.addEventListener("drop", (event) => {
  const column = event.target.closest?.("[data-drop]");
  const id = event.dataTransfer.getData("text/plain");
  if (!column || !id) return;
  event.preventDefault();
  const board = column.closest("[data-group]");
  const collection = board.closest("[data-collection]").dataset.collection;
  save({ collection, id }, { [board.dataset.group]: column.dataset.drop || null });
});

// -- sub-itens (tabela aninhada, como no Notion) -------------------------------

const treeTable = () => document.querySelector("#view .db-table[data-nest]");
const collapsedKey = (table) => `collapsed:${table.closest("[data-collection]").dataset.collection}`;
const collapsed = (table) => new Set(JSON.parse(localStorage.getItem(collapsedKey(table)) || "[]"));

// Esconde os descendentes das linhas fechadas; a escolha fica guardada no navegador.
export function applyTree() {
  const table = treeTable();
  if (!table?.classList.contains("db-tree")) return;
  const closed = collapsed(table);
  let hideBelow = Infinity;
  for (const row of table.querySelectorAll("tbody tr[data-id]")) {
    const depth = Number(row.dataset.depth || 0);
    if (depth > hideBelow) {
      row.hidden = true;
      continue;
    }
    row.hidden = false;
    const open = !closed.has(row.dataset.id);
    hideBelow = open ? Infinity : depth;
    row.querySelector("[data-tree-toggle]")?.setAttribute("aria-expanded", String(open));
  }
}

function setOpen(table, id, open) {
  const closed = collapsed(table);
  open ? closed.delete(id) : closed.add(id);
  localStorage.setItem(collapsedKey(table), JSON.stringify([...closed]));
}

document.addEventListener(
  "click",
  (event) => {
    const toggle = event.target.closest?.("[data-tree-toggle]");
    if (toggle) {
      const table = treeTable();
      setOpen(table, recordOf(toggle).id, toggle.getAttribute("aria-expanded") !== "true");
      event.stopPropagation();
      return applyTree();
    }
    // Criar um sub-item abre o pai, para a linha nova aparecer logo embaixo dele.
    const child = event.target.closest?.(".child-btn");
    if (child && treeTable()) setOpen(treeTable(), recordOf(child).id, true);
  },
  true,
);

document.addEventListener("change", (event) => {
  const choice = event.target.closest?.("[data-nest-choice]");
  if (!choice) return;
  const slug = choice.closest("[data-collection]").dataset.collection;
  document.cookie = `subitens_${slug}=${choice.value}; path=/; max-age=31536000; samesite=lax`;
  refresh();
});

// Arrastar pela alça: soltar em cima de outra linha põe dentro dela; soltar no
// "+ Novo" do rodapé tira de dentro de quem estiver.
const ROW = "application/x-gestao-row";

document.addEventListener("dragstart", (event) => {
  const grip = event.target.closest?.("[data-row-grip]");
  if (!grip) return;
  const row = grip.closest("tr[data-id]");
  event.dataTransfer.setData(ROW, row.dataset.id);
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setDragImage(row, 16, 16);
  row.classList.add("dragging");
});

const rowTarget = (event) => {
  if (!event.dataTransfer?.types.includes(ROW)) return null;
  return event.target.closest?.(".db-table[data-nest] tbody tr[data-id], [data-tree-root]") ?? null;
};

document.addEventListener("dragover", (event) => {
  const target = rowTarget(event);
  if (!target || target.classList.contains("dragging")) return;
  event.preventDefault();
  document.querySelectorAll(".over").forEach((el) => el !== target && el.classList.remove("over"));
  target.classList.add("over");
});

document.addEventListener("drop", (event) => {
  const target = rowTarget(event);
  const id = event.dataTransfer.getData(ROW);
  if (!target || !id || target.dataset.id === id) return;
  event.preventDefault();
  const table = treeTable();
  const parent = target.dataset.id ?? null;
  if (parent) setOpen(table, parent, true);
  const collection = table.closest("[data-collection]").dataset.collection;
  save({ collection, id }, { [table.dataset.parentField]: parent }).catch(() => {});
});

new MutationObserver(applyTree).observe(document.querySelector("main") ?? document.body, {
  childList: true,
});
applyTree();

// Link direto para um registro: /c/tarefas?open=<id>
const params = new URLSearchParams(location.search);
const view = document.querySelector("#view [data-collection]");
if (params.has("open") && view) {
  openPeek({ collection: view.dataset.collection, id: params.get("open") });
  params.delete("open");
  history.replaceState(null, "", `${location.pathname}${params.size ? `?${params}` : ""}`);
}

// "Contexto da IA": o mesmo texto que a ferramenta `contexto` do MCP gestao entrega aos agentes.
async function showAiContext(button) {
  const body = peek.querySelector(".peek-body");
  let box = body.querySelector(".ai-context");
  if (box) {
    box.remove();
    return button.classList.remove("on");
  }
  const { renderMarkdown } = await import("./markdown.js");
  box = element("section", "ai-context");
  const head = element("header");
  head.append(element("h3", "", "O que a IA recebe"), element("span", "hint", "ferramenta contexto"));
  const content = element("article", "markdown", "Consultando…");
  box.append(head, content);
  (body.querySelector(".props") ?? body.lastElementChild).after(box);
  button.classList.add("on");
  try {
    const { text } = await api("POST", "/api/ai/gestao/contexto", { nome: recordOf(button).id });
    content.innerHTML = renderMarkdown(text);
  } catch (error) {
    content.textContent = error.message;
  }
}
