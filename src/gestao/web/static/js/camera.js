// O modo câmera: a webcam ocupa a janela e os quadros do Atom ficam por cima dela, em
// janelas de vidro que se movem com as mãos. É a mesma mesa do wallpaper (os quadros abertos
// e os fixados, /api/atom/sessao), mostrada sobre a sua imagem: compartilhe esta janela
// numa chamada, ou capture-a como câmera virtual, e o que o Atom desenha aparece no vídeo.
//
// Gestos (camera-hands.js): apontar é o cursor, e o clique é manter o dedo apontado no
// mesmo lugar por 2 segundos (o anel em volta do cursor enche); o toque do dedo no ar
// também clica; pinça
// aperta e segura (arrasta e gira dentro do quadro); punho fechado agarra a janela e a leva
// pelo espaço (perto e longe da câmera é o fundo, girar o pulso inclina); dois punhos mudam
// o tamanho e viram a janela de lado; soltar com força joga fora. O mouse faz o mesmo pela
// barra (Alt inclina, a roda é o fundo, dois cliques endireitam), pelo canto e pelo ×.
import { BONES, Hands, setAspect } from "./camera-hands.js";
import "./quadro-video.js";

const $ = (name) => document.querySelector(`[data-${name}]`);
const video = $("video");
const overlay = $("overlay");
const layer = $("windows");
const statusText = $("status");
const statusDot = $("dot");
const notice = $("notice");
const caption = $("caption");
const template = $("window-template");
const ink = overlay.getContext("2d");

const post = (path, payload = {}) =>
  fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) }).catch(() => {});

// -- as janelas -----------------------------------------------------------------------------
// Cada janela tem um lugar na tela (`box`, em frações) e uma pose no espaço (`tilt`: fundo
// em px e três giros em graus). O que aparece (`shown`) corre atrás disso a cada quadro, só
// com `transform`: mover não refaz o layout da página do quadro, e o rastreador das mãos
// pode ler mais devagar que a tela sem a janela andar aos trancos.
const wins = new Map();
const dismissed = new Set(); // apps fixados que ele jogou fora só aqui
const FULL_WIDTH = 960; // abaixo disso a página do quadro encolhe inteira, como miniatura
const DEPTH = 1100; // a distância do olho, em px: dá a perspectiva
const NEAR = 1.9; // o quanto uma janela pode crescer ao vir para perto
const FAR = 0.38; // e encolher ao ir para o fundo
let top = 10;
let openKey = "";

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const zoomOf = (z) => DEPTH / (DEPTH - z);
const depthOf = (zoom) => DEPTH - DEPTH / clamp(zoom, FAR, NEAR);

// Onde uma janela nova nasce: dos lados, para o rosto ficar livre no meio.
function slot(index) {
  const right = index % 2 === 1;
  const row = Math.floor(index / 2);
  return { x: (right ? 0.655 : 0.015) + row * 0.02, y: 0.09 + row * 0.07, w: 0.33, h: 0.66 };
}

// O tamanho: só muda ao redimensionar (é o único ponto que mexe no layout).
function layout(win) {
  const [w, h] = [win.box.w * innerWidth, win.box.h * innerHeight];
  Object.assign(win.el.style, { width: `${w}px`, height: `${h}px` });
  const [vw, vh] = [win.view.clientWidth, win.view.clientHeight];
  win.scale = Math.min(1, vw / FULL_WIDTH) || 1;
  Object.assign(win.frame.style, { width: `${vw / win.scale}px`, height: `${vh / win.scale}px`, transform: win.scale < 1 ? `scale(${win.scale})` : "" });
  Object.assign(win, { w, h, viewX: win.view.offsetLeft, viewY: win.view.offsetTop, viewW: vw, viewH: vh, moved: true });
}

const n = (value) => value.toFixed(3);
function transformOf(win, p) {
  const [cx, cy] = [innerWidth / 2, innerHeight / 2];
  return (
    `translate(${n(cx)}px,${n(cy)}px) perspective(${DEPTH}px) translate(${n(-cx)}px,${n(-cy)}px) ` +
    `translate3d(${n(p.x * innerWidth)}px,${n(p.y * innerHeight)}px,${n(p.z)}px) ` +
    `translate(${n(win.w / 2)}px,${n(win.h / 2)}px) rotateY(${n(p.ry)}deg) rotateX(${n(p.rx)}deg) rotateZ(${n(p.rz)}deg) ` +
    `translate(${n(-win.w / 2)}px,${n(-win.h / 2)}px)`
  );
}
const goal = (win) => ({ x: win.box.x, y: win.box.y, ...win.tilt });

// Onde um ponto da janela (u, v em px dela) cai na tela, numa pose.
function project(matrix, u, v) {
  const p = matrix.transformPoint({ x: u, y: v, z: 0, w: 1 });
  return [p.x / p.w, p.y / p.w];
}

// O contrário: que ponto da janela está debaixo de um ponto da tela (a janela pode estar
// inclinada e no fundo, então é conta de perspectiva, não de retângulo).
function local(win, sx, sy) {
  const m = win.matrix;
  if (!m) return null;
  const [a, b, c] = [m.m11 - sx * m.m14, m.m21 - sx * m.m24, sx * m.m44 - m.m41];
  const [d, e, f] = [m.m12 - sy * m.m14, m.m22 - sy * m.m24, sy * m.m44 - m.m42];
  const det = a * e - b * d;
  if (Math.abs(det) < 1e-9) return null;
  return [(c * e - b * f) / det, (a * f - c * d) / det];
}

// Ajusta o lugar da janela para o ponto (u, v) dela ficar debaixo de (sx, sy) na tela, na
// pose que ela vai ter. É o que mantém a janela presa na mão enquanto vai ao fundo ou gira.
function pin(win, u, v, sx, sy) {
  for (let i = 0; i < 2; i++) {
    const [px, py] = project(new DOMMatrix(transformOf(win, goal(win))), u, v);
    const zoom = zoomOf(win.tilt.z);
    win.box.x += (sx - px) / innerWidth / zoom;
    win.box.y += (sy - py) / innerHeight / zoom;
  }
}

// Um passo da animação: o que aparece chega perto do que foi pedido.
const POSE = ["x", "y", "z", "rx", "ry", "rz"];
function settle(win, dt) {
  const want = goal(win);
  const ease = win.snap ? 1 : 1 - Math.exp(-dt * 20);
  let moved = win.moved || win.snap;
  for (const key of POSE) {
    const gap = want[key] - win.shown[key];
    if (Math.abs(gap) < (key === "x" || key === "y" ? 0.0002 : 0.02)) {
      if (gap) [win.shown[key], moved] = [want[key], true];
      continue;
    }
    win.shown[key] += gap * ease;
    moved = true;
  }
  win.snap = win.moved = false;
  if (!moved) return;
  const text = transformOf(win, win.shown);
  win.el.style.transform = text;
  win.matrix = new DOMMatrix(text);
}

const flatten = (win) => Object.assign(win.tilt, { z: 0, rx: 0, ry: 0, rz: 0 });
const raise = (win) => (win.el.style.zIndex = String(++top));

function create(key, item) {
  const el = template.content.firstElementChild.cloneNode(true);
  const win = { key, chat: item.chat, id: item.id, el, frame: el.querySelector("[data-frame]"), view: el.querySelector("[data-view]"), title: el.querySelector("[data-title]"), scale: 1, parts: 0, wanted: 0, box: slot(wins.size), tilt: { z: 0, rx: 0, ry: 0, rz: 0 } };
  win.shown = { ...goal(win), z: -160 }; // nasce um pouco no fundo e vem para a frente
  raise(win);
  layer.append(el);
  wins.set(key, win);
  layout(win);
  settle(win, 0); // já nasce com lugar na tela: a mão pode pegá-la antes do primeiro quadro
  win.frame.addEventListener("load", () => {
    win.loaded = true;
    win.parts = 0;
    win.caught = !(win.wanted > 0);
    syncParts(win, win.wanted || 0);
  });
  fetch(`/api/atom/quadro/${encodeURIComponent(item.chat)}/${encodeURIComponent(item.id)}`)
    .then((response) => (response.ok ? response.text() : ""))
    .then((html) => {
      win.frame.srcdoc = html || "<p style='color:#aaa;font:14px sans-serif;padding:24px'>Não consegui abrir este quadro.</p>";
    })
    .catch(() => {});
  return win;
}

// As partes que o agente acrescenta ao vivo entram aqui também, sem recarregar a página.
function syncParts(win, total) {
  win.wanted = total;
  if (!win.loaded || win.fetching || total <= win.parts) return;
  win.fetching = true;
  fetch(`/api/atom/quadro/partes/${encodeURIComponent(win.chat)}/${encodeURIComponent(win.id)}?desde=${win.parts}`, { cache: "no-store" })
    .then((response) => (response.ok ? response.json() : { partes: [] }))
    .then(({ partes }) => {
      if (!partes.length) return;
      win.frame.contentWindow?.postMessage({ gestao: "partes", itens: partes }, "*");
      win.parts = partes.at(-1).n + 1;
      const live = win.caught;
      win.caught = true;
      if (!live) return;
      win.el.classList.add("is-drawing");
      clearTimeout(win.drawing);
      win.drawing = setTimeout(() => win.el.classList.remove("is-drawing"), 9000);
    })
    .catch(() => {})
    .finally(() => {
      win.fetching = false;
      win.caught = true;
      if (win.wanted > win.parts) setTimeout(() => syncParts(win, win.wanted), 400);
    });
}

function drop(win) {
  for (const [hand, grab] of grabs) if (grab.win === win) grabs.delete(hand);
  if (hover === win) hover = null;
  win.el.remove();
  wins.delete(win.key);
}

// Fechar: o quadro aberto fecha de verdade (some do wallpaper também); um app fixado só
// sai desta janela, continua fixado na área de trabalho.
function close(win, fling) {
  if (win.closing) return;
  win.closing = true;
  if (fling) {
    // Sai voando para onde foi jogada, indo para o fundo e girando.
    win.box.x += fling.x * 0.7;
    win.box.y += fling.y * 0.7;
    Object.assign(win.tilt, { z: win.tilt.z - 500, rz: win.tilt.rz + (fling.x > 0 ? 14 : -14) });
  }
  win.el.style.opacity = "0";
  if (win.key === openKey) post("/api/atom/quadro/fechar");
  else dismissed.add(win.key);
  setTimeout(() => drop(win), fling ? 360 : 160);
}

let sessionKey = "";
async function refresh() {
  if (document.hidden) return;
  try {
    const response = await fetch("/api/atom/sessao", { cache: "no-store" });
    if (!response.ok) return;
    const text = await response.text();
    if (text === sessionKey) return;
    sessionKey = text;
    const data = JSON.parse(text);
    const want = new Map();
    for (const app of data.apps || []) want.set(`${app.chat}/${app.id}`, app);
    const open = data.aberto;
    openKey = open ? `${open.chat}/${open.id}` : "";
    if (open) want.set(openKey, open);
    for (const key of dismissed) if (!want.has(key)) dismissed.delete(key);
    for (const [key, win] of wins) if (!want.has(key) && !win.closing) drop(win);
    for (const [key, item] of want) {
      if (dismissed.has(key)) continue;
      const win = wins.get(key) ?? create(key, item);
      win.title.textContent = item.titulo || "Quadro";
      syncParts(win, item.partes || 0);
    }
    notice.hidden = wins.size > 0 || !cameraOn;
  } catch {
    // o app reiniciando: tenta de novo na próxima volta
  }
}

addEventListener("resize", () => {
  wins.forEach(layout);
  size();
});

// -- o mouse (a janela é comum: recebe clique de verdade) -----------------------------------
// Barra: arrasta. Alt + arrastar a barra: inclina. Roda na barra: fundo. Dois cliques na
// barra: endireita. Canto: tamanho.
let drag = null;
const winOf = (target) => {
  const el = target.closest?.(".cam-win");
  return el ? [...wins.values()].find((w) => w.el === el) : null;
};
layer.addEventListener("pointerdown", (event) => {
  const win = winOf(event.target);
  if (!win) return;
  raise(win);
  if (event.target.closest("[data-close]")) return close(win);
  if (event.target.closest("[data-flat]")) return flatten(win);
  const grip = event.target.closest("[data-grip]");
  if (!grip && !event.target.closest("[data-bar]")) return;
  drag = { win, kind: grip ? "size" : event.altKey ? "tilt" : "move", x: event.clientX, y: event.clientY, box: { ...win.box }, tilt: { ...win.tilt } };
  layer.classList.add("is-dragging"); // as molduras param de engolir o mouse
  event.preventDefault();
});
addEventListener("pointermove", (event) => {
  if (!drag) return;
  const { win } = drag;
  const zoom = zoomOf(win.tilt.z);
  const [dx, dy] = [(event.clientX - drag.x) / innerWidth, (event.clientY - drag.y) / innerHeight];
  if (drag.kind === "size") {
    [win.box.w, win.box.h] = [Math.max(0.16, drag.box.w + dx / zoom), Math.max(0.2, drag.box.h + dy / zoom)];
    layout(win);
  } else if (drag.kind === "tilt") {
    win.tilt.ry = clamp(drag.tilt.ry + dx * 160, -65, 65);
    win.tilt.rx = clamp(drag.tilt.rx - dy * 120, -50, 50);
  } else [win.box.x, win.box.y] = [drag.box.x + dx / zoom, drag.box.y + dy / zoom];
  win.snap = true;
});
addEventListener("pointerup", () => {
  drag = null;
  layer.classList.remove("is-dragging");
});
layer.addEventListener(
  "wheel",
  (event) => {
    const win = event.target.closest?.("[data-bar]") && winOf(event.target);
    if (!win) return;
    event.preventDefault();
    win.tilt.z = depthOf(zoomOf(win.tilt.z) * Math.exp(-event.deltaY * 0.0012));
  },
  { passive: false },
);
layer.addEventListener("dblclick", (event) => {
  const win = event.target.closest?.("[data-bar]") && !event.target.closest("button") && winOf(event.target);
  if (win) flatten(win);
});

// -- as mãos --------------------------------------------------------------------------------
const hands = new Hands();
const grabs = new Map(); // mão -> o que ela segura
const ripples = []; // os cliques, para o anel que abre no lugar
let hover = null;
let seenHands = [];
let lastTell = 0;

// A janela debaixo de um ponto da tela (a da frente), e onde nela: `u`, `v` em px da
// janela; `inside` diz se caiu na página do quadro (e não na barra).
function hitAt(x, y) {
  let found = null;
  for (const win of wins.values()) {
    if (win.closing) continue;
    const at = local(win, x, y);
    if (!at || at[0] < 0 || at[1] < 0 || at[0] > win.w || at[1] > win.h) continue;
    if (!found || Number(win.el.style.zIndex) > Number(found.win.el.style.zIndex)) found = { win, u: at[0], v: at[1] };
  }
  if (found) {
    const { win, u, v } = found;
    found.inside = u >= win.viewX && v >= win.viewY && u <= win.viewX + win.viewW && v <= win.viewY + win.viewH;
  }
  return found;
}

// O que a mão faz dentro do quadro vai para a página dele como se fosse o mouse (a ponte
// que o wallpaper já usa). `x`, `y` são da tela.
function tell(win, kind, x, y, down = false) {
  const at = kind === "leave" ? [0, 0] : local(win, x, y);
  if (!at) return;
  win.frame.contentWindow?.postMessage({ gestao: "pointer", kind, x: (at[0] - win.viewX) / win.scale, y: (at[1] - win.viewY) / win.scale, down }, "*");
}

const degrees = (radians) => (Math.atan2(Math.sin(radians), Math.cos(radians)) * 180) / Math.PI;
const slack = (value, dead) => (Math.abs(value) <= dead ? 0 : value - Math.sign(value) * dead);

// Uma mão segura a janela: guarda o ponto dela que ficou na mão e como a mão estava (o
// tamanho dá o fundo; o giro do pulso, a inclinação).
function hold(win, hand, x, y) {
  const at = local(win, x, y) || [win.w / 2, win.h / 2];
  return { win, kind: "move", u: at[0], v: at[1], size: hand.size || 1, roll: hand.roll, zoom: zoomOf(win.tilt.z), rz: win.tilt.rz };
}

// Duas mãos na mesma janela: a distância entre elas vira o tamanho, a linha entre elas a
// inclinação, e a mão que chega mais perto da câmera traz o lado dela para a frente.
function pair(win, one, two) {
  const [left, right] = one.x <= two.x ? [one, two] : [two, one];
  const span = Math.hypot((right.x - left.x) * innerWidth, (right.y - left.y) * innerHeight) || 1;
  const line = Math.atan2((right.y - left.y) * innerHeight, (right.x - left.x) * innerWidth);
  return { span, line, lean: Math.log((right.size || 1) / (left.size || 1)), mid: [((left.x + right.x) / 2) * innerWidth, ((left.y + right.y) / 2) * innerHeight] };
}

function release(hand) {
  const state = hand.fling();
  const grab = grabs.get(hand);
  if (!grab) return;
  grabs.delete(hand);
  const win = grab.win;
  win.el.classList.remove("is-held");
  if (grab.kind === "press") return tell(win, "up", grab.x, grab.y);
  // A outra mão continua segurando: volta a só mover, a partir de onde está.
  for (const [other, g] of grabs) {
    if (g.win !== win || g.kind === "press") continue;
    grabs.set(other, hold(win, other, other.x * innerWidth, other.y * innerHeight));
    win.el.classList.add("is-held");
    return;
  }
  // Soltou com força, ou largou a janela quase toda fora da tela: joga fora.
  const speed = Math.hypot(state.vx, state.vy);
  const [cx, cy] = win.matrix ? project(win.matrix, win.w / 2, win.h / 2) : [innerWidth / 2, innerHeight / 2];
  const centre = { x: cx / innerWidth, y: cy / innerHeight };
  const out = centre.x < 0.04 || centre.x > 0.96 || centre.y < 0.02 || centre.y > 0.98;
  if (speed > 1.5 || out) close(win, speed > 0.2 ? { x: state.vx / speed, y: state.vy / speed } : { x: centre.x < 0.5 ? -1 : 1, y: 0 });
}

// O clique: o toque no ar de quem aponta. Na barra, fecha ou endireita; no quadro, clica.
function click(x, y) {
  ripples.push({ x, y, t: performance.now() });
  const hit = hitAt(x, y);
  if (!hit) return;
  const { win, u, v } = hit;
  raise(win);
  if (hit.inside) {
    tell(win, "move", x, y);
    tell(win, "down", x, y, true);
    tell(win, "up", x, y);
  } else if (v < win.viewY && u > win.w - 38) close(win);
  else if (v < win.viewY && u > win.w - 76) flatten(win);
}

// O clique de quem aponta: o dedo parado sobre uma janela por DWELL_MS. `k` (0–1) é o
// quanto falta, e enche o anel do cursor. Sair do lugar recomeça a contagem; depois do
// clique é preciso sair e voltar para clicar de novo no mesmo ponto.
const DWELL_MS = 2000;
const dwells = new Map(); // mão -> { x, y, t, k, done }

function dwell(state, x, y, time) {
  const { hand } = state;
  const aiming = state.mode === "point" && !state.away && !grabs.has(hand) && hitAt(x, y);
  if (!aiming || state.tap) return void dwells.delete(hand);
  const reach = Math.max(30, Math.min(innerWidth, innerHeight) * 0.04);
  const at = dwells.get(hand);
  if (!at || Math.hypot(x - at.x, y - at.y) > reach) return void dwells.set(hand, { x, y, t: time, k: 0, done: false });
  if (at.done) return;
  at.k = clamp((time - at.t) / DWELL_MS, 0, 1);
  if (at.k < 1) return;
  at.done = true;
  click(x, y);
}

function onHands(found, time) {
  const { hands: states, lost } = hands.update(found, time);
  // A mão que some no meio de um arremesso (borrada, ou saiu do quadro) solta com a
  // velocidade que tinha.
  for (const hand of lost) {
    release(hand);
    dwells.delete(hand);
  }
  seenHands = states;
  let over = null;
  for (const state of states) {
    const { hand } = state;
    const [x, y] = [state.x * innerWidth, state.y * innerHeight];
    if (state.ended) release(hand);
    if (state.tap) click(x, y);
    dwell(state, x, y, time);
    if (state.started === "pinch" || state.started === "fist") {
      const hit = hitAt(x, y);
      if (hit) {
        const { win } = hit;
        raise(win);
        if (state.started === "pinch" && hit.inside) {
          grabs.set(hand, { win, kind: "press", x, y });
          tell(win, "move", x, y);
          tell(win, "down", x, y, true);
        } else {
          const partner = [...grabs].find(([, g]) => g.win === win && g.kind !== "press");
          if (partner) {
            const start = { ...pair(win, partner[0], state), box: { ...win.box }, tilt: { ...win.tilt } };
            grabs.set(partner[0], { win, kind: "size", start });
            grabs.set(hand, { win, kind: "size", start });
          } else grabs.set(hand, hold(win, state, x, y));
          win.el.classList.add("is-held");
        }
      }
    }
    const grab = grabs.get(hand);
    if (grab?.kind === "press") {
      Object.assign(grab, { x, y });
      tell(grab.win, "move", x, y, true);
    } else if (grab?.kind === "move" && !state.away) {
      // Perto da câmera a mão cresce na imagem: a janela vem junto. Girar o pulso inclina.
      const { win } = grab;
      const near = Math.exp(slack(Math.log((state.size || grab.size) / grab.size), 0.07) * 1.7);
      win.tilt.z = depthOf(grab.zoom * near);
      win.tilt.rz = clamp(grab.rz + slack(degrees(state.roll - grab.roll), 9), -45, 45);
      pin(win, grab.u, grab.v, x, y);
    } else if (grab?.kind === "size" && !state.away) {
      const [other] = [...grabs].find(([h, g]) => h !== hand && g.win === grab.win) || [];
      if (other) {
        const { win } = grab;
        const { start } = grab;
        const now = pair(win, other, state);
        const k = clamp(now.span / start.span, 0.45, 2.6);
        const [w, h] = [clamp(start.box.w * k, 0.16, 0.96), clamp(start.box.h * k, 0.2, 0.96)];
        const resized = Math.abs(w - win.box.w) > 0.004 || Math.abs(h - win.box.h) > 0.004;
        if (resized) Object.assign(win.box, { w, h });
        win.tilt.rz = clamp(start.tilt.rz + slack(degrees(now.line - start.line), 5), -45, 45);
        win.tilt.ry = clamp(start.tilt.ry - slack(now.lean - start.lean, 0.06) * 130, -65, 65);
        if (resized) layout(win);
        pin(win, win.w / 2, win.h / 2, now.mid[0], now.mid[1]);
      }
    } else if (!state.away && (state.mode === "open" || state.mode === "point") && !over) {
      // Mão aberta ou apontando por cima: a página vê o cursor (realce, dica), sem clicar.
      const hit = hitAt(x, y);
      if (hit?.inside) {
        over = hit.win;
        if (time - lastTell > 40) {
          tell(hit.win, "move", x, y);
          lastTell = time;
        }
      }
    }
  }
  if (hover && hover !== over && wins.has(hover.key)) tell(hover, "leave", -1, -1);
  hover = over;
}

// -- o desenho das mãos sobre o vídeo -------------------------------------------------------
function size() {
  setAspect(innerWidth / innerHeight);
  overlay.width = innerWidth;
  overlay.height = innerHeight;
}

let inked = false;
function paint(time) {
  while (ripples.length && time - ripples[0].t > 420) ripples.shift();
  const any = seenHands.some((s) => s.points) || ripples.length > 0;
  if (!any && !inked) return; // nada na tela e nada para apagar
  inked = any;
  ink.clearRect(0, 0, innerWidth, innerHeight);
  for (const state of seenHands) {
    if (!state.points) continue;
    const held = grabs.has(state.hand);
    const active = state.mode !== "open";
    const tone = active ? "110,168,255" : "255,255,255";
    ink.lineWidth = 1.3;
    ink.strokeStyle = `rgba(${tone},${active ? 0.8 : 0.4})`;
    ink.beginPath();
    for (const [a, b] of BONES) {
      ink.moveTo(state.points[a].x * innerWidth, state.points[a].y * innerHeight);
      ink.lineTo(state.points[b].x * innerWidth, state.points[b].y * innerHeight);
    }
    ink.stroke();
    // O cursor: ponto firme quando aponta (é ali que o clique cai), anel nos outros
    // gestos, cheio quando segura alguma coisa.
    const [x, y] = [state.x * innerWidth, state.y * innerHeight];
    ink.strokeStyle = `rgba(${tone},.95)`;
    ink.lineWidth = 2;
    ink.beginPath();
    ink.arc(x, y, state.mode === "point" ? 11 : active ? 13 : 9, 0, Math.PI * 2);
    ink.stroke();
    if (state.mode === "point") {
      ink.fillStyle = "#fff";
      ink.beginPath();
      ink.arc(x, y, 3.2, 0, Math.PI * 2);
      ink.fill();
      // A contagem do clique: o anel enche em volta do cursor enquanto o dedo fica parado.
      const wait = dwells.get(state.hand);
      if (wait && !wait.done && wait.k > 0.08) {
        ink.strokeStyle = "rgba(255,255,255,.22)";
        ink.lineWidth = 4;
        ink.beginPath();
        ink.arc(x, y, 20, 0, Math.PI * 2);
        ink.stroke();
        ink.strokeStyle = "#0a6cff";
        ink.lineCap = "round";
        ink.beginPath();
        ink.arc(x, y, 20, -Math.PI / 2, -Math.PI / 2 + wait.k * Math.PI * 2);
        ink.stroke();
        ink.lineCap = "butt";
      }
    } else if (held) {
      ink.fillStyle = "rgba(10,108,255,.45)";
      ink.fill();
    }
  }
  for (const r of ripples) {
    const k = clamp((time - r.t) / 420, 0, 1);
    ink.strokeStyle = `rgba(110,168,255,${1 - k})`;
    ink.lineWidth = 3 * (1 - k) + 1;
    ink.beginPath();
    ink.arc(r.x, r.y, 10 + k * 34, 0, Math.PI * 2);
    ink.stroke();
  }
}

// -- a câmera e o rastreador ----------------------------------------------------------------
const VENDOR = "/static/vendor/mediapipe";
let tracker = null;
let cameraOn = false;
let mirrored = true;
let frames = 0;
let rate = 0;
let rateAt = performance.now();
let ticks = 0;
let screenRate = 0; // quadros da tela por segundo
let cost = 12; // quanto dura uma leitura das mãos, em ms (média)
let lastRead = 0;
let lastFrame = performance.now();

function say(text, state = "") {
  statusText.textContent = text;
  statusDot.dataset.state = state;
}

// Os pontos vêm em frações do quadro do vídeo; a tela mostra o vídeo cortado para cobrir
// a janela (object-fit: cover) e espelhado. Devolve frações da janela.
function toScreen(points) {
  const [vw, vh] = [video.videoWidth || 16, video.videoHeight || 9];
  const k = Math.max(innerWidth / vw, innerHeight / vh);
  const [w, h] = [vw * k, vh * k];
  const [ox, oy] = [(innerWidth - w) / 2, (innerHeight - h) / 2];
  return points.map((p) => ({ x: (ox + (mirrored ? 1 - p.x : p.x) * w) / innerWidth, y: (oy + p.y * h) / innerHeight }));
}

// O rastreador roda num Worker (camera-tracker.js): a página só manda um quadro do vídeo
// quando ele está livre e recebe os pontos de volta, sem nunca parar para esperar.
let worker = null;
let busy = 0; // quando o quadro em leitura foi enviado (0 = livre)
let delegate = "";
let handReads = 0;
// Onde o modelo roda. Na placa de vídeo cada leitura deveria levar uns 12 ms, mas nesta
// janela ela espera a vez atrás do que a tela está desenhando (o quadro animado, o vídeo)
// e chegou a 46–123 ms, medido em 20/12/2026. No processador são uns 25–46 ms, sem fila.
// Começa pela placa; se com mão na tela a leitura passar de 35 ms, troca para o
// processador e lembra a escolha.
const PLACA = "camera-placa";
function startTracker(placa = localStorage.getItem(PLACA) || "GPU") {
  return new Promise((done) => {
    const fail = (error) => {
      console.error(error);
      tracker = null;
      say("Câmera ligada · rastreio das mãos não carregou", "warn");
      done();
    };
    try {
      worker = new Worker(new URL(`./camera-tracker.js?placa=${placa}`, import.meta.url));
    } catch (error) {
      return fail(error);
    }
    worker.onerror = (event) => fail(event.message);
    worker.onmessage = ({ data }) => {
      if (data.ready) {
        [tracker, delegate, handReads, cost] = [worker, data.delegate, 0, 12];
        return done();
      }
      if (data.failed) return fail(data.failed);
      if (data.error) return console.error(data.error);
      busy = 0;
      cost += (data.cost - cost) * 0.2;
      if (data.hands.length) handReads += 1;
      if (delegate === "GPU" && handReads > 30 && cost > 35) {
        localStorage.setItem(PLACA, "CPU");
        worker.terminate();
        [tracker, worker] = [null, null];
        say("Trocando o rastreio para o processador…", "on");
        startTracker("CPU");
        return;
      }
      const found = data.hands.map((points, i) => {
        const screen = toScreen(points);
        screen.world = data.world[i]; // a mão em 3D: é por ela que se lê o gesto
        return screen;
      });
      const now = performance.now();
      onHands(found, now);
      record(now);
      frames += 1;
    };
  });
}

async function startCamera() {
  $("retry").hidden = true;
  say("Ligando a câmera…");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30 } }, audio: false });
    video.srcObject = stream;
    await video.play();
    cameraOn = true;
    document.body.classList.add("has-camera");
    say("Câmera ligada · carregando as mãos…", "on");
    notice.hidden = wins.size > 0;
    await startTracker();
  } catch (error) {
    cameraOn = false;
    const denied = error?.name === "NotAllowedError";
    say(denied ? "Câmera não autorizada" : "Não achei a câmera (outro programa pode estar usando)", "warn");
    $("retry").hidden = false;
  }
}
$("retry").addEventListener("click", startCamera);

// O registro de calibragem: as medidas das mãos de verdade (números, nenhuma imagem) vão
// para data/camera-gestos.jsonl, para os limites dos gestos serem ajustados pelo que a
// câmera vê, e não por mãos inventadas.
const samples = [];
let sentAt = 0;
const r2 = (value) => Math.round(value * 100) / 100;
function record(time) {
  for (const s of seenHands) {
    if (!s.points || !s.hand.m) continue;
    const m = s.hand.m;
    const grab = grabs.get(s.hand);
    samples.push([Math.round(time), s.mode, r2(m.curl), r2(m.reach), r2(m.ext), r2(m.pinch), r2(s.size), r2(s.x), r2(s.y), s.started || s.ended ? `${s.ended}>${s.started}` : "", s.tap ? 1 : 0, grab ? grab.kind : "", s.points.world ? 1 : 0]);
  }
  if (time - sentAt < 3000 || !samples.length) return;
  sentAt = time;
  post("/api/atom/camera/registro", { leituras: rate, custo: Math.round(cost), placa: delegate, tela_qps: screenRate, tela: [innerWidth, innerHeight], video: [video.videoWidth, video.videoHeight], amostras: samples.splice(0) });
}

let lastVideoTime = -1;
let fed = null; // mãos de teste (window.cameraHands), em frações da janela

// O ritmo do rastreador: com mão na tela, cada quadro novo da câmera (ele precisa de
// quadros próximos para seguir a mão em vez de procurá-la de novo, que é o caro); sem mão,
// 10 por segundo, só para notar quando ela aparece.
function readGap() {
  return grabs.size > 0 || seenHands.some((s) => s.points) ? 0 : 100;
}

function loop(time) {
  requestAnimationFrame(loop);
  if (document.hidden) return;
  const dt = Math.min(0.1, (time - lastFrame) / 1000);
  lastFrame = time;
  if (fed) onHands(fed, time);
  else if (tracker && cameraOn && video.readyState >= 2 && video.currentTime !== lastVideoTime && time - lastRead >= readGap() && (!busy || time - busy > 2000)) {
    // Um quadro por vez: o próximo só vai quando este voltar (ou se o rastreador sumir por
    // 2 s). O quadro segue reduzido; o rastreador encolhe a imagem de qualquer jeito.
    lastVideoTime = video.currentTime;
    lastRead = time;
    busy = time;
    createImageBitmap(video, { resizeWidth: 640, resizeHeight: Math.round((640 * (video.videoHeight || 9)) / (video.videoWidth || 16)), resizeQuality: "low" })
      .then((bitmap) => worker.postMessage({ bitmap, time: performance.now() }, [bitmap]))
      .catch(() => (busy = 0));
  }
  for (const win of wins.values()) settle(win, dt);
  paint(time);
  ticks += 1;
  if (time - rateAt > 1000) {
    rate = Math.round((frames * 1000) / (time - rateAt));
    screenRate = Math.round((ticks * 1000) / (time - rateAt));
    [frames, ticks, rateAt] = [0, 0, time];
    if (tracker && cameraOn) {
      const count = seenHands.filter((s) => s.points).length;
      say(`${count ? `${count} ${count === 1 ? "mão" : "mãos"} · ${rate} leituras/s` : "Mostre as mãos"}`, "on");
    }
  }
}

// Para testar sem câmera: entrega as mãos prontas (listas de 21 pontos em frações da
// janela); `null` volta ao rastreador.
window.cameraHands = (found) => (fed = found);
// O mesmo, quadro a quadro e com o relógio na mão (para testar gesto que depende de tempo).
window.cameraFeed = (found, time) => onHands(found, time);
window.cameraState = () => ({
  camera: cameraOn,
  tracker: Boolean(tracker),
  rate,
  cost: Math.round(cost),
  delegate,
  windows: [...wins.values()].map((w) => ({ key: w.key, box: { ...w.box }, tilt: { ...w.tilt }, held: w.el.classList.contains("is-held"), closing: Boolean(w.closing) })),
  hands: seenHands.map((s) => ({ mode: s.mode, x: s.x, y: s.y })),
  grabs: [...grabs.values()].map((g) => g.kind),
  clicks: ripples.length,
  dwell: Math.max(0, ...[...dwells.values()].map((d) => (d.done ? 0 : d.k))),
});

// -- a voz: a legenda do que ele entendeu e do que o Atom diz (desktop_shell avisa) --------
let captionUntil = 0;
window.cameraVoice = (event = {}) => {
  const text = event.say || event.command || event.partial;
  if (text) {
    caption.querySelector("[data-caption-who]").textContent = event.say ? document.documentElement.dataset.assistant : "Você";
    caption.querySelector("[data-caption-text]").textContent = event.say && event.more ? `${caption.querySelector("[data-caption-text]").textContent} ${text}` : text;
    caption.classList.add("is-on");
    captionUntil = performance.now() + (event.say ? Math.max(2500, Number(event.ms) || 0) + 1500 : 5000);
  }
  if (event.wake) say("Ouvindo…", "listen");
  if (event.done || event.quiet) captionUntil = Math.min(captionUntil, performance.now() + 1200);
};
setInterval(() => {
  if (performance.now() > captionUntil) caption.classList.remove("is-on");
}, 300);

// Teclas: E espelha a imagem, M mostra ou esconde o esqueleto das mãos, D as dicas, 0
// endireita todas as janelas.
addEventListener("keydown", (event) => {
  const key = event.key.toLowerCase();
  if (key === "e") {
    mirrored = !mirrored;
    video.classList.toggle("is-mirrored", mirrored);
  } else if (key === "m") overlay.classList.toggle("is-hidden");
  else if (key === "d") document.body.classList.toggle("no-hints");
  else if (key === "0") wins.forEach(flatten);
});

size();
refresh();
setInterval(refresh, 1000);
requestAnimationFrame(loop);
startCamera();
