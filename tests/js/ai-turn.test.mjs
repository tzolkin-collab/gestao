// O estado do turno na tela: os mesmos eventos levam ao mesmo estado, venham de uma
// vez, em pedaços, ou repetidos por uma reconexão.
import assert from "node:assert/strict";
import { test } from "node:test";

import { applyEvent, blankTurn, followEvents, readLines } from "../../src/gestao/web/static/js/ai-turn.js";

const EVENTS = [
  { seq: 1, agent: "claude", start: true, round: 0, phase: "" },
  { seq: 2, agent: "claude", think: 3 },
  { seq: 3, agent: "claude", delta: "Olá, " },
  { seq: 4, agent: "claude", step: { id: "a", name: "Read", state: "running" } },
  { seq: 5, agent: "claude", delta: "mundo" },
  { seq: 6, agent: "claude", step: { id: "a", name: "Read", state: "done" } },
  { seq: 7, agent: "claude", done: true, stopped: false },
  { seq: 8, agent: "", end: "done" },
];

const body = (chunks) =>
  new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
      controller.close();
    },
  });
const ndjson = (events) => events.map((e) => JSON.stringify(e) + "\n").join("");

test("os eventos montam a resposta do agente", () => {
  const turn = blankTurn();
  const effects = EVENTS.map((e) => applyEvent(turn, e, 100));
  assert.deepEqual(effects.map((e) => e.kind), ["start", "paint", "paint", "paint", "paint", "paint", "done", "end"]);
  const done = effects[6];
  assert.equal(done.board.text, "Olá, mundo");
  assert.equal(done.board.live, false);
  assert.deepEqual(done.board.work.steps, [{ id: "a", name: "Read", state: "done", started: 100 }]);
  assert.equal(done.board.work.think, 3);
  assert.equal(turn.ended, "done");
  assert.equal(turn.seq, 8);
  assert.equal(turn.boards.size, 0);
});

test("evento repetido por uma reconexão não é aplicado duas vezes", () => {
  const turn = blankTurn();
  for (const event of EVENTS.slice(0, 5)) applyEvent(turn, event);
  assert.equal(applyEvent(turn, EVENTS[2]), null);
  assert.equal(applyEvent(turn, EVENTS[4]), null);
  assert.equal(turn.boards.get("claude").text, "Olá, mundo");
});

test("recarregar no meio chega ao mesmo estado de quem viu ao vivo", () => {
  const live = blankTurn();
  const reloaded = blankTurn();
  for (const event of EVENTS.slice(0, 5)) applyEvent(live, event, 7);
  // Quem recarrega recebe o passado de uma vez e depois o resto.
  for (const event of EVENTS.slice(0, 3)) applyEvent(reloaded, event, 7);
  for (const event of EVENTS.slice(3, 5)) applyEvent(reloaded, event, 7);
  assert.deepEqual([...reloaded.boards], [...live.boards]);
  assert.equal(reloaded.seq, live.seq);
});

test("dois agentes ao mesmo tempo, recomeço, entrega e falha", () => {
  const turn = blankTurn();
  applyEvent(turn, { seq: 1, agent: "claude", start: true, phase: "mesa" });
  applyEvent(turn, { seq: 2, agent: "antigravity", start: true, phase: "mesa" });
  applyEvent(turn, { seq: 3, agent: "claude", delta: "rascunho" });
  applyEvent(turn, { seq: 4, agent: "antigravity", delta: "outro" });
  assert.equal(applyEvent(turn, { seq: 5, agent: "claude", reset: true }).reset, true);
  assert.equal(turn.boards.get("claude").text, "");
  assert.equal(turn.boards.get("claude").work.phase, "mesa");
  assert.equal(turn.boards.get("antigravity").text, "outro");
  assert.equal(applyEvent(turn, { seq: 6, agent: "gemini", delta: "ninguém" }), null);
  assert.equal(turn.delivered, false);
  applyEvent(turn, { seq: 7, agent: "claude", start: true, phase: "unir" });
  assert.equal(turn.delivered, true);
  const failure = applyEvent(turn, { seq: 8, agent: "claude", done: true, error: "limite", note: "Sem cota." });
  assert.deepEqual([failure.error, failure.note], ["limite", "Sem cota."]);
  assert.deepEqual(applyEvent(turn, { seq: 9, agent: "", failed: "RuntimeError: x" }), { kind: "failed", error: "RuntimeError: x" });
  assert.deepEqual(applyEvent(turn, { seq: 10, agent: "", end: "failed", error: "x" }), { kind: "end", state: "failed", error: "x" });
  assert.equal(turn.failed, true);
  assert.equal(turn.boards.get("antigravity").live, false);
});

test("avisos do turno viram efeitos próprios", () => {
  const turn = blankTurn();
  assert.equal(applyEvent(turn, { seq: 1, agent: "claude", debate: { by: "claude", text: "pediu" } }).kind, "debate");
  assert.equal(applyEvent(turn, { seq: 2, agent: "", followup: "recado" }).text, "recado");
  assert.equal(applyEvent(turn, { seq: 3, agent: "", plan: { plan: { etapas: [] } } }).kind, "plan");
});

test("as linhas saem inteiras mesmo quando chegam partidas", async () => {
  const text = ndjson(EVENTS.slice(0, 3));
  const cut = Math.floor(text.length / 2);
  const lines = [];
  for await (const line of readLines(body([text.slice(0, 5), text.slice(5, cut), text.slice(cut)]))) lines.push(line);
  assert.deepEqual(lines, EVENTS.slice(0, 3));
});

test("conexão que cai no meio continua de onde parou, sem repetir", async () => {
  const asked = [];
  // A primeira resposta cai depois de 3 eventos; a segunda falha; a terceira traz o resto.
  const fetcher = async (url) => {
    asked.push(url);
    if (asked.length === 1) return { ok: true, status: 200, body: body([ndjson(EVENTS.slice(0, 3))]) };
    if (asked.length === 2) throw new TypeError("rede caiu");
    const since = Number(url.split("=")[1]);
    return { ok: true, status: 200, body: body([ndjson(EVENTS.filter((e) => e.seq > since))]) };
  };
  const turn = blankTurn();
  const seen = [];
  for await (const event of followEvents((since) => `/eventos?desde=${since}`, turn, { fetcher, wait: 1 })) {
    seen.push(event.seq);
    applyEvent(turn, event);
  }
  assert.deepEqual(asked, ["/eventos?desde=0", "/eventos?desde=3", "/eventos?desde=3"]);
  assert.deepEqual(seen, [1, 2, 3, 4, 5, 6, 7, 8]);
  assert.equal(turn.ended, "done");
});

test("desiste se o turno sumiu ou se o app não volta", async () => {
  const gone = blankTurn();
  for await (const _ of followEvents(() => "/x", gone, { fetcher: async () => ({ ok: false, status: 404 }), wait: 1 })) assert.fail("não devia vir nada");
  assert.equal(gone.ended, "");

  let tries = 0;
  const down = async () => {
    tries += 1;
    throw new TypeError("fora do ar");
  };
  for await (const _ of followEvents(() => "/x", blankTurn(), { fetcher: down, wait: 1, retries: 4 })) assert.fail("não devia vir nada");
  assert.equal(tries, 4);
});

test("trocar de conversa cancela o acompanhamento", async () => {
  const abort = new AbortController();
  const fetcher = async () => ({ ok: true, status: 200, body: body([ndjson(EVENTS.slice(0, 2))]) });
  const run = (async () => {
    for await (const event of followEvents(() => "/x", blankTurn(), { fetcher, wait: 10_000, signal: abort.signal })) if (event.seq === 2) abort.abort(new Error("saiu"));
  })();
  await assert.rejects(run, /saiu/);
});

test("sinal de vida segura a conexão e não chega à tela", async () => {
  const turn = blankTurn();
  const seen = [];
  const fetcher = async () => new Response(body([ndjson([{ ping: 1 }, EVENTS[0], { ping: 1 }, EVENTS[7]])]));
  for await (const event of followEvents(() => "/eventos", turn, { fetcher, wait: 0 })) {
    seen.push(event);
    applyEvent(turn, event);
  }
  assert.deepEqual(seen, [EVENTS[0], EVENTS[7]]);
});

// Uma resposta que manda o começo e fica muda, como a do celular que trocou de rede.
const mute = (events, signal) =>
  new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(ndjson(events)));
        signal.addEventListener("abort", () => controller.error(signal.reason));
      },
    }),
  );

for (const [title, options] of [
  ["conexão muda é trocada por outra, do ponto em que parou", { silence: 30 }],
  ["a tela que volta reconecta na hora", { onWake: (run) => void setTimeout(run, 20) }],
]) {
  test(title, async () => {
    const turn = blankTurn();
    const asked = [];
    const fetcher = async (since, { signal }) => {
      asked.push(since);
      return asked.length === 1 ? mute(EVENTS.slice(0, 3), signal) : new Response(body([ndjson(EVENTS.slice(since))]));
    };
    for await (const event of followEvents((since) => since, turn, { fetcher, wait: 0, ...options })) applyEvent(turn, event);
    assert.deepEqual(asked, [0, 3]);
    assert.equal(turn.ended, "done");
  });
}
