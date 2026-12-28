// O que todo quadro do Atom recebe ao ser aberto (atom_desk.framed injeta este arquivo):
//
// 1. Partes ao vivo. O agente desenha o quadro aos poucos com painel_acrescentar; cada
//    parte fica no arquivo como <template data-q-parte> e é aplicada aqui ao abrir. Com a
//    janela aberta, a parte nova chega por mensagem e entra animada, sem recarregar. Uma
//    parte pode trocar o conteúdo de um lugar (modo "trocar"): é como ele melhora ao vivo.
// 2. q3d: um modelo 3D montável por peças, desenhado em canvas (sem biblioteca e sem rede,
//    que a moldura não tem). Peças por fora e por dentro, modos de vista (sólido, raio-X,
//    corte), camadas, painel de cada peça, líquido nos tanques e efeitos animados (chama,
//    vapor, bolhas, fluxo). O agente declara; ele gira, abre, separa e mexe em cada peça.
(() => {
  // -- partes ---------------------------------------------------------------------------
  let applied = 0;

  function part(html, where, live, mode) {
    const holder = document.createElement("template");
    holder.innerHTML = html;
    const piece = holder.content;
    // Script que veio por innerHTML não roda: troca por um novo, que roda ao entrar.
    piece.querySelectorAll("script").forEach((old) => {
      const fresh = document.createElement("script");
      for (const a of old.attributes) fresh.setAttribute(a.name, a.value);
      fresh.textContent = old.textContent;
      old.replaceWith(fresh);
    });
    const fresh = [...piece.children].filter((el) => !["SCRIPT", "STYLE"].includes(el.tagName));
    let target = null;
    try {
      target = where ? document.querySelector(where) : null;
    } catch {
      target = null;
    }
    const found = Boolean(target);
    target = target || document.querySelector("[data-q-partes]") || document.querySelector(".q-page") || document.body;
    if (live) fresh.forEach((el) => el.classList.add("q-entra"));
    if (mode === "trocar" && found) target.replaceChildren();
    target.append(piece);
    if (live && fresh.length) fresh.at(-1).scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function boot() {
    document.querySelectorAll("template[data-q-parte]").forEach((saved) => {
      part(saved.innerHTML, saved.dataset.em, false, saved.dataset.modo);
      applied = Math.max(applied, Number(saved.dataset.qParte) + 1 || applied + 1);
      saved.remove();
    });
  }
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", boot);
  else boot();

  addEventListener("message", (event) => {
    const m = event.data || {};
    if (m.gestao !== "partes") return;
    for (const item of m.itens || []) {
      if (item.n < applied) continue; // já veio no arquivo
      try {
        part(item.html, item.em, true, item.modo);
      } catch (error) {
        console.error(error);
      }
      applied = item.n + 1;
    }
  });

  // -- vídeo ----------------------------------------------------------------------------
  // <figure class="q-video"><video src="q-video:nome"></video></figure> ganha o tocador
  // daqui: os controles do navegador não respondem ao mouse do wallpaper, que chega por
  // eventos da página. O arquivo vem de quem abriu a moldura (quadro-video.js), como blob:
  // a moldura é isolada e não busca nada na rede.
  const clock = (s) => {
    const t = Math.max(0, Math.floor(s || 0));
    return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0");
  };
  function player(figure) {
    const video = figure.querySelector("video");
    if (!video || figure.dataset.qVideo) return;
    figure.dataset.qVideo = "1";
    video.removeAttribute("controls");
    video.preload = "metadata";
    video.playsInline = true;
    const bar = document.createElement("div");
    bar.className = "q-video-bar";
    bar.innerHTML =
      '<button class="q-btn primario" data-v="tocar">Tocar</button>' +
      '<span class="q-video-trilho"><i><b></b></i></span>' +
      '<span class="q-video-tempo">0:00</span>' +
      '<button class="q-btn" data-v="som">Som</button>';
    video.after(bar);
    const [play, rail, time, sound] = bar.children;
    const fill = rail.querySelector("b");
    const paint = () => {
      play.textContent = video.paused ? "Tocar" : "Pausar";
      sound.textContent = video.muted ? "Sem som" : "Som";
      fill.style.width = (video.duration ? (video.currentTime / video.duration) * 100 : 0) + "%";
      time.textContent = clock(video.currentTime) + " / " + clock(video.duration);
    };
    const toggle = () => (video.paused ? video.play().catch(() => {}) : video.pause());
    play.addEventListener("click", toggle);
    video.addEventListener("click", toggle);
    sound.addEventListener("click", () => {
      video.muted = !video.muted;
      paint();
    });
    rail.addEventListener("click", (event) => {
      const box = rail.getBoundingClientRect();
      if (video.duration && box.width) {
        video.currentTime = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * video.duration;
      }
    });
    for (const name of ["play", "pause", "timeupdate", "loadedmetadata", "ended", "seeked"]) {
      video.addEventListener(name, paint);
    }
    paint();
    const address = video.getAttribute("src") || "";
    if (window.parent === window || !address.startsWith("/api/atom/quadro/video/")) return;
    video.removeAttribute("src");
    time.textContent = "Carregando o vídeo…";
    const arrive = (event) => {
      const m = event.data || {};
      if (m.gestao !== "video" || m.url !== address) return;
      removeEventListener("message", arrive);
      if (m.blob) video.src = URL.createObjectURL(m.blob);
      else time.textContent = "Não consegui carregar o vídeo.";
    };
    addEventListener("message", arrive);
    parent.postMessage({ gestao: "video", url: address }, "*");
  }
  const players = () => document.querySelectorAll("figure.q-video").forEach(player);
  document.addEventListener("DOMContentLoaded", () => {
    players();
    new MutationObserver(players).observe(document.body, { childList: true, subtree: true });
  });

  // -- q3d ------------------------------------------------------------------------------
  const rgb = (color, fallback = 0x9aa0ab) => {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(color || ""));
    const n = m ? parseInt(m[1], 16) : fallback;
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  };
  const DEG = Math.PI / 180;
  const BLUE = [110, 168, 255];
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };

  // As faces de uma peça, no espaço dela (centro na origem, Y para cima).
  function faces(p) {
    const out = [];
    const shape = p.forma || "caixa";
    const N = 24;
    const ring = (r, y) => Array.from({ length: N }, (_, j) => [Math.cos((j / N) * Math.PI * 2) * r, y, Math.sin((j / N) * Math.PI * 2) * r]);
    if (shape === "caixa") {
      const [w, h, d] = p.tam || [1, 1, 1];
      const [x, y, z] = [w / 2, h / 2, d / 2];
      const v = [[-x, -y, -z], [x, -y, -z], [x, y, -z], [-x, y, -z], [-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]];
      for (const q of [[0, 1, 2, 3], [5, 4, 7, 6], [4, 0, 3, 7], [1, 5, 6, 2], [3, 2, 6, 7], [4, 5, 1, 0]]) out.push(q.map((i) => v[i]));
    } else if (shape === "esfera" || shape === "cupula") {
      const r = p.raio ?? 0.5;
      const [A, B] = [18, shape === "cupula" ? 5 : 10];
      const from = shape === "cupula" ? 0 : -Math.PI / 2;
      const at = (i, j) => {
        const lat = from + (i / B) * (Math.PI / 2 - from);
        const lon = (j / A) * Math.PI * 2;
        return [Math.cos(lat) * Math.cos(lon) * r, Math.sin(lat) * r, Math.cos(lat) * Math.sin(lon) * r];
      };
      for (let i = 0; i < B; i++) for (let j = 0; j < A; j++) out.push([at(i, j), at(i, j + 1), at(i + 1, j + 1), at(i + 1, j)]);
    } else if (shape === "anel") {
      // Um toro deitado: raio do anel e espessura do tubo.
      const [R, t] = [p.raio ?? 0.5, (p.espessura ?? 0.1) / 2];
      const [A, B] = [24, 8];
      const at = (i, j) => {
        const [u, v] = [(i / A) * Math.PI * 2, (j / B) * Math.PI * 2];
        return [Math.cos(u) * (R + Math.cos(v) * t), Math.sin(v) * t, Math.sin(u) * (R + Math.cos(v) * t)];
      };
      for (let i = 0; i < A; i++) for (let j = 0; j < B; j++) out.push([at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)]);
    } else {
      // cilindro, tronco (raio2 diferente), cone (raio2 = 0) ou tubo (sem tampas)
      const r1 = p.raio ?? 0.5;
      const r2 = shape === "cone" ? (p.raio2 ?? 0) : (p.raio2 ?? r1);
      const h = p.altura ?? 1;
      // Em fatias na altura: face comprida demais engana a ordem de quem fica na frente.
      const bands = Math.max(1, Math.min(10, Math.ceil(h / (Math.max(r1, r2, 0.05) * 0.9))));
      const rings = Array.from({ length: bands + 1 }, (_, i) => ring(r1 + ((r2 - r1) * i) / bands, -h / 2 + (h * i) / bands));
      for (let i = 0; i < bands; i++) {
        const [low, high] = [rings[i], rings[i + 1]];
        for (let j = 0; j < N; j++) out.push([low[j], low[(j + 1) % N], high[(j + 1) % N], high[j]]);
      }
      if (shape !== "tubo") {
        if (r1 > 0) out.push(rings[0]);
        if (r2 > 0) out.push(rings[bands]);
      }
    }
    return out;
  }

  function turn([x, y, z], [rx, ry, rz]) {
    let [a, b, c] = [x, y, z];
    if (rx) [b, c] = [b * Math.cos(rx) - c * Math.sin(rx), b * Math.sin(rx) + c * Math.cos(rx)];
    if (ry) [a, c] = [a * Math.cos(ry) + c * Math.sin(ry), -a * Math.sin(ry) + c * Math.cos(ry)];
    if (rz) [a, b] = [a * Math.cos(rz) - b * Math.sin(rz), a * Math.sin(rz) + b * Math.cos(rz)];
    return [a, b, c];
  }

  const inside = (pts, x, y) => {
    let hit = false;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      const [a, b] = [pts[i], pts[j]];
      if (a[1] > y !== b[1] > y && x < ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]) + a[0]) hit = !hit;
    }
    return hit;
  };

  window.q3d = (where, options = {}) => {
    const host = typeof where === "string" ? document.querySelector(where) : where;
    if (!host) throw new Error(`q3d: não achei ${where}`);
    host.classList.add("q-3d");
    const stage = el("div", "q-3d-palco");
    const canvas = el("canvas");
    canvas.style.height = `${options.altura || 400}px`;
    const card = el("div", "q-3d-peca");
    card.hidden = true;
    stage.append(canvas, card);
    const ctx = canvas.getContext("2d");

    const parts = [];
    const effects = [];
    const tweens = [];
    const tickers = [];
    const layers = new Map(); // camada -> visível
    const view = { yaw: 0.6, pitch: 0.3, scale: 1, zoom: 1, explode: 0, explodeGoal: 0, mode: "solido", spin: options.girar !== false };
    let hover = null;
    let chosen = null;
    let only = null; // a peça isolada
    let dragging = null;
    let moved = 0;
    let last = performance.now();
    let drawn = []; // o que foi pintado no último quadro, do fundo para a frente
    let clock = 0;

    // -- os controles do próprio modelo ---------------------------------------------------
    const bar = el("div", "q-3d-bar");
    const modes = el("div", "q-tabs");
    const MODES = [["solido", "Sólido"], ["raiox", "Raio-X"], ["corte", "Corte"]];
    for (const [key, name] of MODES) {
      const b = el("button", key === "solido" ? "is-on" : "", name);
      b.type = "button";
      b.dataset.mode = key;
      b.addEventListener("click", () => api.modo(key));
      modes.append(b);
    }
    const button = (name, act) => {
      const b = el("button", "q-btn", name);
      b.type = "button";
      b.addEventListener("click", act);
      return b;
    };
    const split = button("Separar", () => api.explodir(view.explodeGoal ? 0 : 1));
    const spin = button("Pausar", () => api.girar(!view.spin));
    const all = button("Mostrar tudo", () => api.mostrarTudo());
    all.hidden = true;
    bar.append(modes, split, spin, all);
    const chips = el("div", "q-3d-camadas");
    const info = el("div", "q-3d-info");
    if (options.controles !== false) host.append(bar, chips);
    host.append(stage, info);

    function drawChips() {
      chips.replaceChildren();
      if (layers.size < 2) return;
      for (const [name, on] of layers) {
        const b = el("button", `q-tag${on ? " azul is-on" : ""}`, name);
        b.type = "button";
        b.addEventListener("click", () => api.camada(name, !layers.get(name)));
        chips.append(b);
      }
    }

    const visible = (p) => !p.oculto && (only ? p === only : layers.get(p.camada) !== false);

    // O painel da peça escolhida, em cima do próprio modelo: o que ela é e o que fazer com ela.
    function drawCard() {
      const p = chosen;
      card.hidden = !p;
      card.replaceChildren();
      if (!p) return;
      const head = el("header");
      head.append(el("b", "", p.nome || p.id), p.camada ? el("span", "q-tag", p.camada) : "");
      const close = el("button", "q-3d-x", "×");
      close.type = "button";
      close.addEventListener("click", () => api.destacar(null));
      head.append(close);
      card.append(head);
      if (p.foto) {
        const img = el("img");
        img.src = p.foto;
        img.alt = p.nome || "";
        img.addEventListener("error", () => img.remove());
        card.append(img);
      }
      if (p.nota) card.append(el("p", "", p.nota));
      const facts = Object.entries(p.dados || {});
      if (facts.length) {
        const list = el("dl");
        for (const [k, v] of facts) list.append(el("dt", "", k), el("dd", "", String(v)));
        card.append(list);
      }
      const acts = el("div", "q-3d-acoes");
      acts.append(
        button(only === p ? "Ver todas" : "Isolar", () => {
          only = only === p ? null : p;
          refresh();
        }),
        button("Ocultar", () => {
          p.oculto = true;
          api.destacar(null);
        }),
        button(p.vidro ? "Sólida" : "Translúcida", () => {
          p.vidro = !p.vidro;
          refresh();
        }),
      );
      card.append(acts);
    }

    function refresh() {
      all.hidden = !(only || parts.some((p) => p.oculto) || [...layers.values()].includes(false));
      drawCard();
    }

    function bounds() {
      let low = Infinity;
      let high = -Infinity;
      let wide = 0.5;
      for (const p of parts) {
        if (!visible(p)) continue;
        low = Math.min(low, p.pos[1] - p.up);
        high = Math.max(high, p.pos[1] + p.up);
        wide = Math.max(wide, Math.hypot(p.pos[0], p.pos[2]) + p.side);
      }
      if (!Number.isFinite(low)) [low, high] = [-1, 1];
      return { low, mid: (low + high) / 2, tall: (high - low) / 2, wide };
    }

    const shape = (p) => {
      const rot = (p.rot || [0, 0, 0]).map((d) => d * DEG);
      p.faces = faces(p).map((face) => face.map((v) => turn(v, rot)));
      const points = p.faces.flat();
      p.up = Math.max(...points.map((v) => Math.abs(v[1])), 0.05);
      p.side = Math.max(...points.map((v) => Math.hypot(v[0], v[2])), 0.05);
    };

    // -- efeitos: partículas e fluxo, no espaço do modelo -----------------------------------
    function origin(fx) {
      const p = fx.em ? parts.find((q) => q.id === fx.em) : null;
      const off = fx.desvio || [0, 0, 0];
      const base = p ? p.pos : fx.pos || [0, 0, 0];
      return { p, at: [base[0] + off[0], base[1] + off[1], base[2] + off[2]] };
    }

    function stepEffects(dt, unit) {
      for (const fx of effects) {
        const { p, at } = origin(fx);
        if (p && !visible(p)) {
          fx.dots.length = 0;
          continue;
        }
        const force = fx.forca ?? 1;
        const size = (fx.tamanho || 0.5) * unit;
        const dir = fx.dir || (fx.tipo === "chama" ? [0, -1, 0] : [0, 1, 0]);
        const rand = () => Math.random() - 0.5;
        if (fx.tipo === "chama" || fx.tipo === "vapor") {
          const flame = fx.tipo === "chama";
          fx.debt = (fx.debt || 0) + dt * force * (flame ? 110 : 22);
          while (fx.debt >= 1 && fx.dots.length < 360) {
            fx.debt -= 1;
            const speed = size * (flame ? 9 : 1.4) * (0.7 + Math.random() * 0.6);
            const spread = size * (flame ? 1.1 : 0.7);
            fx.dots.push({
              at: [at[0] + rand() * size * 0.5, at[1], at[2] + rand() * size * 0.5],
              v: [dir[0] * speed + rand() * spread, dir[1] * speed + rand() * spread, dir[2] * speed + rand() * spread],
              age: 0,
              life: flame ? 0.3 + Math.random() * 0.3 : 1.2 + Math.random() * 0.9,
            });
          }
        } else if (fx.tipo === "bolhas") {
          // Sobem dentro do líquido da peça (ou num cilindro dado por raio e altura).
          const radius = (fx.raio ?? p?.raio ?? 0.5) * 0.78;
          const tall = (fx.altura ?? (p?.altura ?? 1) * (p?.nivel ?? 1)) || 1;
          const floor = at[1] - (p ? (p.altura ?? 1) / 2 : 0);
          fx.debt = (fx.debt || 0) + dt * force * 26;
          while (fx.debt >= 1 && fx.dots.length < 160) {
            fx.debt -= 1;
            const [a, r] = [Math.random() * Math.PI * 2, Math.sqrt(Math.random()) * radius];
            fx.dots.push({ at: [at[0] + Math.cos(a) * r, floor, at[2] + Math.sin(a) * r], v: [0, tall * (0.5 + Math.random() * 0.7), 0], age: 0, life: 1, top: floor + tall });
          }
        }
        for (const d of fx.dots) {
          d.age += dt / d.life;
          d.at = [d.at[0] + d.v[0] * dt, d.at[1] + d.v[1] * dt, d.at[2] + d.v[2] * dt];
          if (d.top != null && d.at[1] >= d.top) d.age = 1;
        }
        fx.dots = fx.dots.filter((d) => d.age < 1);
      }
    }

    // -- o quadro ---------------------------------------------------------------------------
    function draw(now) {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      clock += dt;
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      const [w, h] = [canvas.clientWidth, canvas.clientHeight];
      if (!w || !h) return requestAnimationFrame(draw);
      if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
        canvas.width = Math.round(w * ratio);
        canvas.height = Math.round(h * ratio);
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, w, h);

      // O que se move sozinho: ajustes com transição, as funções da página e o giro.
      for (const t of [...tweens]) {
        const k = Math.min(1, (now - t.t0) / t.ms);
        const e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
        for (const key of Object.keys(t.to)) {
          const [a, b] = [t.from[key], t.to[key]];
          t.part[key] = Array.isArray(b) ? b.map((v, i) => a[i] + (v - a[i]) * e) : a + (b - a) * e;
        }
        if ("rot" in t.to) shape(t.part);
        if (k >= 1) tweens.splice(tweens.indexOf(t), 1);
      }
      for (const fn of tickers) {
        try {
          fn(clock, dt);
        } catch (error) {
          console.error(error);
        }
      }
      if (view.spin && !dragging && !hover && !chosen) view.yaw += dt * 0.2;
      view.explode += (view.explodeGoal - view.explode) * Math.min(1, dt * 5);

      const box = bounds();
      const labels = options.rotulos !== false && w > 380;
      const room = 1 + view.explode * 0.75;
      const across = (labels ? w * 0.5 : w * 0.9) / 2 / (box.wide * room);
      const upright = (h * 0.86) / 2 / ((box.tall * Math.cos(view.pitch) + box.wide * Math.abs(Math.sin(view.pitch))) * room);
      const goal = Math.min(across, upright) || 1;
      // O primeiro enquadramento é direto; depois acompanha suave (peça nova, peça oculta).
      if (!view.fitted && parts.length) [view.scale, view.fitted] = [goal, true];
      view.scale += (goal - view.scale) * Math.min(1, dt * 5);
      const size = view.scale * view.zoom;
      const [cy, sy, cp, sp] = [Math.cos(view.yaw), Math.sin(view.yaw), Math.cos(view.pitch), Math.sin(view.pitch)];
      const project = ([x, y, z]) => {
        const [a, c] = [x * cy + z * sy, -x * sy + z * cy];
        const [b, d] = [(y - box.mid) * cp - c * sp, (y - box.mid) * sp + c * cp];
        return [w / 2 + a * size, h / 2 - b * size, d, a];
      };
      stepEffects(dt, box.wide);

      // O chão: anéis e raios finos, para o modelo ter onde pousar.
      if (options.chao !== false) {
        ctx.lineWidth = 1;
        const floor = box.low - box.tall * 0.04;
        for (let i = 1; i <= 4; i++) {
          const r = box.wide * 0.55 * i;
          ctx.strokeStyle = `rgba(255,255,255,${0.1 - i * 0.018})`;
          ctx.beginPath();
          for (let j = 0; j <= 48; j++) {
            const q = project([Math.cos((j / 48) * Math.PI * 2) * r, floor, Math.sin((j / 48) * Math.PI * 2) * r]);
            if (j) ctx.lineTo(q[0], q[1]);
            else ctx.moveTo(q[0], q[1]);
          }
          ctx.stroke();
        }
        ctx.strokeStyle = "rgba(255,255,255,0.05)";
        for (let j = 0; j < 12; j++) {
          const [a, b] = [project([0, floor, 0]), project([Math.cos((j / 12) * Math.PI * 2) * box.wide * 2.2, floor, Math.sin((j / 12) * Math.PI * 2) * box.wide * 2.2])];
          ctx.beginPath();
          ctx.moveTo(a[0], a[1]);
          ctx.lineTo(b[0], b[1]);
          ctx.stroke();
        }
      }

      const light = [0.35, 0.75, 0.55];
      const queue = [];
      const push = view.explode * 0.75;
      const place = (p) => [p.pos[0] * (1 + push), box.mid + (p.pos[1] - box.mid) * (1 + push), p.pos[2] * (1 + push)];
      const solid = (list, at, color, alpha, owner, opts = {}) => {
        for (const face of list) {
          const pts = face.map((v) => project([v[0] + at[0], v[1] + at[1], v[2] + at[2]]));
          const centre = face.reduce((s, v) => [s[0] + v[0], s[1] + v[1], s[2] + v[2]], [0, 0, 0]).map((s) => s / face.length);
          if (opts.cut) {
            // O corte fica sempre virado para quem olha: some o quarto da frente, à direita.
            const mid = project([centre[0] + at[0], centre[1] + at[1], centre[2] + at[2]]);
            const axis = project(at);
            if (mid[2] - axis[2] > 0 && mid[3] - axis[3] > 0) continue;
          }
          const [u, v] = [[face[1][0] - face[0][0], face[1][1] - face[0][1], face[1][2] - face[0][2]], [face[2][0] - face[0][0], face[2][1] - face[0][1], face[2][2] - face[0][2]]];
          let n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
          const out = n[0] * centre[0] + n[1] * centre[1] + n[2] * centre[2] >= 0 ? 1 : -1; // para fora da peça
          const len = Math.hypot(...n) || 1;
          n = n.map((c) => (c * out) / len);
          const back = -n[0] * sy + n[2] * cy;
          const seen = [n[0] * cy + n[2] * sy, n[1] * cp - back * sp, n[1] * sp + back * cp];
          const away = seen[2] <= 0;
          if (away && !opts.both) continue; // só as faces viradas para quem olha
          const lit = away ? 0.25 : Math.max(0, seen[0] * light[0] + seen[1] * light[1] + seen[2] * light[2]);
          const shade = (away ? 0.34 : 0.32 + 0.68 * lit) * (opts.bright || 1);
          queue.push({ pts, depth: pts.reduce((s, q) => s + q[2], 0) / pts.length, color: color.map((c) => Math.min(255, Math.round(c * shade))), alpha, owner, wire: opts.wire, edge: opts.edge });
        }
      };

      for (const p of parts) {
        if (!visible(p)) {
          p.screen = null;
          continue;
        }
        const k = Math.min(1, (now - p.born) / 1100);
        const ease = 1 - (1 - k) ** 3;
        const at = place(p);
        at[1] += (1 - ease) * box.tall * 0.5;
        p.screen = project(at);
        const shell = !p.dentro;
        const on = p === chosen || p === hover;
        let alpha = p.opaco ?? 1;
        if (p.nivel != null || p.vidro) alpha *= 0.26; // tanque com líquido: parede de vidro
        if (view.mode === "raiox" && shell) alpha *= 0.13;
        if (chosen && !on) alpha *= 0.5;
        // Entra desenhada em fio azul e depois ganha corpo.
        const wire = k < 0.5 ? 1 - k * 1.2 : 0;
        const body = k < 0.3 ? 0 : Math.min(1, (k - 0.3) / 0.5);
        const cut = view.mode === "corte" && shell;
        solid(p.faces, at, p.rgb, alpha * body, p, { cut, both: cut || alpha < 0.6, bright: on ? 1.28 : 1, wire, edge: on });
        if (p.nivel != null && p.nivel > 0.005) {
          // O líquido: um cilindro um pouco menor, do fundo até o nível.
          const tall = (p.altura ?? 1) * Math.min(1, p.nivel);
          const liquid = faces({ forma: "cilindro", raio: (p.raio ?? 0.5) * 0.93, raio2: (p.raio2 ?? p.raio ?? 0.5) * 0.93, altura: tall });
          const rot = (p.rot || [0, 0, 0]).map((d) => d * DEG);
          const lift = -(p.altura ?? 1) / 2 + tall / 2;
          solid(liquid.map((f) => f.map((v) => turn([v[0], v[1] + lift, v[2]], rot))), at, p.fluidoRgb, 0.9 * body * (chosen && !on ? 0.6 : 1), p, { cut: view.mode === "corte" && shell });
        }
      }

      // As partículas entram na mesma fila, para ficarem atrás do que está na frente.
      for (const fx of effects) {
        const color = fx.rgb;
        if (fx.tipo === "fluxo" && (fx.caminho || []).length > 1) {
          const { p, at } = origin(fx);
          if (p && !visible(p)) continue;
          const base = fx.em ? place(p || { pos: at }) : [0, 0, 0];
          const path = fx.caminho.map((v) => project([v[0] + base[0], v[1] + base[1], v[2] + base[2]]));
          queue.push({ line: path, depth: path.reduce((s, q) => s + q[2], 0) / path.length, color, alpha: 0.22 });
          const total = path.slice(1).reduce((s, q, i) => s + Math.hypot(q[0] - path[i][0], q[1] - path[i][1]), 0) || 1;
          const count = Math.max(2, Math.round(7 * (fx.forca ?? 1)));
          for (let i = 0; i < count; i++) {
            let left = ((clock * (fx.velocidade ?? 0.45) + i / count) % 1) * total;
            for (let j = 1; j < path.length; j++) {
              const seg = Math.hypot(path[j][0] - path[j - 1][0], path[j][1] - path[j - 1][1]);
              if (left <= seg || j === path.length - 1) {
                const t = seg ? Math.min(1, left / seg) : 0;
                queue.push({ dot: [path[j - 1][0] + (path[j][0] - path[j - 1][0]) * t, path[j - 1][1] + (path[j][1] - path[j - 1][1]) * t], r: 2.6, depth: path[j][2] + 0.01, color, alpha: 0.95, glow: true });
                break;
              }
              left -= seg;
            }
          }
          continue;
        }
        const unit = (fx.tamanho || 0.5) * box.wide * size;
        for (const d of fx.dots) {
          const q = project(d.at);
          if (fx.tipo === "chama") {
            const heat = 1 - d.age;
            queue.push({ dot: q, r: Math.max(0.6, unit * 0.42 * (0.35 + heat * 0.65)), depth: q[2], color: color.map((c) => Math.round(c + (255 - c) * heat * heat)), alpha: 0.5 * heat, glow: true });
          } else if (fx.tipo === "vapor") {
            queue.push({ dot: q, r: unit * (0.3 + d.age * 0.9), depth: q[2], color, alpha: 0.16 * (1 - d.age), glow: true });
          } else {
            queue.push({ dot: q, r: Math.max(1.2, unit * 0.09), depth: q[2], color, alpha: 0.75 * (1 - d.age * 0.5), ring: true });
          }
        }
      }

      queue.sort((a, b) => a.depth - b.depth);
      for (const f of queue) {
        ctx.globalAlpha = Math.max(0, Math.min(1, f.alpha));
        if (f.dot) {
          ctx.globalCompositeOperation = f.glow ? "lighter" : "source-over";
          ctx.beginPath();
          ctx.arc(f.dot[0], f.dot[1], f.r, 0, Math.PI * 2);
          if (f.ring) {
            ctx.strokeStyle = `rgb(${f.color})`;
            ctx.lineWidth = 1;
            ctx.stroke();
          } else {
            ctx.fillStyle = `rgb(${f.color})`;
            ctx.fill();
          }
          ctx.globalCompositeOperation = "source-over";
          continue;
        }
        ctx.beginPath();
        (f.line || f.pts).forEach((q, i) => (i ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])));
        if (f.line) {
          ctx.strokeStyle = `rgb(${f.color})`;
          ctx.lineWidth = 1.5;
          ctx.stroke();
          continue;
        }
        ctx.closePath();
        if (f.alpha > 0.004) {
          ctx.fillStyle = `rgb(${f.color})`;
          ctx.fill();
          ctx.strokeStyle = f.edge ? `rgb(${BLUE})` : f.alpha < 0.5 ? "rgba(255,255,255,0.14)" : `rgb(${f.color})`;
          ctx.lineWidth = f.edge ? 0.9 : 0.6;
          ctx.stroke();
        }
        if (f.wire > 0) {
          ctx.globalAlpha = f.wire;
          ctx.strokeStyle = `rgb(${BLUE})`;
          ctx.lineWidth = 1;
          ctx.stroke();
        }
      }
      ctx.globalAlpha = 1;
      drawn = queue;
      if (labels) drawLabels(w, h);
      const shown = hover || chosen;
      const count = parts.filter(visible).length;
      const text = shown ? `${shown.nome || shown.id}${shown.nota ? ` · ${shown.nota}` : ""}` : `${count} peça${count === 1 ? "" : "s"} · arraste para girar · a roda aproxima · clique numa peça`;
      if (info.textContent !== text) info.textContent = text;
      requestAnimationFrame(draw);
    }

    // Os nomes ficam nas duas margens, ligados à peça por um fio.
    function drawLabels(w, h) {
      const named = parts.filter((p) => p.nome && p.screen && p.rotulo !== false && (view.mode !== "solido" || !p.dentro || p === chosen)).sort((a, b) => a.screen[1] - b.screen[1]);
      const sides = [named.filter((p) => p.screen[0] < w / 2), named.filter((p) => p.screen[0] >= w / 2)];
      // Equilibra: se um lado ficou com quase tudo (peças no eixo), alterna.
      if (Math.abs(sides[0].length - sides[1].length) > 2) {
        sides[0] = named.filter((_, i) => i % 2 === 0);
        sides[1] = named.filter((_, i) => i % 2 === 1);
      }
      ctx.font = "600 10.5px ui-sans-serif, system-ui, 'Segoe UI', sans-serif";
      ctx.textBaseline = "middle";
      sides.forEach((list, side) => {
        let floor = 14;
        for (const p of list) {
          const y = Math.min(h - 12, Math.max(floor, p.screen[1]));
          floor = y + 18;
          if (floor > h + 6) break; // não cabe mais nome deste lado
          const x = side ? w - 12 : 12;
          const on = p === hover || p === chosen;
          const name = p.nome.toUpperCase();
          ctx.textAlign = side ? "right" : "left";
          ctx.fillStyle = on ? "#6ea8ff" : "rgba(255,255,255,0.66)";
          ctx.fillText(name, x, y);
          const edge = x + (side ? -1 : 1) * (ctx.measureText(name).width + 8);
          ctx.strokeStyle = on ? "rgba(110,168,255,0.9)" : "rgba(255,255,255,0.18)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(edge, y);
          ctx.lineTo(p.screen[0], p.screen[1]);
          ctx.stroke();
          ctx.fillStyle = ctx.strokeStyle;
          ctx.beginPath();
          ctx.arc(p.screen[0], p.screen[1], 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
      });
    }

    // A peça sob o cursor: a face mais à frente que contém o ponto.
    function under(event) {
      const box = canvas.getBoundingClientRect();
      const [x, y] = [event.clientX - box.left, event.clientY - box.top];
      for (let i = drawn.length - 1; i >= 0; i--) {
        const f = drawn[i];
        if (f.pts && f.owner && f.alpha > 0.03 && inside(f.pts, x, y)) return f.owner;
      }
      return null;
    }

    canvas.addEventListener("pointerdown", (event) => {
      dragging = [event.clientX, event.clientY];
      moved = 0;
    });
    addEventListener("pointermove", (event) => {
      if (dragging) {
        const [dx, dy] = [event.clientX - dragging[0], event.clientY - dragging[1]];
        moved += Math.abs(dx) + Math.abs(dy);
        view.yaw += dx * 0.01;
        view.pitch = Math.max(-1.3, Math.min(1.3, view.pitch + dy * 0.008));
        dragging = [event.clientX, event.clientY];
      } else {
        hover = event.target === canvas ? under(event) : null;
      }
    });
    addEventListener("pointerup", (event) => {
      if (dragging && moved < 6 && event.target === canvas) {
        const hit = under(event);
        api.destacar(hit && hit !== chosen ? hit.id : null);
      }
      dragging = null;
    });
    canvas.addEventListener("mouseout", () => (hover = null));
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault(); // a roda aproxima o modelo em vez de rolar a página
      view.zoom = Math.max(0.5, Math.min(5, view.zoom * (event.deltaY < 0 ? 1.12 : 0.89)));
    });

    const api = {
      pecas: parts,
      aoEscolher: null,
      // Uma peça: {id, nome, nota, forma, pos:[x,y,z], rot:[x,y,z] em graus, cor:"#rrggbb",
      // camada, dentro, opaco, nivel, fluido, foto, dados}. Formas: "cilindro" (raio, altura,
      // raio2), "cone", "tubo", "caixa" (tam), "esfera", "cupula", "anel" (raio, espessura).
      peca(p) {
        const old = parts.findIndex((q) => q.id && q.id === p.id);
        const made = { ...p, pos: [...(p.pos || [0, 0, 0])], rgb: rgb(p.cor), fluidoRgb: rgb(p.fluido, 0x3b82f6), born: old >= 0 ? parts[old].born : performance.now() };
        made.camada = p.camada || (p.dentro ? "Interior" : "Estrutura");
        shape(made);
        if (old >= 0) {
          if (chosen === parts[old]) chosen = made;
          parts[old] = made;
        } else parts.push(made);
        if (!layers.has(made.camada)) {
          layers.set(made.camada, true);
          drawChips();
        }
        refresh();
        return api;
      },
      // Muda uma peça que já existe, com transição: pos, rot, opaco, nivel (números) mudam
      // aos poucos em `ms`; o resto (cor, nome, nota, dados, oculto...) troca na hora.
      ajustar(id, props = {}, ms = 700) {
        const p = parts.find((q) => q.id === id);
        if (!p) return api;
        const smooth = {};
        for (const [key, value] of Object.entries(props)) {
          const numeric = ["pos", "rot", "opaco", "nivel"].includes(key);
          if (numeric && ms > 0) {
            if (p[key] == null) p[key] = Array.isArray(value) ? value.map(() => 0) : key === "opaco" ? 1 : 0;
            smooth[key] = value;
          } else p[key] = value;
        }
        if ("cor" in props) p.rgb = rgb(props.cor);
        if ("fluido" in props) p.fluidoRgb = rgb(props.fluido, 0x3b82f6);
        if (["forma", "raio", "raio2", "altura", "tam", "espessura"].some((k) => k in props) || ("rot" in props && !(ms > 0))) shape(p);
        if (Object.keys(smooth).length) {
          const from = Object.fromEntries(Object.keys(smooth).map((k) => [k, Array.isArray(p[k]) ? [...p[k]] : p[k]]));
          tweens.push({ part: p, from, to: smooth, t0: performance.now(), ms });
        }
        refresh();
        return api;
      },
      remover(id) {
        const at = parts.findIndex((q) => q.id === id);
        if (at >= 0) parts.splice(at, 1);
        return api;
      },
      // Um efeito animado: {id, tipo: "chama"|"vapor"|"bolhas"|"fluxo", em: id da peça (ou
      // pos:[x,y,z]), desvio:[x,y,z], dir:[x,y,z], cor, forca: 0..1, tamanho, e para o
      // fluxo caminho:[[x,y,z],...] e velocidade}. Mesmo id troca o efeito.
      efeito(fx) {
        const made = { ...fx, rgb: rgb(fx.cor, fx.tipo === "chama" ? 0xff8a3c : fx.tipo === "fluxo" ? 0x6ea8ff : 0xffffff), dots: [] };
        const old = effects.findIndex((q) => q.id && q.id === fx.id);
        if (old >= 0) {
          made.dots = effects[old].dots;
          effects[old] = made;
        } else effects.push(made);
        return api;
      },
      semEfeito(id) {
        for (let i = effects.length - 1; i >= 0; i--) if (id == null || effects[i].id === id) effects.splice(i, 1);
        return api;
      },
      // Chama `fn(t, dt)` a cada quadro (t em segundos): é onde a página anima o modelo.
      cada(fn) {
        tickers.push(fn);
        return () => tickers.splice(tickers.indexOf(fn), 1);
      },
      destacar(id) {
        chosen = parts.find((q) => q.id === id) || null;
        refresh();
        api.aoEscolher?.(chosen);
        return api;
      },
      modo(name) {
        view.mode = MODES.some(([key]) => key === name) ? name : "solido";
        modes.querySelectorAll("button").forEach((b) => b.classList.toggle("is-on", b.dataset.mode === view.mode));
        return api;
      },
      camada(name, on = true) {
        layers.set(name, Boolean(on));
        drawChips();
        refresh();
        return api;
      },
      mostrarTudo() {
        only = null;
        parts.forEach((p) => (p.oculto = false));
        for (const name of layers.keys()) layers.set(name, true);
        drawChips();
        refresh();
        return api;
      },
      explodir(amount = 1) {
        view.explodeGoal = Math.max(0, Math.min(1, Number(amount) || 0));
        split.textContent = view.explodeGoal ? "Juntar" : "Separar";
        split.classList.toggle("is-on", view.explodeGoal > 0);
        return api;
      },
      girar(on = true) {
        view.spin = Boolean(on);
        spin.textContent = view.spin ? "Pausar" : "Girar";
        return api;
      },
      // Para onde a câmera olha: {yaw, pitch} em graus e zoom (1 = enquadrado).
      olhar({ yaw, pitch, zoom } = {}) {
        if (yaw != null) view.yaw = yaw * DEG;
        if (pitch != null) view.pitch = pitch * DEG;
        if (zoom != null) view.zoom = Math.max(0.5, Math.min(5, zoom));
        return api;
      },
    };
    requestAnimationFrame(draw);
    return api;
  };
})();
