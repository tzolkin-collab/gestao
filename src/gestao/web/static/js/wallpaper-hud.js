// O HUD do workspace (a cena dois do wallpaper): em volta do mapa das notas, o que o
// Atom está fazendo, os agentes em execução, o tamanho do mapa, a nota sob o mouse e o
// relógio. Só mostra; não recebe clique. wallpaper.js chama `draw` a cada quadro com a
// descida da câmera (0 a 1) e uma função que monta os dados; o texto é refeito duas vezes
// por segundo, e só quando mudou.

const root = document.querySelector("[data-hud]");
const part = (name) => root.querySelector(`[data-hud-${name}]`);

const WEEKDAYS = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"];
const MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const STATES = {
  idle: "Em espera",
  listening: "Ouvindo",
  working: "Trabalhando",
  done: "Pronto",
};

let shown = -1;
let drawnAt = 0;
let key = "";

const two = (n) => String(n).padStart(2, "0");

function elapsed(since) {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(since).getTime()) / 1000));
  if (!Number.isFinite(seconds)) return "";
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${two(seconds % 60)} s`;
}

function row(name, detail, time) {
  const li = document.createElement("li");
  const b = document.createElement("b");
  b.textContent = name;
  const span = document.createElement("span");
  span.textContent = detail;
  const i = document.createElement("i");
  i.textContent = time;
  li.append(b, span, i);
  return li;
}

function fill(info) {
  const now = new Date();
  part("clock").textContent = `${two(now.getHours())}:${two(now.getMinutes())}`;
  part("date").textContent = `${WEEKDAYS[now.getDay()]} · ${now.getDate()} ${MONTHS[now.getMonth()]}`;

  root.dataset.state = info.state;
  part("state").textContent = STATES[info.state] || STATES.idle;
  part("agent").textContent = info.state === "idle" ? `Responde: ${info.voiceAgent}` : info.agent || info.voiceAgent;

  part("scope").textContent = info.scope || "Cofre inteiro";
  part("notes").textContent = info.nodes;
  part("links").textContent = info.edges;
  part("groups").textContent = info.groups;

  const agents = info.running.map((r) => row(r.agent, r.activity || "pensando", elapsed(r.since)));
  const list = part("agents");
  list.replaceChildren(...(agents.length ? agents : [row("Nenhum agente", "trabalhando agora", "")]));
  list.classList.toggle("is-empty", !agents.length);
  part("windows").textContent =
    info.apps || info.open ? `${info.apps} fixado${info.apps === 1 ? "" : "s"} · ${info.open ? "1 aberto" : "nenhum aberto"}` : "nenhum na tela";

  const focus = part("focus");
  focus.classList.toggle("is-on", Boolean(info.hover));
  part("focus-title").textContent = info.hover ? info.hover.title : "Passe o mouse numa nota";
  part("focus-meta").textContent = info.hover
    ? [info.hover.group, info.hover.folder].filter(Boolean).join(" · ")
    : "arraste para girar · a roda aproxima · clique abre";
}

export function draw(view, build) {
  if (!root) return;
  const show = Math.max(0, (view - 0.55) / 0.45);
  if (Math.abs(show - shown) > 0.004) {
    shown = show;
    root.style.setProperty("--show", show.toFixed(3));
  }
  const now = performance.now();
  if (show <= 0 || now - drawnAt < 500) return;
  drawnAt = now;
  const info = build();
  const next = JSON.stringify(info) + new Date().getMinutes() + (info.running.length ? Math.floor(now / 1000) : "");
  if (next === key) return;
  key = next;
  fill(info);
}
