// A tela PC: a conta do toque e da largura da imagem.
import assert from "node:assert/strict";
import { test } from "node:test";

import { clampPan, clock, fraction, lagOf, widthFor, zoomAt } from "../../src/gestao/web/static/js/pc.js";

test("o toque vira a proporção dentro da imagem, onde quer que ela esteja", () => {
  const rect = { left: 10, top: 100, width: 400, height: 200 };
  assert.deepEqual(fraction(rect, 110, 150), { x: 0.25, y: 0.25 });
  assert.equal(fraction(rect, 5, 150), null);
  assert.equal(fraction(rect, 110, 301), null);
});

test("a largura pedida acompanha a tela do aparelho e para no teto", () => {
  assert.equal(widthFor(374, 3, 1), 960);
  assert.equal(widthFor(374, 3, 3), 1568);
  assert.equal(widthFor(300, 1), 640);
  assert.equal(widthFor(1200, 2, 2), 1568);
});

test("a hora do registro sai curta", () => {
  assert.equal(clock("2026-12-22T21:05:09"), "22/12 21:05");
  assert.equal(clock(""), "");
});

test("só passo de computador conta, e a aba aparece uma vez por leva de ações", async () => {
  const { agentTouched, onAgentReveal, pcTool } = await import("../../src/gestao/web/static/js/pc.js");
  assert.equal(pcTool({ name: "mcp__gestao__computador_clicar" }), "computador clicar");
  assert.equal(pcTool({ name: "call_mcp_tool", args: { ToolName: "computador_captura" } }), "computador captura");
  assert.equal(pcTool({ name: "mcp__gestao__navegador_clicar" }), "");
  let shown = 0;
  onAgentReveal(() => (shown += 1));
  assert.equal(agentTouched({ id: "a", name: "Bash" }, 1000), false);
  assert.equal(agentTouched({ id: "b", name: "mcp__gestao__computador_clicar" }, 100000), true);
  assert.equal(agentTouched({ id: "b", name: "mcp__gestao__computador_clicar" }, 100500), false); // o mesmo passo
  assert.equal(agentTouched({ id: "c", name: "mcp__gestao__computador_digitar" }, 101000), false); // a mesma leva
  assert.equal(agentTouched({ id: "d", name: "mcp__gestao__computador_clicar" }, 300000), true);
  assert.equal(shown, 2);
});

test("a pinça amplia em torno dos dedos e o arrasto não tira a imagem de vista", () => {
  const start = { scale: 1, tx: 0, ty: 0 };
  const twice = zoomAt(start, 100, 50, 2);
  assert.deepEqual(twice, { scale: 2, tx: -100, ty: -50 }); // o ponto (100, 50) fica onde estava
  assert.equal(zoomAt(start, 0, 0, 9).scale, 5);
  assert.equal(zoomAt(twice, 100, 50, 0.2).scale, 1);
  assert.deepEqual(clampPan({ scale: 2, tx: 40, ty: -900 }, 400, 200), { tx: 0, ty: -200 });
  assert.deepEqual(clampPan({ scale: 1, tx: -30, ty: -30 }, 400, 200), { tx: 0, ty: 0 });
});

test("o atraso é medido contra o quadro mais rápido, não contra o relógio do PC", () => {
  const state = {};
  assert.equal(lagOf(state, 1000, 9000), 0); // relógios 8 s fora: sem atraso ainda
  assert.equal(lagOf(state, 2000, 10050), 50);
  assert.equal(lagOf(state, 3000, 12500), 1500);
  assert.equal(lagOf(state, 4000, 11900), 0); // um quadro mais rápido vira a referência
});
