// O grafo das notas em 3D: cada pasta vira um grupo de notas que brilha na cor do grupo,
// as ligações entre grupos são curvas finas com partículas andando por elas.
//
// `NoteGraph` é o desenho (posições, brilho, partículas, destaque); só o wallpaper
// (wallpaper.js) o usa, no lugar do globo, e cuida do mouse e da câmera. O grafo existe só
// ali: o gestão não tem mais grafo de notas.
//
// Os grupos e as cores são os das pastas do cofre; o Diário fica escondido por padrão
// (localStorage "graph-hidden") e cada pasta com duas ou mais notas vira um polo.

import * as THREE from "three";

export const GROUP_COLORS = {
  projetos: "#a785c1", tarefas: "#6c9b7d", reunioes: "#5b97bd", contatos: "#d7813e",
  metas: "#cb912f", base: "#cd749f", empresa: "#e16f64", fontes: "#bb846c",
  diario: "#91918e", nota: "#9fa3b8",
};
const ORDER = Object.keys(GROUP_COLORS);
const MAX_NODES = 600;
const MAX_PARTICLES = 1600;

// As cores do gestão são suaves (fundo claro); no escuro, com brilho, ganham saturação.
export function glowColor(group) {
  const color = new THREE.Color(GROUP_COLORS[group] || GROUP_COLORS.nota);
  const hsl = {};
  color.getHSL(hsl);
  return color.setHSL(hsl.h, Math.min(1, hsl.s * 1.5 + 0.18), 0.64);
}

// Sorteio fixo por nome: o mesmo cofre desenha sempre o mesmo grafo.
function hash(text) {
  let h = 2166136261;
  for (const ch of String(text)) {
    h ^= ch.codePointAt(0);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 100003) / 100003;
}

function fibonacci(i, n, radius) {
  const y = n > 1 ? 1 - (2 * (i + 0.5)) / n : 0;
  const ring = Math.sqrt(Math.max(0, 1 - y * y));
  const turn = i * 2.39996;
  return new THREE.Vector3(Math.cos(turn) * ring * radius, y * radius * 0.75, Math.sin(turn) * ring * radius);
}

// -- disposição --------------------------------------------------------------------------

export function layoutGraph(data, { hidden = new Set(), max = MAX_NODES } = {}) {
  const degree = {};
  for (const e of data.edges || []) {
    degree[e.source] = (degree[e.source] || 0) + 1;
    degree[e.target] = (degree[e.target] || 0) + 1;
  }
  const picked = (data.nodes || [])
    .filter((n) => !hidden.has(n.group || "nota"))
    .sort((a, b) => (degree[b.id] || 0) - (degree[a.id] || 0) || String(a.id).localeCompare(String(b.id)))
    .slice(0, max);
  const notes = picked.map((n) => ({
    id: n.id, title: n.title || String(n.id).split("/").pop().replace(/\.md$/, ""),
    group: n.group || "nota", folder: n.folder || "", links: 0, neighbors: new Set(),
  }));
  const byId = new Map(notes.map((n) => [n.id, n]));
  const edges = [];
  for (const e of data.edges || []) {
    const a = byId.get(e.source);
    const b = byId.get(e.target);
    if (!a || !b || a === b) continue;
    edges.push({ a, b, kind: e.relation ? "relation" : "link" });
    a.links++;
    b.links++;
    a.neighbors.add(b.id);
    b.neighbors.add(a.id);
  }

  // Cada pasta com duas ou mais notas vira um polo, na cor do grupo que mais aparece nela.
  const folders = new Map();
  // As notas soltas na raiz do cofre também formam um grupo, senão viram uma nuvem no meio.
  for (const n of notes) folders.set(n.folder || "", [...(folders.get(n.folder || "") || []), n]);
  const hubs = [];
  for (const [folder, members] of folders) {
    if (members.length < 2) continue;
    const count = {};
    members.forEach((m) => (count[m.group] = (count[m.group] || 0) + 1));
    const group = Object.entries(count).sort((x, y) => y[1] - x[1])[0][0];
    const hub = {
      id: `pasta:${folder}`, title: folder ? folder.split("/").pop() : "Notas soltas", group, folder, hub: true,
      links: members.length, members, neighbors: new Set(members.map((m) => m.id)),
    };
    hubs.push(hub);
    for (const m of members) {
      m.hubRef = hub;
      m.neighbors.add(hub.id);
      edges.push({ a: hub, b: m, kind: "folder" });
    }
  }
  const titles = {};
  hubs.forEach((hub) => (titles[hub.title] = (titles[hub.title] || 0) + 1));
  for (const hub of hubs) {
    const parts = hub.folder.split("/");
    if (titles[hub.title] > 1 && parts.length > 1) hub.title = `${parts.at(-2)} · ${hub.title}`;
  }
  hubs.sort((x, y) => ORDER.indexOf(x.group) - ORDER.indexOf(y.group) || x.title.localeCompare(y.title));
  hubs.forEach((hub, i) => (hub.pos = fibonacci(i, hubs.length, 2.2)));
  for (const n of notes) {
    const dir = new THREE.Vector3(hash(n.id) - 0.5, hash(`${n.id}~`) - 0.5, hash(`~${n.id}`) - 0.5).normalize();
    n.pos = n.hubRef
      ? n.hubRef.pos.clone().addScaledVector(dir, 0.22 + 0.2 * hash(`r${n.id}`))
      : dir.multiplyScalar(0.6 + 1.2 * hash(`r${n.id}`));
  }
  const all = [...hubs, ...notes];
  simulate(all, edges);

  // Centro no meio e o grupo mais longe no raio 1: a câmera enquadra sempre do mesmo jeito.
  const center = new THREE.Vector3();
  all.forEach((n) => center.add(n.pos));
  center.divideScalar(all.length || 1);
  let far = 0.001;
  for (const n of all) far = Math.max(far, n.pos.sub(center).length());
  all.forEach((n) => n.pos.multiplyScalar(1 / far));

  // A teia de cada grupo: cada nota ligada às duas mais perto (só desenho, sem filtro).
  const seen = new Set();
  for (const hub of hubs) {
    for (const a of hub.members) {
      const near = hub.members
        .filter((b) => b !== a)
        .sort((x, y) => x.pos.distanceToSquared(a.pos) - y.pos.distanceToSquared(a.pos))
        .slice(0, 3);
      for (const b of near) {
        const key = a.id < b.id ? `${a.id}|${b.id}` : `${b.id}|${a.id}`;
        if (!seen.has(key)) seen.add(key) && edges.push({ a, b, kind: "mesh" });
      }
    }
  }
  return { nodes: all, edges, byId: new Map(all.map((n) => [n.id, n])) };
}

const reachOf = (hub) => 0.3 + 0.075 * Math.sqrt(hub.members.length);

// Forças: todas se afastam, as ligadas se puxam, cada nota fica perto do polo da pasta.
function simulate(all, edges, rounds = 260) {
  all.forEach((n, i) => (n.index = i));
  const speed = all.map(() => new THREE.Vector3());
  const d = new THREE.Vector3();
  for (let round = 0; round < rounds; round++) {
    const heat = 1 - round / rounds;
    for (let i = 0; i < all.length; i++) {
      for (let j = i + 1; j < all.length; j++) {
        d.subVectors(all[i].pos, all[j].pos);
        let l2 = d.lengthSq();
        if (l2 > 9) continue;
        if (l2 < 1e-4) {
          d.set(hash(`${i}.${j}`) - 0.5, 0.2, hash(`${j}.${i}`) - 0.5);
          l2 = 1e-4;
        }
        const push = ((all[i].hub && all[j].hub ? 0.2 * Math.sqrt(all[i].members.length + all[j].members.length) : 0.004) / l2) * heat;
        d.multiplyScalar(push / Math.sqrt(l2));
        speed[i].add(d);
        speed[j].sub(d);
      }
    }
    for (const e of edges) {
      const folder = e.kind === "folder";
      const rest = folder ? 0.12 + 0.03 * Math.sqrt(e.a.members.length) : 1.2;
      d.subVectors(e.b.pos, e.a.pos);
      const length = d.length() || 1e-3;
      d.multiplyScalar(((length - rest) / length) * (folder ? 0.12 : 0.006) * heat);
      speed[e.a.index].add(d);
      speed[e.b.index].sub(d);
    }
    all.forEach((n, i) => {
      speed[i].addScaledVector(n.pos, -0.012 * heat).multiplyScalar(0.78).clampLength(0, 0.18);
      n.pos.add(speed[i]);
    });
    // Cada grupo fica compacto em volta do polo: as ligações com outros grupos viram os
    // feixes longos entre eles, em vez de puxar notas para o meio.
    const hubs = all.filter((n) => n.hub);
    for (let i = 0; i < hubs.length; i++) {
      for (let j = i + 1; j < hubs.length; j++) {
        d.subVectors(hubs[i].pos, hubs[j].pos);
        const room = reachOf(hubs[i]) + reachOf(hubs[j]) + 0.25; // grupos não se sobrepõem
        const length = d.length() || 1e-3;
        if (length < room) {
          d.multiplyScalar(((room - length) / length) * 0.5);
          hubs[i].pos.add(d);
          hubs[j].pos.sub(d);
        }
      }
    }
    for (const n of all) {
      if (!n.hubRef) continue;
      d.subVectors(n.pos, n.hubRef.pos);
      const reach = reachOf(n.hubRef);
      if (d.length() > reach) n.pos.copy(n.hubRef.pos).addScaledVector(d.normalize(), reach);
    }
  }
}

// -- desenho -----------------------------------------------------------------------------

const POINT_VERTEX = `
  attribute vec3 tint;
  attribute float size;
  attribute float alpha;
  uniform float scale;
  varying vec3 vTint;
  varying float vAlpha;
  void main() {
    vTint = tint;
    vAlpha = alpha;
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_PointSize = size * scale / max(0.05, -mv.z);
    gl_Position = projectionMatrix * mv;
  }`;
const POINT_FRAGMENT = `
  varying vec3 vTint;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord * 2.0 - 1.0);
    if (d > 1.0) discard;
    float core = smoothstep(0.3, 0.12, d);
    float body = smoothstep(0.4, 0.33, d);
    float rim = body * smoothstep(0.2, 0.38, d);
    float halo = pow(1.0 - d, 2.6) * 0.5;
    vec3 color = mix(vTint, vec3(1.0), core * 0.75 + rim * 0.25);
    gl_FragColor = vec4(color, vAlpha * max(body * (0.55 + rim * 0.45 + core * 0.4), halo));
  }`;

function pointCloud(count) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geometry.setAttribute("tint", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geometry.setAttribute("size", new THREE.BufferAttribute(new Float32Array(count), 1));
  geometry.setAttribute("alpha", new THREE.BufferAttribute(new Float32Array(count), 1));
  geometry.setDrawRange(0, 0);
  const material = new THREE.ShaderMaterial({
    uniforms: { scale: { value: 900 } },
    vertexShader: POINT_VERTEX,
    fragmentShader: POINT_FRAGMENT,
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geometry, material);
  points.frustumCulled = false;
  return points;
}

const BASE_EDGE = { link: 0.2, relation: 0.16, folder: 0.16, mesh: 0.1 };
const CURVE_STEPS = 14;

export class NoteGraph {
  constructor() {
    this.group = new THREE.Group();
    this.dots = pointCloud(MAX_NODES + 200);
    this.sparks = pointCloud(MAX_PARTICLES);
    this.lines = new THREE.LineSegments(
      new THREE.BufferGeometry(),
      new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }),
    );
    this.lines.frustumCulled = false;
    this.group.add(this.lines, this.sparks, this.dots);
    this.data = { nodes: [], edges: [], byId: new Map() };
    this.flows = []; // as partículas, uma por ligação (setData)
    this.focused = null;
    this.lit = new Map(); // id → quando acendeu (o agente leu ou escreveu a nota)
    this.opacity = 1;
    this.built = 0;
  }

  // Câmera em perspectiva: a altura da tela em pixels e o campo de visão.
  setScale(heightPx, fovDeg) {
    this.setPointScale(heightPx / (2 * Math.tan(THREE.MathUtils.degToRad(fovDeg) / 2)));
  }

  // Direto: o tamanho na tela é tamanho × valor ÷ distância da câmera (câmera ortográfica:
  // escala do grupo × distância da câmera × pixels por ponto).
  setPointScale(value) {
    this.dots.material.uniforms.scale.value = value;
    this.sparks.material.uniforms.scale.value = value;
  }

  setData(data, hidden = new Set()) {
    this.data = layoutGraph(data, { hidden });
    this.built = performance.now();
    const { nodes, edges } = this.data;
    nodes.forEach((n, i) => {
      n.slot = i;
      n.color = glowColor(n.group);
      n.size = n.hub ? 0.2 : 0.052 + 0.011 * Math.min(Math.sqrt(n.links), 4);
      n.alpha = 0;
      n.born = this.built + (n.hub ? 0 : 120) + i * 7;
    });

    // Ligações: entre grupos diferentes, curvas que passam perto do centro (os feixes da
    // imagem); dentro do grupo, retas.
    const positions = [];
    const colors = [];
    let vertex = 0;
    for (const e of edges) {
      const crossing = (e.kind === "link" || e.kind === "relation") && e.a.hubRef !== e.b.hubRef;
      e.control = e.a.pos.clone().add(e.b.pos).multiplyScalar(crossing ? 0.45 : 0.5);
      e.steps = crossing ? CURVE_STEPS : 1;
      e.first = vertex;
      e.base = BASE_EDGE[e.kind];
      e.alpha = 0;
      let last = e.a.pos;
      for (let k = 1; k <= e.steps; k++) {
        const next = this.along(e, k / e.steps, new THREE.Vector3());
        positions.push(last.x, last.y, last.z, next.x, next.y, next.z);
        const c0 = e.a.color.clone().lerp(e.b.color, (k - 1) / e.steps);
        const c1 = e.a.color.clone().lerp(e.b.color, k / e.steps);
        colors.push(c0.r, c0.g, c0.b, 0, c1.r, c1.g, c1.b, 0);
        last = next;
        vertex += 2;
      }
      e.count = vertex - e.first;
    }
    this.lines.geometry.dispose();
    this.lines.geometry = new THREE.BufferGeometry();
    this.lines.geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    this.lines.geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 4));

    // Partículas: duas por ligação, uma por pasta (mais devagar), até o limite.
    this.flows = [];
    for (const e of edges) {
      const many = e.kind === "link" ? 2 : e.kind === "relation" || e.kind === "folder" ? 1 : 0;
      for (let k = 0; k < many && this.flows.length < MAX_PARTICLES; k++) {
        this.flows.push({ edge: e, phase: hash(`${e.a.id}>${e.b.id}${k}`), speed: (e.kind === "folder" ? 0.12 : 0.22) * (0.7 + 0.6 * hash(`${k}${e.b.id}`)) });
      }
    }
    const sparkTint = this.sparks.geometry.attributes.tint;
    const sparkSize = this.sparks.geometry.attributes.size;
    this.flows.forEach((f, i) => {
      const c = f.edge.a.color.clone().lerp(f.edge.b.color, hash(i)).lerp(new THREE.Color(1, 1, 1), 0.35);
      sparkTint.setXYZ(i, c.r, c.g, c.b);
      sparkSize.setX(i, f.edge.kind === "folder" ? 0.022 : 0.03);
    });
    sparkTint.needsUpdate = sparkSize.needsUpdate = true;
    this.sparks.geometry.setDrawRange(0, this.flows.length);
    this.dots.geometry.setDrawRange(0, nodes.length);
    const pos = this.dots.geometry.attributes.position;
    const tint = this.dots.geometry.attributes.tint;
    nodes.forEach((n) => {
      pos.setXYZ(n.slot, n.pos.x, n.pos.y, n.pos.z);
      tint.setXYZ(n.slot, n.color.r, n.color.g, n.color.b);
    });
    pos.needsUpdate = tint.needsUpdate = true;
  }

  along(edge, t, out) {
    const u = 1 - t;
    return out
      .copy(edge.a.pos).multiplyScalar(u * u)
      .addScaledVector(edge.control, 2 * u * t)
      .addScaledVector(edge.b.pos, t * t);
  }

  focus(id) {
    this.focused = id && this.data.byId.has(id) ? this.data.byId.get(id) : null;
  }

  light(ids, now = performance.now()) {
    for (const id of ids) if (this.data.byId.has(id) && !this.lit.has(id)) this.lit.set(id, now);
  }

  litNodes(now, within = 6000) {
    return [...this.lit].filter(([, since]) => now - since < within).map(([id]) => this.data.byId.get(id)).filter(Boolean);
  }

  update(now) {
    const { nodes, edges } = this.data;
    const focus = this.focused;
    const keep = focus ? new Set([focus.id, ...focus.neighbors]) : null;
    const pos = this.dots.geometry.attributes.position;
    const tint = this.dots.geometry.attributes.tint;
    const size = this.dots.geometry.attributes.size;
    const alpha = this.dots.geometry.attributes.alpha;
    const white = new THREE.Color(1, 1, 1);
    const mixed = new THREE.Color();
    for (const n of nodes) {
      const grow = Math.min(1, Math.max(0, (now - n.born) / 600));
      const since = this.lit.get(n.id);
      const glowing = since !== undefined && now - since < 8000;
      const target = (keep && !keep.has(n.id) ? 0.12 : n.hub ? 0.75 : 0.95) * grow;
      n.alpha += (target - n.alpha) * 0.18;
      const pulse = glowing ? 1.55 + 0.25 * Math.sin((now - since) / 140) : n === focus ? 1.35 : 1;
      size.setX(n.slot, n.size * pulse * (0.4 + 0.6 * grow));
      alpha.setX(n.slot, (glowing ? 1 : n.alpha) * this.opacity);
      mixed.copy(n.color).lerp(white, glowing ? 0.65 : 0);
      tint.setXYZ(n.slot, mixed.r, mixed.g, mixed.b);
      // Respira um pouco: o grafo não fica parado.
      const wobble = 0.006 * Math.sin(now / 1300 + n.slot);
      pos.setXYZ(n.slot, n.pos.x, n.pos.y + wobble, n.pos.z);
    }
    pos.needsUpdate = tint.needsUpdate = size.needsUpdate = alpha.needsUpdate = true;

    const color = this.lines.geometry.attributes.color;
    if (color) {
      for (const e of edges) {
        const touches = focus && (e.a === focus || e.b === focus);
        const lit = this.lit.has(e.a.id) || this.lit.has(e.b.id);
        const grow = Math.min(1, Math.max(0, (now - Math.max(e.a.born, e.b.born)) / 700));
        const target = (focus ? (touches ? 0.85 : 0.03) : lit ? Math.max(e.base, 0.6) : e.base) * grow;
        if (Math.abs(target - e.alpha) < 0.002) continue;
        e.alpha += (target - e.alpha) * 0.18;
        for (let v = e.first; v < e.first + e.count; v++) color.setW(v, e.alpha * this.opacity);
        color.needsUpdate = true;
      }
    }

    const sparkPos = this.sparks.geometry.attributes.position;
    const sparkAlpha = this.sparks.geometry.attributes.alpha;
    const at = new THREE.Vector3();
    this.flows.forEach((f, i) => {
      const t = (now / 1000 * f.speed + f.phase) % 1;
      this.along(f.edge, t, at);
      sparkPos.setXYZ(i, at.x, at.y, at.z);
      const dim = focus && f.edge.a !== focus && f.edge.b !== focus ? 0.05 : 0.9;
      sparkAlpha.setX(i, dim * Math.sin(Math.PI * t) * Math.min(1, f.edge.alpha * 4) * this.opacity);
    });
    sparkPos.needsUpdate = sparkAlpha.needsUpdate = true;
  }

  // Onde a nota cai na tela (px, origem no canto de cima) e se está de frente.
  screen(node, camera, width, height, out = new THREE.Vector3()) {
    out.copy(node.pos).applyMatrix4(this.group.matrixWorld);
    const depth = out.clone().sub(camera.position).length();
    out.project(camera);
    return { x: (out.x * 0.5 + 0.5) * width, y: (-out.y * 0.5 + 0.5) * height, depth, inside: out.z < 1 };
  }

  pick(camera, x, y, width, height, radius = 18) {
    let best = null;
    let bestDistance = radius;
    for (const n of this.data.nodes) {
      if (n.alpha < 0.05) continue;
      const p = this.screen(n, camera, width, height);
      if (!p.inside) continue;
      const reach = Math.max(radius, (n.hub ? 26 : 10) * (3 / p.depth));
      const d = Math.hypot(p.x - x, p.y - y);
      if (d < reach && d < bestDistance + (n.hub ? 0 : 6)) {
        best = n;
        bestDistance = d;
      }
    }
    return best;
  }

  dispose() {
    for (const object of [this.dots, this.sparks, this.lines]) {
      object.geometry.dispose();
      object.material.dispose();
    }
  }
}
