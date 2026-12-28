// layout.js: o dono das medidas da tela. Roda aqui com uma janela de mentira.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const source = readFileSync(new URL("../../src/gestao/web/static/js/layout.js", import.meta.url), "utf8");

function page({ path = "/ia", width = 1440, height = 900, saved = {}, body = true } = {}) {
  const vars = new Map();
  const data = new Map(Object.entries(saved));
  const classes = new Set();
  const window = {
    innerWidth: width,
    innerHeight: height,
    location: { pathname: path },
    localStorage: { getItem: (k) => (data.has(k) ? data.get(k) : null), setItem: (k, v) => data.set(k, String(v)), removeItem: (k) => data.delete(k) },
    document: {
      documentElement: { style: { setProperty: (k, v) => vars.set(k, v), removeProperty: (k) => vars.delete(k) } },
      body: body ? { dataset: {}, classList: { toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)) } } : null,
      querySelector: () => null,
    },
  };
  new Function("window", source)(window);
  return { layout: window.tzLayout, vars, data, classes, window };
}

test("sem nada guardado valem as medidas iniciais", () => {
  const { vars } = page();
  assert.equal(vars.get("--sidebar-width"), "240px");
  assert.equal(vars.get("--panel-width"), "300px");
  assert.equal(vars.get("--peek-width"), "560px");
});

test("valor estragado ou fora de propósito é ignorado", () => {
  for (const bad of ["abc", "", "NaN", "-50", "99999", "0"]) {
    const { vars } = page({ saved: { "ui-sidebar-width-ai": bad, "ui-panel-width-ai": bad } });
    assert.equal(vars.get("--sidebar-width"), "240px", bad);
    assert.equal(vars.get("--panel-width"), "300px", bad);
  }
});

test("o painel nunca espreme o meio da tela, mesmo com largura antiga guardada", () => {
  const { vars, layout } = page({ width: 1300, saved: { "ui-panel-width-ai": "2000", "ui-sidebar-width-ai": "440" } });
  assert.equal(vars.get("--sidebar-width"), "440px");
  assert.equal(vars.get("--panel-width"), "500px"); // 1300 - 440 - 360
  assert.equal(layout.set("panel", 5000), 500);
  assert.equal(layout.set("panel", 10), 260);
});

test("a aba de trabalho tem largura própria, já na primeira pintura", () => {
  const dock = JSON.stringify({ side: "right", active: { a: "files", b: null } });
  const first = page({ body: false, saved: { "ai-dock": dock, "ui-panel-width-ai": "320", "ui-panel-width-ai-work": "700" } });
  assert.equal(first.vars.get("--panel-width"), "700px");
  const fresh = page({ body: false, saved: { "ai-dock": dock } });
  assert.equal(fresh.vars.get("--panel-width"), "600px");
  // Depois que a página montou, quem diz a aba é o <body>.
  const live = page({ saved: { "ai-dock": dock, "ui-panel-width-ai": "320", "ui-panel-width-ai-work": "700" } });
  live.window.document.body.dataset.pane = "env";
  live.layout.apply();
  assert.equal(live.vars.get("--panel-width"), "320px");
});

test("guardar, voltar ao padrão e cada modo com a sua largura", () => {
  const ai = page();
  assert.equal(ai.layout.save("sidebar", 333.4), 333);
  assert.equal(ai.data.get("ui-sidebar-width-ai"), "333");
  assert.equal(ai.layout.reset("sidebar"), 240);
  assert.equal(ai.data.has("ui-sidebar-width-ai"), false);
  const app = page({ path: "/c/tarefas", saved: { "ui-sidebar-width-ai": "400", "ui-panel-width-app": "900" } });
  assert.equal(app.vars.get("--sidebar-width"), "240px");
  assert.equal(app.vars.get("--panel-width"), "560px"); // fora da IA o painel vai até 560
});

test("painel escondido e painel à esquerda valem desde o começo do <body>", () => {
  const dock = JSON.stringify({ side: "left" });
  const hidden = page({ saved: { "ai-panel-hidden": "1", "ai-dock": dock } });
  assert.ok(hidden.classes.has("panel-hidden"));
  assert.equal(hidden.window.document.body.dataset.dock, "left");
  hidden.layout.hidden.set(false);
  assert.equal(hidden.classes.has("panel-hidden"), false);
  assert.equal(hidden.data.has("ai-panel-hidden"), false);
  // Em tela média o painel é gaveta: o lado guardado não se aplica.
  assert.equal(page({ width: 1100, saved: { "ai-dock": dock } }).window.document.body.dataset.dock, undefined);
  // Fora da IA, a preferência do painel da IA não esconde nada.
  assert.equal(page({ path: "/", saved: { "ai-panel-hidden": "1" } }).classes.has("panel-hidden"), false);
});

test("a altura do painel embaixo cabe na janela", () => {
  const { layout, vars } = page({ height: 700, saved: { "ui-panel-height-ai": "2000" } });
  assert.equal(vars.get("--panel-height"), "500px");
  assert.equal(layout.height.save(50), 160);
  layout.height.reset();
  assert.equal(vars.has("--panel-height"), false);
});
