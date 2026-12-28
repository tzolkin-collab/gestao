// A tela PC: espelho do computador com toque e teclado, energia e pedidos ao Atom.
// A imagem é buscada uma a uma (a próxima só depois que a anterior chegou), porque pelo
// túnel do celular cada quadro leva o tempo que levar.

import { api, ask, element, toast } from "./core.js";

const mirrors = new Set(); // os espelhos montados (a página PC, a aba PC de uma conversa)
const seen = new Set();
let reveal = () => {};
let lastAgent = 0;
let chatOf = () => "";

// A conversa aberta: o que o dono faz pela aba PC fica anotado nela.
export function setPcChat(get) {
  chatOf = get;
}

export function onAgentReveal(show) {
  reveal = show;
}

// A ferramenta de computador que um passo do agente usa ("computador clicar"), ou "".
export function pcTool(step) {
  const args = step?.args ?? {};
  const names = [step?.name, args.ToolName, args.tool_name, args.toolName, args.tool];
  const found = names.map((n) => String(n ?? "").match(/computador_[a-z_]+/)).find(Boolean);
  return found ? found[0].replace(/_/g, " ") : "";
}

// Um passo do agente chegou na tela. Se ele mexe no PC, a aba PC aparece (uma vez por
// leva de ações, sem puxar a aba a cada clique) e o espelho se atualiza logo.
export function agentTouched(step, now = Date.now()) {
  const tool = pcTool(step);
  if (!tool || seen.has(step.id)) return false;
  seen.add(step.id);
  const fresh = now - lastAgent > 60000;
  lastAgent = now;
  if (fresh) reveal();
  for (const mirror of mirrors) mirror.agent(tool);
  return fresh;
}

// A proporção do toque dentro da imagem (0 a 1), que é o que o servidor recebe.
export function fraction(rect, x, y) {
  const fx = (x - rect.left) / rect.width;
  const fy = (y - rect.top) / rect.height;
  return fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1 ? { x: fx, y: fy } : null;
}

// A largura pedida ao servidor: a da imagem na tela vezes a densidade e o zoom, sem
// passar do teto.
export function widthFor(css, ratio, scale = 1) {
  const want = css * Math.min(ratio || 1, 2) * Math.max(1, scale);
  return [640, 960, 1280, 1568].find((w) => w >= want) || 1568;
}

// Zoom em torno de um ponto (ox, oy, medidos a partir do canto da imagem sem zoom): o que
// está debaixo dos dedos continua debaixo deles. Devolve o novo { scale, tx, ty }.
export function zoomAt(view, ox, oy, scale) {
  const next = Math.min(5, Math.max(1, scale));
  const k = next / view.scale;
  return { scale: next, tx: ox - (ox - view.tx) * k, ty: oy - (oy - view.ty) * k };
}

// O arrasto não deixa a imagem ampliada sair de vista: no máximo encosta nas bordas.
export function clampPan(view, width, height) {
  const fit = (value, size) => Math.min(0, Math.max(-size * (view.scale - 1), value));
  return view.scale <= 1 ? { tx: 0, ty: 0 } : { tx: fit(view.tx, width), ty: fit(view.ty, height) };
}

// Atraso de um quadro: quanto ele demorou a mais que o mais rápido já visto. Os relógios
// do PC e do aparelho não batem, então só a diferença entre quadros diz alguma coisa.
export function lagOf(state, sentMs, nowMs) {
  const offset = nowMs - sentMs;
  state.best = Math.min(state.best ?? offset, offset);
  return offset - state.best;
}

export function clock(iso) {
  const [date = "", time = ""] = String(iso).split("T");
  const [, month, day] = date.split("-");
  return day && time ? `${day}/${month} ${time.slice(0, 5)}` : "";
}

export function mountPc(root, { chat = chatOf } = {}) {
  if (!root || root.dataset.pcMounted) return;
  root.dataset.pcMounted = "1";
  const q = (name) => root.querySelector(`[data-pc-${name}]`);
  const img = q("img"), stage = q("stage"), note = q("note"), state = q("state");
  const view = { screen: 0, tap: "esquerdo", paused: false, last: null, timer: 0, on: false, scale: 1, tx: 0, ty: 0, moved: false, asked: "", rate: 8, late: 0, seen: [], lag: {} };

  function say(text, bad = false) {
    state.textContent = text;
    state.dataset.kind = bad ? "bad" : "";
  }

  let live = null; // o fluxo aberto (AbortController)

  function stop() {
    live?.abort();
    live = null;
    clearTimeout(view.timer);
  }

  // Um quadro (ou sinal de vida) que chegou pelo fluxo.
  function show(data) {
    if (data.erro) return say(data.erro, true);
    if (data.fim) return;
    if (data.imagem) {
      img.src = `data:${data.tipo};base64,${data.imagem}`;
      stage.classList.add("has-img");
      const now = Date.now();
      view.seen = [...view.seen.filter((at) => now - at < 2000), now];
      // Chegando com mais de 1,2 s de atraso três vezes seguidas, a conexão não dá conta:
      // reabre pedindo metade dos quadros, em vez de mostrar o passado.
      view.late = lagOf(view.lag, data.ms, now) > 1200 ? view.late + 1 : 0;
      if (view.late >= 3 && view.rate > 1) {
        view.rate = Math.max(1, Math.floor(view.rate / 2));
        view.late = 0;
        view.lag = {};
        view.asked = "";
        setTimeout(frame, 0);
      }
    }
    screens(data.tela, data.telas);
    const rate = Math.round(view.seen.filter((at) => Date.now() - at < 2000).length / 2);
    say(data.travado ? "PC travado: a imagem é a tela de bloqueio e o toque não passa." : rate ? `Ao vivo · ${rate} por segundo` : "Ao vivo · tela parada", data.travado);
  }

  // Mantém o fluxo certo aberto: abre, troca quando muda a tela ou o tamanho pedido, e
  // fecha quando o espelho está pausado ou fora de vista.
  async function frame() {
    clearTimeout(view.timer);
    if (!view.on || view.paused || document.hidden) return stop();
    if (!stage.offsetParent) {
      stop();
      view.timer = setTimeout(frame, 1500); // aba escondida: espera aparecer
      return;
    }
    const width = widthFor(img.offsetWidth || stage.clientWidth, window.devicePixelRatio, view.scale);
    const ask = `largura=${width}${view.screen ? `&tela=${view.screen}` : ""}&qps=${view.rate}`;
    if (live && ask === view.asked) return;
    stop();
    view.asked = ask;
    const mine = (live = new AbortController());
    try {
      const response = await fetch(`/api/pc/fluxo?${ask}`, { cache: "no-store", signal: mine.signal });
      if (!response.ok || !response.body) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || `Erro ${response.status}`);
      }
      const reader = response.body.getReader(), text = new TextDecoder();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        rest += text.decode(value, { stream: true });
        for (let cut = rest.indexOf("\n"); cut >= 0; cut = rest.indexOf("\n")) {
          const line = rest.slice(0, cut);
          rest = rest.slice(cut + 1);
          if (line) show(JSON.parse(line));
        }
        if (!stage.offsetParent) break; // a aba saiu de vista
      }
    } catch (error) {
      if (mine.signal.aborted) return;
      say(error.message || "Sem resposta do PC.", true);
    }
    if (live !== mine) return;
    stop(); // o fluxo acabou (o PC fecha a cada 90 s) ou caiu: abre outro
    view.asked = "";
    view.timer = setTimeout(frame, 500);
  }

  // -- zoom e arrasto ---------------------------------------------------------------------

  function place() {
    Object.assign(view, clampPan(view, img.offsetWidth, img.offsetHeight));
    img.style.transform = view.scale > 1 ? `translate(${view.tx}px, ${view.ty}px) scale(${view.scale})` : "";
    stage.classList.toggle("zoom", view.scale > 1);
    const button = q("zoom");
    button.textContent = view.scale > 1 ? `${view.scale.toFixed(1).replace(".0", "")}×` : "Ampliar";
    button.setAttribute("aria-pressed", String(view.scale > 1));
  }

  function zoomTo(scale, x, y) {
    const box = img.getBoundingClientRect();
    // O canto da imagem sem zoom, na tela: o da imagem ampliada menos o deslocamento dela.
    const ox = (x ?? box.left + box.width / 2) - (box.left - view.tx);
    const oy = (y ?? box.top + box.height / 2) - (box.top - view.ty);
    Object.assign(view, zoomAt(view, ox, oy, scale));
    place();
  }

  const touches = new Map();
  let pinch = null, drag = null, hold = 0;

  stage.addEventListener("pointerdown", (event) => {
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    view.moved = false;
    clearTimeout(hold);
    if (touches.size === 2) {
      const [a, b] = [...touches.values()];
      pinch = { gap: Math.hypot(a.x - b.x, a.y - b.y) || 1, scale: view.scale };
      view.moved = true; // dois dedos nunca são um clique
    } else if (touches.size === 1) {
      drag = { x: event.clientX, y: event.clientY, tx: view.tx, ty: view.ty };
      // Dedo parado: clique direito, como o toque longo do celular.
      if (event.pointerType !== "mouse") {
        hold = setTimeout(() => {
          if (view.moved || touches.size !== 1) return;
          view.moved = true;
          navigator.vibrate?.(15);
          send(drag.x, drag.y, "direito");
        }, 550);
      }
    }
  });
  stage.addEventListener("pointermove", (event) => {
    if (!touches.has(event.pointerId)) return;
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch && touches.size === 2) {
      const [a, b] = [...touches.values()];
      zoomTo(pinch.scale * (Math.hypot(a.x - b.x, a.y - b.y) / pinch.gap), (a.x + b.x) / 2, (a.y + b.y) / 2);
    } else if (drag && touches.size === 1) {
      const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
      if (Math.hypot(dx, dy) > 8) {
        view.moved = true;
        clearTimeout(hold);
      }
      if (view.scale > 1 && view.moved) {
        view.tx = drag.tx + dx;
        view.ty = drag.ty + dy;
        place();
      }
    }
  });
  const lift = (event) => {
    touches.delete(event.pointerId);
    clearTimeout(hold);
    if (pinch && touches.size < 2) {
      pinch = null;
      frame(); // ampliou: pede a imagem mais nítida
    }
    if (!touches.size) drag = null;
  };
  stage.addEventListener("pointerup", lift);
  stage.addEventListener("pointercancel", lift);
  stage.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return; // Ctrl + roda (ou pinça no touchpad) amplia; a roda sozinha rola a página
    event.preventDefault();
    zoomTo(view.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15), event.clientX, event.clientY);
  }, { passive: false });

  function screens(current, total) {
    const box = q("screens");
    if (!total || total < 2) return box.replaceChildren();
    if (box.children.length !== total) {
      box.replaceChildren(...Array.from({ length: total }, (_, i) => {
        const button = element("button", "", `Tela ${i + 1}`);
        button.type = "button";
        button.dataset.screen = String(i + 1);
        return button;
      }));
    }
    for (const button of box.children) button.setAttribute("aria-pressed", String(Number(button.dataset.screen) === current));
    if (!view.screen) view.screen = current;
  }

  async function act(path, body, done) {
    try {
      const answer = await api("POST", `/api/pc/${path}`, { ...body, chat: chat() });
      note.textContent = done + (answer.janela ? ` · ${answer.janela}` : "");
      clearTimeout(view.timer);
      view.timer = setTimeout(frame, 250); // mostra logo o efeito
      log();
    } catch {
      /* o aviso já apareceu */
    }
  }

  // Um toque num ponto da tela (x e y da janela do navegador): vira clique no PC.
  function send(x, y, kind) {
    const spot = fraction(img.getBoundingClientRect(), x, y);
    if (!spot) return;
    view.last = spot;
    const ping = q("ping"), box = stage.getBoundingClientRect();
    ping.hidden = false;
    ping.style.left = `${x - box.left}px`;
    ping.style.top = `${y - box.top}px`;
    ping.classList.add("on");
    requestAnimationFrame(() => requestAnimationFrame(() => ping.classList.remove("on")));
    const body = { tela: view.screen, ...spot };
    if (kind === "direito") body.botao = "direito";
    if (kind === "duplo") body.duplo = true;
    act("toque", body, kind === "duplo" ? "Clique duplo" : kind === "direito" ? "Clique direito" : "Clique");
  }

  img.addEventListener("click", (event) => {
    if (view.moved) return; // foi arrasto, pinça ou toque longo
    send(event.clientX, event.clientY, view.tap);
  });
  img.addEventListener("contextmenu", (event) => event.preventDefault());

  root.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const data = button.dataset;
    if (data.screen) {
      view.screen = Number(data.screen);
      frame();
    } else if (data.pcTap) {
      view.tap = data.pcTap;
      for (const other of root.querySelectorAll("[data-pc-tap]")) other.setAttribute("aria-pressed", String(other === button));
    } else if ("pcZoom" in data) {
      zoomTo(view.scale >= 3 ? 1 : view.scale >= 2 ? 3 : 2); // 1× → 2× → 3× → 1×
      frame();
    } else if ("pcFull" in data) {
      const full = q("on").classList.toggle("full");
      document.documentElement.classList.toggle("pc-full", full);
      button.textContent = full ? "Sair" : "Tela cheia";
      button.setAttribute("aria-pressed", String(full));
      zoomTo(1);
      frame();
    } else if ("pcPause" in data) {
      view.paused = !view.paused;
      button.setAttribute("aria-pressed", String(view.paused));
      button.textContent = view.paused ? "Retomar" : "Pausar";
      if (view.paused) say("Pausado.");
      frame();
    } else if (data.pcKey) {
      act("tecla", { tecla: data.pcKey }, `Tecla ${button.textContent.trim()}`);
    } else if (data.pcWheel) {
      act("rolar", { tela: view.screen, quanto: Number(data.pcWheel), ...(view.last || { x: 0.5, y: 0.5 }) }, "Rolagem");
    } else if (data.pcPower) {
      power(data.pcPower, data.ask);
    }
  });

  async function power(action, question) {
    if (question && !(await ask(question))) return;
    try {
      const answer = await api("POST", "/api/pc/energia", { acao: action });
      toast(answer.fala);
      log();
    } catch {
      /* o aviso já apareceu */
    }
  }

  q("type").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = event.target.elements.texto;
    if (!input.value) return;
    act("texto", { texto: input.value }, "Digitado");
    input.value = "";
  });

  async function log() {
    const status = await api("GET", "/api/pc/status").catch(() => null);
    if (!status) return null;
    q("log")?.replaceChildren(...status.acoes.map((row) => {
      const li = element("li");
      li.append(element("time", "", clock(row.quando)), element("span", "", row.quem), element("span", "", row.o_que));
      return li;
    }));
    return status;
  }

  // -- Atom -----------------------------------------------------------------------------

  const talk = q("talk");
  let talkChat = "", waiting = 0;

  async function atom() {
    if (!talk) return;
    const found = await fetch("/api/pc/atom").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (!found) return;
    talkChat = found.chat;
    const link = q("chat");
    link.hidden = !talkChat;
    if (talkChat) link.href = `/ia#${talkChat}`;
    const rows = found.mensagens.map((m) => {
      const li = element("li", "", m.texto);
      li.dataset.from = m.de;
      return li;
    });
    if (found.ocupado) rows.push(element("li", "busy", "Trabalhando…"));
    talk.replaceChildren(...rows);
    clearTimeout(waiting);
    if (found.ocupado && !document.hidden) waiting = setTimeout(atom, 2500);
  }

  q("ask")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const box = event.target.elements.texto;
    const text = box.value.trim();
    if (!text) return;
    try {
      const where = await api("POST", "/api/pc/atom");
      await api("POST", `/api/ai/chats/${where.chat}/messages`, { text, stream: false });
      box.value = "";
      await atom();
      clearTimeout(waiting);
      waiting = setTimeout(atom, 2000);
    } catch {
      /* o aviso já apareceu */
    }
  });
  q("ask")?.elements.texto.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      q("ask").requestSubmit();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    frame();
    atom();
  });

  log().then((status) => {
    view.on = Boolean(status && status.ligado && status.suportado);
    for (const box of root.querySelectorAll("[data-pc-on]")) box.hidden = !view.on;
    q("off").hidden = view.on;
    if (!status) say("Sem resposta do PC.", true);
    else if (!view.on) say(status.suportado ? "Controle desligado" : "Só funciona no Windows", true);
    frame();
  });
  atom();
  mirrors.add({
    agent(tool) {
      note.textContent = `Agente: ${tool}`;
      clearTimeout(view.timer);
      view.timer = setTimeout(frame, 400);
    },
  });
}

if (typeof document !== "undefined") mountPc(document.querySelector("[data-pc]"));
