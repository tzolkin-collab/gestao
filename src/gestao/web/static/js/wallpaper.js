// Wallpaper: a cena 3D da área de trabalho, reagindo aos agentes do gestão.
//
// Duas partes, uma acima da outra, como na cena original do Spline:
//   - Anéis: o robô (uma bola branca com dois olhos) sobre 18 anéis com partículas.
//     É o estado parado; "ouvindo" quando a voz escuta, "preparando" quando um turno começa.
//   - Globo: um globo de arame com um número que corre, o que o agente está fazendo, a
//     pílula com o nome dele e a barra de progresso, palavras soltas e o brilho azul
//     embaixo. É o estado trabalhando.
// A câmera desce de uma para a outra. O estado vem de /api/ai/sessions/status.
// desktop_shell.py chama window.wallpaperPause (tela cheia por cima) e
// window.wallpaperCursor (o cursor do Windows, que não chega a uma janela atrás dos ícones).

import * as THREE from "three";

import { toolInfo, toolLogo } from "./ai-tools.js";
import { NoteGraph } from "./graph3d.js";
import * as diagram from "./wallpaper-diagram.js";
import * as hud from "./wallpaper-hud.js";
import * as session from "./wallpaper-session.js";

const canvas = document.querySelector("[data-wallpaper]");
// Parado gasta menos; com o mouse em uso ou o agente trabalhando, a tela inteira anda a 60.
const FPS = { idle: 30, live: 60, working: 60, resting: 12 };
const LIVE_FOR = 2500; // depois do último movimento do mouse, ainda fluido por este tempo
let pointerAt = -1e9;
const REST_AFTER = 120000; // 2 min sem mexer no wallpaper: descanso
const POLL = 1000;
const STEP_CARDS = 7; // ações na coluna da direita
// Depois do fim do turno o globo fica com os cartões, para dar tempo de clicar neles.
const BACK_TO_IDLE = 30000;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "low-power" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
renderer.setClearColor(0x000000, 1);
renderer.outputColorSpace = THREE.SRGBColorSpace;

const scene = new THREE.Scene();
// Câmera ortográfica em pixels: 1 unidade = 1 px CSS, origem no centro da tela.
const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 1, 4000);
camera.position.set(0, 0, 1500);

let W = 0;
let H = 0;
let gap = 0; // distância vertical entre as duas partes

const rings = new THREE.Group();
const globe = new THREE.Group();
scene.add(rings, globe);

scene.add(new THREE.HemisphereLight(0xffffff, 0x202028, 1.4));
const sun = new THREE.DirectionalLight(0xffffff, 2.2);
sun.position.set(-0.6, 1, 0.9);
scene.add(sun);

// -- utilidades ---------------------------------------------------------------------------

const rand = (a, b) => a + Math.random() * (b - a);
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);
const FONT = '"Inter", "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif';
const MONO = '"Inter", "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif';

// Um texto (ou uma pílula com texto) desenhado num canvas e posto num plano do tamanho
// certo em pixels. `set` redesenha sem criar outro plano.
function label(options) {
  const dpr = 2;
  const c = document.createElement("canvas");
  const g = c.getContext("2d");
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  const material = new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), material);
  let current = null;
  mesh.userData.set = (text, extra = {}) => {
    const o = { ...options, ...extra };
    const key = JSON.stringify([text, o]);
    if (key === current) return;
    current = key;
    const font = `${o.weight || 400} ${o.size}px ${o.font || FONT}`;
    g.font = font;
    const spacing = (o.spacing || 0) * o.size;
    const chars = [...String(text)];
    const textWidth = chars.reduce((sum, ch) => sum + g.measureText(ch).width + spacing, 0) - spacing;
    const padX = o.pill ? o.size * (o.padX ?? 1.1) : 2;
    const padY = o.pill ? o.size * (o.padY ?? 0.65) : 2;
    const w = Math.ceil(o.width || textWidth + padX * 2);
    const h = Math.ceil(o.height || o.size * 1.25 + padY * 2);
    c.width = w * dpr;
    c.height = h * dpr;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    if (o.pill) {
      g.beginPath();
      g.roundRect(0.5, 0.5, w - 1, h - 1, h / 2);
      g.fillStyle = o.pill;
      g.fill();
      if (o.border) {
        g.strokeStyle = o.border;
        g.lineWidth = 1;
        g.stroke();
      }
    }
    g.font = font;
    g.fillStyle = o.color || "#fff";
    g.textBaseline = "middle";
    let x = o.align === "left" ? padX : (w - textWidth) / 2;
    for (const ch of chars) {
      g.fillText(ch, x, h / 2 + o.size * 0.04);
      x += g.measureText(ch).width + spacing;
    }
    texture.needsUpdate = true;
    mesh.scale.set(w, h, 1);
    mesh.userData.width = w;
  };
  return mesh;
}

// Pontos redondos e macios, com tamanho em pixels e brilho por ponto.
function softPoints(count, sharp = false) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geometry.setAttribute("tint", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geometry.setAttribute("size", new THREE.BufferAttribute(new Float32Array(count), 1));
  geometry.setAttribute("alpha", new THREE.BufferAttribute(new Float32Array(count), 1));
  const material = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: { ratio: { value: renderer.getPixelRatio() } },
    vertexShader: `
      attribute float size; attribute float alpha; attribute vec3 tint;
      uniform float ratio; varying vec3 vColor; varying float vAlpha;
      void main() {
        vColor = tint; vAlpha = alpha;
        gl_PointSize = size * ratio;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      varying vec3 vColor; varying float vAlpha;
      void main() {
        float d = length(gl_PointCoord - 0.5) * 2.0;
        float a = smoothstep(1.0, 0.0, d);
        ${sharp ? "a = max(smoothstep(0.62, 0.45, d), a * a * 0.6);" : "a = a * a;"}
        gl_FragColor = vec4(vColor, vAlpha * a);
      }`,
  });
  return new THREE.Points(geometry, material);
}

// Um brilho radial num plano (névoa, halo).
function glow(inner, outer, stops = [[0, 1], [1, 0]]) {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(128, 128, 0, 128, 128, 128);
  for (const [at, a] of stops) grad.addColorStop(at, a === 1 ? inner : a === 0 ? outer : a);
  g.fillStyle = grad;
  g.fillRect(0, 0, 256, 256);
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  const material = new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: false });
  return new THREE.Mesh(new THREE.PlaneGeometry(1, 1), material);
}

// -- parte 1: o robô sobre os anéis -------------------------------------------------------

const RING_COUNT = 18;
const TILT = Math.asin(0.29); // o quanto o disco deita: elipse com altura de 29% da largura

const disc = new THREE.Group(); // os anéis deitados (plano XZ inclinado para a câmera)
disc.rotation.x = TILT;
rings.add(disc);

const haze = glow("rgba(120,120,128,0.42)", "rgba(0,0,0,0)", [[0, 1], [0.45, "rgba(70,70,78,0.2)"], [1, 0]]);
haze.renderOrder = -2;
rings.add(haze);

const ringLines = [];
const orbiters = [];
for (let i = 0; i < RING_COUNT; i++) {
  const points = [];
  for (let k = 0; k <= 160; k++) {
    const a = (k / 160) * Math.PI * 2;
    points.push(new THREE.Vector3(Math.cos(a), 0, Math.sin(a)));
  }
  const t = i / (RING_COUNT - 1);
  const material = new THREE.LineBasicMaterial({
    color: new THREE.Color().setScalar(0.5 - t * 0.2),
    transparent: true,
    opacity: 0.62 - t * 0.5,
  });
  const line = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(points), material);
  disc.add(line);
  ringLines.push(line);
  // Uma ou duas bolinhas brancas correndo no anel, cada anel num ritmo.
  for (let n = 0; n < (i % 3 === 0 ? 2 : 1); n++) {
    const dot = new THREE.Mesh(
      new THREE.SphereGeometry(1, 16, 12),
      new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xffffff, emissiveIntensity: 0.55, roughness: 0.4 }),
    );
    dot.userData = { ring: i, angle: rand(0, Math.PI * 2), speed: rand(0.05, 0.16) * (i % 2 ? 1 : -1) };
    disc.add(dot);
    orbiters.push(dot);
  }
}

// O pó do disco: pontos brancos e azuis, uns nítidos, outros desfocados.
const DUST = 820;
const dust = softPoints(DUST);
const dustSeed = [];
for (let i = 0; i < DUST; i++) {
  const blue = Math.random() < 0.32;
  dustSeed.push({
    r: Math.sqrt(Math.random()),
    a: rand(0, Math.PI * 2),
    y: rand(-0.05, 0.05),
    speed: rand(0.01, 0.05),
    size: blue ? rand(3, 7.5) : Math.random() < 0.14 ? rand(10, 24) : rand(2, 5),
    color: blue ? [0.22, 0.4, 1.0] : [0.95, 0.95, 1.0],
    twinkle: rand(0.4, 1.6),
    phase: rand(0, 10),
  });
}
disc.add(dust);

// O robô: a bola branca e os olhos.
const robot = new THREE.Group();
rings.add(robot);
const ball = new THREE.Mesh(
  new THREE.SphereGeometry(1, 64, 48),
  new THREE.MeshPhysicalMaterial({ color: 0xf1f1f3, roughness: 0.28, clearcoat: 1, clearcoatRoughness: 0.18, sheen: 0.4 }),
);
ball.scale.set(1, 0.86, 1);
robot.add(ball);

function eyeTexture() {
  const c = document.createElement("canvas");
  c.width = 64;
  c.height = 128;
  const g = c.getContext("2d");
  g.fillStyle = "#0b0b0d";
  g.beginPath();
  g.roundRect(4, 4, 56, 120, 28);
  g.fill();
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}
const eyeMaterial = new THREE.MeshBasicMaterial({ map: eyeTexture(), transparent: true, depthTest: false });
const eyes = new THREE.Group();
const eyeL = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), eyeMaterial);
const eyeR = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), eyeMaterial);
eyes.add(eyeL, eyeR);
eyes.renderOrder = 5;
robot.add(eyes);


// -- parte 2: o globo de dados ------------------------------------------------------------

const sky = new THREE.Mesh(
  new THREE.PlaneGeometry(1, 1),
  new THREE.ShaderMaterial({
    depthWrite: false,
    uniforms: { time: { value: 0 }, energy: { value: 0 } },
    vertexShader: `varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `
      varying vec2 vUv; uniform float time; uniform float energy;
      void main() {
        vec2 p = vec2((vUv.x - 0.5), vUv.y);
        float d = length(vec2(p.x * 0.75, p.y * 2.4));
        float blue = smoothstep(0.9, 0.0, d);
        float core = smoothstep(0.38, 0.0, length(vec2(p.x * 0.95, p.y * 4.2)));
        float wave = 0.04 * sin(time * 0.6 + vUv.x * 5.0);
        vec3 col = vec3(0.0);
        col += vec3(0.11, 0.12, 0.85) * blue * (0.85 + wave + energy * 0.25);
        col += vec3(0.36, 0.30, 0.98) * pow(blue, 2.2) * 0.9;
        col += vec3(0.86, 0.84, 1.0) * core * (0.75 + energy * 0.25);
        gl_FragColor = vec4(col, 1.0);
      }`,
  }),
);
sky.renderOrder = -3;
globe.add(sky);

const sphere = new THREE.LineSegments(
  new THREE.WireframeGeometry(new THREE.IcosahedronGeometry(1, 5)),
  new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    uniforms: { pulse: { value: 0 }, dim: { value: 1 } },
    vertexShader: `
      varying float vY; varying float vZ;
      void main() {
        vY = position.y; vZ = (modelMatrix * vec4(position, 0.0)).z;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }`,
    fragmentShader: `
      varying float vY; varying float vZ; uniform float pulse; uniform float dim;
      void main() {
        vec3 white = vec3(0.96, 0.97, 1.0);
        vec3 blue = vec3(0.28, 0.45, 1.0);
        vec3 col = mix(blue, white, smoothstep(-0.85, 0.15, vY));
        float front = smoothstep(-1.0, 1.0, vZ);
        float a = mix(0.16, 0.9, front) * (0.9 + pulse * 0.3) * dim;
        gl_FragColor = vec4(col, a);
      }`,
  }),
);
globe.add(sphere);

// O mapa das notas no lugar do globo: o mesmo grafo 3D do gestão (graph3d.js), cada pasta
// um grupo que brilha e as ligações entre grupos com partículas andando. Trabalhando num
// projeto, o mapa é o das notas dele; fora disso, o geral. As notas que o agente lê ou
// escreve acendem, ganham o nome e o grafo gira até elas. Os filtros de grupo são os da
// legenda do grafo no gestão (mesmo navegador, mesmo localStorage).
const notes = new NoteGraph();
notes.group.renderOrder = 4;
globe.add(notes.group);
const labelsBox = document.querySelector("[data-labels]");
const map = { folder: null };
const hiddenGroups = () => {
  try {
    return new Set(JSON.parse(localStorage.getItem("graph-hidden") || '["diario"]'));
  } catch {
    return new Set(["diario"]);
  }
};

async function loadMap(folder) {
  if (folder === map.folder) return;
  map.folder = folder;
  try {
    const query = folder ? `?folder=${encodeURIComponent(folder)}` : "";
    let data = await (await fetch(`/api/vault/graph${query}`, { cache: "no-store" })).json();
    if (folder && (data.nodes || []).length < 4) data = await (await fetch("/api/vault/graph", { cache: "no-store" })).json();
    if (map.folder !== folder) return;
    notes.setData(data, hiddenGroups());
    labelsBox.replaceChildren();
  } catch {
    map.folder = null; // tenta de novo na próxima volta
  }
}

// As notas citadas nas ações: o caminho no cofre (lido, escrito) ou o título (Gestão).
function touchedNotes(steps) {
  const found = [];
  for (const step of steps) {
    const text = String(step.detail || step.label || "").replace(/\\/g, "/");
    if (!text) continue;
    for (const node of notes.data.nodes) {
      if (node.hub) continue;
      const bare = node.id.replace(/\.md$/i, "");
      if (text.includes(bare) || (node.title.length >= 6 && text.toLowerCase().includes(node.title.toLowerCase()))) found.push(node.id);
    }
  }
  return found;
}

function animateMap(now) {
  notes.light(touchedNotes(state.steps), now);
  notes.update(now);
  const shown = notes.litNodes(now).slice(-6);
  if (notes.focused && !shown.includes(notes.focused)) shown.push(notes.focused);
  drawLabels(shown);
  drawLinks(now);
}

// Cada ação que tocou uma nota ganha uma linha fina, na cor dela, do cartão até o ponto
// no grafo: dá para ver onde no mapa o agente está mexendo.
const links = document.querySelector("[data-links]");
function drawLinks(now) {
  const show = Number(panel.style.getPropertyValue("--show") || 0);
  const paths = [];
  if (show > 0.05) {
    for (const row of stepsColumn.children) {
      const ids = JSON.parse(row.dataset.notes || "[]");
      if (!ids.length) continue;
      const node = notes.data.byId.get(ids[0]);
      if (!node) continue;
      const at = notes.screen(node, camera, W, H);
      const box = row.getBoundingClientRect();
      const sx = box.left - 6;
      const sy = box.top + box.height / 2;
      const bend = (sx - at.x) * 0.45;
      const tone = row.style.getPropertyValue("--tone");
      const live = row.classList.contains("is-run");
      paths.push(
        `<path d="M${sx.toFixed(1)},${sy.toFixed(1)} C${(sx - bend).toFixed(1)},${sy.toFixed(1)} ${(at.x + bend).toFixed(1)},${at.y.toFixed(1)} ${at.x.toFixed(1)},${at.y.toFixed(1)}" stroke="${tone}" class="${live ? "live" : ""}" style="opacity:${(show * (row.classList.contains("is-old") ? 0.35 : 0.8)).toFixed(2)}"/>`,
        `<circle cx="${at.x.toFixed(1)}" cy="${at.y.toFixed(1)}" r="${live ? 5 + 1.5 * Math.sin(now / 160) : 3.5}" fill="${tone}" style="opacity:${show.toFixed(2)}"/>`,
      );
    }
  }
  const html = paths.join("");
  if (links.innerHTML !== html) links.innerHTML = html;
}

// O nome das notas acesas, como etiqueta de vidro ao lado do ponto.
function drawLabels(lit) {
  const keep = new Set(lit.map((node) => node.id));
  for (const chip of [...labelsBox.children]) if (!keep.has(chip.dataset.id)) chip.remove();
  for (const node of lit) {
    let chip = labelsBox.querySelector(`[data-id="${CSS.escape(node.id)}"]`);
    if (!chip) {
      chip = document.createElement("span");
      chip.className = "wp-label";
      chip.dataset.id = node.id;
      chip.style.setProperty("--c", `#${node.color.getHexString()}`);
      chip.textContent = node.title;
      labelsBox.append(chip);
    }
    const at = notes.screen(node, camera, W, H);
    chip.style.transform = `translate(${at.x + 12}px, ${at.y - 10}px)`;
  }
}

const innerGlow = glow("rgba(70,110,255,0.55)", "rgba(0,0,0,0)");
globe.add(innerGlow);

const digits = label({ size: 64, weight: 300, color: "#f7f7fb", spacing: 0.16, font: MONO });
const caption = label({ size: 11, weight: 500, color: "rgba(255,255,255,0.86)", spacing: 0.08 });
const pill = label({ size: 14, weight: 600, color: "#111", pill: "#fbfbfd", padX: 1.6, padY: 0.75 });
const track = label({ size: 1, pill: "#fbfbfd", width: 200, height: 40 });
const knob = label({ size: 14, weight: 600, color: "#fff", pill: "#0d0d0f", width: 30, height: 30 });
for (const mesh of [digits, caption, pill, track, knob]) {
  mesh.renderOrder = 8;
  globe.add(mesh);
}
// A legenda, a pílula do agente e o trilho viraram a barra da voz (HTML, clicável e
// alinhada à cena): as versões 3D ficam escondidas.
for (const mesh of [caption, pill, track, knob]) mesh.visible = false;
knob.renderOrder = 9;

// (Os riscos de luz à esquerda saíram a pedido dele, 19/12: pareciam neve solta.)

// -- layout: tudo em proporção da tela ----------------------------------------------------

let ballR = 30;
let ringMin = 0;
let ringMax = 0;
let sphereR = 0;

// O trilho dos widgets ocupa a direita: a cena se centra no espaço que sobra à esquerda.
let railPx = 0;
let shift = 0; // quanto a câmera anda para a direita (metade do trilho; 0 no descanso)

// -- descanso ------------------------------------------------------------------------------
// Dois minutos sem mexer no wallpaper (o mouse sobre a área de trabalho, a voz, um clique da
// bandeja) e sem agente trabalhando: o trilho, os cartões e a nota somem, a cena volta ao
// meio, o robô fecha os olhos e os quadros caem para 12 por segundo. Qualquer movimento
// sobre a área de trabalho acorda; o primeiro clique só acorda, não aciona nada.
let activeAt = performance.now();
let resting = false;
let sleepy = 0; // 0..1, os olhos fechando
let wakingTimer = 0;

function touch() {
  activeAt = performance.now();
  if (!resting) return false;
  resting = false;
  document.body.classList.remove("is-resting");
  document.body.classList.add("is-waking");
  clearTimeout(wakingTimer);
  wakingTimer = setTimeout(() => document.body.classList.remove("is-waking"), 1000);
  return true;
}

function rest(now, mode) {
  if (mode !== "idle") activeAt = now; // ouvindo ou trabalhando não descansa
  if (resting || now - activeAt < REST_AFTER) return;
  resting = true;
  document.body.classList.remove("is-waking");
  document.body.classList.add("is-resting");
}

function railWidth() {
  const rail = document.querySelector("[data-dock]");
  if (!railOpen) return 0; // recolhido: a cena usa a tela toda
  return rail && getComputedStyle(rail).display !== "none" ? rail.offsetWidth : 0;
}

// O trilho dos widgets abre e recolhe pela setinha da borda direita. Começa recolhido e
// lembra a última escolha (localStorage). A cena recentra quando ele termina de deslizar.
const RAIL_KEY = "wallpaper-trilho";
let railOpen = localStorage.getItem(RAIL_KEY) === "aberto";
document.body.classList.toggle("rail-open", railOpen);

function setRail(open) {
  railOpen = open;
  localStorage.setItem(RAIL_KEY, open ? "aberto" : "fechado");
  document.body.classList.toggle("rail-open", open);
  setTimeout(() => {
    layout();
    placeColumns();
  }, 380);
}

function layout() {
  W = window.innerWidth;
  H = window.innerHeight;
  renderer.setSize(W, H, false);
  railPx = railWidth();
  document.body.style.setProperty("--wp-free", `${railPx}px`);
  if (!resting) shift = railPx / 2;
  camera.left = -W / 2 + shift;
  camera.right = W / 2 + shift;
  camera.top = H / 2;
  camera.bottom = -H / 2;
  camera.updateProjectionMatrix();
  gap = H * 1.25;
  globe.position.y = -gap;

  // Parte 1
  const cy = -H * 0.035;
  ringMin = W * 0.052;
  ringMax = W * 0.345;
  disc.position.set(0, cy, 0);
  ringLines.forEach((line, i) => {
    const r = ringMin + ((ringMax - ringMin) * i) / (RING_COUNT - 1);
    line.scale.setScalar(r);
    line.userData.r = r;
  });
  orbiters.forEach((dot) => dot.scale.setScalar(Math.max(1.6, W * 0.0014) * (dot.userData.ring % 4 === 0 ? 1.3 : 1)));
  haze.position.set(0, cy - H * 0.04, -600);
  haze.scale.set(ringMax * 2.6, ringMax * 1.15, 1);
  ballR = W * 0.03;
  robot.position.set(0, cy + ballR * 0.62, 50);
  ball.scale.set(ballR, ballR * 0.86, ballR);
  eyeL.scale.set(ballR * 0.2, ballR * 0.42, 1);
  eyeR.scale.copy(eyeL.scale);
  eyes.position.set(0, ballR * 0.08, ballR + 2);

  // Parte 2
  sky.position.set(0, -H * 0.5 + H * 0.5, -900);
  sky.scale.set(W + shift * 2, H, 1); // cobre também atrás do trilho, que agora é de vidro
  sky.position.y = 0;
  sphereR = H * 0.33;
  sphere.scale.setScalar(sphereR);
  notes.group.scale.setScalar(sphereR * 1.08);
  notes.setPointScale(sphereR * 1.08 * camera.position.z * renderer.getPixelRatio());
  innerGlow.position.set(0, -sphereR * 0.45, -50);
  innerGlow.scale.set(sphereR * 1.7, sphereR * 1.1, 1);
  digits.position.set(0, H * 0.035, 100);
  caption.position.set(0, -H * 0.012, 100);
  const rowY = -H * 0.058;
  track.userData.set("", { width: W * 0.17, height: H * 0.04 });
  knob.userData.set("↔", { width: H * 0.03, height: H * 0.03 });
  track.position.set(W * 0.038, rowY, 100);
  pill.position.y = rowY;
  pill.position.z = 100;
}

// -- estado dos agentes -------------------------------------------------------------------

const state = {
  mode: "idle", // idle | listening | working
  agent: "",
  activity: "",
  speaking: 0, // 0..1, o ritmo do texto que está saindo
  progress: 0,
  doneAt: 0,
  steps: [], // as últimas ações, para os cartões
  thought: "", // o fim do raciocínio que o agente mostra
  chat: "", // a sessão que está trabalhando (o projeto dela escolhe o mapa)
  running: [], // todos os agentes em execução, para o HUD
};
let lastText = "";
let lastTextAt = 0;

const NAMES = { claude: "Claude", codex: "Codex", antigravity: "Antigravity", gemini: "Gemini" };
const pretty = (name) => NAMES[name] || (name ? name[0].toUpperCase() + name.slice(1) : "Agente");

function read(data) {
  const running = Object.entries(data.running || {}).map(([chat, live]) => ({ ...live, chat }));
  const now = performance.now();
  state.running = running.flatMap((live) =>
    (live.agents || []).map((board) => {
      const step = (board.steps || []).at(-1);
      const doing = step && step.state !== "done" ? String(step.label || step.name || "") : board.text ? "escrevendo" : "";
      return { agent: pretty(board.agent), activity: doing.split("\n")[0].slice(0, 48), since: live.since };
    }),
  );
  if (!running.length) {
    if (state.mode !== "idle" && !state.doneAt) {
      state.doneAt = now;
      state.activity = "PRONTO";
      state.speaking = 0;
    }
    if (state.doneAt && now - state.doneAt > BACK_TO_IDLE) {
      state.mode = "idle";
      state.doneAt = 0;
    }
    return;
  }
  state.doneAt = 0;
  running.sort((a, b) => String(b.since).localeCompare(String(a.since)));
  const live = running[0];
  state.chat = live.chat;
  const board = (live.agents || [])[0];
  if (!board) {
    state.mode = "listening";
    return;
  }
  state.agent = pretty(board.agent);
  const steps = board.steps || [];
  const step = steps[steps.length - 1];
  const text = board.text || "";
  if (text !== lastText) {
    const grown = Math.max(0, text.length - lastText.length);
    state.speaking = Math.min(1, 0.35 + grown / 240);
    lastText = text;
    lastTextAt = now;
  } else if (now - lastTextAt > 1500) {
    state.speaking *= 0.4;
  }
  if (!steps.length && !text && !board.think) {
    state.mode = "listening";
    return;
  }
  state.mode = "working";
  if (step && step.state !== "done" && now - lastTextAt > 1200) {
    state.activity = `USANDO ${String(step.label || step.name || "ferramenta").toUpperCase()}`;
  } else if (now - lastTextAt < 1500) {
    state.activity = "ESCREVENDO";
  } else {
    state.activity = "PENSANDO";
  }
  state.progress = Math.min(0.92, steps.length / 14 + (board.text || "").length / 9000);
  state.steps = steps.slice(-STEP_CARDS);
  // O agente gravou a tela: o vídeo e o mosaico aparecem aqui, uma vez por gravação.
  for (const step of steps) {
    const key = `${live.chat}:${step.id}`;
    if (/computador_grava(r|cao)$/.test(step.name || "") && step.state === "done" && !recorded.has(key)) {
      recorded.add(key);
      fetch("/api/computer/gravacao", { cache: "no-store" })
        .then((response) => response.json())
        .then((rec) => {
          if (!rec.at || recorded.has(rec.at)) return; // iniciar e marcar não trazem gravação nova
          recorded.add(rec.at);
          diagram.showRecording(rec);
        })
        .catch(() => {});
    }
  }
  state.thought = board.thought || "";
}

const recorded = new Set(); // gravações já mostradas (sessão:passo)

async function poll() {
  if (forced()) return; // exemplo na tela: não mistura com o estado de verdade
  try {
    const response = await fetch("/api/ai/sessions/status", { cache: "no-store" });
    if (response.ok) read(await response.json());
  } catch {
    // servidor reiniciando: na próxima volta resolve
  }
}

// -- cartões do raciocínio ---------------------------------------------------------------
// Por cima da cena, dos lados do globo: à esquerda o raciocínio do agente, à direita cada
// ação dele com o ícone, quem fez, o detalhe e o estado. Só redesenha quando algo muda.

const panel = document.querySelector("[data-thinking]");
const thoughtCard = document.querySelector("[data-thought]");
const thoughtText = document.querySelector("[data-thought-text]");
const thoughtAgent = document.querySelector("[data-thought-agent]");
const stepsColumn = document.querySelector("[data-steps]");
const icon = (key) =>
  (document.querySelector(`[data-icon="${key}"]`) || document.querySelector('[data-icon="other"]')).content.cloneNode(true);
let cardsKey = "";

// O fim do raciocínio, cortado num começo de frase para não abrir no meio de uma palavra.
function lastThought(text, size = 420) {
  const clean = String(text).replace(/\s+\n/g, "\n").trim();
  if (clean.length <= size) return clean;
  const tail = clean.slice(-size);
  const start = tail.search(/(?<=[.!?\n]\s*)[A-ZÀ-Ú0-9]/);
  return "…" + (start > 0 && start < size / 2 ? tail.slice(start) : tail);
}

// A cor de cada tipo de ação: o ícone, o brilho do cartão em curso e a linha até a nota.
const TONES = {
  terminal: "#f5b971", files: "#7fb2ff", search: "#b69cff", web: "#5fd4e6",
  agent: "#ff9ad5", gestao: "#7fe0a8", mcp: "#66d1c1", other: "#c4c7d4",
};

function stepCard(step, old) {
  const info = toolInfo(step);
  const key = info.kind === "mcp" ? (info.key === "gestao" ? "gestao" : "mcp") : info.key;
  const card = document.createElement("article");
  const status = ["done", "error"].includes(step.state) ? step.state : "run";
  card.className = `wp-step is-${status}${old ? " is-old" : ""}`;
  card.style.setProperty("--tone", TONES[key] || TONES.other);
  card.dataset.step = "";
  card.dataset.notes = JSON.stringify(touchedNotes([step]));
  const badge = document.createElement("span");
  badge.className = "wp-icon";
  // Um conector (Notion, Drive, Gmail...) mostra o logo dele, como no chat do gestão.
  badge.append(info.kind === "mcp" && key !== "gestao" ? toolLogo(info) : icon(key));
  const what = document.createElement("div");
  what.className = "wp-what";
  const title = document.createElement("b");
  title.textContent = info.label;
  const tool = document.createElement("span");
  tool.className = "wp-tool";
  tool.textContent = info.tool && info.tool.toLowerCase() !== info.label.toLowerCase() ? ` · ${info.tool}` : "";
  const detail = document.createElement("div");
  detail.className = "wp-detail";
  detail.textContent = String(step.label || step.detail || "").split("\n")[0].slice(0, 160);
  what.append(title, tool, detail);
  const mark = document.createElement("span");
  mark.className = "wp-state";
  mark.append(icon(status));
  card.append(badge, what, mark);
  return card;
}

// O que o HUD do workspace mostra (wallpaper-hud.js).
let hoverNote = null;
function hudInfo() {
  const { nodes, edges } = notes.data;
  const node = hoverNote ? nodes.find((n) => n.id === hoverNote) : null;
  const mode = currentMode();
  return {
    state: mode === "idle" && state.doneAt ? "done" : mode,
    agent: state.agent,
    voiceAgent: pretty(voiceAgent),
    scope: map.folder ? map.folder.split("/").pop() : "",
    nodes: nodes.length,
    edges: edges.length,
    groups: new Set(nodes.map((n) => n.group)).size,
    running: state.running,
    hover: node && !node.hub ? { title: node.title || node.id, group: node.group || "", folder: node.folder || "" } : null,
    ...session.windows(),
  };
}

function drawCards(view) {
  panel.style.setProperty("--show", Math.max(0, (view - 0.55) / 0.45).toFixed(3));
  const thought = lastThought(state.thought);
  const key = JSON.stringify([state.agent, thought, notes.data.nodes.length, state.steps.map((s) => [s.id, s.state, s.label, s.detail])]);
  if (key === cardsKey) return;
  cardsKey = key;
  thoughtCard.hidden = !thought;
  thoughtText.textContent = thought;
  thoughtAgent.textContent = state.agent;
  const cards = state.steps.map((step, i) => stepCard(step, i < state.steps.length - 3));
  // Cartão que já estava na tela não anima de novo: só os novos entram deslizando.
  const before = new Set([...stepsColumn.children].map((c) => c.dataset.id));
  cards.forEach((card, i) => {
    card.dataset.id = state.steps[i].id;
    if (before.has(card.dataset.id)) card.style.animation = "none";
  });
  stepsColumn.replaceChildren(...cards);
}

// Para conferir sem agente rodando (#trabalhando): um raciocínio e ações de exemplo.
const SAMPLE = {
  agent: "Claude",
  thought:
    "O pedido é revisar o orçamento do Aurora. Primeiro vejo as tarefas abertas do projeto e a última ata.\n" +
    "A ata fala em fechar o CRM até sexta; confiro o que já está em produção antes de propor a ordem.",
  steps: [
    { id: "1", name: "mcp__gestao__contexto", detail: "Aurora - Site + CRM", state: "done" },
    { id: "2", name: "Read", detail: "data/cofre/Projetos/Aurora - Site + CRM/index.md", state: "done" },
    { id: "3", name: "Grep", detail: "orçamento|proposta", state: "done" },
    { id: "4", name: "WebSearch", detail: "preço médio CRM sob medida 2026", state: "done" },
    { id: "4b", name: "mcp__claude_ai_Google_Drive__search_files", detail: "proposta Aurora", state: "done" },
    { id: "5", name: "Bash", detail: "git log --oneline -5", state: "error" },
    { id: "6", name: "mcp__gestao__criar", detail: "tarefa: Fechar orçamento do CRM", state: "run" },
  ],
};

// -- animação -----------------------------------------------------------------------------

const cursor = { x: 0, y: 0, tx: 0, ty: 0 };
window.wallpaperCursor = (x, y) => {
  cursor.tx = Math.max(-1, Math.min(1, x));
  cursor.ty = Math.max(-1, Math.min(1, y));
};
window.addEventListener("pointermove", (event) => window.wallpaperCursor((event.clientX / W) * 2 - 1, -((event.clientY / H) * 2 - 1)));

// O mouse na área de trabalho (desktop_wallpaper.Pointer repassa; a janela em si não
// recebe clique). Arrastar gira o grafo, a roda aproxima, passar o mouse destaca a nota
// e as vizinhas. O que o clique pede volta para o Python: abrir uma nota, a sessão do
// agente ou o mapa no gestão, ou ouvir um pedido (clique no robô).
const pointer = { down: null, dragged: false, diagram: false, spin: 0, tilt: 0.18, zoom: 1, until: 0, x: -1, y: -1 };
let swallowUp = false;
window.wallpaperPointer = (event) => {
  pointerAt = performance.now();
  if (touch() && event.type === "down") {
    swallowUp = true;
    return null;
  }
  if (swallowUp && event.type === "up") {
    swallowUp = false;
    return null;
  }
  const x = event.x * W;
  const y = event.y * H;
  const now = performance.now();
  pointer.x = x;
  pointer.y = y;
  cursor.tx = event.x * 2 - 1;
  cursor.ty = -(event.y * 2 - 1);
  // As janelas dos quadros do Atom: arrastar, redimensionar, os botões da barra e o
  // mouse dentro da página (wallpaper-session.js). Não com o grafo sendo girado.
  if (!pointer.down) {
    const onStage = session.stageEvent(event, x, y);
    if (onStage !== undefined) return onStage;
  }
  // A explicação visual (diagrama do Atom) fica por cima de tudo, menos da nota aberta.
  const inNote = !notePanel.hidden && overNote(x, y);
  if (pointer.diagram || (!inNote && !pointer.down && event.type !== "wheel" && diagram.hit(x, y))) {
    if (event.type === "down") pointer.diagram = diagram.down(x, y);
    else if (event.type === "move") diagram.move(x, y);
    else if (event.type === "up") {
      pointer.diagram = false;
      const action = diagram.up(x, y);
      if (action && typeof action === "object") return action; // abrir um site
    }
    return null;
  }
  if (event.type === "move" && !pointer.down) diagram.move(x, y); // tira o destaque ao sair
  if (event.type === "wheel") {
    if (overNote(x, y)) {
      noteBody.scrollTop += event.delta;
      return null;
    }
    if (overChat(x, y)) {
      chatBody.scrollTop += event.delta;
      return null;
    }
    const scroller = overDock(x, y) && document.elementFromPoint(x, y)?.closest(".wp-widget-body");
    if (overDock(x, y)) {
      if (scroller) scroller.scrollTop += event.delta;
      return null;
    }
    pointer.zoom = Math.max(0.6, Math.min(2.2, pointer.zoom * Math.exp(-event.delta * 0.0012)));
    pointer.until = now + 8000;
    return null;
  }
  if (event.type === "down") {
    const ui = overChat(x, y) || Boolean(document.elementFromPoint(x, y)?.closest("[data-voice-bar]"));
    pointer.down = { x, y, ui, spin: notes.group.rotation.y, tilt: notes.group.rotation.x };
    pointer.dragged = false;
    return null;
  }
  if (event.type === "move") {
    if (pointer.down) {
      const dx = x - pointer.down.x;
      const dy = y - pointer.down.y;
      if (Math.hypot(dx, dy) > 5) pointer.dragged = true;
      if (pointer.dragged && view > 0.5 && !pointer.down.ui) {
        pointer.spin = pointer.down.spin + dx * 0.006;
        pointer.tilt = Math.max(-1.2, Math.min(1.2, pointer.down.tilt + dy * 0.005));
        pointer.until = now + 8000;
      }
      return null;
    }
    hover(x, y);
    return null;
  }
  if (event.type === "up") {
    const was = pointer.down;
    pointer.down = null;
    return was && !pointer.dragged ? clickAt(x, y) : null;
  }
  return null;
};

// O painel não recebe mouse (pointer-events: none), então elementFromPoint não acha os
// cartões: procura pela caixa de cada um.
function cardAt(x, y) {
  if (view < 0.5) return null;
  for (const el of document.querySelectorAll("[data-step], [data-thought]:not([hidden])")) {
    const box = el.getBoundingClientRect();
    if (x >= box.left && x <= box.right && y >= box.top && y <= box.bottom) return el;
  }
  return null;
}

function hover(x, y) {
  if (overNote(x, y) || overDock(x, y) || overChat(x, y) || document.elementFromPoint(x, y)?.closest("[data-rail-toggle], [data-voice-bar]")) {
    const link = document.elementFromPoint(x, y)?.closest("a[data-note], button, .wp-widget li");
    document.querySelectorAll(".is-hover").forEach((el) => el !== link && el.classList.remove("is-hover"));
    link?.classList.add("is-hover");
    return;
  }
  const card = cardAt(x, y);
  document.querySelectorAll(".is-hover").forEach((el) => el !== card && el.classList.remove("is-hover"));
  card?.classList.add("is-hover");
  const near = view > 0.5 && !card ? notes.pick(camera, x, y, W, H, 20)?.id : null;
  hoverNote = near ?? null;
  notes.focus(near ?? (openNote || null));
}

function clickAt(x, y) {
  if (!notePanel.hidden) {
    if (overNote(x, y)) return noteClick(document.elementFromPoint(x, y));
    closeNote(); // fora da nota: fecha e o clique segue (pode abrir outra)
  }
  if (document.elementFromPoint(x, y)?.closest("[data-rail-toggle]")) return setRail(!railOpen), null;
  if (overChat(x, y)) return chatClick(document.elementFromPoint(x, y));
  const onBar = voiceBarClick(document.elementFromPoint(x, y));
  if (onBar !== undefined) return onBar;
  if (railOpen && overDock(x, y)) return dockClick(document.elementFromPoint(x, y));
  const card = cardAt(x, y);
  if (card) {
    const touched = JSON.parse(card.dataset.notes || "[]");
    if (touched.length) return showNote(touched[0]);
    if (state.chat) openChat(state.chat);
    return null;
  }
  if (view > 0.5) {
    const node = notes.pick(camera, x, y, W, H, 20);
    if (node?.hub) return null;
    if (node) return showNote(node.id);
    return null;
  }
  const at = robot.getWorldPosition(new THREE.Vector3()).project(camera);
  const rx = ((at.x + 1) / 2) * W;
  const ry = ((1 - at.y) / 2) * H;
  // Clicar no robô leva à cena dois, o workspace (o mapa das notas), e NÃO liga a escuta
  // (pedido dele, 19/12): a fala começa pelo nome ou pela tecla de segurar.
  if (Math.hypot(x - rx, y - ry) < ballR * 1.4) setWorkspace(true);
  return null;
}

// O workspace: a cena dois aberta por ele, que fica até ele voltar pelo botão da barra.
let workspace = false;
const homeButton = document.querySelector("[data-scene-home]");
function setWorkspace(on) {
  workspace = on;
  if (homeButton) homeButton.hidden = !on;
}

// -- a nota aberta ---------------------------------------------------------------------
// Uma janela de vidro no meio da tela, com o texto da nota já em HTML (/api/vault/note).
// Dentro dela: a roda rola, um link para outra nota abre aquela aqui mesmo, o botão de
// cima abre a nota no gestão e o X fecha; clicar fora também fecha. A nota fica acesa no
// grafo enquanto está aberta.
const notePanel = document.querySelector("[data-note-panel]");
const noteBody = document.querySelector("[data-note-body]");
let openNote = "";

function overNote(x, y) {
  if (notePanel.hidden) return false;
  const box = notePanel.getBoundingClientRect();
  return x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
}

const folderOf = (path) => path.split("/").slice(0, -1).join(" / ");
const titleOf = (path) => path.split("/").pop().replace(/\.md$/, "");

function showNote(path) {
  if (!String(path).endsWith(".md")) return { open: `/ia/notas?nota=${encodeURIComponent(path)}` };
  fetch(`/api/vault/note?path=${encodeURIComponent(path)}`, { cache: "no-store" })
    .then((response) => (response.ok ? response.json() : null))
    .then((note) => {
      if (!note) return;
      openNote = note.path;
      document.querySelector("[data-note-title]").textContent = titleOf(note.path);
      document.querySelector("[data-note-folder]").textContent = folderOf(note.path) || "Cofre";
      noteBody.innerHTML = note.html;
      noteBody.querySelectorAll("input").forEach((box) => (box.disabled = true));
      const links = document.querySelector("[data-note-backlinks]");
      links.replaceChildren();
      if (note.backlinks.length) {
        links.append(Object.assign(document.createElement("span"), { textContent: "Ligam para cá" }));
        for (const back of note.backlinks.slice(0, 6)) {
          const a = Object.assign(document.createElement("a"), { textContent: back.title });
          a.dataset.note = back.path;
          links.append(a);
        }
      }
      notePanel.hidden = false;
      noteBody.scrollTop = 0;
      notes.focus(openNote);
    })
    .catch(() => {});
  return null;
}

function closeNote() {
  notePanel.hidden = true;
  openNote = "";
  notes.focus(null);
}

// Um link da nota: o caminho (termina em .md) ou o nome de uma nota; o nome de um
// registro da Gestão (tarefa, contato) abre no gestão.
function linkTarget(link) {
  const target = link.dataset.note || "";
  if (target.endsWith(".md")) return target;
  const found = (notes.data.nodes || []).find((n) => n.title?.toLowerCase() === target.trim().toLowerCase());
  return found ? found.id : target;
}

function noteClick(el) {
  if (!el) return null;
  if (el.closest("[data-note-close]")) return closeNote(), null;
  if (el.closest("[data-note-pin]")) {
    pinNote(openNote);
    return closeNote(), null;
  }
  if (el.closest("[data-note-gestao]")) {
    const path = openNote;
    closeNote();
    return { open: `/ia/notas?nota=${encodeURIComponent(path)}` };
  }
  const link = el.closest("a[data-note]");
  if (link && !link.classList.contains("missing")) return showNote(linkTarget(link));
  return null;
}

// -- os widgets, dentro do wallpaper -----------------------------------------------------
// O Hoje fica no canto de cima à direita: agenda, tarefas e próximos dias, o mesmo miolo
// do widget solto (/widgets/hoje?parte=lista), redesenhado quando os dados mudam.
// Clicar no círculo conclui a tarefa; numa tarefa ou compromisso, abre no gestão; "Nova
// tarefa" pede a caixinha por cima (o wallpaper não recebe teclado). A bandeja liga e
// desliga cada widget (desktop_shell.push_widgets chama window.wallpaperWidgets).
const dock = document.querySelector("[data-dock]");
const hojePanel = document.querySelector('[data-widget-panel="hoje"]');
const hojeList = document.querySelector("[data-hoje-list]");
let dataVersion = null;

function overDock(x, y) {
  for (const el of dock.children) {
    if (el.hidden) continue;
    const box = el.getBoundingClientRect();
    if (x >= box.left && x <= box.right && y >= box.top && y <= box.bottom) return true;
  }
  return false;
}

function dockRects() {
  return [...dock.children]
    .filter((el) => !el.hidden)
    .map((el) => el.getBoundingClientRect())
    .map((b) => [b.left / W, b.top / H, b.right / W, b.bottom / H]);
}

function dayHeader() {
  const now = new Date();
  const weekday = now.toLocaleDateString("pt-BR", { weekday: "long" });
  document.querySelector("[data-hoje-weekday]").textContent = weekday.charAt(0).toUpperCase() + weekday.slice(1);
  document.querySelector("[data-hoje-date]").textContent = now.toLocaleDateString("pt-BR", { day: "numeric", month: "long" });
}

async function loadHoje() {
  if (hojePanel.hidden) return;
  try {
    const response = await fetch("/widgets/hoje?parte=lista", { cache: "no-store" });
    if (!response.ok) return;
    const top = hojeList.scrollTop;
    hojeList.innerHTML = await response.text();
    hojeList.scrollTop = top;
    dayHeader();
    placeColumns();
  } catch {
    // servidor reiniciando: a próxima volta tenta de novo
  }
}

// Os dados mudaram (tarefa criada, concluída, reunião nova): /api/version troca.
async function watchData() {
  try {
    const response = await fetch("/api/version", { cache: "no-store" });
    if (response.ok) {
      const now = (await response.json()).data;
      if (dataVersion !== null && now !== dataVersion) loadHoje(), loadPinned();
      dataVersion = now;
    }
  } catch {
    // idem
  }
}
setInterval(watchData, 3000);

window.wallpaperWidgets = (shown) => {
  touch();
  if ("hoje" in shown) hojePanel.hidden = !shown.hoje;
  loadHoje();
  layout(); // com o trilho fechado, a cena volta para o meio da tela
  placeColumns();
};

async function finishTask(button) {
  const row = button.closest("li");
  button.setAttribute("aria-pressed", "true");
  try {
    const response = await fetch(`/api/c/tarefas/${encodeURIComponent(button.dataset.done)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: "concluida" }),
    });
    if (!response.ok) throw new Error(String(response.status));
    row.dataset.leaving = "";
    setTimeout(loadHoje, 350);
  } catch {
    button.removeAttribute("aria-pressed");
  }
}

// O trilho tem abas (Hoje, Atom e, se houver, as notas fixadas): uma de cada vez, em vez
// de tudo empilhado. A escolhida fica guardada entre uma abertura e outra.
const TAB_KEY = "wallpaper-aba";
const dockTabs = document.querySelector("[data-dock-tabs]");
const tabOf = (el) => (el.classList.contains("wp-pinned") ? "notas" : el.dataset.widgetPanel);

function showTab(name = localStorage.getItem(TAB_KEY) || "hoje") {
  const notes = dock.querySelector(".wp-pinned") !== null;
  if (name === "notas" && !notes) name = "hoje";
  localStorage.setItem(TAB_KEY, name);
  dockTabs.querySelectorAll("[data-dock-tab]").forEach((tab) => {
    tab.classList.toggle("is-on", tab.dataset.dockTab === name);
    if (tab.dataset.dockTab === "notas") tab.hidden = !notes;
  });
  dock.querySelectorAll(":scope > .wp-widget").forEach((el) => el.classList.toggle("is-tab", tabOf(el) === name));
}

function dockClick(el) {
  if (!el) return null;
  const tab = el.closest("[data-dock-tab]");
  if (tab) return showTab(tab.dataset.dockTab), null;
  const onSession = session.click(el);
  if (onSession !== undefined) return onSession;
  const pinned = el.closest(".wp-pinned");
  if (pinned) {
    if (el.closest("[data-pin-close]")) return unpinNote(pinned.dataset.path), null;
    if (el.closest("[data-pin-open]")) return showNote(pinned.dataset.path);
    const link = el.closest("a[data-note]");
    if (link && !link.classList.contains("missing")) return showNote(linkTarget(link));
    return null;
  }
  const done = el.closest("[data-done]");
  if (done) return finishTask(done), null;
  if (el.closest("[data-add-task]")) return { add: "tarefa" };
  const open = el.closest("[data-open-app]");
  if (open) return { open: open.dataset.openApp };
  return null;
}

// Notas fixadas como widget: o botão de alfinete da nota aberta põe a nota na coluna
// dos widgets, embaixo do Hoje, e ela fica lá entre uma abertura e outra (localStorage,
// que o gestão de desktop guarda em data/webview). O título abre a nota inteira; o X tira.
const PINNED_KEY = "wallpaper-notas-fixadas";
const pinnedTemplate = document.querySelector("[data-pinned-template]");
const pinnedPaths = () => JSON.parse(localStorage.getItem(PINNED_KEY) || "[]");

function pinNote(path) {
  if (!path) return;
  const paths = pinnedPaths().filter((p) => p !== path);
  paths.unshift(path);
  localStorage.setItem(PINNED_KEY, JSON.stringify(paths.slice(0, 4))); // cabe até 4
  loadPinned().then(() => showTab("notas"));
}

function unpinNote(path) {
  localStorage.setItem(PINNED_KEY, JSON.stringify(pinnedPaths().filter((p) => p !== path)));
  loadPinned().then(() => showTab());
}

async function loadPinned() {
  const paths = pinnedPaths();
  const kept = new Map([...dock.querySelectorAll(".wp-pinned")].map((el) => [el.dataset.path, el]));
  for (const [path, el] of kept) if (!paths.includes(path)) el.remove();
  for (const path of paths) {
    let note;
    try {
      const response = await fetch(`/api/vault/note?path=${encodeURIComponent(path)}`, { cache: "no-store" });
      if (response.status === 404) {
        unpinNote(path); // a nota sumiu do cofre
        return;
      }
      if (!response.ok) continue;
      note = await response.json();
    } catch {
      continue;
    }
    let card = kept.get(path);
    if (!card) {
      card = pinnedTemplate.content.firstElementChild.cloneNode(true);
      card.dataset.path = path;
    }
    card.querySelector("b").textContent = titleOf(path);
    const body = card.querySelector(".wp-widget-body");
    const top = body.scrollTop;
    body.innerHTML = note.html;
    body.querySelectorAll("input").forEach((box) => (box.disabled = true));
    body.scrollTop = top;
    dock.append(card); // na ordem da lista, na aba Notas
  }
  showTab();
  // Depois do módulo carregar (placeColumns usa o que vem abaixo); o trilho pode ter
  // aparecido ou sumido, então a cena se recentra.
  setTimeout(() => {
    layout();
    placeColumns();
  });
}
setInterval(loadPinned, 120000); // uma nota mudada fora do gestão aparece em até 2 min

dayHeader();
loadHoje();
loadPinned();

// Os widgets abertos (desktop_wallpaper manda onde estão, em 0..1 da tela): as colunas do
// raciocínio e das ações se afastam deles em vez de ficar por baixo.
// O vão do meio encolhe até 40% da altura (o grafo continua no centro, só passa por
// trás das colunas na borda) para cada coluna manter pelo menos 280px.
let avoidRects = [];
window.wallpaperAvoid = (rects) => {
  avoidRects = rects || [];
  placeColumns();
};

function placeColumns() {
  // O painel das colunas vai da borda esquerda até o trilho (--wp-free), e o grafo fica no
  // meio desse espaço: as colunas ficam simétricas em volta dele.
  const free = W - railWidth();
  let side = W * 0.03;
  for (const [x0, , x1] of avoidRects) {
    if ((x0 + x1) / 2 < 0.5) side = Math.max(side, x1 * W + 24);
    else side = Math.max(side, free - x0 * W + 24);
  }
  const room = free - 2 * side;
  const column = Math.max(280, Math.min(380, (room - H * 0.72) / 2));
  const gap = Math.max(H * 0.4, room - 2 * column);
  panel.style.paddingLeft = `${Math.round(side)}px`;
  panel.style.paddingRight = `${Math.round(side)}px`;
  panel.style.gridTemplateColumns = `${Math.round(column)}px ${Math.round(column)}px`;
  panel.style.columnGap = `${Math.round(gap)}px`;
}

let paused = false;
window.wallpaperPause = (value) => {
  paused = Boolean(value);
  if (!paused) last = performance.now();
};

// A voz ("Atom"): desktop_shell.py chama window.wallpaperVoice com o que ouviu. A cena
// desce para o globo com o mapa geral e mostra a frase; o comando vira uma sessão e, quando
// o turno começa, o estado dos agentes assume.
const voice = { until: 0, at: -1e9, text: "", converseUntil: 0, level: 0, levelAt: -1e9, say: "", sayAt: -1e9, speakUntil: 0 };
const LISTEN_FOR = 12000;
const NAME = document.documentElement.dataset.assistant;
window.wallpaperVoice = (event = {}) => {
  touch();
  const now = performance.now();
  if (event.wake) Object.assign(voice, { until: now + LISTEN_FOR, text: "" });
  if (event.partial || event.command) {
    voice.text = event.command || event.partial;
    voice.at = now;
    voice.until = Math.max(voice.until, now + (event.command ? LISTEN_FOR : 4000));
  }
  if (event.done) voice.until = 0;
  if ("level" in event) Object.assign(voice, { level: Number(event.level) || 0, levelAt: now });
  if (event.say) {
    // O que ele fala: a legenda junta os trechos da mesma resposta; "ms" é a estimativa.
    voice.say = event.more && now < voice.speakUntil + 1500 ? `${voice.say} ${event.say}` : event.say;
    voice.sayAt = now;
    voice.speakUntil = Math.max(now, event.more ? voice.speakUntil : 0) + (Number(event.ms) || 2000);
  }
  if (event.speaking) voice.speakUntil = Math.max(voice.speakUntil, now + Number(event.speaking));
  if (event.quiet) voice.speakUntil = 0;
  if ("converse" in event) voice.converseUntil = event.converse ? now + event.converse * 1000 : 0;
  if (event.command) diagram.ask(event.command); // pergunta "como funciona": vira diagrama
};
// -- a barra da voz ----------------------------------------------------------------------
// Fica embaixo da cena, no meio do espaço livre. Mostra, numa linha só: o que ele está
// ouvindo, o que o agente está fazendo (com o progresso) ou o convite para falar. A
// pílula diz quem responde: clicar troca entre Claude e Antigravity (desktop_shell guarda).
const voiceBar = document.querySelector("[data-voice-bar]");
const voiceText = document.querySelector("[data-voice-text]");
const voiceProgress = document.querySelector("[data-voice-progress]");
const voiceAgentName = document.querySelector("[data-voice-agent-name]");
const voiceAgentLogo = document.querySelector("[data-voice-agent-logo]");
const LOGO = (key) => voiceAgentLogo.src.replace(/[^/]+\.svg$/, `${key === "antigravity" ? "antigravity" : "claude"}.svg`);
const VOICE_AGENTS = ["claude", "antigravity"];
let voiceAgent = "claude";
let barState = "";

window.wallpaperAgent = (key) => {
  if (VOICE_AGENTS.includes(key) || /^ia-[0-9a-f]{8}$/.test(key)) voiceAgent = key;
};

const tail = (text, size = 72) => (text.length > size ? `…${text.slice(-size + 1)}` : text);

// -- a presença da voz ------------------------------------------------------------------
// Ouvindo, a onda da barra e o robô seguem o volume do microfone; falando, seguem um
// ritmo de fala (a voz sintetizada não manda volume). A legenda mostra as duas falas.
const wave = document.querySelector("[data-voice-wave]");
const waveCtx = wave.getContext("2d");
const captionBox = document.querySelector("[data-caption]");
const captionWho = document.querySelector("[data-caption-who]");
const captionText = document.querySelector("[data-caption-text]");
const BARS = 9;
const bars = new Array(BARS).fill(0);
let amp = 0; // 0..1, já suavizado
let captionKey = "";

const speakingNow = (now) => now < voice.speakUntil;

function voiceAmp(now, dt) {
  let goal = 0;
  if (speakingNow(now)) goal = 0.3 + 0.6 * Math.abs(Math.sin(elapsed * 9.5) * Math.sin(elapsed * 2.7 + 1));
  else if (now - voice.levelAt < 300) goal = voice.level;
  amp += (goal - amp) * Math.min(1, dt * (goal > amp ? 22 : 9));
  return amp;
}

function drawWave(now, on, speaking) {
  if (wave.dataset.on !== String(on)) wave.dataset.on = String(on);
  if (!on) return;
  wave.dataset.who = speaking ? "atom" : "voce";
  const w = wave.width;
  const h = wave.height;
  waveCtx.clearRect(0, 0, w, h);
  waveCtx.fillStyle = speaking ? "#6ea8ff" : "#ffffff";
  const step = w / BARS;
  for (let i = 0; i < BARS; i++) {
    const mid = 1 - Math.abs(i - (BARS - 1) / 2) / ((BARS - 1) / 2); // mais alto no meio
    const wobble = 0.55 + 0.45 * Math.sin(elapsed * (7 + i * 1.3) + i * 1.9);
    const goal = 0.1 + amp * (0.35 + 0.65 * mid) * wobble;
    bars[i] += (goal - bars[i]) * 0.45;
    const bh = Math.max(4, bars[i] * h);
    waveCtx.beginPath();
    waveCtx.roundRect(i * step + step * 0.25, (h - bh) / 2, step * 0.5, bh, step * 0.25);
    waveCtx.fill();
  }
}

function drawCaption(now, hearing) {
  let who = "";
  let text = "";
  if (hearing && voice.text) [who, text] = ["Você", tail(voice.text, 140)];
  else if (speakingNow(now) || now - voice.sayAt < 1200) [who, text] = voice.say ? [NAME, tail(voice.say, 180)] : ["", ""];
  const key = `${who}|${text}`;
  if (key === captionKey) return;
  captionKey = key;
  captionBox.classList.toggle("is-on", Boolean(text));
  if (!text) return;
  captionBox.dataset.who = who === NAME ? "atom" : "voce";
  captionWho.textContent = who;
  captionText.textContent = text;
}

function drawVoiceBar(now, mode) {
  const hearing = now < voice.until && state.mode === "idle";
  let kind = "idle";
  let text = `Diga “${NAME}” ou segure Ctrl+Espaço`;
  if (hearing) {
    kind = "listening";
    text = voice.text ? tail(voice.text) : "Ouvindo…";
  } else if (mode === "idle" && now < voice.converseUntil) {
    kind = "listening";
    text = "Pode falar, estou ouvindo";
  } else if (mode === "listening") {
    kind = "busy";
    text = voice.text ? tail(voice.text) : "Preparando…";
  } else if (mode === "working" && state.doneAt) {
    kind = "done";
    text = "Pronto";
  } else if (mode === "working") {
    kind = "busy";
    text = state.activity ? state.activity.charAt(0) + state.activity.slice(1).toLowerCase() : "Pensando…";
  }
  const speaking = speakingNow(now);
  if (speaking && kind !== "listening") {
    kind = "speaking";
    text = `${NAME} falando…`;
  }
  drawWave(now, kind === "listening" || speaking, speaking);
  drawCaption(now, hearing);
  const name = mode === "working" && state.agent ? state.agent : NAMES[voiceAgent];
  const key = `${kind}|${text}|${name}`;
  if (key !== barState) {
    barState = key;
    voiceBar.dataset.state = kind;
    voiceText.textContent = text;
    voiceAgentName.textContent = name;
    voiceAgentLogo.src = LOGO(name.toLowerCase());
  }
  const progress = forced() ? (Math.sin(elapsed * 0.5) + 1) / 2 : mode === "working" ? state.progress : 0;
  voiceProgress.style.transform = `scaleX(${progress.toFixed(3)})`;
}

function voiceBarClick(el) {
  if (el?.closest("[data-voice-agent]")) {
    voiceAgent = VOICE_AGENTS[(VOICE_AGENTS.indexOf(voiceAgent) + 1) % VOICE_AGENTS.length];
    barState = "";
    return { agent: voiceAgent };
  }
  if (el?.closest("[data-voice-field]")) return null; // clique não liga a fala
  if (el?.closest("[data-scene-home]")) return setWorkspace(false), null;
  if (el?.closest("[data-chat-toggle]")) return chatPanel.hidden ? openChat() : closeChat(), null;
  return undefined;
}

// -- a conversa ---------------------------------------------------------------------------
// Um painel acima da barra: a última conversa (a que está rodando ou a mais recente), com
// os pedidos, as respostas e, enquanto ele trabalha, o raciocínio e a ação de agora.
const chatPanel = document.querySelector("[data-chat]");
const chatBody = document.querySelector("[data-chat-body]");
const chatTitle = document.querySelector("[data-chat-title]");
const chatLogo = document.querySelector("[data-chat-logo]");
const chatToggle = document.querySelector("[data-chat-toggle]");
let chatId = "";
let chatKey = "";
let chatTimer = 0;

fetch("/api/ai/chats", { cache: "no-store" })
  .then((response) => response.json())
  .then((chats) => {
    const last = [...chats].sort((a, b) => String(b.updated).localeCompare(String(a.updated)))[0];
    if (last && !chatId) chatId = last.id;
  })
  .catch(() => {});

const overChat = (x, y) => {
  if (chatPanel.hidden) return false;
  const box = chatPanel.getBoundingClientRect();
  return x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
};

// O texto de uma resposta para ler na tela: sem a linha falada, sem [[ ]] e sem negrito.
function readable(text, size = 700) {
  const clean = String(text || "")
    .split("\n")
    .filter((line) => !/^\s*para falar:/i.test(line))
    .join("\n")
    .replace(/\[\[([^\]|]+)(\|[^\]]*)?\]\]/g, "$1")
    .replace(/\*\*|__/g, "")
    .replace(/^#+\s*/gm, "")
    .trim();
  return clean.length > size ? `${clean.slice(0, size - 1)}…` : clean;
}

function chatLine(message) {
  const you = message.role === "user";
  const row = document.createElement("article");
  row.className = you ? "wp-chat-you" : "wp-chat-agent";
  if (!you) {
    const who = document.createElement("img");
    who.className = "wp-voice-logo";
    who.src = LOGO(message.role);
    who.alt = "";
    row.append(who);
  }
  const text = document.createElement("p");
  text.textContent = readable(message.text) || (you ? "" : "(sem texto)");
  row.append(text);
  const steps = (message.steps || []).length;
  if (!you && steps) {
    const meta = document.createElement("small");
    meta.textContent = steps === 1 ? "1 ação" : `${steps} ações`;
    row.append(meta);
  }
  return row;
}

function drawChat(chat) {
  const running = Boolean(chat.running);
  const live = running && state.chat === chat.id;
  const key = JSON.stringify([chat.id, chat.messages.length, chat.messages.at(-1)?.text?.length, running, live && state.activity, live && state.thought.length]);
  if (key === chatKey) return;
  chatKey = key;
  chatTitle.textContent = chat.title || "Conversa";
  const agentRole = [...chat.messages].reverse().find((m) => m.role !== "user")?.role || voiceAgent;
  chatLogo.src = LOGO(agentRole);
  // A resposta que ainda está saindo vazia é a mesma coisa que o bloco "agora" embaixo.
  const shown = chat.messages.filter((m) => m.role === "user" || readable(m.text));
  const rows = shown.slice(-12).map(chatLine);
  if (running) {
    const now = document.createElement("article");
    now.className = "wp-chat-live";
    const what = document.createElement("b");
    const step = live ? state.steps.at(-1) : null;
    what.textContent = live && state.activity ? state.activity.charAt(0) + state.activity.slice(1).toLowerCase() : "Raciocinando…";
    now.append(what);
    if (step?.detail) {
      const detail = document.createElement("small");
      detail.textContent = String(step.detail).slice(0, 140);
      now.append(detail);
    }
    if (live && state.thought) {
      const thought = document.createElement("p");
      thought.textContent = lastThought(state.thought, 260);
      now.append(thought);
    }
    rows.push(now);
  }
  const atEnd = chatBody.scrollHeight - chatBody.scrollTop - chatBody.clientHeight < 40;
  chatBody.replaceChildren(...rows);
  if (atEnd || !chatBody.dataset.seen) chatBody.scrollTop = chatBody.scrollHeight;
  chatBody.dataset.seen = "1";
}

async function loadChat() {
  const id = state.chat || chatId;
  if (!id) {
    chatTitle.textContent = "Nenhuma conversa ainda";
    chatBody.replaceChildren();
    return;
  }
  try {
    const response = await fetch(`/api/ai/chats/${encodeURIComponent(id)}`, { cache: "no-store" });
    if (response.ok) drawChat(await response.json());
  } catch {
    // servidor reiniciando: na próxima volta resolve
  }
}

function openChat(id) {
  if (id) chatId = id;
  chatKey = "";
  delete chatBody.dataset.seen;
  chatPanel.hidden = false;
  chatToggle.classList.add("is-on");
  loadChat();
  clearInterval(chatTimer);
  chatTimer = setInterval(loadChat, 1500);
}

function closeChat() {
  chatPanel.hidden = true;
  chatToggle.classList.remove("is-on");
  clearInterval(chatTimer);
}

function chatClick(el) {
  if (el?.closest("[data-chat-close]")) return closeChat(), null;
  if (el?.closest("[data-chat-open]")) return { open: `/ia#${state.chat || chatId}` };
  return null;
}

// Para conferir sem falar: window.wallpaperDiagram("como funciona um reator nuclear?").
// A mesa de trabalho: o agente monta o painel pelas ferramentas painel_*; aqui se
// acompanha pela versão (barato: com a mesma versão a resposta é só {igual: true}).
let boardVersion = -1;
async function followBoard() {
  if (document.hidden) return;
  try {
    const response = await fetch(`/api/atom/painel?versao=${boardVersion}`, { cache: "no-store" });
    const snap = await response.json();
    if (!response.ok || snap.igual) return;
    const first = boardVersion < 0;
    boardVersion = snap.versao;
    if (snap.caixas?.length) {
      touch();
      diagram.showBoard(snap);
    } else if (!first && diagram.boardShown()) {
      diagram.clear();
    }
  } catch {
    // o app reiniciando: tenta de novo na próxima volta
  }
}
setInterval(followBoard, 800);
session.start(() => touch());

window.wallpaperDiagram = (question) => {
  touch();
  diagram.ask(question);
};
diagram.setAvoid(() => [...dock.children].filter((el) => !el.hidden).map((el) => el.getBoundingClientRect()));
const currentMode = () =>
  forced() || (state.mode !== "idle" ? state.mode : performance.now() < voice.until ? "listening" : "idle");

// Para conferir sem agente rodando: /wallpaper#trabalhando, #ouvindo ou #parado.
const forced = () => ({ "#trabalhando": "working", "#ouvindo": "listening", "#parado": "idle" })[location.hash];

let view = 0; // 0 = anéis, 1 = globo (a câmera vai interpolando)
let from = 0;
let to = 0;
let moveStart = 0;
let blinkAt = performance.now() + rand(2000, 5000);
let digitsAt = 0;
let digitsText = "4361602";
let mapShown = 0; // 0 = globo de arame, 1 = o grafo das notas no lugar dele
let last = performance.now();
let elapsed = 0;

function frame(now) {
  requestAnimationFrame(frame);
  if (paused || document.hidden) return;
  const mode = currentMode();
  rest(now, mode);
  const live = now - pointerAt < LIVE_FOR;
  const fps = resting ? FPS.resting : mode === "working" ? FPS.working : live ? FPS.live : FPS.idle;
  if (now - last < 1000 / fps - 2) return;
  const dt = Math.min(0.1, (now - last) / 1000);
  voiceAmp(now, dt);
  last = now;
  elapsed += dt;

  // A câmera anda até o centro do espaço livre (ou até o meio da tela, no descanso).
  const goal = resting ? 0 : railPx / 2;
  if (Math.abs(goal - shift) > 0.5) {
    shift += (goal - shift) * Math.min(1, dt * 2.5);
    camera.left = -W / 2 + shift;
    camera.right = W / 2 + shift;
    camera.updateProjectionMatrix();
  }
  sleepy += ((resting ? 1 : 0) - sleepy) * Math.min(1, dt * 1.5);
  if (resting) {
    cursor.tx = 0; // dormindo, olha para baixo e para o meio
    cursor.ty = -0.35;
  }

  // Ouvindo ou trabalhando: o globo. Parado, só logo depois de escolher uma conversa no
  // widget de sessão, para ver o mapa do projeto dela.
  const target = mode === "idle" && !session.peeking() && !workspace ? 0 : 1;
  if (target !== to) {
    from = view;
    to = target;
    moveStart = now;
  }
  const t = Math.min(1, (now - moveStart) / 1600);
  view = from + (to - from) * ease(t);
  camera.position.y = -gap * view;

  cursor.x += (cursor.tx - cursor.x) * 0.12;
  cursor.y += (cursor.ty - cursor.y) * 0.12;

  if (view < 0.999) animateRings(now, mode, dt);
  if (view > 0.001) animateGlobe(now, mode, dt);
  drawVoiceBar(now, mode); // a barra vale em qualquer cena, parada ou com o globo
  drawCards(view);
  hud.draw(view, hudInfo);
  renderer.render(scene, camera);
}

function animateRings(now, mode, dt) {
  const busy = mode === "listening" ? 2.2 : 1;
  for (const dot of orbiters) {
    const d = dot.userData;
    d.angle += d.speed * dt * busy;
    const r = ringLines[d.ring].userData.r;
    dot.position.set(Math.cos(d.angle) * r, 0, Math.sin(d.angle) * r);
  }
  const pos = dust.geometry.attributes.position;
  const col = dust.geometry.attributes.tint;
  const size = dust.geometry.attributes.size;
  const alpha = dust.geometry.attributes.alpha;
  for (let i = 0; i < DUST; i++) {
    const s = dustSeed[i];
    s.a += s.speed * dt * busy;
    const r = ringMin * 0.6 + s.r * (ringMax * 1.08 - ringMin * 0.6);
    pos.setXYZ(i, Math.cos(s.a) * r, s.y * r, Math.sin(s.a) * r);
    col.setXYZ(i, s.color[0], s.color[1], s.color[2]);
    size.setX(i, s.size);
    const tw = 0.55 + 0.45 * Math.sin(elapsed * s.twinkle + s.phase);
    alpha.setX(i, (s.size > 9 ? 0.2 : 1) * tw * (1 - s.r * 0.35));
  }
  pos.needsUpdate = col.needsUpdate = size.needsUpdate = alpha.needsUpdate = true;

  // O robô flutua, olha para o cursor e pisca; ouvindo, ele pula e olha para cima.
  const bob = Math.sin(elapsed * 1.6) * ballR * 0.06;
  const hop = mode === "listening" ? Math.abs(Math.sin(elapsed * 5)) * ballR * 0.25 : 0;
  robot.position.y = disc.position.y + ballR * 0.62 + bob + hop;
  robot.rotation.y = cursor.x * 0.35;
  robot.rotation.x = -cursor.y * 0.25 + (mode === "listening" ? -0.15 : 0);
  const look = mode === "listening" ? 0.22 : 0;
  eyes.position.x = cursor.x * ballR * 0.28;
  eyes.position.y = ballR * 0.08 + (cursor.y + look) * ballR * 0.18;
  const spread = ballR * 0.27;
  eyeL.position.x = -spread;
  eyeR.position.x = spread;
  let blink = 1;
  if (now > blinkAt) {
    const k = (now - blinkAt) / 140;
    blink = k < 1 ? 1 - Math.sin(k * Math.PI) * 0.9 : 1;
    if (k >= 1) blinkAt = now + rand(2500, 6000);
  }
  // A voz no corpo: os olhos abrem e o robô cresce um pouco com o volume (dele ou seu).
  eyes.scale.y = blink * (1 - sleepy * 0.86) * (1 + amp * 0.45);
  eyes.scale.x = 1 + amp * 0.12;
  robot.scale.setScalar(1 + amp * 0.07);
}

// Qual mapa: o do projeto da sessão que trabalha; parado, o do projeto selecionado no
// widget de sessão; sem projeto selecionado, o geral.
const projects = new Map(); // sessão -> pasta do projeto no cofre ("" sem projeto)
let askingChat = "";
function chooseMap(mode) {
  if (forced()) return loadMap(forced() === "working" ? "Projetos/Aurora - Site + CRM" : "");
  if (mode !== "working" || !state.chat) return loadMap(session.mapFolder());
  if (projects.has(state.chat)) return loadMap(projects.get(state.chat));
  if (askingChat === state.chat) return;
  askingChat = state.chat;
  fetch("/api/ai/chats", { cache: "no-store" })
    .then((response) => response.json())
    .then((chats) => {
      for (const chat of chats) projects.set(chat.id, chat.project ? `Projetos/${chat.project}` : "");
      if (!projects.has(state.chat)) projects.set(state.chat, "");
    })
    .catch(() => {})
    .finally(() => (askingChat = ""));
}

function animateGlobe(now, mode, dt) {
  chooseMap(mode);
  animateMap(now);
  const energy = Math.max(mode === "working" ? 0.4 + state.speaking * 0.6 : 0.2, amp);
  sky.material.uniforms.time.value = elapsed;
  sky.material.uniforms.energy.value = energy;
  // O grafo gira devagar; quando uma nota acende, vira até ela ficar de frente.
  const focus = notes.litNodes(now, 5000).at(-1);
  const spin = notes.group.rotation;
  const handled = now < pointer.until;
  if (handled) {
    spin.y += (pointer.spin - spin.y) * Math.min(1, dt * 10);
    spin.x += (pointer.tilt - spin.x) * Math.min(1, dt * 10);
  } else if (focus) {
    const want = -Math.atan2(focus.pos.x, focus.pos.z);
    spin.y += Math.atan2(Math.sin(want - spin.y), Math.cos(want - spin.y)) * Math.min(1, dt * 2.5);
    spin.x += (0.18 - spin.x) * Math.min(1, dt * 2);
  } else {
    spin.y += dt * (0.08 + state.speaking * 0.35);
    spin.x += (0.18 + Math.sin(elapsed * 0.2) * 0.05 - spin.x) * Math.min(1, dt * 2);
  }
  if (!handled) pointer.zoom += (1 - pointer.zoom) * Math.min(1, dt * 1.5);
  notes.group.scale.setScalar(sphereR * 1.08 * pointer.zoom);
  notes.setPointScale(sphereR * 1.08 * pointer.zoom * camera.position.z * renderer.getPixelRatio());
  sphere.rotation.y += dt * (0.08 + state.speaking * 0.35);
  sphere.rotation.x = 0.18 + Math.sin(elapsed * 0.2) * 0.05;
  const pulse = state.speaking * (0.5 + 0.5 * Math.sin(elapsed * 9));
  sphere.material.uniforms.pulse.value = pulse;
  sphere.scale.setScalar(sphereR * (1 + pulse * 0.012));
  innerGlow.material.opacity = 0.75 + energy * 0.25;

  // O número corre enquanto o agente trabalha.
  if (mode === "working" && now - digitsAt > 70 + (1 - state.speaking) * 60) {
    digitsAt = now;
    digitsText = String(Math.floor(rand(1000000, 9999999)));
  }
  digits.userData.set(digitsText);
  // "Ouvindo" é só a voz; um turno que começou e ainda não fez nada está "preparando".
  const hearing = performance.now() < voice.until && state.mode === "idle";
  caption.userData.set(hearing ? "OUVINDO" : mode === "listening" ? "PREPARANDO" : state.activity || "PENSANDO");
  // Com o mapa, o globo de arame e o número saem e os controles descem para baixo dele.
  const hasMap = notes.data.nodes.length > 0;
  mapShown += ((hasMap ? 1 : 0) - mapShown) * Math.min(1, dt * 3);
  sphere.material.uniforms.dim.value = 1 - mapShown;
  sphere.visible = mapShown < 0.99;
  digits.visible = mapShown < 0.5;
  const drop = mapShown * (sphereR * 1.18 - H * 0.012);
  caption.position.y = -H * 0.012 - drop;

  pill.userData.set(state.agent || "Agente");
  const rowY = -H * 0.058 - drop;
  track.position.y = rowY;
  pill.position.y = rowY;
  const left = track.position.x - track.userData.width / 2;
  pill.position.x = left - H * 0.012 - pill.userData.width / 2;
  const travel = track.userData.width - knob.userData.width - H * 0.012;
  const progress = forced() ? (Math.sin(elapsed * 0.5) + 1) / 2 : state.progress;
  knob.position.set(left + H * 0.006 + knob.userData.width / 2 + travel * progress, rowY, 110);
}

if (forced()) Object.assign(state, SAMPLE);
layout();
window.addEventListener("resize", () => {
  layout();
  placeColumns();
});
setInterval(poll, POLL);
poll();
requestAnimationFrame(frame);
