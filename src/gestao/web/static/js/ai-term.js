// O terminal da bancada: um shell de verdade (PowerShell ou cmd) vivo no servidor, dentro
// de um pseudo-terminal. O que se digita vai para ele tecla por tecla, e a tela é um
// emulador (xterm.js, em static/vendor/xterm, licença MIT): programa que pergunta, pede
// código ou desenha a tela inteira funciona como numa janela do Windows Terminal.

import { element } from "./core.js";

const q = (selector) => document.querySelector(selector);
const BASE = "/api/ai/work/terminal/sessoes";
const KEY = "ai-term-session"; // a sessão desta janela: recarregar a tela volta para ela
const FONT = '"Cascadia Code", "Cascadia Mono", Consolas, ui-monospace, monospace';

let term = null;
let fit = null;
let booting = null;
let session = null; // { id, shell, cwd }
let at = 0; // até onde da saída esta tela já recebeu
let follower = null;
let pending = "";
let sending = false;
let tail = ""; // o fim da saída, em texto puro, para achar endereços locais
let typed = false; // houve Enter desde a última vez que a saída sossegou
let idleTimer = 0;
let hooks = {};

export const setTerminalHooks = (next) => (hooks = next);
const shellChoice = () => (q("[data-term-shell]")?.value === "cmd" ? "cmd" : "powershell");

async function post(path, body) {
  const response = await fetch(`${BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail ?? `Erro ${response.status}`);
  return response.json();
}

// As cores saem dos tokens do app; a paleta ANSI muda com o fundo, para o amarelo e o
// branco dos programas continuarem legíveis no tema claro.
function theme() {
  const css = getComputedStyle(document.documentElement);
  const pick = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const dark = document.documentElement.dataset.theme === "dark";
  const base = { background: pick("--bg", dark ? "#17171a" : "#ffffff"), foreground: pick("--text", dark ? "#ececf0" : "#1f2328"), cursor: pick("--text", "#888"), cursorAccent: pick("--bg", "#fff") };
  const selection = dark ? "#3a4a66" : "#c9dcf7";
  const ansi = dark
    ? { black: "#3b3f46", red: "#ff7b72", green: "#56d364", yellow: "#e3b341", blue: "#79c0ff", magenta: "#d2a8ff", cyan: "#56d4dd", white: "#c9d1d9", brightBlack: "#8b949e", brightRed: "#ffa198", brightGreen: "#7ee787", brightYellow: "#f2cc60", brightBlue: "#a5d6ff", brightMagenta: "#e2c5ff", brightCyan: "#b3f0ff", brightWhite: "#ffffff" }
    : { black: "#1f2328", red: "#cf222e", green: "#116329", yellow: "#7d4e00", blue: "#0969da", magenta: "#8250df", cyan: "#1b7c83", white: "#6e7781", brightBlack: "#57606a", brightRed: "#a40e26", brightGreen: "#1a7f37", brightYellow: "#633c01", brightBlue: "#218bff", brightMagenta: "#a475f9", brightCyan: "#3192aa", brightWhite: "#8c959f" };
  return { ...base, selectionBackground: selection, ...ansi };
}

function boot() {
  booting ??= (async () => {
    if (!q("link[data-xterm]")) {
      const sheet = element("link");
      sheet.rel = "stylesheet";
      sheet.href = "/static/vendor/xterm/xterm.css";
      sheet.dataset.xterm = "";
      document.head.append(sheet);
    }
    const [{ Terminal }, { FitAddon }] = await Promise.all([import("/static/vendor/xterm/xterm.mjs"), import("/static/vendor/xterm/addon-fit.mjs")]);
    term = new Terminal({ cursorBlink: true, fontFamily: FONT, fontSize: 13, lineHeight: 1.25, scrollback: 8000, theme: theme() });
    fit = new FitAddon();
    term.loadAddon(fit);
    const screen = q("[data-term-screen]");
    term.open(screen);
    term.onData(type);
    term.onResize(({ cols, rows }) => session && post(`/${session.id}/tamanho`, { cols, rows }).catch(() => {}));
    // Ctrl+C com texto selecionado copia; sem seleção, interrompe o programa, como num
    // terminal. Ctrl+V cola pelo próprio navegador.
    term.attachCustomKeyEventHandler((event) => {
      if (event.type !== "keydown" || !(event.ctrlKey || event.metaKey)) return true;
      const key = event.key.toLowerCase();
      if (key === "c" && term.hasSelection()) {
        navigator.clipboard.writeText(term.getSelection()).catch(() => {});
        term.clearSelection();
        return false;
      }
      return key !== "v";
    });
    new ResizeObserver(refit).observe(screen);
    new MutationObserver(() => (term.options.theme = theme())).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  })();
  return booting;
}

function refit() {
  const screen = q("[data-term-screen]");
  if (!term || !screen || !screen.offsetWidth || !screen.offsetHeight) return; // aba escondida
  try {
    fit.fit();
  } catch {
    /* ainda sem medida */
  }
}

// As teclas vão em ordem: um envio de cada vez, juntando o que chegou no meio.
async function type(data) {
  if (!session) {
    if (data === "\r") start(hooks.folder?.() ?? "");
    return;
  }
  if (data.includes("\r")) typed = true;
  pending += data;
  if (sending) return;
  sending = true;
  try {
    while (pending && session) {
      const chunk = pending;
      pending = "";
      await post(`/${session.id}/entrada`, { data: chunk });
    }
  } catch {
    pending = "";
  } finally {
    sending = false;
  }
}

function showState() {
  const chip = q("[data-term-cwd]");
  if (!chip) return;
  const folder = session?.cwd ?? "";
  chip.textContent = folder ? folder.replace(/[\\/]+$/, "").split(/[\\/]/).pop() : "sem terminal";
  const now = hooks.folder?.() ?? "";
  const moved = Boolean(session && now && now.replace(/[\\/]+$/, "").toLowerCase() !== folder.replace(/[\\/]+$/, "").toLowerCase());
  chip.classList.toggle("stale", moved);
  chip.title = moved ? `Aberto em ${folder}. A sessão agora está em ${now}: use Reabrir para ir para lá.` : folder ? `Aberto em ${folder}` : "";
}

function offerLinks() {
  const box = q("[data-term-links]");
  if (!box) return;
  const found = [...new Set(tail.match(/https?:\/\/(?:localhost|127\.0\.0\.1)(?::\d+)?[^\s"')]*/g) ?? [])].slice(-3);
  box.hidden = !found.length;
  box.replaceChildren(
    ...found.map((url) => {
      const b = element("button", "text-btn", `Abrir ${url.replace(/^https?:\/\//, "")} no Navegador`);
      b.type = "button";
      b.dataset.webGo = url;
      return b;
    }),
  );
}

function received(text) {
  term.write(text);
  // eslint-disable-next-line no-control-regex
  tail = (tail + text.replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]/g, "")).slice(-4000);
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => {
    offerLinks();
    if (typed) hooks.changed?.(); // um comando rodou: a aba Alterações pode ter mudado
    typed = false;
  }, 1200);
}

function ended(code) {
  session = null;
  sessionStorage.removeItem(KEY);
  showState();
  const why = code ? ` (código ${code})` : "";
  term.write(`\r\n\x1b[2m[terminal encerrado${why}. Enter abre outro.]\x1b[0m\r\n`);
}

async function follow(mine) {
  follower?.abort();
  const control = (follower = new AbortController());
  try {
    const response = await fetch(`${BASE}/${mine.id}/saida?desde=${at}`, { signal: control.signal });
    if (!response.ok) return ended(0);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      rest += decoder.decode(value, { stream: true });
      const lines = rest.split("\n");
      rest = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const piece = JSON.parse(line);
        if ("exit" in piece) return session?.id === mine.id && ended(piece.exit);
        at = piece.at;
        received(piece.d);
      }
    }
  } catch {
    if (control.signal.aborted) return;
  }
  if (control.signal.aborted || session?.id !== mine.id) return;
  // A leitura caiu sem o shell avisar que saiu: o app pode ter reiniciado.
  const state = await fetch(`${BASE}/${mine.id}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (session?.id !== mine.id) return;
  if (state?.alive) setTimeout(() => session?.id === mine.id && follow(mine), 800);
  else ended(0);
}

async function start(folder) {
  await boot();
  refit();
  try {
    session = await post("", { cwd: folder, shell: shellChoice(), cols: term.cols, rows: term.rows });
  } catch (error) {
    term.write(`\r\n\x1b[31m[${error.message}]\x1b[0m\r\n`);
    return;
  }
  sessionStorage.setItem(KEY, session.id);
  at = 0;
  tail = "";
  term.reset();
  showState();
  follow(session);
  term.focus();
}

// A aba apareceu: abre o shell na pasta da sessão, ou volta para o que já estava aberto.
export async function showTerminal(folder) {
  await boot();
  refit();
  if (session) {
    showState();
    return term.focus();
  }
  const kept = sessionStorage.getItem(KEY);
  const state = kept ? await fetch(`${BASE}/${kept}`).then((r) => (r.ok ? r.json() : null)).catch(() => null) : null;
  if (!state?.alive) return start(folder);
  session = state;
  at = 0;
  term.reset();
  showState();
  follow(session);
  post(`/${session.id}/tamanho`, { cols: term.cols, rows: term.rows }).catch(() => {});
  term.focus();
}

export async function restartTerminal(folder) {
  const old = session;
  session = null;
  follower?.abort();
  if (old) await post(`/${old.id}/fechar`).catch(() => {});
  return start(folder);
}

export function clearTerminal() {
  term?.clear();
  term?.focus();
}
