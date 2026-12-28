// Widget Hoje: agenda, tarefas e próximos dias; concluir e criar tarefa sem abrir o app.
// Roda numa janela solta (desktop_shell.py); no navegador comum funciona igual, só que
// os links abrem na própria aba e o fundo fica sólido.

const INTERVAL = 3000;
const MINUTE = 60000;
const list = document.querySelector("[data-widget-list]");
const form = document.querySelector("[data-add-task]");
const glass = document.querySelector("[data-glass]");
const today = document.querySelector("[data-today]")?.dataset.today;
const day = new Date().toDateString();
let seen = null;
let busy = false;

async function redraw() {
  const response = await fetch("/widgets/hoje?parte=lista", { cache: "no-store" });
  if (response.ok) list.innerHTML = await response.text();
}

async function check() {
  if (new Date().toDateString() !== day) return location.reload(); // virou o dia
  if (busy) return;
  let now;
  try {
    const response = await fetch("/api/version", { cache: "no-store" });
    if (!response.ok) return;
    now = (await response.json()).data;
  } catch {
    return; // servidor reiniciando; a próxima checagem resolve
  }
  if (seen !== null && now !== seen) await redraw();
  seen = now;
}

async function finish(button) {
  const id = button.dataset.done;
  const row = button.closest("li");
  busy = true;
  button.setAttribute("aria-pressed", "true");
  try {
    const response = await fetch(`/api/c/tarefas/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "concluida" }),
    });
    if (!response.ok) throw new Error(String(response.status));
    row.dataset.leaving = "";
    await new Promise((done) => setTimeout(done, 350));
    await redraw();
  } catch {
    button.removeAttribute("aria-pressed");
  } finally {
    busy = false;
  }
}

async function create(event) {
  event.preventDefault();
  const input = form.elements.title;
  const title = input.value.trim();
  if (!title || form.dataset.busy !== undefined) return;
  form.dataset.busy = "";
  try {
    const response = await fetch("/api/c/tarefas", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title, due_on: today }),
    });
    if (!response.ok) throw new Error(String(response.status));
    input.value = "";
    await redraw();
  } catch {
    input.select(); // fica o texto para tentar de novo
  } finally {
    delete form.dataset.busy;
  }
}

function openInApp(event, path) {
  const api = window.pywebview?.api;
  if (!api?.abrir_no_app) return; // navegador comum: o link segue normal
  event.preventDefault();
  api.abrir_no_app(path);
}

// Vidro: o wallpaper de cada monitor, desfocado, no lugar em que está atrás da janela.
// Os monitores vêm em pixels físicos; a posição da janela (screenX), em pixels da página.
let walls = [];
let backdrop = "";
let placed = "";

async function loadBackdrop() {
  let data;
  try {
    const response = await fetch("/widgets/fundo", { cache: "no-store" });
    if (!response.ok) return;
    data = await response.json();
  } catch {
    return;
  }
  const key = JSON.stringify(data);
  if (key === backdrop) return;
  backdrop = key;
  for (const wall of walls) wall.el.remove();
  walls = [];
  const ratio = window.devicePixelRatio || 1;
  for (const monitor of data.monitors) {
    const el = document.createElement("div");
    el.className = "glass-wall";
    el.style.width = `${monitor.width / ratio}px`;
    el.style.height = `${monitor.height / ratio}px`;
    el.style.backgroundImage = `url("${monitor.image}")`;
    el.style.backgroundSize = data.fit;
    glass.append(el);
    walls.push({ el, left: monitor.left / ratio, top: monitor.top / ratio });
  }
  if (walls.length) glass.dataset.ready = "";
  else delete glass.dataset.ready;
  placed = "";
  place();
}

function place() {
  const where = `${window.screenX},${window.screenY}`;
  if (where === placed) return;
  placed = where;
  for (const wall of walls) {
    wall.el.style.transform = `translate(${wall.left - window.screenX}px, ${wall.top - window.screenY}px)`;
  }
}

// Arrastando: acompanha quadro a quadro; parado, uma olhada de vez em quando basta.
let dragging = false;
function follow() {
  place();
  if (dragging) requestAnimationFrame(follow);
}
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".pywebview-drag-region")) return;
  dragging = true;
  requestAnimationFrame(follow);
});
window.addEventListener("pointerup", () => {
  dragging = false;
  place();
});

document.addEventListener("click", (event) => {
  const done = event.target.closest("[data-done]");
  if (done) return void finish(done);
  const open = event.target.closest("[data-open-app]");
  if (open) openInApp(event, open.dataset.openApp);
});
form.addEventListener("submit", create);

// O tema muda no app: o widget acompanha (mesmo endereço, mesmo localStorage).
window.addEventListener("storage", (event) => {
  if (event.key === "theme" && event.newValue) document.documentElement.dataset.theme = event.newValue;
});

setInterval(check, INTERVAL);
setInterval(place, 400);
setInterval(() => {
  loadBackdrop(); // o slideshow do Windows troca a imagem
  if (!busy) redraw(); // a agenda marca o que já passou e o que está acontecendo
}, MINUTE);
window.addEventListener("focus", check);
window.addEventListener("resize", place);
loadBackdrop();
check();
