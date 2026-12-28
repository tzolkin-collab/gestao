// O grafo das notas: o desenho por forças, a legenda e os filtros por grupo.
// Serve a página Notas (o cofre inteiro ou uma pasta) e a aba Notas de uma sessão.

import { api, element } from "./core.js";

export async function openGraph(folder = "") {
  const dialog = document.querySelector("[data-graph-dialog]");
  graphHost = dialog;
  dialog.querySelector("h2").textContent = folder ? `Grafo de ${folder.split("/").pop()}` : "Grafo das notas";
  if (!dialog.open) dialog.showModal();
  drawGraph(await api("GET", `/api/vault/graph${folder ? `?folder=${encodeURIComponent(folder)}` : ""}`));
}

// Grupos do grafo: a coleção do registro ou a pasta central (cor e filtro).
const GRAPH_GROUPS = {
  projetos: "Projetos", tarefas: "Tarefas", reunioes: "Reuniões", contatos: "Contatos",
  metas: "Metas", base: "Base dos projetos", empresa: "Empresa", fontes: "Fontes",
  diario: "Diário", nota: "Outras notas",
};
let graphData = null;
let graphHost = null; // onde o grafo está desenhado: o diálogo do cofre ou a aba Notas
const graphBox = () => graphHost ?? document.querySelector("[data-graph-dialog]");
const graphHidden = () => new Set(JSON.parse(localStorage.getItem("graph-hidden") || '["diario"]'));

function graphLegend(data) {
  const dialog = graphBox();
  let legend = dialog.querySelector("[data-graph-legend]");
  if (!legend) {
    legend = element("div", "graph-legend");
    legend.dataset.graphLegend = "";
    dialog.querySelector("header").after(legend);
  }
  const counts = {};
  data.nodes.forEach((n) => (counts[n.group || "nota"] = (counts[n.group || "nota"] || 0) + 1));
  const off = graphHidden();
  legend.replaceChildren(...Object.entries(GRAPH_GROUPS).filter(([g]) => counts[g]).map(([group, label]) => {
    const button = element("button", `graph-key g-${group}`);
    button.type = "button";
    button.dataset.graphGroup = group;
    button.setAttribute("aria-pressed", String(!off.has(group)));
    button.append(element("i", ""), element("span", "", label), element("b", "", String(counts[group])));
    return button;
  }));
  const relation = element("span", "graph-key-note hint", "Linha tracejada: ligação que vem da Gestão (registro → projeto).");
  legend.append(relation);
}

document.addEventListener("click", (event) => {
  const key = event.target.closest("[data-graph-group]");
  if (!key || !graphData) return;
  const off = graphHidden();
  off.has(key.dataset.graphGroup) ? off.delete(key.dataset.graphGroup) : off.add(key.dataset.graphGroup);
  localStorage.setItem("graph-hidden", JSON.stringify([...off]));
  drawGraph(graphData);
});

// O grafo: as notas se acomodam por forças (ligadas ficam perto, todas se afastam um
// pouco), e a vista se ajusta ao desenho. Roda do mouse dá zoom, arrastar o fundo move,
// arrastar uma nota a reposiciona, passar o mouse destaca as ligações dela, duplo clique
// no fundo reenquadra. Clicar abre a nota.
const SVG_NS = "http://www.w3.org/2000/svg";
const svgEl = (tag, attrs = {}) => {
  const el = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
  return el;
};
const shortTitle = (t) => (t.length > 26 ? `${t.slice(0, 24).trimEnd()}…` : t);

export function drawGraph(data, host = null) {
  if (host) graphHost = host;
  graphData = data;
  graphLegend(data);
  const off = graphHidden();
  data = { ...data, nodes: data.nodes.filter((n) => !off.has(n.group || "nota")) };
  const svg = graphBox().querySelector("[data-graph-svg]");
  svg._graph?.stop();
  svg.replaceChildren();
  svg.classList.remove("focus");

  // Posição inicial em espiral (sempre a mesma para as mesmas notas): sem sorteio, o
  // grafo não muda de cara a cada vez que abre.
  const nodes = data.nodes.map((n, i) => {
    const angle = i * 2.39996, radius = 18 * Math.sqrt(i + 1);
    return { ...n, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius, vx: 0, vy: 0, fixed: false };
  });
  // Quase nenhuma nota tem link: sem isso o grafo vira uma nuvem de pontos soltos.
  // Cada pasta com duas ou mais notas vira um polo, e as notas dela ficam em volta.
  const perFolder = {};
  nodes.forEach((n) => n.folder && (perFolder[n.folder] = (perFolder[n.folder] || 0) + 1));
  const hubs = Object.entries(perFolder)
    .filter(([, count]) => count >= 2)
    .map(([folder], i) => {
      const angle = i * 2.39996, radius = 120 + 30 * i;
      return { id: `pasta:${folder}`, title: folder.split("/").pop(), hub: true, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius, vx: 0, vy: 0 };
    });
  nodes.push(...hubs);
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const edges = data.edges
    .map((e) => ({ a: byId[e.source], b: byId[e.target], relation: e.relation }))
    .filter((e) => e.a && e.b && e.a !== e.b);
  nodes.forEach((n) => {
    const hub = !n.hub && n.folder && byId[`pasta:${n.folder}`];
    if (hub) edges.push({ a: hub, b: n, folder: true, length: 30 + 7 * Math.sqrt(perFolder[n.folder]) });
  });
  const degree = {};
  const near = {};
  nodes.forEach((n) => (near[n.id] = new Set([n.id])));
  edges.forEach(({ a, b, folder }) => {
    if (folder) return void near[b.id].add(a.id);
    degree[a.id] = (degree[a.id] || 0) + 1;
    degree[b.id] = (degree[b.id] || 0) + 1;
    near[a.id].add(b.id);
    near[b.id].add(a.id);
  });
  const links = (n) => edges.filter((e) => !e.folder && (e.a === n || e.b === n)).length;
  const linkCount = Object.fromEntries(nodes.map((n) => [n.id, links(n)]));
  const radius = (n) => (n.hub ? 3 : 5 + Math.min(Math.sqrt(linkCount[n.id] || 0) * 2.4, 9));

  if (!nodes.length) {
    svg.setAttribute("viewBox", "0 0 900 600");
    svg.append(svgEl("text", { x: 450, y: 300, class: "graph-empty" }));
    svg.lastChild.textContent = "Sem notas ainda.";
    return;
  }

  // -- forças -------------------------------------------------------------------
  let alpha = 1;
  function tick() {
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i];
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j];
        let dx = a.x - b.x, dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 > 40000) continue; // longe demais para importar
        if (d2 < 1) (dx = Math.random() - 0.5), (dy = Math.random() - 0.5), (d2 = 1);
        const d = Math.sqrt(d2);
        let push = 320 / d2;
        const room = radius(a) + radius(b) + 10; // não encostam
        if (d < room) push += (room - d) * 0.25 / d;
        const fx = dx * push * alpha, fy = dy * push * alpha;
        a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
      }
    }
    for (const { a, b, folder, length } of edges) {
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = ((d - (folder ? length : 56)) / d) * (folder ? 0.04 : 0.08) * alpha;
      a.vx += dx * pull; a.vy += dy * pull; b.vx -= dx * pull; b.vy -= dy * pull;
    }
    for (const n of nodes) {
      // As soltas sentem mais o centro: ficam em volta do grupo, não nas bordas.
      const gravity = (degree[n.id] ? 0.012 : 0.045) * alpha;
      n.vx -= n.x * gravity; n.vy -= n.y * gravity;
      if (n.fixed) { n.vx = n.vy = 0; continue; }
      n.x += (n.vx *= 0.82);
      n.y += (n.vy *= 0.82);
    }
    alpha = Math.max(alpha * 0.985, 0.002);
  }
  for (let i = 0; i < 200; i++) tick(); // o resto se acomoda na tela

  // -- desenho ------------------------------------------------------------------
  const view = svgEl("g", { class: "graph-view" });
  const edgeLayer = svgEl("g");
  const nodeLayer = svgEl("g");
  view.append(edgeLayer, nodeLayer);
  svg.append(view);
  const lines = edges.map((e) => {
    const line = svgEl("line", { class: e.folder ? "graph-edge folder" : e.relation ? "graph-edge relation" : "graph-edge" });
    e.el = line;
    edgeLayer.append(line);
    return line;
  });
  // Nomes: sempre nas notas com ligação e em grafos pequenos; nas outras, ao chegar perto.
  const fewNodes = nodes.length <= 40;
  for (const n of nodes) {
    if (n.hub) {
      const g = svgEl("g", { class: "graph-hub" });
      const t = svgEl("text", { dy: 4 });
      t.textContent = n.title;
      g.append(t);
      nodeLayer.prepend(g);
      n.el = g;
      continue;
    }
    const g = svgEl("g", { class: `graph-node g-${n.group || "nota"}${linkCount[n.id] || fewNodes ? "" : " minor"}` });
    g.dataset.note = n.id;
    const tip = svgEl("title");
    tip.textContent = n.title;
    const c = svgEl("circle", { r: radius(n) });
    const t = svgEl("text", { class: "graph-label", "data-r": radius(n) });
    t.textContent = shortTitle(n.title);
    g.append(tip, c, t);
    nodeLayer.append(g);
    n.el = g;
  }
  const byWeight = nodes.filter((n) => !n.hub).sort((a, b) => (linkCount[b.id] || 0) - (linkCount[a.id] || 0) || a.title.length - b.title.length);
  let declutterQueued = 0;
  function declutter() {
    declutterQueued = 0;
    const kept = [];
    for (const n of byWeight) {
      n.el.classList.remove("crowded");
      const label = n.el.querySelector("text");
      if (getComputedStyle(label).display === "none") continue;
      const r = label.getBoundingClientRect();
      if (!r.width) continue;
      const box = { l: r.left - 2, r: r.right + 2, t: r.top - 1, b: r.bottom + 1 };
      if (kept.some((k) => box.l < k.r && box.r > k.l && box.t < k.b && box.b > k.t)) n.el.classList.add("crowded");
      else kept.push(box);
    }
  }
  const queueDeclutter = () => declutterQueued || (declutterQueued = requestAnimationFrame(declutter));

  function paint() {
    edges.forEach(({ a, b }, i) => {
      lines[i].setAttribute("x1", a.x.toFixed(1)); lines[i].setAttribute("y1", a.y.toFixed(1));
      lines[i].setAttribute("x2", b.x.toFixed(1)); lines[i].setAttribute("y2", b.y.toFixed(1));
    });
    nodes.forEach((n) => n.el.setAttribute("transform", `translate(${n.x.toFixed(1)} ${n.y.toFixed(1)})`));
    queueDeclutter();
  }
  paint();

  // -- vista: enquadrar, zoom e mover --------------------------------------------
  let drag = null;
  let running = 0;
  let touched = false; // a pessoa mexeu na vista: para de reenquadrar sozinho
  let box = { x: 0, y: 0, w: 900, h: 600 };
  const setBox = () => {
    svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
    const k = 1 / scale(); // unidades do grafo por pixel da tela
    svg.style.setProperty("--k", k.toFixed(3));
    svg.querySelectorAll(".graph-label").forEach((t) => t.setAttribute("y", -(Number(t.dataset.r) + 4 * k)));
    svg.classList.toggle("zoomed", scale() > 1.6);
    if (typeof queueDeclutter === "function") queueDeclutter();
  };
  const size = () => {
    const r = svg.getBoundingClientRect();
    return r.width > 10 && r.height > 10 ? { w: r.width, h: r.height } : { w: 900, h: 600 };
  };
  const scale = () => size().w / box.w;
  function fit() {
    const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
    const pad = 40;
    let x0 = Math.min(...xs) - pad, x1 = Math.max(...xs) + pad;
    let y0 = Math.min(...ys) - pad - 10, y1 = Math.max(...ys) + pad;
    const { w, h } = size();
    let bw = Math.max(x1 - x0, 240), bh = Math.max(y1 - y0, 160);
    // Mesma proporção da área visível, e nunca mais perto que 1,5× (bolinhas gigantes).
    if (bw / bh > w / h) bh = (bw * h) / w; else bw = (bh * w) / h;
    const minW = w / 1.5;
    if (bw < minW) { bh *= minW / bw; bw = minW; }
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    box = { x: cx - bw / 2, y: cy - bh / 2, w: bw, h: bh };
    setBox();
  }
  fit();
  alpha = 0.35;
  animate(true); // termina de se acomodar na tela, reenquadrando junto

  const toGraph = (event) => {
    const r = svg.getBoundingClientRect();
    return { x: box.x + ((event.clientX - r.left) / r.width) * box.w, y: box.y + ((event.clientY - r.top) / r.height) * box.h };
  };
  svg.onwheel = (event) => {
    event.preventDefault();
    touched = true;
    const p = toGraph(event);
    const k = Math.exp(event.deltaY * 0.0015);
    const w = Math.min(Math.max(box.w * k, 120), 8000);
    const f = w / box.w;
    box = { x: p.x - (p.x - box.x) * f, y: p.y - (p.y - box.y) * f, w, h: box.h * f };
    setBox();
  };
  svg.ondblclick = (event) => !event.target.closest(".graph-node") && ((touched = false), fit());

  // Arrastar: no fundo move a vista; numa nota, move a nota (e o resto se reacomoda).
  function animate(refit = false) {
    cancelAnimationFrame(running);
    const step = () => {
      tick();
      paint();
      if (refit && !touched) fit();
      running = alpha > 0.01 || drag?.node ? requestAnimationFrame(step) : 0;
    };
    running = requestAnimationFrame(step);
  }
  svg.onpointerdown = (event) => {
    if (event.button !== 0) return;
    const g = event.target.closest(".graph-node");
    drag = { el: g, node: g ? byId[g.dataset.note] : null, start: toGraph(event), sx: event.clientX, sy: event.clientY, box: { ...box }, moved: false };
    svg.setPointerCapture(event.pointerId);
  };
  svg.onpointermove = (event) => {
    if (!drag) return;
    if (!drag.moved && Math.hypot(event.clientX - drag.sx, event.clientY - drag.sy) < 4) return;
    drag.moved = true;
    touched = true;
    svg.classList.add("dragging");
    if (drag.node) {
      const p = toGraph(event);
      Object.assign(drag.node, { x: p.x, y: p.y, fixed: true });
      alpha = Math.max(alpha, 0.25);
      if (!running) animate();
    } else {
      const r = svg.getBoundingClientRect();
      box.x = drag.box.x - ((event.clientX - drag.sx) / r.width) * box.w;
      box.y = drag.box.y - ((event.clientY - drag.sy) / r.height) * box.h;
      setBox();
    }
  };
  svg.onpointerup = (event) => {
    if (drag?.node) drag.node.fixed = false;
    // Com o ponteiro capturado, o clique do navegador chega ao fundo do grafo e não à
    // nota: soltar sem arrastar abre a nota daqui mesmo.
    if (drag?.el && !drag.moved) {
      const { ctrlKey, metaKey } = event;
      drag.el.dispatchEvent(new MouseEvent("click", { bubbles: true, ctrlKey, metaKey }));
    }
    // O clique que o navegador manda em seguida não faz mais nada (nem abre duas vezes).
    if (drag?.moved || drag?.el) svg.addEventListener("click", (e) => e.stopPropagation(), { capture: true, once: true });
    drag = null;
    svg.classList.remove("dragging");
  };

  // Passar o mouse: a nota, as vizinhas e as ligações entre elas; o resto apaga.
  svg.onpointerover = (event) => {
    const g = event.target.closest(".graph-node");
    if (!g || drag?.moved) return;
    const keep = near[g.dataset.note];
    svg.classList.add("focus");
    nodes.forEach((n) => n.el.classList.toggle("near", keep.has(n.id)));
    edges.forEach((e) => e.el.classList.toggle("near", !e.folder && (e.a.id === g.dataset.note || e.b.id === g.dataset.note)));
    nodes.forEach((n) => n.hub && n.el.classList.toggle("near", keep.has(n.id)));
  };
  svg.onpointerout = (event) => {
    if (!event.target.closest(".graph-node") || event.relatedTarget?.closest?.(".graph-node")) return;
    svg.classList.remove("focus");
  };

  svg._graph = { stop: () => cancelAnimationFrame(running), fit };
}
