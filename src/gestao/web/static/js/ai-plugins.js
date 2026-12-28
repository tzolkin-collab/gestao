// Página Plugins: seus plugins, conectores e skills em linhas (com estado e logo),
// o catálogo dos marketplaces e a gaveta de detalhes.

import { api, ask, element, toast } from "./core.js";
import { logoFor, openFile } from "./ai-common.js";
import { renderMarkdown } from "./markdown.js";

const page = document.querySelector('[data-ai="plugins"]');
const FEATURED = ["notion", "slack", "github", "linear", "figma", "canva", "stripe", "supabase", "vercel", "cloudflare", "sentry", "atlassian", "asana", "gitlab", "playwright", "firebase", "hubspot", "google"];
const STATUS = {
  failed: "Servidor não está respondendo",
  auth: "Precisa autenticar",
  pending: "Aguardando aprovação",
};
const CATEGORY = { development: "Desenvolvimento", productivity: "Produtividade", database: "Banco de dados", monitoring: "Monitoramento", security: "Segurança", deployment: "Deploy", design: "Design", learning: "Aprendizado", automation: "Automação", testing: "Testes", location: "Mapas", migration: "Migração", math: "Matemática" };

// Pedidos de exemplo: aparecem os três primeiros cujo conector a pessoa tem.
const EXAMPLES = [
  ["canva", "Monte uma apresentação de vendas de 6 slides a partir desta proposta"],
  ["google calendar", "Ache três horários livres esta semana para uma reunião de 1 hora"],
  ["notion", "Resuma as páginas que mudaram esta semana e o que ficou em aberto"],
  ["stripe", "Quais assinaturas foram canceladas este mês e quanto valiam?"],
  ["gmail", "Liste os e-mails que esperam resposta minha e prepare os rascunhos"],
  ["figma", "Explique o fluxo desta tela e o que falta para começar a programar"],
  ["google drive", "Ache o contrato mais recente deste cliente e resuma os prazos"],
  ["supabase", "Quais tabelas cresceram mais e o que vale indexar?"],
  ["vercel", "O último deploy falhou? Mostre o erro e a causa provável"],
  ["github", "Resuma os pull requests abertos e o que trava cada um"],
  ["gestao", "O que pede a minha atenção hoje, em ordem de urgência?"],
];

let data = null;
let catalog = [];
let fresh = new Set(); // plugins do marketplace que acabou de entrar: vêm na frente
let kind = "todos";
let showAll = false;
let catalogAll = false;
let category = "";
let pollTimer = null;
let agyError = "";

const icon = (name) => document.querySelector(`[data-icons]`).content.querySelector(`[data-i="${name}"]`).firstElementChild.cloneNode(true);
const short = (path) => String(path).replace(/[\\/]+$/, "").split(/[\\/]/).pop();
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// -- dados -------------------------------------------------------------------------

async function load(refresh = false) {
  data = await api("GET", `/api/ai/customize${refresh ? "?refresh=1" : ""}`);
  render();
  // O aviso do Antigravity aparece uma vez por erro, não a cada tecla da busca.
  if (data.antigravity.error && data.antigravity.error !== agyError) toast(`Antigravity: ${data.antigravity.error}`);
  agyError = data.antigravity.error;
  clearTimeout(pollTimer);
  if (data.checking) pollTimer = setTimeout(() => load(), 6000);
}

function problem(item) {
  if (item.kind === "plugin" && item.errors) return plural(item.errors, "erro", "erros");
  return STATUS[item.status] ?? "";
}

function subtitle(item) {
  if (item.kind === "plugin") {
    const c = item.counts ?? {};
    const parts = [c.skills && plural(c.skills, "skill", "skills"), c.commands && plural(c.commands, "comando", "comandos"), c.mcp && plural(c.mcp, "conector", "conectores"), c.mods && plural(c.mods, "mod", "mods")].filter(Boolean);
    return ["Plugin", item.author && `Por ${item.author}`, parts.join(", "), item.enabled && item.cost != null && `~${item.cost.toLocaleString("pt-BR")} tok sempre`].filter(Boolean).join(" · ");
  }
  if (item.kind === "skill") {
    const where = { pessoal: "pessoal", plugin: `plugin ${item.scope}`, projeto: `projeto ${item.scope}` }[item.origin];
    return ["Skill", where, item.uses && `usada ${plural(item.uses, "vez", "vezes")}`].filter(Boolean).join(" · ");
  }
  if (item.kind === "antigravity-plugin") return ["Plugin do Antigravity", item.version, item.components].filter(Boolean).join(" · ");
  if (item.scope === "claude.ai") return "Conector · Por claude.ai";
  if (item.scope === "plugin") return `Conector · Por ${item.by}`;
  if (item.scope === "pasta" || item.scope === "projeto") return `Servidor MCP local · ${short(item.folder)}`;
  if (item.transport === "http" || item.transport === "sse") return `Conector personalizado · ${item.target}`;
  return `Servidor MCP local · ${item.target}`;
}

function tag(item) {
  if (item.scope === "pasta" || item.scope === "projeto") return "Dev local";
  if (item.kind === "skill" && item.origin === "pessoal") return "Pessoal";
  return "";
}

function rowsFor(selected) {
  const q = page.querySelector("[data-plugins-search]").value.trim().toLowerCase();
  const agent = page.querySelector("[data-plugins-agent]").value;
  const connectors = data.connectors;
  const agy = data.antigravity.items.map((p) => ({ ...p, kind: "antigravity-plugin", agent: "antigravity" }));
  let items =
    selected === "connector" ? connectors : selected === "skill" ? data.skills : [...data.plugins, ...connectors, ...agy];
  items = items.filter((i) => (!agent || (i.agent ?? "claude") === agent) && (!q || `${i.name} ${i.description ?? ""} ${subtitle(i)}`.toLowerCase().includes(q)));
  return items.sort((a, b) => Boolean(problem(b)) - Boolean(problem(a)) || (b.enabled !== false) - (a.enabled !== false) || (b.uses ?? 0) - (a.uses ?? 0));
}

// -- linhas ------------------------------------------------------------------------

function row(item) {
  const li = element("li", `plugin-row${item.enabled === false ? " off" : ""}`);
  li.dataset.key = `${item.kind}:${item.id ?? item.path ?? item.name}:${item.scope ?? ""}:${item.folder ?? ""}`;
  const main = element("button", "plugin-main");
  main.type = "button";
  main.dataset.detail = "";
  const name = element("span", "plugin-name");
  name.append(element("b", "", item.name));
  if (item.verified) name.append(Object.assign(icon("badge"), { classList: "icon verified" }));
  const sub = element("span", "plugin-sub");
  const label = tag(item);
  if (label) sub.append(element("span", "pill", label));
  sub.append(element("span", "", subtitle(item)));
  main.append(name, sub);
  li.append(logoFor(item), main);
  const issue = problem(item);
  if (issue) {
    li.append(element("span", "pill warn", issue));
    const fix = element("button", "btn", item.kind === "plugin" ? "Ver erro" : item.status === "pending" ? "Como aprovar" : "Reconectar");
    fix.type = "button";
    fix.dataset[item.kind === "plugin" || item.status === "pending" ? "detail" : "reconnect"] = "";
    li.append(fix);
  }
  if (item.kind === "plugin" || item.kind === "antigravity-plugin") {
    const sw = element("label", "switch");
    sw.title = item.enabled ? "Desligar" : "Ligar";
    const box = element("input");
    box.type = "checkbox";
    box.checked = item.enabled;
    box.dataset.pluginToggle = item.kind === "plugin" ? "claude" : "antigravity";
    box.dataset.pluginId = item.id;
    sw.append(box, element("span"));
    li.append(sw);
  }
  const more = element("button", "icon-btn");
  more.type = "button";
  more.dataset.detail = "";
  more.setAttribute("aria-label", `Detalhes de ${item.name}`);
  more.append(icon("ellipsis"));
  li.append(more);
  li._item = item;
  return li;
}

const agentOf = (item) => (item.kind === "antigravity-plugin" ? "antigravity" : (item.agent ?? "claude"));

function render() {
  const all = rowsFor(kind);
  const limit = kind === "todos" && !showAll && !page.querySelector("[data-plugins-search]").value ? 6 : Infinity;
  const wanted = page.querySelector("[data-plugins-agent]").value;
  let hidden = 0;
  // Um bloco por agente, cada um com a sua lista e a sua contagem.
  for (const group of page.querySelectorAll("[data-group]")) {
    const items = all.filter((item) => agentOf(item) === group.dataset.group);
    group.hidden = Boolean(wanted) && wanted !== group.dataset.group;
    group.querySelector("[data-group-count]").textContent = plural(items.length, "item", "itens");
    const list = group.querySelector("[data-yours]");
    list.replaceChildren(...items.slice(0, limit).map(row));
    if (!items.length) list.append(element("li", "hint", "Nada encontrado."));
    const rest = items.slice(limit);
    hidden += rest.length;
    const restLine = group.querySelector("[data-rest]");
    restLine.hidden = !rest.length;
    restLine.textContent = rest.length ? `${rest.slice(0, 3).map((i) => i.name).join(", ")}${rest.length > 3 ? ` e mais ${rest.length - 3}` : ""}` : "";
  }
  page.querySelector("[data-show-all]").hidden = !hidden && !showAll;
  page.querySelector("[data-show-all]").firstChild.textContent = showAll ? "Mostrar menos " : "Mostrar tudo ";
  page.querySelector("[data-discover]").hidden = kind !== "todos";
  renderExamples();
}

function renderExamples() {
  const broken = ["failed", "auth", "pending", "off"];
  const cards = EXAMPLES.flatMap(([name, text]) => {
    const item = data.connectors.find((c) => c.name.toLowerCase() === name && !broken.includes(c.status));
    return item ? [{ item, text }] : [];
  }).slice(0, 3);
  page.querySelector("[data-examples]").hidden = !cards.length || kind === "skill" || Boolean(page.querySelector("[data-plugins-search]").value.trim());
  page.querySelector("[data-examples-list]").replaceChildren(
    ...cards.map(({ item, text }) => {
      const li = element("li");
      const link = element("a", "prompt-card");
      link.href = `/ia?${new URLSearchParams({ escreva: text })}#nova`;
      link.title = "Levar este pedido para uma conversa nova";
      const foot = element("span", "prompt-foot");
      const add = element("span", "prompt-add");
      add.append(icon("plus"));
      foot.append(logoFor(item), element("b", "", item.name), add);
      link.append(element("span", "", `“${text}”`), foot);
      li.append(link);
      return li;
    }),
  );
}

// -- catálogo ----------------------------------------------------------------------

async function loadCatalog() {
  catalog = await api("GET", "/api/ai/catalog");
  renderCatalog();
}

function featuredRank(item) {
  const i = FEATURED.findIndex((f) => item.name.toLowerCase().startsWith(f));
  return i < 0 ? 100 + (item.logo?.light ? 0 : 50) : i;
}

function renderCatalog() {
  const grid = page.querySelector("[data-catalog]");
  const q = page.querySelector("[data-plugins-search]").value.trim().toLowerCase();
  let items = catalog.filter((p) => (!category || p.category === category) && (!q || `${p.name} ${p.description} ${p.author}`.toLowerCase().includes(q)));
  items = [...items].sort((a, b) => fresh.has(b.id) - fresh.has(a.id) || featuredRank(a) - featuredRank(b) || a.name.localeCompare(b.name));
  if (!catalogAll && !q) {
    const known = items.filter((p) => fresh.has(p.id) || p.logo?.light);
    items = (known.length ? known : items).slice(0, 12);
  }
  grid.replaceChildren(
    ...items.map((p) => {
      const li = element("li", "catalog-item");
      const b = element("button", "catalog-main");
      b.type = "button";
      b.dataset.catalog = p.id;
      const text = element("span", "catalog-text");
      const name = element("span", "plugin-name");
      name.append(element("b", "", p.name));
      if (p.verified) name.append(Object.assign(icon("badge"), { classList: "icon verified" }));
      if (p.installed) name.append(element("span", "pill", "Instalado"));
      text.append(name, element("span", "catalog-desc", p.description), element("span", "plugin-sub", ["Plugin", p.author && `Por ${p.author}`, CATEGORY[p.category] ?? p.category].filter(Boolean).join(" · ")));
      b.append(logoFor(p), text);
      li.append(b);
      li._item = p;
      return li;
    }),
  );
  if (!items.length) grid.append(element("li", "hint", "Nada no catálogo com esse filtro."));
  const chips = page.querySelector("[data-catalog-categories]");
  chips.hidden = !catalogAll;
  if (catalogAll && !chips.childElementCount) {
    const cats = [...new Set(catalog.map((p) => p.category).filter(Boolean))];
    chips.append(...["", ...cats].map((c) => {
      const chip = element("button", `chip${c === category ? " on" : ""}`, c ? CATEGORY[c] ?? c : "Todas");
      chip.type = "button";
      chip.dataset.category = c;
      return chip;
    }));
  }
  page.querySelector("[data-catalog-all]").firstChild.textContent = catalogAll ? "Mostrar menos " : "Mostrar tudo ";
}

// -- gaveta de detalhe ---------------------------------------------------------------

function fact(dl, label, value) {
  if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) return;
  dl.append(element("dt", "", label), element("dd", "", Array.isArray(value) ? value.join(", ") : String(value)));
}

function action(label, dataset, primary = false) {
  const b = element("button", primary ? "btn-primary" : "btn", label);
  b.type = "button";
  Object.assign(b.dataset, dataset);
  return b;
}

const PARTS = { skills: "Skills", commands: "Comandos", agents: "Agents", hooks: "Hooks", mods: "Mods (interface do Claude)", mcp: "Conectores" };

function openDetail(item) {
  if (item.kind === "skill") return openFile(item.path);
  const drawer = document.querySelector("[data-plugin-drawer]");
  const logo = logoFor(item, true);
  logo.dataset.drawerLogo = "";
  drawer.querySelector("[data-drawer-logo]").replaceWith(logo);
  drawer.querySelector("[data-drawer-name]").textContent = item.name;
  drawer.querySelector("[data-drawer-sub]").textContent = item.catalogItem ? ["Plugin", item.author && `Por ${item.author}`].filter(Boolean).join(" · ") : subtitle(item);
  drawer.querySelector("[data-drawer-desc]").textContent = item.description || (item.kind === "connector" ? "Servidor MCP: dá ferramentas novas aos agentes." : "");
  const actions = drawer.querySelector("[data-drawer-actions]");
  const facts = drawer.querySelector("[data-drawer-facts]");
  const parts = drawer.querySelector("[data-drawer-parts]");
  actions.replaceChildren();
  facts.replaceChildren();
  parts.replaceChildren();
  drawer._item = item;
  if (item.catalogItem) {
    if (item.installed) actions.append(element("span", "pill", "Já instalado"));
    else actions.append(action("Instalar", { pluginInstall: item.id }, true));
    if (item.homepage) actions.append(Object.assign(element("a", "btn", "Página do plugin"), { href: item.homepage, target: "_blank", rel: "noopener noreferrer" }));
    fact(facts, "Marketplace", item.market);
    fact(facts, "Categoria", CATEGORY[item.category] ?? item.category);
  } else if (item.kind === "plugin") {
    actions.append(action(item.enabled ? "Desligar" : "Ligar", { pluginSet: item.enabled ? "0" : "1" }, !item.enabled));
    actions.append(action("Atualizar", { pluginUpdate: item.id }));
    actions.append(action("Remover", { pluginUninstall: item.id }));
    if (item.homepage) actions.append(Object.assign(element("a", "btn", "Página"), { href: item.homepage, target: "_blank", rel: "noopener noreferrer" }));
    // O que o Claude Code reclamou deste plugin: o que significa e o texto dele.
    (item.error_list ?? []).forEach((error) => {
      const box = element("div", "drawer-error");
      box.append(element("b", "", error.title));
      if (error.meaning) box.append(element("p", "", error.meaning));
      const raw = element("details");
      raw.append(element("summary", "", "Texto do Claude Code"), element("pre", "", error.raw));
      box.append(raw);
      parts.append(box);
    });
    fact(facts, "Versão", item.version);
    fact(facts, "Marketplace", item.market);
    fact(facts, "Instalado em", item.installed_at);
    fact(facts, "Contexto sempre carregado", item.cost != null ? `~${item.cost.toLocaleString("pt-BR")} tokens` : item.enabled ? "medindo…" : "desligado");
    fact(facts, "Usado", item.uses ? plural(item.uses, "vez", "vezes") : "");
    fact(facts, "Pasta", item.path);
    Object.entries(PARTS).forEach(([key, title]) => {
      const list = item.components?.[key] ?? [];
      if (!list.length) return;
      parts.append(element("h3", "drawer-part", `${title} · ${list.length}`));
      const ul = element("ul", "drawer-list");
      list.forEach((c) => {
        const li = element("li");
        const b = element(c.path && c.path.endsWith(".md") ? "button" : "span", "drawer-item");
        if (b.tagName === "BUTTON") {
          b.type = "button";
          b.dataset.openFile = c.path;
        }
        b.append(element("b", "", c.name), element("small", "", c.description));
        li.append(b);
        ul.append(li);
      });
      parts.append(ul);
    });
  } else if (item.kind === "antigravity-plugin") {
    fact(facts, "Versão", item.version);
    fact(facts, "Fonte", item.source);
    fact(facts, "Componentes", item.components);
  } else {
    actions.append(action("Verificar conexão", { reconnect: "" }, true));
    // Conector do usuário que o outro agente ainda não tem: um clique copia a configuração.
    const other = item.agent === "antigravity" ? "claude" : "antigravity";
    const missing = !data.connectors.some((c) => (c.agent ?? "claude") === other && c.name === item.name);
    if (item.scope === "usuário" && missing) {
      actions.append(action(`Adicionar também no ${other === "antigravity" ? "Antigravity" : "Claude Code"}`, { connectorCopy: item.agent ?? "claude" }));
    }
    fact(facts, "Agente", item.agent === "antigravity" ? "Antigravity" : "Claude Code");
    fact(facts, "Escopo", { "usuário": "Usuário (todas as pastas)", pasta: "Só nesta pasta", projeto: "Projeto (.mcp.json)", plugin: `Plugin ${item.plugin ?? ""}`, "claude.ai": "Conta claude.ai" }[item.scope] ?? item.scope);
    fact(facts, "Transporte", item.transport);
    fact(facts, "Endereço / pacote", item.target);
    fact(facts, "Pasta", item.folder);
    fact(facts, "Variáveis", item.env);
    fact(facts, "Estado", { ok: "Conectado", failed: "Não responde", auth: "Precisa autenticar", pending: "Aguardando aprovação", off: "Desligado no claude.ai" }[item.status] ?? "Não verificado");
    if (item.status === "pending") parts.append(element("p", "hint", `Este servidor vem do .mcp.json da pasta e ainda não foi aprovado. Abra o claude nessa pasta (${item.folder}) e aceite o servidor quando ele perguntar.`));
    if (item.status === "auth") parts.append(element("p", "hint", "Para autenticar, rode no terminal: claude mcp, escolha o conector e faça o login no navegador."));
  }
  if (!drawer.open) drawer.showModal();
}

// -- eventos -------------------------------------------------------------------------

async function togglePlugin(cli, id, enabled) {
  const result = await api("POST", `/api/ai/plugins/${cli}`, { id, enabled });
  toast(result.message);
  await load(true);
}

async function reconnect() {
  toast((await api("POST", "/api/ai/connectors/check")).message);
  setTimeout(() => load(), 5000);
}

function openAdd(kindName) {
  const dialog = document.querySelector("[data-add-dialog]");
  const form = dialog.querySelector("form");
  form.reset();
  form.elements.kind.value = kindName;
  const fields = { http: ["name", "url"], stdio: ["name", "command"], marketplace: ["source"] }[kindName];
  dialog.querySelectorAll("[data-add-field]").forEach((f) => (f.hidden = !fields.includes(f.dataset.addField)));
  dialog.querySelector("[data-add-title]").textContent = { http: "Conector personalizado", stdio: "Servidor MCP local", marketplace: "Adicionar marketplace" }[kindName];
  dialog.querySelector("[data-add-hint]").textContent = {
    http: "Fica disponível em todas as pastas (escopo do usuário). Se o servidor pedir login, o Claude Code abre o navegador na primeira vez.",
    stdio: "O comando roda nesta máquina quando um agente precisar. Chaves de API não vão por aqui: use o cofre de variáveis.",
    marketplace: "Ex.: anthropics/claude-plugins-public ou o caminho de uma pasta com .claude-plugin/marketplace.json.",
  }[kindName];
  dialog.showModal();
  form.elements[fields[0]].focus();
}

if (page) {
  document.addEventListener("click", async (event) => {
    const on = (s) => event.target.closest(s);
    const seg = on("[data-plugins-kind]");
    if (seg) {
      kind = seg.dataset.pluginsKind;
      page.querySelectorAll("[data-plugins-kind]").forEach((b) => {
        b.classList.toggle("on", b === seg);
        b.setAttribute("aria-selected", b === seg);
      });
      return render();
    }
    if (on("[data-show-all]")) {
      showAll = !showAll;
      return render();
    }
    if (on("[data-catalog-all]")) {
      catalogAll = !catalogAll;
      return renderCatalog();
    }
    const chip = on("[data-category]");
    if (chip) {
      category = chip.dataset.category;
      page.querySelectorAll("[data-category]").forEach((c) => c.classList.toggle("on", c === chip));
      return renderCatalog();
    }
    const addToggle = on("[data-add-toggle]");
    const menu = page.querySelector("[data-add-menu]");
    if (addToggle) return (menu.hidden = !menu.hidden);
    if (!on("[data-add-menu]")) menu.hidden = true;
    const add = on("[data-add]");
    if (add) {
      menu.hidden = true;
      return openAdd(add.dataset.add);
    }
    if (on("[data-add-close]")) return document.querySelector("[data-add-dialog]").close();
    if (on("[data-plugins-menu]")) {
      toast("Atualizando plugins, conectores e skills…");
      await load(true);
      return reconnect();
    }

    const drawer = document.querySelector("[data-plugin-drawer]");
    if (on("[data-drawer-close]")) return drawer.close();
    if (on("[data-reconnect]")) return reconnect();
    const copy = on("[data-connector-copy]");
    if (copy) {
      copy.disabled = true;
      try {
        toast((await api("POST", "/api/ai/connectors/copy", { name: drawer._item.name, agent: copy.dataset.connectorCopy })).message);
        drawer.close();
        await load(true);
      } catch (error) {
        toast(error.message);
        copy.disabled = false;
      }
      return;
    }
    const catalogButton = on("[data-catalog]");
    if (catalogButton) return openDetail({ ...catalogButton.closest("li")._item, catalogItem: true, kind: "plugin" });
    const detail = on("[data-detail]");
    if (detail) return openDetail(detail.closest("li")._item);

    const install = on("[data-plugin-install]");
    if (install) {
      install.disabled = true;
      install.textContent = "Instalando…";
      try {
        toast((await api("POST", "/api/ai/plugins/claude/install", { id: install.dataset.pluginInstall })).message);
        drawer.close();
        await Promise.all([load(true), loadCatalog()]);
      } finally {
        install.disabled = false;
        install.textContent = "Instalar";
      }
      return;
    }
    const set = on("[data-plugin-set]");
    if (set) {
      drawer.close();
      return togglePlugin("claude", drawer._item.id, set.dataset.pluginSet === "1");
    }
    const update = on("[data-plugin-update]");
    if (update) {
      update.disabled = true;
      update.textContent = "Atualizando…";
      try {
        toast((await api("POST", "/api/ai/plugins/claude/update", { id: update.dataset.pluginUpdate })).message);
      } finally {
        update.disabled = false;
        update.textContent = "Atualizar";
      }
      drawer.close();
      return load(true);
    }
    const remove = on("[data-plugin-uninstall]");
    if (remove) {
      if (!(await ask(`Remover o plugin ${drawer._item.name}? Dá para instalar de novo pelo catálogo.`, { ok: "Remover", danger: true }))) return;
      toast((await api("POST", "/api/ai/plugins/claude/uninstall", { id: remove.dataset.pluginUninstall })).message);
      drawer.close();
      return Promise.all([load(true), loadCatalog()]);
    }
  });

  document.addEventListener("change", async (event) => {
    const box = event.target.closest("[data-plugin-toggle]");
    if (box) {
      box.disabled = true;
      try {
        await togglePlugin(box.dataset.pluginToggle, box.dataset.pluginId, box.checked);
      } catch {
        box.checked = !box.checked;
      }
      box.disabled = false;
      return;
    }
    if (event.target.matches("[data-plugins-agent]")) render();
  });

  page.querySelector("[data-plugins-search]").addEventListener("input", () => {
    render();
    renderCatalog();
  });

  document.addEventListener("submit", async (event) => {
    const form = event.target.closest("[data-add-form]");
    if (!form) return;
    event.preventDefault();
    const f = form.elements;
    const body = { kind: f.kind.value, name: f.name.value.trim(), url: f.kind.value === "http" ? f.url.value.trim() : "", command: f.kind.value === "stdio" ? f.command.value.trim() : "", source: f.source.value.trim() };
    const send = form.querySelector("[type=submit]");
    if (send.disabled) return;
    send.disabled = true;
    send.textContent = "Adicionando…";
    let done;
    try {
      done = await api("POST", "/api/ai/connectors", body);
    } finally {
      send.disabled = false;
      send.textContent = "Adicionar";
    }
    document.querySelector("[data-add-dialog]").close();
    toast(done.message);
    if (body.kind === "marketplace") {
      const before = new Set(catalog.map((p) => p.id));
      catalog = await api("GET", "/api/ai/catalog");
      fresh = new Set(catalog.map((p) => p.id).filter((id) => !before.has(id)));
      renderCatalog();
      if (fresh.size) page.querySelector("[data-discover]").scrollIntoView({ behavior: "smooth" });
    }
    await load(true);
  });

  load();
  loadCatalog();
  setupGestao();
}

// "A Gestão para as IAs": as ferramentas do servidor MCP gestao e um teste ao vivo.
async function setupGestao() {
  const box = page.querySelector("[data-gestao]");
  if (!box) return;
  // Fechado no fim da página; o link do menu e o endereço com # o abrem.
  const reveal = () => location.hash === "#gestao-ia" && (box.open = true);
  addEventListener("hashchange", reveal);
  reveal();
  const info = await api("GET", "/api/ai/gestao");
  const on = Object.entries(info.connected).filter(([, ok]) => ok).map(([k]) => (k === "claude" ? "Claude Code" : "Antigravity"));
  box.querySelector("[data-gestao-status]").textContent = on.length ? `Conectado: ${on.join(" e ")}` : "Não registrado em nenhum CLI";
  const list = box.querySelector("[data-gestao-tools]");
  for (const tool of info.tools) {
    const item = element("li", "gestao-tool");
    item.append(element("code", "", tool.name), element("span", "", tool.description.split(". ")[0].replace(/\.$/, "")));
    list.append(item);
  }
  const form = box.querySelector("[data-gestao-form]");
  const output = box.querySelector("[data-gestao-output]");
  form.tool.addEventListener("change", () => {
    form.text.hidden = form.tool.value === "panorama";
    if (!form.text.hidden) form.text.focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const tool = form.tool.value;
    const text = form.text.value.trim();
    if (tool !== "panorama" && !text) return form.text.focus();
    const args = tool === "contexto" ? { nome: text } : tool === "buscar" ? { texto: text } : {};
    output.hidden = false;
    output.textContent = "Consultando…";
    try {
      output.innerHTML = renderMarkdown((await api("POST", `/api/ai/gestao/${tool}`, args)).text);
    } catch (error) {
      output.textContent = error.message;
    }
  });
}
