// Os visuais dos cartões do Atom (o "visual" de cada caixa, conferido em explain.py):
// número em destaque, gráfico, linha do tempo, cena 3D e desenho livre em HTML+CSS.
// Cores e regras vêm do brandbook (services/brandbook_atom.md); aqui só se desenha.
//
// Tudo cabe na área do cartão e cresce quando o cartão abre grande: o gráfico mostra os
// valores ao passar o mouse, a cena 3D gira com o arrasto. O desenho roda num iframe sem
// script e sem rede (CSP), com as variáveis da marca.

import * as THREE from "three";

const svgNS = "http://www.w3.org/2000/svg";
export const SERIES = ["#8c96ff", "#5fd0b4", "#f2b45c", "#6ba6f2", "#f0646e"];
const COLORS = {
  indigo: "#8c96ff",
  verde: "#5fd0b4",
  ambar: "#f2b45c",
  azul: "#6ba6f2",
  vermelho: "#f0646e",
  branco: "#ececec",
  cinza: "#858585",
  terra: "#3f7fd9",
  lua: "#c9c9c9",
  sol: "#ffb547",
};
const BRAND_CSS = `:root{--accent:#8c96ff;--c1:#8c96ff;--c2:#5fd0b4;--c3:#f2b45c;--c4:#6ba6f2;--c5:#f0646e;--text:#ececec;--text-2:#ababab;--text-3:#858585;--line:rgba(255,255,255,.08);--surface:rgba(17,17,17,.74)}
html,body{margin:0;height:100%;background:transparent;color:var(--text);font:13px/1.4 "Segoe UI Variable Text","Segoe UI",sans-serif;overflow:hidden}
body{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;text-align:center}`;

const fmt = (n) => (Math.abs(n) >= 1000 ? n.toLocaleString("pt-BR", { maximumFractionDigits: 0 }) : n.toLocaleString("pt-BR", { maximumFractionDigits: 2 }));
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};
const svg = (tag, attrs = {}) => {
  const node = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};

// Cada visual devolve o elemento e, se precisar, um "stop" (a cena 3D para de desenhar).
export function render(visual) {
  const box = el("div", `wp-vis wp-vis-${visual.tipo}`);
  let stop = () => {};
  if (visual.tipo === "numero") {
    // Numa linha só: o tamanho da fonte cede quando o valor é longo ("111 m de altura").
    const value = el("b", "wp-vis-value", visual.valor);
    value.style.setProperty("--fit", String(Math.min(1, 9 / Math.max(1, visual.valor.length))));
    box.append(value, el("span", "wp-vis-caption", visual.legenda || ""));
  } else if (visual.tipo === "grafico") {
    box.wpChart = visual;
    box.append(chart(visual));
  } else if (visual.tipo === "tempo") {
    box.append(timeline(visual));
  } else if (visual.tipo === "cena3d") {
    stop = scene(box, visual);
  } else if (visual.tipo === "desenho") {
    box.append(drawing(visual));
  }
  return { node: box, stop };
}

// -- gráfico --------------------------------------------------------------------------

// O gráfico é desenhado no tamanho de verdade da caixa (texto não estica ao abrir).
// O desenho foi feito para 280×160: cresce por inteiro, sem refazer o layout de dentro.
export function refit(box) {
  if (!box?.clientWidth) return;
  if (box.wpChart) box.replaceChildren(chart(box.wpChart, box.clientWidth, box.clientHeight));
  const frame = box.querySelector(".wp-drawing");
  if (frame) frame.style.transform = `translate(-50%, -50%) scale(${Math.min(box.clientWidth / 280, box.clientHeight / 160)})`;
}

function chart(v, W = 276, H = 160) {
  const big = W > 400;
  const pad = { l: big ? 20 : 8, r: big ? 20 : 8, t: big ? 34 : 16, b: big ? 34 : 22 };
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: big ? "wp-chart is-big" : "wp-chart" });
  const all = v.series.flatMap((s) => s.valores);
  const unit = v.unidade ? ` ${v.unidade}` : "";
  if (v.forma === "pizza") {
    const values = v.series[0].valores.map((n) => Math.max(0, n));
    const total = values.reduce((a, b) => a + b, 0) || 1;
    const cx = W / 2;
    const cy = (H - 6) / 2;
    const r = Math.min(cx, cy) - 6;
    let angle = -Math.PI / 2;
    values.forEach((n, i) => {
      const part = (n / total) * Math.PI * 2;
      const a2 = angle + part;
      const large = part > Math.PI ? 1 : 0;
      const p = (a) => `${cx + r * Math.cos(a)} ${cy + r * Math.sin(a)}`;
      const path = svg("path", { d: `M ${cx} ${cy} L ${p(angle)} A ${r} ${r} 0 ${large} 1 ${p(a2)} Z`, fill: SERIES[i % SERIES.length], "data-tip": `${v.rotulos[i] ?? ""}: ${fmt(n)}${unit} (${Math.round((n / total) * 100)}%)` });
      path.style.animationDelay = `${i * 70}ms`;
      root.append(path);
      angle = a2;
    });
    root.append(svg("circle", { cx, cy, r: r * 0.55, fill: "rgba(17,17,17,.92)" }));
    return root;
  }
  const max = Math.max(...all, 0);
  const min = Math.min(...all, 0);
  const span = max - min || 1;
  const n = v.rotulos.length;
  const x = (i) => pad.l + ((W - pad.l - pad.r) * (i + 0.5)) / n;
  const y = (value) => pad.t + (H - pad.t - pad.b) * (1 - (value - min) / span);
  root.append(svg("line", { x1: pad.l, x2: W - pad.r, y1: y(0), y2: y(0), class: "wp-chart-base" }));
  if (v.forma === "barras") {
    const group = (W - pad.l - pad.r) / n;
    const bw = Math.min(28, (group * 0.7) / v.series.length);
    v.series.forEach((s, si) => {
      s.valores.forEach((value, i) => {
        const bx = x(i) - (bw * v.series.length) / 2 + si * bw;
        const top = Math.min(y(value), y(0));
        const bar = svg("rect", { x: bx, y: top, width: Math.max(1, bw - 2), height: Math.max(1, Math.abs(y(value) - y(0))), rx: 2, fill: SERIES[si], "data-tip": `${v.rotulos[i]}${s.nome ? ` · ${s.nome}` : ""}: ${fmt(value)}${unit}` });
        bar.style.animationDelay = `${i * 40}ms`;
        root.append(bar);
      });
    });
  } else {
    v.series.forEach((s, si) => {
      const pts = s.valores.map((value, i) => [x(i), y(value)]);
      const d = pts.map(([px, py], i) => `${i ? "L" : "M"} ${px} ${py}`).join(" ");
      if (v.forma === "area") root.append(svg("path", { d: `${d} L ${pts.at(-1)[0]} ${y(0)} L ${pts[0][0]} ${y(0)} Z`, fill: SERIES[si], "fill-opacity": "0.18" }));
      root.append(svg("path", { d, fill: "none", stroke: SERIES[si], "stroke-width": 2, class: "wp-chart-line" }));
      pts.forEach(([px, py], i) => root.append(svg("circle", { cx: px, cy: py, r: 3, fill: SERIES[si], "data-tip": `${v.rotulos[i]}${s.nome ? ` · ${s.nome}` : ""}: ${fmt(s.valores[i])}${unit}` })));
    });
  }
  const every = Math.ceil(n / Math.max(2, Math.floor((W - pad.l - pad.r) / (big ? 56 : 44))));
  v.rotulos.forEach((label, i) => {
    if (i % every) return;
    const t = svg("text", { x: x(i), y: H - (big ? 12 : 6), class: "wp-chart-label", "text-anchor": "middle" });
    t.textContent = label;
    root.append(t);
  });
  if (v.series.length > 1 || v.unidade) {
    const legend = svg("text", { x: pad.l, y: big ? 18 : 10, class: "wp-chart-label" });
    legend.textContent = [v.series.map((s) => s.nome).filter(Boolean).join(" · "), v.unidade].filter(Boolean).join(" — ");
    root.append(legend);
  }
  return root;
}

// -- linha do tempo -------------------------------------------------------------------

function timeline(v) {
  const list = el("ol", "wp-time");
  v.itens.forEach((item, i) => {
    const li = el("li");
    li.style.animationDelay = `${i * 80}ms`;
    li.append(el("b", "", item.quando), el("span", "", item.texto));
    list.append(li);
  });
  return list;
}

// -- desenho livre --------------------------------------------------------------------

function drawing(v) {
  const frame = document.createElement("iframe");
  frame.className = "wp-drawing";
  frame.setAttribute("sandbox", ""); // sem script, sem formulário, sem navegação
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("tabindex", "-1");
  const csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'";
  frame.srcdoc = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${csp}"><style>${BRAND_CSS}\n${v.css}</style><body>${v.html}</body>`;
  return frame;
}

// -- cena 3D --------------------------------------------------------------------------

const live = new Set(); // as cenas na tela: um laço só desenha todas
let ticking = false;

function scene(box, v) {
  const canvas = el("canvas", "wp-3d");
  const labels = el("div", "wp-3d-labels");
  box.append(canvas, labels);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(2, devicePixelRatio));
  const world = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 300 / 170, 0.1, 100);
  world.add(new THREE.AmbientLight(0xffffff, 0.45));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(4, 5, 6);
  world.add(sun);
  const pivot = new THREE.Group();
  world.add(pivot);
  const items = v.objetos.map((o) => {
    const s = o.tamanho;
    const geometry = {
      esfera: () => new THREE.SphereGeometry(s * 0.5, 40, 24),
      cubo: () => new THREE.BoxGeometry(s, s, s),
      cilindro: () => new THREE.CylinderGeometry(s * 0.35, s * 0.35, s, 32),
      cone: () => new THREE.ConeGeometry(s * 0.4, s, 32),
      anel: () => new THREE.RingGeometry(s * 0.45, s * 0.5, 64),
      toro: () => new THREE.TorusGeometry(s * 0.45, s * 0.08, 16, 64),
    }[o.forma]();
    const color = new THREE.Color(COLORS[o.cor] || COLORS.indigo);
    const material = new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.1, side: o.forma === "anel" ? THREE.DoubleSide : THREE.FrontSide, emissive: o.cor === "sol" ? color : 0x000000, emissiveIntensity: o.cor === "sol" ? 0.8 : 0 });
    const mesh = new THREE.Mesh(geometry, material);
    if (o.forma === "anel") mesh.rotation.x = -Math.PI / 2.4;
    mesh.position.set(...o.pos);
    pivot.add(mesh);
    let tag = null;
    if (o.rotulo) {
      tag = el("span", "", o.rotulo);
      labels.append(tag);
    }
    return { o, mesh, tag, phase: Math.random() * Math.PI * 2 };
  });
  // A câmera recua o bastante para caber tudo (órbitas incluídas).
  const reach = Math.max(
    1.5,
    ...items.map(({ o }) => (o.orbita ? Math.hypot(...(v.objetos[o.orbita.centro]?.pos || [0, 0, 0])) + o.orbita.raio : Math.hypot(...o.pos)) + o.tamanho / 2),
  );
  const state = { yaw: 0.6, pitch: 0.38, dist: reach * 2.4, spin: 0.12, box, canvas, renderer, world, camera, items, labels, pivot };
  live.add(state);
  if (!ticking) {
    ticking = true;
    requestAnimationFrame(tick);
  }
  box.wpScene = state;
  return () => {
    live.delete(state);
    renderer.dispose();
  };
}

export function spin(box, dx, dy) {
  const state = box?.wpScene;
  if (!state) return;
  state.yaw -= dx * 0.008;
  state.pitch = Math.max(-1.2, Math.min(1.2, state.pitch + dy * 0.006));
  state.spin = 0; // quem arrastou decide o ângulo; o giro automático para
}

let last = performance.now();
function tick(now) {
  const dt = Math.min(0.05, (now - last) / 1000);
  last = now;
  if (!live.size) {
    ticking = false;
    return;
  }
  for (const s of live) {
    if (!s.canvas.isConnected) {
      live.delete(s);
      s.renderer.dispose();
      continue;
    }
    const w = s.box.clientWidth;
    const h = s.box.clientHeight;
    if (!w || !h) continue;
    if (s.canvas.width !== Math.round(w * s.renderer.getPixelRatio())) {
      s.renderer.setSize(w, h, false);
      s.camera.aspect = w / h;
      s.camera.updateProjectionMatrix();
    }
    s.yaw += s.spin * dt;
    for (const it of s.items) {
      if (it.o.gira) it.mesh.rotation.y += dt * 0.6;
      if (it.o.orbita) {
        const center = s.items[it.o.orbita.centro]?.mesh.position || new THREE.Vector3();
        it.phase += ((Math.PI * 2) / it.o.orbita.segundos) * dt;
        it.mesh.position.set(center.x + Math.cos(it.phase) * it.o.orbita.raio, center.y, center.z + Math.sin(it.phase) * it.o.orbita.raio);
      }
    }
    s.camera.position.set(Math.sin(s.yaw) * Math.cos(s.pitch) * s.dist, Math.sin(s.pitch) * s.dist, Math.cos(s.yaw) * Math.cos(s.pitch) * s.dist);
    s.camera.lookAt(0, 0, 0);
    s.renderer.render(s.world, s.camera);
    for (const it of s.items) {
      if (!it.tag) continue;
      const p = it.mesh.getWorldPosition(new THREE.Vector3()).project(s.camera);
      it.tag.style.transform = `translate(${((p.x + 1) / 2) * w}px, ${((1 - p.y) / 2) * h + 14}px) translateX(-50%)`;
      it.tag.style.opacity = p.z < 1 ? "1" : "0";
    }
  }
  requestAnimationFrame(tick);
}
