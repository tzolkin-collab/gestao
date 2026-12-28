// Cartões de ferramenta do chat: cada passo do agente ganha o ícone e o nome do conector
// que o fez ("Gestão · criar", "Notion · buscar") em vez do nome cru do CLI
// (`mcp__gestao__criar`), e as gravações na Gestão viram um cartão com o registro.

import { highlight } from "./code-colors.js";
import { api, element } from "./core.js";

const BUILTIN = [
  [/^(bash|powershell|shell|run_command|run_shell_command|execute_command|bashoutput|killshell)$/i, "terminal", "Terminal"],
  [/^(read|write|edit|multiedit|notebookedit|read_file|write_file|write_to_file|edit_file|replace_file_content|view_file|list_dir|ls)$/i, "files", "Arquivos"],
  [/^(grep|glob|search|find|grep_search|find_by_name|codebase_search|toolsearch)$/i, "search", "Busca"],
  [/^(webfetch|websearch|web_fetch|web_search|read_url_content|search_web)$/i, "web", "Web"],
  [/^(task|agent|skill|todowrite|exitplanmode|update_steps|task_boundary|notify_user)$/i, "agent", "Agente"],
];
const NAMES = { gestao: "Gestão", aurora: "Aurora" };
const GLYPH = { terminal: ">_", files: "▤", search: "⌕", web: "◍", agent: "✦" };
const COLORS = ["#d97757", "#0f9d58", "#4285f4", "#db4437", "#7e57c2", "#00897b", "#f4a300"];

const norm = (text) => String(text).toLowerCase().replace(/^claude[_.\s]?ai[_.\s]?/, "").replace(/[^a-z0-9]/g, "");

/** De onde veio a ferramenta: `{ key, label, tool, kind }` (kind: "mcp" ou "builtin"). */
export function toolInfo(step) {
  let raw = String(step?.name || "");
  if (/^call_mcp_tool$/i.test(raw)) {
    // Antigravity: o conector e a ferramenta vêm nos argumentos (ou só o conector, no detalhe).
    const args = step.args ?? {};
    const pick = (...keys) => keys.map((k) => args[k]).find((v) => typeof v === "string" && v) ?? "";
    const server = pick("ServerName", "server_name", "serverName", "server") || String(step.detail || "").split(/\s/)[0];
    const tool = pick("ToolName", "tool_name", "toolName", "tool", "name");
    raw = `mcp__${server.split("_")[0] || "conector"}__${tool || "ferramenta"}`;
  }
  const mcp = raw.match(/^mcp__(.+?)__(.+)$/) || raw.match(/^mcp\((.+?)\/(.+)\)$/) || raw.match(/^([\w .-]+)[/:]([\w.-]+)$/);
  if (mcp) {
    const key = norm(mcp[1]);
    const label = NAMES[key] ?? mcp[1].replace(/^claude[_.\s]?ai[_.\s]?/i, "").replace(/[_-]+/g, " ").trim();
    return { key, label, tool: mcp[2].replace(/[_-]+/g, " "), rawTool: mcp[2], kind: "mcp" };
  }
  for (const [pattern, key, label] of BUILTIN) if (pattern.test(raw)) return { key, label, tool: raw, rawTool: raw, kind: "builtin" };
  return { key: "other", label: raw || "Ferramenta", tool: "", rawTool: raw, kind: "builtin" };
}

// Logos dos conectores: os mesmos da tela Plugins, pedidos uma vez.
let logos = null;
let loading = null;
const waiting = new Set();

function loadLogos() {
  loading ??= api("GET", "/api/ai/customize")
    .then((data) => {
      logos = new Map();
      for (const item of data.connectors ?? []) if (item.logo && !logos.has(norm(item.name))) logos.set(norm(item.name), item.logo);
      waiting.forEach((redraw) => redraw());
      waiting.clear();
    })
    .catch(() => (logos = new Map()));
}

function letterLogo(info) {
  const mark = element("span", "tool-logo tool-logo-letter", info.kind === "builtin" ? (GLYPH[info.key] ?? "•") : info.label.slice(0, 1).toUpperCase());
  if (info.kind === "mcp") mark.style.background = COLORS[[...info.key].reduce((sum, c) => sum + c.charCodeAt(0), 0) % COLORS.length];
  else mark.classList.add("builtin");
  return mark;
}

/** O ícone do conector; enquanto os logos não chegam, a letra (e troca sozinho depois). */
export function toolLogo(info) {
  if (info.kind !== "mcp") return letterLogo(info);
  if (!logos) {
    loadLogos();
    const mark = letterLogo(info);
    waiting.add(() => mark.isConnected && mark.replaceWith(toolLogo(info)));
    return mark;
  }
  const logo = logos.get(info.key);
  const dark = document.documentElement.dataset.theme === "dark" || matchMedia("(prefers-color-scheme: dark)").matches;
  const src = logo && (logo.favicon || (dark ? logo.dark : logo.light));
  if (!src) {
    const mark = letterLogo(info);
    if (logo?.color) mark.style.background = logo.color;
    return mark;
  }
  const image = element("img", "tool-logo");
  image.alt = "";
  image.src = src;
  image.onerror = () => image.replaceWith(letterLogo(info));
  return image;
}

/** "Usou Gestão ×3 · Notion · Terminal ×5": o que apareceu neste turno, com ícone. */
export function usedChips(steps) {
  const groups = new Map();
  for (const step of steps) {
    const info = toolInfo(step);
    const group = groups.get(info.key) ?? { info, count: 0, failed: 0, running: false };
    group.count += 1;
    group.failed += step.state === "error" ? 1 : 0;
    group.running ||= step.state === "run";
    groups.set(info.key, group);
  }
  const row = element("span", "used-chips");
  // Conectores primeiro (é o que a pessoa quer ver), ferramentas do próprio agente depois.
  const ordered = [...groups.values()].sort((a, b) => (a.info.kind === b.info.kind ? 0 : a.info.kind === "mcp" ? -1 : 1));
  for (const group of ordered) {
    const chip = element("span", `used-chip${group.failed ? " failed" : ""}${group.running ? " running" : ""}`);
    chip.title = `${group.info.label}: ${group.count} ${group.count === 1 ? "uso" : "usos"}${group.failed ? `, ${group.failed} com erro` : ""}`;
    chip.append(toolLogo(group.info), element("span", "", group.info.label));
    if (group.count > 1) chip.append(element("small", "", `×${group.count}`));
    row.append(chip);
  }
  return row;
}

const WROTE = { criar: "Criou", editar: "Editou", concluir: "Concluiu", reuniaoata: "Gravou a ata", desfazer: "Desfez" };

/** Gravação na Gestão: cartão com o que foi feito, o número da mudança e o registro. */
function gestaoCard(step, info) {
  const verb = WROTE[norm(info.rawTool)];
  if (!verb || step.state !== "done" || !step.output) return null;
  const seq = step.output.match(/Mudança nº (\d+)/)?.[1];
  const id = step.output.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/)?.[0] ?? (typeof step.args?.registro === "string" ? step.args.registro : "");
  const collection = String(step.args?.colecao ?? (norm(info.rawTool) === "reuniaoata" ? "reunioes" : ""));
  const title = step.args?.campos?.title ?? step.args?.campos?.Título ?? step.args?.campos?.titulo ?? step.detail;
  const card = element("div", "tool-card");
  const text = element("div", "tool-card-text");
  text.append(element("b", "", `${verb}${collection ? ` em ${collection}` : ""}`), element("span", "", String(title || "").slice(0, 140)));
  if (seq) text.append(element("small", "", `mudança nº ${seq} · dá para desfazer na Linha do tempo`));
  card.append(toolLogo(info), text);
  if (collection && /^[0-9a-f-]{36}$/.test(id)) {
    const open = element("a", "btn", "Abrir");
    open.href = `/c/${encodeURIComponent(collection)}?open=${id}`;
    card.append(open);
  }
  return card;
}

/** Os argumentos da chamada, um por linha (o que o agente pediu à ferramenta). */
function argsList(args) {
  const entries = Object.entries(args ?? {}).filter(([, value]) => value !== "" && value != null);
  if (!entries.length) return null;
  const list = element("dl", "tool-args");
  for (const [key, value] of entries.slice(0, 8)) {
    const shown = typeof value === "string" ? value : JSON.stringify(value);
    list.append(element("dt", "", key), element("dd", "", shown.length > 240 ? `${shown.slice(0, 240)}…` : shown));
  }
  return list;
}

const STATE = { run: "rodando", done: "feito", error: "falhou" };

// -- resumo de um grupo de passos ---------------------------------------------------
// "Executou 3 comandos, leu 2 arquivos e editou app.css": a linha que fica entre dois
// trechos da resposta. Um passo só com descrição do agente usa a descrição.

const KINDS = [
  [/^(bash|powershell|shell|run_command|run_shell_command|execute_command|bashoutput)$/i, "cmd"],
  [/^(killshell)$/i, "stop"],
  [/^(read|read_file|view_file)$/i, "read"],
  [/^(write|edit|multiedit|notebookedit|write_file|write_to_file|edit_file|replace_file_content)$/i, "edit"],
  [/^(glob|list_dir|ls|find_by_name|find)$/i, "list"],
  [/^(grep|search|grep_search|codebase_search)$/i, "search"],
  [/^(webfetch|web_fetch|read_url_content)$/i, "page"],
  [/^(websearch|web_search|search_web)$/i, "web"],
  [/^(task|agent)$/i, "agent"],
  [/^(todowrite|update_steps|task_boundary)$/i, "plan"],
  [/^(toolsearch)$/i, "tools"],
];
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const baseName = (path) => String(path || "").replace(/\\/g, "/").split("/").filter(Boolean).pop() || "";

function phraseFor(kind, items) {
  const n = items.length;
  if (kind === "cmd") return `executou ${plural(n, "comando", "comandos")}`;
  if (kind === "stop") return `parou ${plural(n, "comando", "comandos")}`;
  if (kind === "read") return `leu ${plural(n, "arquivo", "arquivos")}`;
  if (kind === "edit") {
    const names = [...new Set(items.map((s) => baseName(s.args?.file_path ?? s.args?.TargetFile ?? s.detail)).filter(Boolean))];
    if (names.length && names.length <= 2) return `editou ${names.join(" e ")}`;
    return `editou ${plural(names.length || n, "arquivo", "arquivos")}`;
  }
  if (kind === "list") return "listou arquivos";
  if (kind === "search") return n === 1 ? "buscou no código" : `fez ${n} buscas no código`;
  if (kind === "page") return `abriu ${plural(n, "página", "páginas")}`;
  if (kind === "web") return "pesquisou na web";
  if (kind === "agent") return `chamou ${plural(n, "subagente", "subagentes")}`;
  if (kind === "plan") return "atualizou a lista de tarefas";
  if (kind === "tools") return "carregou ferramentas";
  const info = toolInfo(items[0]);
  if (info.kind === "mcp") return `usou ${info.label}${n > 1 ? ` ×${n}` : ""}`;
  return `usou ${info.label}${n > 1 ? ` ×${n}` : ""}`;
}

/** A linha de um grupo de passos seguidos, em português. */
export function groupLabel(steps) {
  const main = steps.filter((s) => !s.sub);
  const shown = main.length ? main : steps;
  if (shown.length === 1 && shown[0].label) return shown[0].label;
  const kinds = new Map();
  for (const step of shown) {
    const info = toolInfo(step);
    const kind = info.kind === "mcp" ? `mcp:${info.key}` : (KINDS.find(([p]) => p.test(step.name))?.[1] ?? `other:${step.name}`);
    kinds.set(kind, [...(kinds.get(kind) ?? []), step]);
  }
  const phrases = [...kinds].map(([kind, items]) => phraseFor(kind, items));
  const head = phrases.slice(0, 3);
  const rest = phrases.length - head.length;
  let text = head.length > 1 && !rest ? `${head.slice(0, -1).join(", ")} e ${head.at(-1)}` : head.join(", ");
  if (rest) text += ` e mais ${plural(rest, "ação", "ações")}`;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Um passo da trilha: ícone, conector e ferramenta, e o detalhe ao abrir. */
export function toolStep(step) {
  const info = toolInfo(step);
  const item = element("li", `work-step ${step.state}${step.sub ? " sub" : ""}`);
  const args = info.kind === "mcp" ? argsList(step.args) : null;
  const card = info.key === "gestao" ? gestaoCard(step, info) : null;
  // Com a descrição do agente ("Confere os arquivos alterados"), ela é a linha e o
  // comando cru só aparece ao abrir.
  const described = Boolean(step.label);
  const opens = Boolean(step.output || args || described);
  const head = element(opens ? "summary" : "div", "work-step-head");
  const name = element("b", "", described ? step.label : info.kind === "mcp" ? info.label : step.name);
  head.append(toolLogo(info), name);
  if (!described && info.kind === "mcp" && info.tool !== "ferramenta") head.append(element("span", "tool-name", info.tool));
  if (!described && !(info.kind === "mcp" && step.detail === info.key)) head.append(element("code", "", step.detail));
  head.append(element("small", `work-state ${step.state}`, STATE[step.state] ?? ""));
  if (opens) {
    const more = element("details");
    more.append(head);
    if (described && step.detail) {
      // O comando com as cores do shell em que rodou (PowerShell ou Bash).
      const command = element("pre", "work-command");
      command.innerHTML = highlight(step.detail, /powershell/i.test(step.name) ? "powershell" : "bash");
      more.append(command);
    }
    if (args) more.append(args);
    if (step.output) more.append(element("pre", "", step.output));
    item.append(more);
  } else item.append(head);
  if (card) item.append(card);
  return item;
}
