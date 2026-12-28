// O turno na tela, sem tocar na tela: o estado de um turno em andamento e a função que
// aplica um evento a ele. Quem acabou de enviar, quem recarregou a página e quem
// reconectou passam os mesmos eventos (gravados e numerados pelo app) por aqui, então
// chegam ao mesmo estado. Sem DOM de propósito: roda em `node --test`.

export function blankTurn() {
  return {
    seq: 0, // o número do último evento aplicado: é de onde uma reconexão continua
    boards: new Map(), // agente -> { agent, text, work, live }: quem está respondendo agora
    ended: "", // done, stopped, failed ou interrupted
    failed: false,
    delivered: false, // houve fase de entrega: a conversa é redesenhada no fim
  };
}

const blankWork = (from) => ({ steps: [], think: 0, thought: "", round: from.round, phase: from.phase, stage: from.stage });

// Aplica o evento ao turno e devolve o que mudou, para quem desenha: { kind, … } ou null
// quando não há nada a fazer (evento repetido, ou de um agente que não está na tela).
export function applyEvent(turn, event, now = Date.now() / 1000) {
  if (event.seq) {
    if (event.seq <= turn.seq) return null; // já aplicado: veio de novo numa reconexão
    turn.seq = event.seq;
  }
  if ("end" in event) {
    turn.ended = event.end;
    if (event.end === "failed") turn.failed = true;
    for (const board of turn.boards.values()) board.live = false;
    return { kind: "end", state: event.end, error: event.error ?? "" };
  }
  if (event.failed) {
    turn.failed = true;
    return { kind: "failed", error: event.failed };
  }
  if (event.debate) return { kind: "debate", by: event.debate.by, text: event.debate.text };
  if (event.plan) return { kind: "plan", plan: event.plan.plan };
  if (event.followup) return { kind: "followup", text: event.followup };
  if (event.start) {
    const board = { agent: event.agent, text: "", work: blankWork(event), live: true };
    if (event.phase === "entrega" || event.phase === "unir") turn.delivered = true;
    turn.boards.set(event.agent, board);
    return { kind: "start", agent: event.agent, board };
  }
  const board = turn.boards.get(event.agent);
  if (!board) return null;
  if (event.delta) board.text += event.delta;
  else if (event.think) board.work.think = event.think;
  else if (event.thought) board.work.thought += event.thought;
  else if (event.step) {
    const at = board.work.steps.findIndex((s) => s.id === event.step.id);
    const step = { ...event.step, started: board.work.steps[at]?.started ?? now };
    if (at < 0) board.work.steps.push(step);
    else board.work.steps[at] = step;
  } else if (event.reset) {
    // A sessão guardada do agente não abriu: ele recomeça com a conversa inteira.
    board.text = "";
    board.work = blankWork(board.work);
  } else if (event.done) {
    board.live = false;
    turn.boards.delete(event.agent);
    return { kind: "done", agent: event.agent, board, stopped: Boolean(event.stopped), error: event.error ?? "", note: event.note ?? "" };
  } else return null;
  return { kind: "paint", agent: event.agent, board, reset: Boolean(event.reset) };
}

// As linhas NDJSON de uma resposta, uma a uma, conforme chegam.
export async function* readLines(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) if (line.trim()) yield JSON.parse(line);
  }
  if (buffer.trim()) yield JSON.parse(buffer);
}

const sleep = (ms, signal) =>
  new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(signal.reason ?? new Error("cancelado"));
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => (clearTimeout(timer), reject(signal.reason ?? new Error("cancelado"))), { once: true });
  });

// Os eventos do turno a partir do que `turn` já tem, até o evento de fim. Se a conexão
// cai no meio, liga de novo pedindo só o que falta (`urlFrom(turn.seq)`): nada repete e
// nada se perde. Desiste depois de `retries` tentativas seguidas sem receber nada, ou
// se o turno não existe mais; quem chama vê que `turn.ended` ficou vazio.
// Quem consome aplica cada evento a `turn` antes de pedir o próximo.
// O app dá sinal de vida (`ping`) a cada 10 s. Sem nada por `silence`, a conexão morreu
// sem avisar (celular que trocou de rede ou ficou no bolso) e outra é aberta. `onWake`
// recebe uma função a chamar quando a tela volta: confere na hora, sem esperar.
export async function* followEvents(urlFrom, turn, { signal, fetcher = fetch, wait = 1000, retries = 30, silence = 30_000, onWake } = {}) {
  let quiet = 0;
  while (quiet < retries) {
    if (signal?.aborted) throw signal.reason ?? new Error("cancelado");
    let got = false;
    const line = new AbortController(); // só esta conexão; `signal` é o acompanhamento todo
    const drop = () => line.abort(new Error("conexão parada"));
    const quit = () => line.abort(signal.reason);
    signal?.addEventListener("abort", quit, { once: true });
    const unwake = onWake?.(drop);
    let timer = setTimeout(drop, silence);
    try {
      const response = await fetcher(urlFrom(turn.seq), { signal: line.signal });
      if (response.status === 404) return;
      if (response.ok) {
        for await (const event of readLines(response.body)) {
          got = true;
          clearTimeout(timer);
          timer = setTimeout(drop, silence);
          if (event.ping) continue;
          yield event;
          if ("end" in event) return;
        }
      }
    } catch (error) {
      if (signal?.aborted) throw error;
    } finally {
      clearTimeout(timer);
      unwake?.();
      signal?.removeEventListener("abort", quit);
    }
    quiet = got ? 0 : quiet + 1;
    await sleep(wait, signal);
  }
}
