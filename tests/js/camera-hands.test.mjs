// As mãos do modo câmera: dos 21 pontos sai o gesto certo, sem piscar na fronteira, e a
// mão é a mesma de um quadro para o outro mesmo que o rastreador troque a ordem.
import assert from "node:assert/strict";
import { test } from "node:test";

import { Hand, Hands, measure } from "../../src/gestao/web/static/js/camera-hands.js";

// Uma mão inventada, com a palma em (x, y): `pinch` junta polegar e indicador, `fist`
// recolhe os outros dedos para perto do pulso.
// `point` deixa só o indicador esticado; `bend` (0 a 1) o dobra, como num toque no ar.
function hand(x, y, { pinch = false, fist = false, point = false, bend = 0 } = {}) {
  if (point) {
    const s = 0.1;
    const points = Array.from({ length: 21 }, () => ({ x, y }));
    points[0] = { x, y: y + s };
    points[12] = { x, y: y + s - s * 0.9 };
    points[16] = { x: x + 0.02, y: y + s - s * 0.9 };
    points[20] = { x: x + 0.04, y: y + s - s * 0.9 };
    points[8] = { x: x - 0.03, y: y - s * (1 - bend * 0.75) };
    points[4] = { x: x + 0.05, y: y + 0.03 };
    return points;
  }
  const s = 0.1; // pulso até a base do dedo médio
  const points = Array.from({ length: 21 }, () => ({ x, y }));
  points[0] = { x, y: y + s };
  points[9] = { x, y };
  const far = fist ? 0.9 : 2;
  points[12] = { x, y: y + s - s * far };
  points[16] = { x: x + 0.02, y: y + s - s * far };
  points[20] = { x: x + 0.04, y: y + s - s * far };
  points[8] = { x: x - 0.03, y: fist ? y + 0.02 : y - s };
  points[4] = pinch || fist ? { x: points[8].x + 0.005, y: points[8].y + 0.005 } : { x: x - 0.09, y };
  return points;
}

test("mede a pinça e o punho em tamanhos de mão", () => {
  assert.ok(measure(hand(0.5, 0.5)).pinch > 0.8);
  assert.ok(measure(hand(0.5, 0.5, { pinch: true })).pinch < 0.2);
  assert.ok(measure(hand(0.5, 0.5, { fist: true })).curl < 1.1);
  assert.ok(measure(hand(0.5, 0.5)).curl > 1.8);
});

test("a pinça só começa depois de dois quadros seguidos, e avisa quando começa e acaba", () => {
  const h = new Hand();
  let t = 0;
  const step = (opts) => h.update(hand(0.5, 0.5, opts), (t += 33));
  assert.equal(step().mode, "open");
  assert.equal(step({ pinch: true }).started, "");
  const began = step({ pinch: true });
  assert.deepEqual([began.mode, began.started], ["pinch", "pinch"]);
  assert.equal(step({ pinch: true }).started, "");
  step();
  const done = step();
  assert.deepEqual([done.mode, done.ended], ["open", "pinch"]);
});

test("punho fechado é agarrar, não pinça, mesmo com o polegar encostado", () => {
  const h = new Hand();
  let state;
  for (let i = 1; i <= 3; i++) state = h.update(hand(0.4, 0.4, { fist: true }), i * 33);
  assert.equal(state.mode, "fist");
});

test("a mão que se move ganha velocidade na direção do movimento", () => {
  const h = new Hand();
  let state;
  for (let i = 0; i < 12; i++) state = h.update(hand(0.2 + i * 0.05, 0.5), i * 33);
  assert.ok(state.vx > 0.8, `vx ${state.vx}`);
  assert.ok(Math.abs(state.vy) < 0.1);
});

test("duas mãos continuam sendo as mesmas quando o rastreador troca a ordem", () => {
  const hands = new Hands();
  const first = hands.update([hand(0.2, 0.5), hand(0.8, 0.5)], 33).hands.map((s) => s.hand);
  const next = hands.update([hand(0.79, 0.5), hand(0.21, 0.5)], 66).hands.map((s) => s.hand);
  assert.equal(next[0], first[1]);
  assert.equal(next[1], first[0]);
});

test("mão que some por um instante é mantida; se demora, é dada por perdida", () => {
  const hands = new Hands(300);
  const [{ hand: only }] = hands.update([hand(0.5, 0.5)], 0).hands;
  const soon = hands.update([], 100);
  assert.deepEqual([soon.hands.length, soon.lost.length], [1, 0]);
  assert.ok(soon.hands[0].away);
  const late = hands.update([], 500);
  assert.deepEqual([late.hands.length, late.lost[0]], [0, only]);
});

test("o arremesso vale pela velocidade de antes de frear para abrir a mão", () => {
  const h = new Hand();
  let t = 0;
  for (let i = 0; i < 10; i++) h.update(hand(0.1 + i * 0.07, 0.5, { fist: true }), (t += 33));
  for (let i = 0; i < 3; i++) h.update(hand(0.73, 0.5), (t += 33)); // parou e abriu
  assert.ok(Math.abs(h.vx) < 1, `parada: ${h.vx}`);
  assert.ok(h.fling().vx > 1.5, `arremesso: ${h.fling().vx}`);
  for (let i = 0; i < 12; i++) h.update(hand(0.73, 0.5), (t += 33));
  assert.ok(h.fling().vx < 0.3); // meio segundo depois, já não é arremesso
});

test("só o indicador esticado é apontar, e o cursor é a ponta do dedo", () => {
  const h = new Hand();
  let t = 0;
  let last;
  for (let i = 0; i < 6; i++) last = h.update(hand(0.5, 0.5, { point: true }), (t += 40));
  assert.equal(last.mode, "point");
  assert.ok(Math.abs(last.x - 0.47) < 0.01 && Math.abs(last.y - 0.4) < 0.01, `${last.x}, ${last.y}`);
});

test("dobrar o dedo e voltar é um clique, no lugar para onde ele apontava", () => {
  const h = new Hand();
  let t = 0;
  const step = (opts) => h.update(hand(0.5, 0.5, { point: true, ...opts }), (t += 40));
  for (let i = 0; i < 6; i++) step();
  const taps = [];
  for (const bend of [0.5, 1, 1, 0.5, 0, 0]) {
    const s = step({ bend });
    assert.equal(s.mode, "point"); // o meio do toque não vira punho
    assert.equal(s.started, "");
    if (s.tap) taps.push(s);
  }
  assert.equal(taps.length, 1);
  assert.ok(Math.abs(taps[0].y - 0.4) < 0.012, `clicou em ${taps[0].y}`); // não desceu com o dedo
});

test("dedo que dobra e fica dobrado não clica: a mão fechou e vira punho", () => {
  const h = new Hand();
  let t = 0;
  for (let i = 0; i < 6; i++) h.update(hand(0.5, 0.5, { point: true }), (t += 40));
  let tapped = false;
  let last;
  for (let i = 0; i < 20; i++) {
    last = h.update(hand(0.5, 0.5, { fist: true }), (t += 40));
    tapped ||= last.tap;
  }
  assert.equal(tapped, false);
  assert.equal(last.mode, "fist");
});

test("a mão perto da câmera é maior, e girar o pulso muda o giro", () => {
  const h = new Hand();
  let t = 0;
  for (let i = 0; i < 12; i++) h.update(hand(0.5, 0.5, { fist: true }), (t += 40));
  const far = h.size;
  assert.ok(Math.abs(far - 0.1) < 0.005);
  assert.ok(Math.abs(h.roll + Math.PI / 2) < 0.05); // dedos para cima
  const turned = hand(0.5, 0.5, { fist: true }).map((p) => ({ x: 0.5 - (p.y - 0.5), y: 0.5 + (p.x - 0.5) }));
  for (let i = 0; i < 20; i++) h.update(turned, (t += 40));
  assert.ok(Math.abs(h.roll) < 0.05, `giro ${h.roll}`); // um quarto de volta
  assert.ok(Math.abs(h.size - far) < 0.005); // e a mão não mudou de tamanho por girar
});

// A mão em 3D (metros): cada dedo com base, junta e ponta. `bent` dobra o dedo na junta.
function world({ index = 0, others = 0, pinch = false } = {}) {
  const w = Array.from({ length: 21 }, () => ({ x: 0, y: 0, z: 0 }));
  w[9] = { x: 0, y: -0.09, z: 0 };
  const finger = (base, knuckle, tip, x, bent) => {
    w[base] = { x, y: -0.09, z: 0 };
    w[knuckle] = { x, y: -0.13, z: 0 };
    const a = (bent * Math.PI) / 180;
    w[tip] = { x, y: -0.13 - 0.05 * Math.cos(a), z: 0.05 * Math.sin(a) };
  };
  finger(5, 6, 8, -0.02, index);
  finger(9, 10, 12, 0, others);
  finger(13, 14, 16, 0.02, others);
  finger(17, 18, 20, 0.04, others);
  w[4] = pinch ? { ...w[8], x: w[8].x + 0.015 } : { x: -0.07, y: -0.05, z: 0 };
  return w;
}

test("com a mão em 3D, dedo apontado para a câmera continua apontando", () => {
  // Na imagem o indicador está encolhido (curto), como quando aponta para a lente;
  // pelo ângulo da junta ele está reto, e é isso que vale.
  const flat = hand(0.5, 0.5, { point: true, bend: 0.9 });
  assert.ok(measure(flat).reach < 1.42); // pela imagem, pareceria punho
  const h = new Hand();
  let t = 0;
  let last;
  for (let i = 0; i < 6; i++) {
    const points = hand(0.5, 0.5, { point: true, bend: 0.9 });
    points.world = world({ index: 0, others: 150 });
    last = h.update(points, (t += 40));
  }
  assert.equal(last.mode, "point");
  const fist = hand(0.5, 0.5, { fist: true });
  fist.world = world({ index: 150, others: 150 });
  for (let i = 0; i < 20; i++) last = h.update(fist, (t += 40));
  assert.equal(last.mode, "fist");
  const open = hand(0.5, 0.5);
  open.world = world();
  for (let i = 0; i < 6; i++) last = h.update(open, (t += 40));
  assert.equal(last.mode, "open");
  const pinching = hand(0.5, 0.5);
  pinching.world = world({ index: 40, pinch: true });
  for (let i = 0; i < 6; i++) last = h.update(pinching, (t += 40));
  assert.equal(last.mode, "pinch");
});

test("parada a mão não treme; em movimento o cursor não fica para trás", () => {
  const h = new Hand();
  let t = 0;
  for (let i = 0; i < 30; i++) h.update(hand(0.5 + (i % 2 ? 0.004 : -0.004), 0.5), (t += 33));
  const a = h.x;
  h.update(hand(0.496, 0.5), (t += 33));
  assert.ok(Math.abs(h.x - a) < 0.002, `tremeu ${Math.abs(h.x - a)}`);
  for (let i = 1; i <= 10; i++) h.update(hand(0.5 + i * 0.03, 0.5), (t += 33));
  assert.ok(0.8 - 0.06 - h.x < 0.012, `ficou para trás: ${h.x}`); // o cursor é o meio da pinça, 0.06 à esquerda
});
