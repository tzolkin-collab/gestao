// Peças comuns da IA: visualizador/editor de arquivos dos agentes, seletor de pasta,
// configurações (settings.json, instruções, memória) e o logo de plugins e conectores.

import { api, ask, element, toast } from "./core.js";

// -- logo ----------------------------------------------------------------------

export function logoFor(item, big = false) {
  const box = element("span", `plugin-logo${big ? " big" : ""}`);
  const logo = item.logo ?? {};
  const src = logo.light || logo.favicon;
  if (src) {
    const img = element("img");
    img.alt = "";
    img.loading = "lazy";
    const dark = document.documentElement.dataset.theme === "dark";
    img.src = logo.light ? (dark ? logo.dark || logo.light : logo.light) : logo.favicon;
    img.referrerPolicy = "no-referrer";
    img.onerror = () => box.replaceChildren(monogram(item.name, logo));
    box.append(img);
  } else {
    box.append(monogram(item.name, logo));
  }
  return box;
}

function monogram(name, logo) {
  const letter = element("span", "plugin-letter", logo.letter ?? (name || "?")[0].toUpperCase());
  letter.style.setProperty("--c", logo.color ?? "#888");
  return letter;
}

// -- arquivo (instruções, memória, skills) --------------------------------------

let filePath = null;

export async function openFile(path, { edit = false } = {}) {
  // Numa conversa, o arquivo abre no leitor ao lado (aba Arquivos), já no editor: a janela
  // por cima da tela fica só para as telas sem esse painel (Configurações, Plugins).
  if (document.querySelector("[data-files-view]")) return (await import("./ai-work.js")).openInReader(path);
  const dialog = document.querySelector("[data-file-dialog]");
  if (!dialog) return;
  const data = await api("GET", `/api/ai/file?path=${encodeURIComponent(path)}`);
  filePath = data.path;
  dialog.querySelector("[data-file-title]").textContent = data.name;
  dialog.querySelector("[data-file-path]").textContent = data.path;
  dialog.querySelector("[data-file-tokens]").textContent = `~${data.tokens.toLocaleString("pt-BR")} tokens`;
  dialog.querySelector("[data-file-body]").innerHTML = data.html;
  dialog.querySelector("[data-file-editor]").value = data.text;
  setEditing(dialog, edit);
  if (!dialog.open) dialog.showModal();
}

function setEditing(dialog, on) {
  dialog.querySelector("[data-file-body]").hidden = on;
  dialog.querySelector("[data-file-editor]").hidden = !on;
  dialog.querySelector("[data-file-save]").hidden = !on;
  dialog.querySelector("[data-file-edit]").textContent = on ? "Ler" : "Editar";
  if (on) dialog.querySelector("[data-file-editor]").focus();
}

async function saveFile(dialog) {
  const text = dialog.querySelector("[data-file-editor]").value;
  const result = await api("PUT", "/api/ai/file", { path: filePath, text });
  dialog.querySelector("[data-file-body]").innerHTML = result.html;
  dialog.querySelector("[data-file-tokens]").textContent = `~${result.tokens.toLocaleString("pt-BR")} tokens`;
  setEditing(dialog, false);
  toast("Salvo. Vale a partir da próxima sessão.");
}

// -- seletor de pasta ------------------------------------------------------------

let folders = null;
let folderTarget = null; // o chip que abriu o seletor
const shortName = (path) => path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || path;

export function folderLabel(path) {
  if (!path) return "Cofre";
  if (folders?.vault && path.toLowerCase() === folders.vault.toLowerCase()) return "Cofre";
  return shortName(path);
}

export function setFolder(chip, path) {
  const wrap = chip.parentElement;
  const input = wrap.querySelector("[data-folder-value]");
  input.value = path;
  chip.querySelector("[data-folder-label]").textContent = folderLabel(path);
  chip.title = path || "Cofre do app";
}

export async function loadFolders() {
  folders ??= await api("GET", "/api/ai/folders");
  return folders;
}

function folderButton(path, label, sub, current) {
  const b = element("button", `folder-item${current ? " on" : ""}`);
  b.type = "button";
  b.dataset.folderChoose = path;
  b.append(element("b", "", label), element("small", "", sub));
  return b;
}

async function openFolderPop(chip) {
  const pop = document.querySelector("[data-folder-pop]");
  const data = await loadFolders();
  folderTarget = chip;
  const current = chip.parentElement.querySelector("[data-folder-value]")?.value ?? "";
  const search = pop.querySelector("[data-folder-search]");
  search.value = "";
  const render = () => {
    const q = search.value.trim().toLowerCase();
    const items = [];
    if (!q) {
      items.push(element("p", "folder-label", "Atalhos"));
      items.push(folderButton("", "Cofre", "Notas do app", !current));
      items.push(folderButton(data.workspace, shortName(data.workspace), data.workspace, current === data.workspace));
      items.push(element("p", "folder-label", "Recentes"));
    }
    const recent = data.recent.filter((f) => !q || f.path.toLowerCase().includes(q));
    recent.slice(0, q ? 40 : 12).forEach((f) => items.push(folderButton(f.path, f.label, f.parent, f.path === current)));
    if (!recent.length) items.push(element("p", "hint", "Nenhuma pasta recente com esse nome."));
    pop.querySelector("[data-folder-items]").replaceChildren(...items);
  };
  search.oninput = render;
  render();
  pop.hidden = false;
  const rect = chip.getBoundingClientRect();
  const height = Math.min(pop.offsetHeight, 420);
  const above = rect.top - height - 6;
  pop.style.left = `${Math.max(8, Math.min(rect.left, innerWidth - pop.offsetWidth - 8))}px`;
  pop.style.top = `${above > 8 ? above : rect.bottom + 6}px`;
  search.focus();
}

function closeFolderPop() {
  const pop = document.querySelector("[data-folder-pop]");
  if (pop) pop.hidden = true;
}

function chooseFolder(path) {
  closeFolderPop();
  if (!folderTarget) return;
  setFolder(folderTarget, path);
  folderTarget.parentElement.querySelector("[data-folder-value]").dispatchEvent(new Event("change", { bubbles: true }));
}

// Pede uma pasta: na janela do app, o diálogo nativo; no navegador, o servidor abre um.
// Devolve o caminho, ou vazio se a pessoa desistiu.
export async function pickFolder(start = "") {
  const native = window.pywebview?.api?.pick_folder;
  return (native ? await native(start) : (await api("POST", "/api/ai/folders/pick", { start })).path) || "";
}

async function pickNative() {
  const start = folderTarget?.parentElement.querySelector("[data-folder-value]")?.value || folders?.workspace || "";
  closeFolderPop();
  const chosen = await pickFolder(start);
  if (chosen) {
    folders?.recent.unshift({ path: chosen, label: shortName(chosen), parent: chosen });
    chooseFolder(chosen);
  }
}

// -- configurações ---------------------------------------------------------------

// Sem seção, no celular começa pela lista; com ela (depois de salvar), abre direto.
async function openConfig(section = "") {
  const dialog = document.querySelector("[data-config-dialog]");
  const data = await api("GET", "/api/ai/config");
  const error = dialog.querySelector("[data-config-error]");
  error.hidden = !data.error;
  error.textContent = data.error;
  const lists = { ...data.choices, outputStyle: Object.entries(data.output_styles) };
  for (const box of dialog.querySelectorAll("[data-config-key]")) {
    fillControl(box, data.settings[box.dataset.configKey], lists[box.dataset.configKey]);
    box.disabled = Boolean(data.error); // settings.json quebrado: nada seria salvo
  }
  dialog.querySelector("[data-config-instructions]").replaceChildren(
    ...data.instructions.map((f) => configRow(f.path, f.name, `${f.scope} · ${(f.size / 1024).toFixed(1)} KB`, f.description)),
  );
  dialog.querySelector("[data-config-memory]").replaceChildren(
    ...data.memory.map((m) => configRow(m.path, shortName(String(m.folder)), `${m.origin}${m.facts ? ` · ${m.facts} fatos` : ""} · ${m.modified.slice(8, 10)}/${m.modified.slice(5, 7)}`, m.folder)),
  );
  if (!data.memory.length) dialog.querySelector("[data-config-memory]").append(element("li", "hint", "Nenhuma memória ainda."));
  showConfigTab(dialog, section || "geral");
  if (!section) configList(dialog);
  if (!dialog.open) dialog.showModal();
  paintPermissions(dialog);
  paintPreferences(dialog);
}

// Uma chave ou uma lista com o valor de agora. Um valor escrito à mão, fora da lista,
// aparece como está em vez de virar outro.
function fillControl(box, value, options) {
  if (box.type === "checkbox") return (box.checked = value !== false);
  box.replaceChildren(...options.map(([v, label]) => new Option(label, v)));
  if (![...box.options].some((o) => o.value === String(value))) box.append(new Option(String(value), String(value)));
  box.value = String(value);
}

// As preferências do gestão: quem obedece a cada uma está em services/preferences.py.
async function paintPreferences(dialog) {
  dialog.querySelector("[data-theme-pick]").value = localStorage.getItem("theme") ?? "";
  const { values, choices, app } = await api("GET", "/api/preferencias");
  for (const box of dialog.querySelectorAll("[data-pref]")) {
    const key = box.dataset.pref;
    if (key === "modelo_antigravity") fillControl(box, values[key], [["", "O último que usei"]]);
    else fillControl(box, values[key], choices[key]);
  }
  const start = dialog.querySelector("[data-autostart]");
  if (!start) return antigravityModels(dialog, values); // no celular, o que é do PC não aparece
  start.checked = app.iniciar;
  dialog.querySelector("[data-app-off]").hidden = app.aberto;
  const ear = dialog.querySelector("[data-atom-ear]");
  ear.checked = app.ouvir;
  ear.disabled = !app.aberto;
  for (const box of dialog.querySelectorAll("[data-atom]")) {
    const key = box.dataset.atom;
    fillControl(box, app[key], app[`${key}s`]);
    box.disabled = !app.aberto;
  }
  return antigravityModels(dialog, values);
}

async function antigravityModels(dialog, values, tries = 0) {
  const models = await api("GET", "/api/ai/models").catch(() => null);
  if (!models || !dialog.open) return;
  // Logo depois de abrir o app, o CLI ainda está respondendo a lista.
  if (models.checking) return void (tries < 8 && setTimeout(() => antigravityModels(dialog, values, tries + 1), 2500));
  const known = Object.entries(models.antigravity).filter(([value]) => value);
  fillControl(dialog.querySelector('[data-pref="modelo_antigravity"]'), values.modelo_antigravity, [["", "O último que usei"], ...known]);
}

// Muda e, se o servidor recusar, devolve o controle ao que valia.
async function changeSetting(box, send) {
  box.disabled = true;
  try {
    return await send(box.type === "checkbox" ? box.checked : box.value);
  } catch {
    await openConfig(document.querySelector("[data-config-dialog]").dataset.aberta); // o api() já avisou
    return null;
  } finally {
    box.disabled = false;
  }
}

async function preferenceChanged(box) {
  if (box.matches("[data-theme-pick]")) {
    if (box.value) localStorage.setItem("theme", box.value);
    else localStorage.removeItem("theme");
    document.documentElement.dataset.theme = box.value || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  } else if (box.matches("[data-pref]")) {
    const key = box.dataset.pref;
    const saved = await changeSetting(box, (value) => api("PATCH", "/api/preferencias", { [key]: key === "aviso_segundos" ? Number(value) : value }));
    if (!saved) return;
    if (key === "idioma") return location.reload();
    document.dispatchEvent(new CustomEvent("preferencias", { detail: saved.values }));
    toast("Salvo.");
  } else if (box.matches("[data-autostart]")) {
    const now = await changeSetting(box, (on) => api("POST", "/api/preferencias/iniciar", { on }));
    if (now) toast(now.on ? "O gestão abre com o Windows." : "O gestão não abre mais com o Windows.");
  } else if (box.matches("[data-atom-ear]")) {
    const now = await changeSetting(box, (on) => api("POST", "/api/modules/voz", { on }));
    if (now) toast(now.message);
  } else if (box.matches("[data-atom]")) {
    if (await changeSetting(box, (value) => api("POST", "/api/preferencias/atom", { [box.dataset.atom]: value }))) toast("Salvo.");
  } else return false;
  return true;
}

// Permissões globais: o modo das conversas, a chave do computador e a extensão.
async function paintPermissions(dialog) {
  const [perm, desk, ext] = await Promise.all([
    api("GET", "/api/ai/permissoes"),
    api("GET", "/api/computer/status").catch(() => null),
    api("GET", "/api/browser/status").catch(() => null),
  ]);
  const select = dialog.querySelector("[data-perm-mode]");
  select.replaceChildren(...Object.entries(perm.modes).map(([v, l]) => new Option(l, v)));
  select.value = perm.mode;
  window.globalAgentMode = perm.mode;
  const box = dialog.querySelector("[data-perm-desk]");
  box.checked = Boolean(desk?.enabled);
  box.disabled = !desk;
  api("GET", "/api/ai/permissoes/acoes").then((found) => paintActions(dialog, found)).catch(() => {
    dialog.querySelector("[data-perm-actions]").replaceChildren(element("p", "hint", "Estas permissões mudam na tela do PC."));
  });
  dialog.querySelector("[data-perm-ext]").textContent = ext?.paired ? "pareada" : ext ? "não pareada" : "—";
}

// O modo de cada ação das IAs: perguntar, direto ou desligado.
function paintActions(dialog, found) {
  const pick = (key, label, options, value) => {
    const select = element("select", "config-select");
    select.dataset.permAction = key;
    select.setAttribute("aria-label", label);
    select.append(...Object.entries(options).map(([v, l]) => new Option(l, v)));
    select.value = value;
    return select;
  };
  const row = (title, about, control) => {
    const line = element("div", "config-row");
    const text = element("div");
    text.append(element("b", "", title));
    if (about) text.append(element("p", "", about));
    line.append(text, control);
    return line;
  };
  const all = pick("todas", "Todas as ações", { "": "Escolher", ...found.modes }, "");
  const box = dialog.querySelector("[data-perm-actions]");
  box.replaceChildren(
    row("Todas de uma vez", "Muda todas as ações abaixo.", all),
    row("Pedidos de fora do PC", "Pelo conector, no claude.ai ou no app do Claude.", pick("remoto", "Pedidos de fora do PC", found.remotes, found.remote)),
    ...found.groups.map((group) => {
      const part = element("details", "perm-group");
      part.append(element("summary", "", group.label), ...group.actions.map((a) => row(a.label, "", pick(a.key, a.label, found.modes, a.mode))));
      return part;
    }),
  );
}

function configRow(path, title, meta, description) {
  const li = element("li");
  const b = element("button", "config-item");
  b.type = "button";
  b.dataset.openFile = path;
  const main = element("span", "config-item-main");
  main.append(element("b", "", title), element("small", "", description || path));
  b.append(main, element("span", "panel-meta", meta));
  li.append(b);
  return li;
}

function showConfigTab(dialog, name) {
  const tab = parentOf(dialog, name) || name; // a página de uma IA fica dentro de IAs
  dialog.querySelectorAll("[data-config-tab]").forEach((b) => b.classList.toggle("active", b.dataset.configTab === tab));
  dialog.querySelectorAll("[data-config-section]").forEach((s) => (s.hidden = s.dataset.configSection !== name));
  dialog.querySelectorAll(".config-pane, .config-body").forEach((box) => (box.scrollTop = 0));
  // Só o celular olha para isto: a seção ocupa a tela, com o nome dela no topo.
  dialog.dataset.aberta = name;
  if (phone.matches) dialog.querySelector("[data-config-title]").textContent = dialog.querySelector(`[data-config-section="${name}"] h3`).textContent;
}

const phone = matchMedia("(width <= 820px)");

const parentOf = (dialog, name) => dialog.querySelector(`[data-config-section="${name}"]`)?.dataset.configParent;

function configList(dialog) {
  const from = dialog.dataset.aberta;
  const parent = parentOf(dialog, from);
  if (parent) return showConfigTab(dialog, parent);
  delete dialog.dataset.aberta;
  dialog.querySelector("[data-config-title]").textContent = "Configurações";
  if (phone.matches && dialog.open) dialog.querySelector(`[data-config-tab="${from}"]`)?.focus();
}

// O gesto de voltar do Android fecha a janela: numa seção, ele volta para a lista.
document.querySelector("[data-config-dialog]")?.addEventListener("cancel", (event) => {
  const dialog = event.currentTarget;
  if (event.target !== dialog || !phone.matches || !dialog.dataset.aberta) return;
  event.preventDefault();
  configList(dialog);
});

// -- eventos -----------------------------------------------------------------------

document.addEventListener("click", async (event) => {
  if (!document.body.classList.contains("mode-ai")) return;
  const on = (s) => event.target.closest(s);

  const chip = on("[data-folder-chip]");
  if (chip) return openFolderPop(chip);
  if (on("[data-folder-chip-alt]")) return openFolderPop(document.querySelector("[data-chat-form] [data-folder-chip]"));
  const choice = on("[data-folder-choose]");
  if (choice) return chooseFolder(choice.dataset.folderChoose);
  if (on("[data-folder-pick]")) return pickNative();
  if (!on("[data-folder-pop]")) closeFolderPop();

  const file = on("[data-open-file]");
  if (file) return openFile(file.dataset.openFile);
  const fileDialog = document.querySelector("[data-file-dialog]");
  if (on("[data-file-close]")) return fileDialog.close();
  if (on("[data-file-edit]")) return setEditing(fileDialog, fileDialog.querySelector("[data-file-editor]").hidden);
  if (on("[data-file-save]")) return saveFile(fileDialog);

  if (on("[data-config-open]")) return openConfig();
  const config = document.querySelector("[data-config-dialog]");
  if (on("[data-config-close]")) return config.close();
  if (on("[data-config-back]")) return configList(config);
  const oneAi = on("[data-config-open-ai]");
  if (oneAi) return showConfigTab(config, oneAi.dataset.configOpenAi);
  const tab = on("[data-config-tab]");
  if (tab) return showConfigTab(config, tab.dataset.configTab);
  const personal = on("[data-personal]");
  if (personal) {
    const { path } = await api("POST", "/api/ai/personal", { agent: personal.dataset.personal });
    return openFile(path, { edit: true });
  }
  if (on("[data-settings-json]")) {
    const data = await api("GET", "/api/ai/config/settings-json");
    config.querySelector("[data-settings-text]").value = data.text;
    config.querySelector("[data-settings-box]").hidden = false;
    return config.querySelector("[data-settings-text]").focus();
  }
  if (on("[data-settings-cancel]")) return (config.querySelector("[data-settings-box]").hidden = true);
  if (on("[data-settings-save]")) {
    const text = config.querySelector("[data-settings-text]").value;
    try {
      JSON.parse(text);
    } catch (problem) {
      return toast(`JSON inválido: ${problem.message}`);
    }
    toast((await api("PUT", "/api/ai/config/settings-json", { text })).message);
    config.querySelector("[data-settings-box]").hidden = true;
    return openConfig("ia-claude");
  }
});

document.addEventListener("change", async (event) => {
  const mode = event.target.closest("[data-perm-mode]");
  if (mode) {
    const saved = await api("PUT", "/api/ai/permissoes", { mode: mode.value });
    window.globalAgentMode = saved.mode;
    document.dispatchEvent(new CustomEvent("agent-mode-global"));
    return toast(saved.mode ? `Todas as conversas: ${saved.modes[saved.mode]}.` : "Cada conversa volta a escolher o modo.");
  }
  const action = event.target.closest("[data-perm-action]");
  if (action) {
    const { permAction: key } = action.dataset;
    if (!action.value) return;
    const risky = action.value === "direto" && key === "todas" || action.value === "mesmo";
    const said = key === "todas"
      ? "As IAs vão excluir, enviar e publicar sem perguntar. Um texto mal-intencionado que elas lerem pode levar a isso. Fazer tudo direto?"
      : "Quem usar o conector de fora do PC vai seguir os mesmos modos daqui, inclusive os diretos. Mudar?";
    const open = [...document.querySelectorAll(".perm-group")].map((g) => g.open);
    const paint = (found) => {
      paintActions(action.closest("dialog") || document, found);
      document.querySelectorAll(".perm-group").forEach((g, i) => { g.open = open[i]; });
    };
    if (risky && !(await ask(said, { ok: "Mudar" }))) return paint(await api("GET", "/api/ai/permissoes/acoes"));
    paint(await api("PUT", "/api/ai/permissoes/acoes", { key, mode: action.value }));
    return toast("Salvo. Já vale para o próximo pedido.");
  }
  const desk = event.target.closest("[data-perm-desk]");
  if (desk) {
    const state = await api("POST", "/api/computer/enable", { enabled: desk.checked });
    desk.checked = Boolean(state.enabled);
    return toast(state.enabled ? "Controle do computador ligado." : "Controle do computador desligado.");
  }
  const key = event.target.closest("[data-config-key]");
  if (!key) return preferenceChanged(event.target);
  const number = "number" in key.dataset;
  const saved = await changeSetting(key, (value) => api("PATCH", "/api/ai/config", { [key.dataset.configKey]: number ? Number(value) : value }));
  if (saved) toast(saved.message);
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeFolderPop();
  if (event.key === "s" && (event.ctrlKey || event.metaKey) && event.target.matches("[data-file-editor]")) {
    event.preventDefault();
    saveFile(document.querySelector("[data-file-dialog]"));
  }
});

// Copiar bloco de código das respostas.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-copy-code]");
  if (!button) return;
  navigator.clipboard.writeText(button.closest("pre").querySelector("code").textContent).then(() => {
    button.textContent = "Copiado";
    setTimeout(() => (button.textContent = "Copiar"), 1500);
  });
});

// Configurações abertas pelo endereço (/ia?config=1 ou #config).
if (document.body.classList.contains("mode-ai")) {
  const asked = new URLSearchParams(location.search).get("config");
  const known = asked && document.querySelector(`[data-config-section="${CSS.escape(asked)}"]`);
  if (location.hash === "#config" || asked !== null) openConfig(known ? asked : "");
}
