// Botão de IA na lista de tarefas: escolhe quem faz (Claude Code, Antigravity ou os dois)
// e a tarefa vira uma sessão do chat; subtarefa vira subsessão da sessão da tarefa mãe.
import { api, element, toast } from "./core.js";
import { closeMenu, placeMenu } from "./database.js";

const menu = document.getElementById("menu");
// As que podem ficar com uma tarefa; as cadastradas em Integrações entram ao carregar.
let AGENTS = [
  ["claude", "Claude Code"],
  ["antigravity", "Antigravity"],
];
let pairs = ["claude", "antigravity"]; // as que trabalham em dupla
const KEY = "task-ai-agents";
let sessions = {}; // tarefa -> { chat, running, agents }
let loading = null;

function chosen() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || "[]").filter((k) => AGENTS.some(([key]) => key === k));
    return saved.length ? saved : ["claude"];
  } catch {
    return ["claude"];
  }
}

async function load() {
  loading ??= api("GET", "/api/ai/tasks/sessions")
    .then((data) => (sessions = data || {}))
    .catch(() => {})
    .finally(() => (loading = null));
  await loading;
  paint();
}

api("GET", "/api/ai/ias")
  .then((list) => {
    const known = AGENTS.map(([key]) => key);
    const more = list.filter((ai) => ai.roles.includes("tarefa") && !known.includes(ai.key));
    AGENTS = [...AGENTS, ...more.map((ai) => [ai.key, ai.label])];
    pairs = list.filter((ai) => ai.roles.includes("dupla")).map((ai) => ai.key);
  })
  .catch(() => {});

// Marca os botões das tarefas que já têm sessão (e as que estão rodando agora).
function paint() {
  let running = false;
  document.querySelectorAll("[data-ai-task]").forEach((button) => {
    const info = sessions[button.dataset.aiTask];
    button.classList.toggle("has-session", Boolean(info));
    button.classList.toggle("running", Boolean(info?.running));
    button.title = info?.running ? "A IA está trabalhando nesta tarefa" : info ? "Delegada à IA: ver a sessão" : "Delegar à IA";
    running ||= Boolean(info?.running);
  });
  clearTimeout(paint.timer);
  if (running) paint.timer = setTimeout(load, 5000); // enquanto roda, confere de novo
}

function explain(button, picked) {
  const kids = Number(button.dataset.aiKids || 0);
  const who = picked.length > 1 ? "Os dois" : AGENTS.find(([key]) => key === picked[0])?.[1];
  if (!picked.length) return "Escolha quem faz.";
  if (button.hasAttribute("data-ai-sub")) return `${who}: abre uma subsessão dentro da sessão da tarefa mãe, com o contexto geral.`;
  if (kids && picked.length > 1) return `Os dois gerenciam tudo: abrem as ${kids} subsessões, escolhem os modelos, conferem e anotam o resultado.`;
  if (kids) return `${who} gerencia a tarefa e abre uma subsessão para cada uma das ${kids} subtarefas.`;
  if (picked.length > 1) return "Os dois dividem a tarefa: um faz, o outro confere.";
  return `${who} abre uma sessão com o contexto da tarefa e anota o resultado nela.`;
}

function open(button) {
  const id = button.dataset.aiTask;
  const info = sessions[id];
  let picked = chosen();
  menu.replaceChildren();
  menu.classList.add("ai-menu");
  menu.append(element("div", "menu-title", "Quem faz esta tarefa"));
  const hint = element("p", "ai-menu-hint");
  const go = element("button", "btn-primary ai-menu-go", info ? "Delegar de novo" : "Delegar");
  go.type = "button";
  const sync = () => {
    hint.textContent = explain(button, picked);
    go.disabled = !picked.length || Boolean(info?.running);
  };
  const items = [];
  AGENTS.forEach(([key, label]) => {
    const item = element("button", "menu-item ai-menu-agent");
    item.type = "button";
    item.setAttribute("role", "menuitemcheckbox");
    const set = () => {
      const on = picked.includes(key);
      item.setAttribute("aria-checked", String(on));
      item.classList.toggle("on", on);
    };
    item.append(element("i", "ai-menu-box"), element("span", "", label));
    item.addEventListener("click", () => {
      if (picked.includes(key)) picked = picked.filter((k) => k !== key);
      else picked = [...(pairs.includes(key) ? picked.filter((k) => pairs.includes(k)).slice(-1) : []), key];
      items.forEach((paintItem) => paintItem());
      sync();
    });
    items.push(set);
    set();
    menu.append(item);
  });
  menu.append(hint);
  if (info) {
    const link = element("a", "menu-item", info.running ? "Ver a sessão trabalhando" : "Abrir a sessão anterior");
    link.href = `/ia#${info.chat}`;
    menu.append(link);
  }
  go.addEventListener("click", async () => {
    go.disabled = true;
    const order = AGENTS.map(([key]) => key).filter((k) => picked.includes(k));
    localStorage.setItem(KEY, JSON.stringify(order));
    try {
      const made = await api("POST", `/api/ai/tasks/${id}/delegate`, { agents: order });
      sessions[id] = { chat: made.chat, running: true, agents: order };
      closeMenu();
      menu.classList.remove("ai-menu");
      toast(made.text);
      paint();
      setTimeout(load, 1500);
    } catch (error) {
      go.disabled = false;
      toast(error.message);
    }
  });
  menu.append(go);
  sync();
  placeMenu(button);
}

document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-ai-task]");
  if (!button) {
    if (!event.target.closest?.("#menu")) menu.classList.remove("ai-menu");
    return;
  }
  event.preventDefault();
  open(button);
});

// A lista é redesenhada a cada mudança: repinta os botões novos.
if (document.querySelector("[data-ai-task]") || document.querySelector(".deadline, [data-database]")) {
  let pending = 0;
  new MutationObserver(() => {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => {
      if (document.querySelector("[data-ai-task]:not([title])")) paint();
    });
  }).observe(document.querySelector("main") || document.body, { childList: true, subtree: true });
  load();
}
