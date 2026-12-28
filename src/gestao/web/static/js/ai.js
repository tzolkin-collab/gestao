// IA: sessões de chat com os agentes da máquina (pasta, modelo, modo e esforço na
// caixa de mensagem; ambiente e uso do contexto no painel), notas e agendados.

import { api, askForm, ask as askUser, element, toast } from "./core.js";
import { folderLabel, loadFolders, logoFor, openFile, pickFolder, setFolder } from "./ai-common.js";
import { AGENT_NAMES, thousands } from "./ai-shared.js";
import { leanSteps, paintAnswer, paintWork, planCard } from "./ai-rich.js";
import { createDrafts } from "./ai-drafts.js";
import { applyEvent, blankTurn, followEvents, readLines } from "./ai-turn.js";
import { paintPreviews, refreshWork, showPane, workChanged } from "./ai-work.js";
import { agentTouched, setPcChat } from "./pc.js";
import { isCommand } from "./ai-compose.js";
import { drawGraph } from "./ai-graph.js";

const page = document.querySelector("[data-ai]");
// As IAs cadastradas em Integrações têm um botão na caixa; das apagadas sobra o nome.
const extraBoxes = () => [...document.querySelectorAll("[data-chat-form] input[data-extra]")];
const LABELS = {
  ...AGENT_NAMES,
  user: "Você",
  flash: `${document.documentElement.dataset.assistant} (rápido)`,
  ...JSON.parse(page?.dataset.goneAgents || "{}"),
  ...Object.fromEntries(extraBoxes().map((box) => [box.value, box.dataset.extra])),
};

// As preferências de Configurações › Conversas; mudam ao vivo quando trocam lá.
let prefs = JSON.parse(page?.dataset.prefs || "{}");
const narrow = matchMedia("(width <= 820px)");
const sendsWithCtrl = () => prefs.enviar === "ctrl";
function paintSendHint() {
  const button = document.querySelector("[data-chat-form] .send-btn");
  if (!button) return;
  const [send, line] = sendsWithCtrl() ? ["Ctrl Enter", "Enter"] : ["Enter", "Shift Enter"];
  button.title = `Enviar (${send}) · ${line} quebra a linha`;
  button.setAttribute("aria-label", `Enviar (${send}; ${line} quebra a linha)`);
}
document.addEventListener("preferencias", (event) => {
  prefs = event.detail;
  paintSendHint();
});
paintSendHint();

/** As opções de uma conversa nova: o que está nas Configurações passa na frente. */
function freshOptions(base) {
  const models = { ...base.models };
  if (prefs.modelo_claude) models.claude = prefs.modelo_claude;
  if (prefs.modelo_antigravity) models.antigravity = prefs.modelo_antigravity;
  return { ...base, models, ...(prefs.capacidade ? { effort: prefs.capacidade } : {}) };
}

/** A marca de quem fala: a cor ou o logo do agente. */
function agentMark(key) {
  const logo = document.querySelector(`[data-agent-logo="${CSS.escape(key)}"]`);
  if (!logo) return element("span", `agent-dot agent-${key}`);
  const copy = logo.cloneNode(true);
  delete copy.dataset.agentLogo;
  return copy;
}

// A ficha de cada IA (services/ai_sheet.py): true faz, false não faz, null não se sabe.
const sheets = JSON.parse(page?.dataset.sheets || "{}");
const pairs = (box) => sheets[box.value]?.roles.includes("dupla") ?? !box.dataset.extra;

/** O que as IAs ligadas fazem, juntas: o que nenhuma faz some da caixa. */
function abilities() {
  const on = [...(form()?.querySelectorAll("input[name=agents]:checked") ?? [])].map((b) => sheets[b.value]).filter(Boolean);
  const some = (key) => !on.length || on.some((sheet) => sheet.can[key] !== false);
  const levels = new Set(on.flatMap((sheet) => sheet.efforts));
  return { on, files: some("files"), image: some("image"), effort: on.length ? levels.size > 0 : true, levels };
}

/** Só faz dupla quem mexe em arquivos; quem não mexe responde sozinha. No máximo duas. */
function chooseAgent(box) {
  const boxes = [...form().querySelectorAll("input[name=agents]")];
  if (box.checked) {
    for (const other of boxes) {
      if (other !== box && !(pairs(box) && pairs(other))) other.checked = false;
    }
    const others = boxes.filter((other) => other !== box && other.checked);
    if (others.length > 1) others[0].checked = false;
  } else if (!boxes.some((other) => other.checked) && box.dataset.extra) restoreAgents();
  syncModePicker();
  renderPending();
}

function restoreAgents() {
  form().querySelectorAll("input[name=agents]").forEach((box) => (box.checked = !box.dataset.extra && !box.disabled));
}

/** Conversa aberta: volta a IA que respondeu por último nela. */
function followAgent(messages) {
  const last = messages.findLast((m) => m.role !== "user")?.role;
  const boxes = extraBoxes();
  const mine = boxes.find((box) => box.value === last && !box.disabled);
  if (mine) {
    boxes.concat([...form().querySelectorAll("input[name=agents]")]).forEach((box) => (box.checked = box === mine));
    chooseAgent(mine);
  } else if (boxes.some((box) => box.checked)) restoreAgents();
}
// Mensagens que não vêm de você: o pedido da sessão mãe e os relatórios das filhas.
const AUTO = { mae: "Sessão mãe", filhas: "Sessões filhas", gestao: "Gestão", pc: "PC" };

// -- sessão ----------------------------------------------------------------------

let chatId = null;
setPcChat(() => chatId ?? "");
let extraDirs = []; // pastas extras da sessão, além da pasta de trabalho
let projects = null; // projetos da Gestão, com a pasta de cada um
const log = () => document.querySelector("[data-chat-log]");
const form = () => document.querySelector("[data-chat-form]");

// -- anexos (colar, arrastar ou clipe) -------------------------------------------

let pending = []; // anexos já guardados no cofre, esperando o envio
const fileUrl = (path) => `/api/ai/attachments/file?path=${encodeURIComponent(path)}`;
const KIND_ICON = { image: "🖼", pdf: "📄", doc: "📄", video: "🎬", audio: "🎙", other: "📎" };

function attachmentView(item, removable = false) {
  const chip = element(item.kind === "image" ? "a" : "a", `attach attach-${item.kind}`);
  chip.href = fileUrl(item.path);
  chip.target = "_blank";
  chip.title = item.name;
  if (item.kind === "image") {
    const img = element("img", "");
    img.src = fileUrl(item.path);
    img.alt = item.name;
    chip.append(img);
  } else {
    chip.append(element("span", "attach-icon", KIND_ICON[item.kind] || "📎"), element("span", "attach-name", item.name));
    if (item.kind === "video" && item.frames?.length) chip.append(element("small", "", `${item.frames.length} quadros`));
    if (item.kind === "audio" || item.kind === "video") {
      if (item.transcript) chip.title = `${item.name}

${item.transcript.slice(0, 600)}`;
      if (item.kind === "audio" || item.transcript) chip.append(element("small", "", item.transcript ? "transcrito" : "sem transcrição"));
    }
  }
  if (removable) {
    const x = element("button", "attach-x", "×");
    x.type = "button";
    x.title = "Tirar";
    x.dataset.attachRemove = item.path;
    chip.append(x);
  }
  return chip;
}

// O texto da caixa e os anexos são da conversa em que foram postos (ai-drafts.js).
const drafts = createDrafts(localStorage); // o texto guardado sobrevive a um F5
function moveDraft(from, to) {
  const box = form()?.elements.text;
  if (!box) return;
  const current = { text: box.value, files: pending };
  const back = drafts.swap(from, to, current);
  if (back === current) return;
  box.value = back.text;
  pending = back.files;
  renderPending();
  box.dispatchEvent(new Event("input", { bubbles: true }));
}

function renderPending() {
  const tray = document.querySelector("[data-chat-files]");
  if (!tray) return;
  tray.hidden = !pending.length;
  tray.replaceChildren(...pending.map((item) => attachmentView(item, true)));
  const { on, image } = abilities();
  if (!image && pending.some((item) => item.kind === "image" || item.kind === "video")) {
    const names = on.map((sheet) => sheet.label).join(" e ");
    tray.append(element("p", "attach-blind", `${names} não enxerga fotos. Troque de IA para ela ver a imagem.`));
  }
}

async function addFiles(files) {
  files = [...files].filter((f) => f.size);
  if (!files.length) return;
  const tray = document.querySelector("[data-chat-files]");
  tray.hidden = false;
  const media = files.some((f) => /^(audio|video)\//.test(f.type));
  const verb = media ? "Enviando e transcrevendo" : "Enviando";
  const loading = element("span", "attach attach-loading", files.length === 1 ? `${verb} ${files[0].name || "arquivo"}…` : `${verb} ${files.length} arquivos…`);
  tray.append(loading);
  const body = new FormData();
  // Imagem colada vem sem nome: ganha um.
  files.forEach((f, i) => body.append("files", f, f.name || `colado-${Date.now()}-${i}.${(f.type.split("/")[1] || "png").split(";")[0]}`));
  try {
    const response = await fetch("/api/ai/attachments", { method: "POST", body });
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Não deu para anexar.");
    pending.push(...(await response.json()));
  } catch (error) {
    toast(error.message);
  }
  renderPending();
}

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-chat-attach]")) document.querySelector("[data-chat-file-input]")?.click();
  const remove = event.target.closest("[data-attach-remove]");
  if (remove) {
    event.preventDefault();
    pending = pending.filter((item) => item.path !== remove.dataset.attachRemove);
    renderPending();
  }
});
// Ditado: grava no microfone, o Whisper da máquina transcreve e o texto entra na caixa.
let recorder = null;
async function toggleDictation(button) {
  if (recorder) return recorder.stop();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    return toast("Sem acesso ao microfone. Dá para usar o Win + H do Windows.");
  }
  const chunks = [];
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (event) => event.data.size && chunks.push(event.data);
  recorder.onstop = async () => {
    stream.getTracks().forEach((track) => track.stop());
    recorder = null;
    button.classList.remove("recording");
    button.classList.add("busy");
    button.title = "Transcrevendo…";
    try {
      const body = new FormData();
      body.append("file", new Blob(chunks, { type: chunks[0]?.type || "audio/webm" }), "ditado.webm");
      const response = await fetch("/api/ai/dictate", { method: "POST", body });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "Não deu para transcrever.");
      const box = form()?.elements.text;
      if (box && result.text) {
        const start = box.selectionStart ?? box.value.length;
        const before = box.value.slice(0, start);
        const glue = before && !/\s$/.test(before) ? " " : "";
        box.value = before + glue + result.text + box.value.slice(box.selectionEnd ?? start);
        box.dispatchEvent(new Event("input", { bubbles: true }));
        box.focus();
      } else if (!result.text) toast("Não entendi nada no áudio.");
    } catch (error) {
      toast(error.message);
    } finally {
      button.classList.remove("busy");
      button.title = "Ditar por voz: clique, fale e clique de novo (o Whisper transcreve)";
    }
  };
  recorder.start();
  button.classList.add("recording");
  button.title = "Gravando… clique para parar";
}

document.addEventListener("click", (event) => {
  const mic = event.target.closest("[data-chat-mic]");
  if (mic && !mic.classList.contains("busy")) toggleDictation(mic);
});

document.addEventListener("change", (event) => {
  if (!event.target.matches("[data-chat-file-input]")) return;
  addFiles(event.target.files);
  event.target.value = "";
});
document.addEventListener("paste", (event) => {
  if (!event.target.closest?.("[data-chat-form]")) return;
  const files = [...(event.clipboardData?.files || [])];
  if (!files.length) return;
  event.preventDefault();
  addFiles(files);
});
for (const type of ["dragover", "dragenter"]) {
  document.addEventListener(type, (event) => {
    const box = event.target.closest?.("[data-ai='chat']");
    if (!box || !event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    form()?.classList.add("dropping");
  });
}
document.addEventListener("dragleave", (event) => {
  if (!event.relatedTarget || !event.target.closest?.("[data-ai='chat']")?.contains(event.relatedTarget)) form()?.classList.remove("dropping");
});
document.addEventListener("drop", (event) => {
  const box = event.target.closest?.("[data-ai='chat']");
  if (!box || !event.dataTransfer?.files.length) return;
  event.preventDefault();
  form()?.classList.remove("dropping");
  addFiles(event.dataTransfer.files);
});

function bubble(role, text = "", files = [], work = {}) {
  if (work.auto === "debate") return debateNote(work.by, text);
  if (work.auto === "divisao") return planNote(work.plan);
  if (work.error) return errorNote(role, text); // o CLI não respondeu (cota, login, permissão)
  const auto = AUTO[work.auto];
  const box = element("article", `msg msg-${role}${auto ? " msg-auto" : ""}`);
  const who = element("header", "msg-who");
  if (work.phase === "unir") {
    // A resposta da dupla: uma voz só, com os dois nomes.
    who.append(element("span", "agent-dot agent-claude"), element("span", "agent-dot agent-antigravity"), "Claude Code e Antigravity");
    who.append(element("span", "msg-round", `resposta da dupla · escrita por ${LABELS[role] ?? role}`));
  } else who.append(agentMark(role), auto ?? LABELS[role] ?? role);
  // Com que modelo e esforço esta resposta rodou: aparece ao passar o mouse no nome.
  if (work.ran) who.title = `Modelo: ${work.ran.model} · esforço: ${work.ran.effort}`;
  if (role === "user" && work.recado) box.classList.add("msg-mesa");
  if (work.held) who.append(element("span", "msg-round", "guardado: a sessão já continuou sozinha várias vezes"));
  if (work.phase === "mesa") who.append(element("span", "msg-round", "na mesa · em paralelo"));
  else if (work.phase === "unir") {
    /* rótulo já posto acima */
  } else if (work.phase === "analise") who.append(element("span", "msg-round", work.idle ? "resposta" : "análise · em paralelo"));
  else if (work.phase === "execucao") who.append(element("span", "msg-round", work.stage ? `execução · etapa ${work.stage}` : "execução · em paralelo"));
  else if (work.phase === "entrega") who.append(element("span", "msg-round", "entrega · juntou as duas partes"));
  else if (work.phase === "propor") who.append(element("span", "msg-round", "propõe a divisão"));
  else if (work.phase === "revisar") who.append(element("span", "msg-round", "confere a divisão"));
  else if (work.phase === "conferir") who.append(element("span", "msg-round", "conferência · abriu o resultado"));
  else if (work.phase === "corrigir") who.append(element("span", "msg-round", "resposta final · corrigido após a conferência"));
  else if (work.round) who.append(element("span", "msg-round", `discussão · rodada ${work.round}`));
  const body = element("div", role === "user" && !auto ? "msg-body" : "msg-body markdown");
  if (auto) paintAnswer(body, text, false);
  else paint(body, role, text, false, work.steps ?? []);
  const copy = element("button", "msg-copy", "Copiar");
  copy.type = "button";
  copy.dataset.copyMsg = "";
  copy.title = "Copiar o texto desta mensagem";
  who.append(copy);
  box.append(who);
  if (files.length) {
    const list = element("div", "msg-files");
    list.append(...files.map((item) => attachmentView(item)));
    box.append(list);
  }
  if (role !== "user") {
    const trail = element("details", "msg-work");
    box.append(trail);
    paintWork(trail, work);
  }
  if (NEGOTIATION.has(work.phase)) {
    // Proposta e contraproposta de divisão são conversa entre os agentes: uma linha, que abre.
    const fold = element("details", "msg-fold");
    fold.append(element("summary", "", work.phase === "propor" ? "propôs a divisão do trabalho" : "conferiu a divisão"), body);
    box.append(fold);
  } else box.append(body);
  place(box);
  return body;
}

const NEGOTIATION = new Set(["propor", "revisar"]);

// Um bloco de opções só vale enquanto é a última pergunta em aberto: os anteriores, e o
// último se o usuário já escreveu depois dele, ficam desativados.
function markChoices() {
  const users = [...log().querySelectorAll(".msg-user:not(.msg-auto)")];
  // Caixa de próximo passo respondida (ou de um turno antigo): vira só a linha da pergunta.
  const nexts = [...log().querySelectorAll(".next-card")];
  nexts.forEach((card, at) => {
    const answered = users.some((u) => card.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_FOLLOWING);
    card.classList.toggle("answered", answered || at < nexts.length - 1);
  });
  const cards = [...log().querySelectorAll(".choice-card")];
  if (!cards.length) return;
  cards.forEach((card, at) => {
    const answered = users.some((u) => card.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_FOLLOWING);
    const expired = at < cards.length - 1 || answered;
    card.classList.toggle("expired", expired);
    card.querySelectorAll("button").forEach((b) => (b.disabled = expired && !b.classList.contains("picked")));
    if (expired) card.title = "Pergunta já respondida ou substituída por outra mais recente.";
  });
}

// -- rolagem: acompanha o fim só se você já está nele; se subiu para ler, um botão avisa

const nearEnd = () => {
  const box = log();
  return !box || box.scrollHeight - box.scrollTop - box.clientHeight < 120;
};

// Quem está lendo o fim continua no fim quando a caixa de escrever cresce, o teclado abre
// ou a faixa das filhas aparece: a conversa encolhe sem ninguém ter rolado.
let atEnd = true;
const settleEnd = new ResizeObserver(() => {
  const box = log();
  if (box && atEnd) box.scrollTop = box.scrollHeight;
});
function watchEnd() {
  const box = log();
  if (!box) return;
  settleEnd.disconnect();
  settleEnd.observe(box);
  atEnd = nearEnd();
}

// Abrindo uma conversa, tudo é montado aqui e entra na tela de uma vez. Um a um, cada
// balão media e rolava a conversa inteira de novo.
let building = null;

function place(node, into = building ?? log()) {
  if (building) return into.append(node);
  const stick = nearEnd();
  into.append(node);
  if (stick) log().scrollTop = log().scrollHeight;
  else showNewer();
}

function showNewer() {
  let pill = document.querySelector("[data-chat-newer]");
  if (!pill) {
    pill = element("button", "chat-newer", "↓ novas mensagens");
    pill.type = "button";
    pill.dataset.chatNewer = "";
    log().after(pill);
  }
  pill.hidden = false;
}

document.addEventListener("click", (event) => {
  if (!event.target.closest("[data-chat-newer]")) return;
  log().scrollTo({ top: log().scrollHeight, behavior: "smooth" });
  event.target.closest("[data-chat-newer]").hidden = true;
});
document.addEventListener(
  "scroll",
  (event) => {
    if (event.target !== log()) return;
    atEnd = nearEnd();
    if (!atEnd) return;
    const pill = document.querySelector("[data-chat-newer]");
    if (pill) pill.hidden = true;
  },
  true,
);

// -- a mesa do turno: os dois trabalhando juntos num cartão só, e as notas entre eles --


function mesaLine(note) {
  const line = element("div", `mesa-line mesa-${note.by}`);
  line.append(element("span", `agent-dot agent-${note.by}`), element("b", "", LABELS[note.by] ?? note.by), element("span", "mesa-text", note.text), element("small", "", (note.at || "").slice(11, 16)));
  return line;
}

function mesaBlock(notes, open = false) {
  const box = element("details", "mesa-board");
  box.open = open;
  box.append(element("summary", "", `Mesa do turno · ${notes.length === 1 ? "1 nota" : `${notes.length} notas`}`));
  const list = element("div", "mesa-lines");
  list.append(...notes.map(mesaLine));
  box.append(list);
  return box;
}

// O cartão ao vivo: uma faixa por agente, lado a lado, e a mesa embaixo.
function duoCard() {
  const card = element("section", "duo");
  card.append(element("header", "duo-head", "Claude Code e Antigravity trabalhando juntos"));
  const lanes = element("div", "duo-lanes");
  const board = element("div", "mesa-lines duo-mesa");
  card.append(lanes, board);
  place(card);
  return { card, lanes, board };
}

let mesaTimer = null;
function watchMesa(board, id) {
  clearInterval(mesaTimer);
  const shown = new Set();
  const pull = async () => {
    const data = await fetch(`/api/ai/chats/${id}/mesa`).then((r) => r.json()).catch(() => null);
    if (!data || !board.isConnected) return clearInterval(mesaTimer);
    for (const note of data.notes) {
      const key = `${note.at}|${note.by}|${note.text}`;
      if (shown.has(key)) continue;
      shown.add(key);
      place(mesaLine(note), board);
    }
    if (!data.open) clearInterval(mesaTimer);
  };
  pull();
  mesaTimer = setInterval(pull, 2000);
}

// Escrever enquanto eles trabalham: o recado vai para a mesa e chega a eles depois da
// próxima ação. Se o turno acabou nesse meio tempo, vira mensagem comum.
async function sendToMesa(f, text) {
  const response = await fetch(`/api/ai/chats/${chatId}/mesa`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  }).catch(() => null);
  if (response?.status === 409) {
    await new Promise((r) => setTimeout(r, 1200));
    if (!page.dataset.busy) {
      f.elements.text.value = text;
      return send(f);
    }
  }
  if (!response?.ok) return toast("Não consegui deixar o recado. Tente de novo.");
  f.elements.text.value = "";
  const body = bubble("user", text, [], { recado: true });
  body.closest(".msg")?.querySelector(".msg-who")?.remove();
  body.closest(".msg")?.prepend(element("small", "mesa-tag", "recado na mesa · eles leem depois da próxima ação"));
}

// Botões que respondem pelo usuário: opções do agente, "repetir" nos erros, e o texto
// que um quadro quer mandar (vai para a caixa, não é enviado sozinho).
let replyTo = ""; // a pergunta do bloco de opções que o clique está respondendo
// "Repetir": o pedido que falhou roda de novo sem virar uma segunda mensagem. O servidor
// reaproveita a que já está na conversa (agents._retried); aqui a tela faz o mesmo.
let retrying = false;

function submitText(text) {
  const f = form();
  if (!f) return;
  f.elements.text.value = text;
  f.requestSubmit();
}

document.addEventListener("chat-draft", (event) => {
  const box = form()?.elements.text;
  if (!box) return;
  box.value = event.detail.text;
  box.dispatchEvent(new Event("input", { bubbles: true }));
  box.focus();
});

document.addEventListener("click", async (event) => {
  const toggle = event.target.closest("[data-next-toggle]");
  if (toggle) return toggle.closest(".next-card").classList.toggle("show");
  const reply = event.target.closest("[data-chat-reply]");
  if (reply) {
    if (reply.closest(".next-card.answered")) return toast("Essa pergunta já foi respondida: responda à mais recente.");
    if (reply.closest(".next-card")) {
      reply.closest(".next-actions").querySelectorAll("button").forEach((b) => b.classList.toggle("picked", b === reply));
      replyTo = reply.closest(".next-card").querySelector(".next-question")?.textContent ?? "";
      return submitText(reply.dataset.chatReply);
    }
    const card = reply.closest(".choice-card");
    if (card?.classList.contains("expired")) return toast("Essa pergunta já foi respondida ou substituída: responda à mais recente.");
    card?.querySelectorAll("button").forEach((b) => b.classList.toggle("picked", b === reply));
    replyTo = card?.querySelector(".choice-question")?.textContent ?? "";
    return submitText(reply.dataset.chatReply);
  }
  const retry = event.target.closest("[data-chat-retry]");
  if (!retry || !chatId) return;
  const chat = await api("GET", `/api/ai/chats/${chatId}`);
  const last = [...chat.messages].reverse().find((m) => m.role === "user" && !m.auto);
  if (!last) return toast("Não achei a mensagem para repetir.");
  if (retry.dataset.chatRetry === "auto") {
    form().querySelector("[name=mode]").value = "auto";
    syncModePicker();
  }
  retrying = true;
  submitText(last.text);
  retrying = false;
});

// Turno que morreu no meio: o que houve e o botão de repetir.
function stalledCard(title, text) {
  const card = element("div", "problem-card");
  const words = element("div", "problem-text");
  words.append(element("b", "", title), element("p", "", text));
  const actions = element("div", "problem-actions");
  const retry = element("button", "btn", "Repetir");
  retry.type = "button";
  retry.dataset.chatRetry = "retry";
  actions.append(retry);
  card.append(words, actions);
  return card;
}

// Um agente pediu discussão (ferramenta discussao_pedir): uma linha no meio da conversa.
// Com a entrega pronta, o caminho até ela (análises, divisão, execução) fica recolhido
// num só bloco acima dela: o usuário vê o resultado primeiro e abre o resto se quiser.
const TRAIL = new Set(["analise", "propor", "revisar", "execucao"]);

function foldTrails(messages, nodes) {
  messages.forEach((m, at) => {
    if (m.phase === "unir") return foldDuo(messages, nodes, at);
    if (m.mesa?.length && nodes[at]) nodes[at].append(mesaBlock(m.mesa));
    if (m.phase !== "entrega") return;
    let first = at;
    while (first > 0 && (TRAIL.has(messages[first - 1].phase) || messages[first - 1].auto === "divisao")) first -= 1;
    const steps = nodes.slice(first, at).filter(Boolean);
    if (!steps.length) return;
    const answers = messages.slice(first, at).filter((x) => x.role !== "user").length;
    const fold = element("details", "turn-trail");
    fold.append(element("summary", "", `Como os dois chegaram aqui · ${answers} respostas`));
    steps[0].before(fold);
    fold.append(...steps);
  });
}

function foldDuo(messages, nodes, at) {
  let first = at;
  while (first > 0 && messages[first - 1].phase === "mesa") first -= 1;
  const parts = nodes.slice(first, at).filter(Boolean);
  const answer = nodes[at];
  if (!answer) return;
  const fold = element("details", "turn-trail duo-trail");
  const notes = messages[at].mesa ?? [];
  const extra = notes.length ? ` · ${notes.length === 1 ? "1 nota" : `${notes.length} notas`} na mesa` : "";
  fold.append(element("summary", "", `Como os dois trabalharam · ${parts.length} partes${extra}`));
  if (notes.length) fold.append(mesaBlock(notes, true));
  const lanes = element("div", "duo-lanes");
  lanes.append(...parts);
  fold.append(lanes);
  answer.append(fold);
}

// A divisão que os dois combinaram antes de executar.
function planNote(plan) {
  const card = planCard(plan, "Divisão combinada");
  const box = element("div", "msg-plan");
  if (card) box.append(card);
  place(box);
  return box;
}

function debateNote(by, text) {
  const note = element("div", "msg-note");
  note.title = text;
  note.append(element("span", `agent-dot agent-${by || "claude"}`), element("span", "msg-note-text", text));
  place(note);
  return note;
}

// O que o modelo rápido disse antes de repassar o pedido ao executor.
function firstNote(text) {
  const note = debateNote("flash", text);
  note.classList.add("msg-note-first");
  return note;
}

// O aviso de que o agente não respondeu, com o botão que roda o mesmo pedido de novo.
function errorNote(by, text) {
  const note = debateNote(by, text);
  note.classList.add("msg-note-error");
  const retry = element("button", "btn btn-small", "Repetir");
  retry.type = "button";
  retry.dataset.chatRetry = "retry";
  note.append(retry);
  return note;
}

function paint(body, role, text, live = false, steps = [], cut = 0) {
  if (role !== "user") return paintAnswer(body, text, live, steps, cut);
  body._source = text;
  // Na sua mensagem, cada [[Nome]] aparece como a referência que é.
  const parts = text.split(/\[\[([^\]|\n]+)(?:\|[^\]\n]+)?\]\]/);
  body.replaceChildren(...parts.map((part, at) => (at % 2 ? element("span", "msg-ref", part) : part)));
}

// Um comando seu (/tarefa, /buscar…): o app roda na hora, sem chamar um agente, e a
// resposta fica na conversa para os agentes saberem o que já foi feito.
async function runCommand(f, text) {
  if (page.dataset.busy) return toast("Os agentes estão trabalhando: rode o comando quando terminarem.");
  if (!chatId) {
    chatId = (await api("POST", "/api/ai/chats", { options: readOptions() })).id;
    localStorage.setItem("ai-chat", chatId);
    history.replaceState(null, "", `/ia#${chatId}`);
  }
  const box = f.elements.text;
  box.value = "";
  box.dispatchEvent(new Event("input", { bubbles: true }));
  const done = await api("POST", `/api/ai/chats/${chatId}/command`, { text }).catch(() => null);
  if (!done || done.failed) {
    box.value = text; // o que você escreveu volta para a caixa, para corrigir
    box.dispatchEvent(new Event("input", { bubbles: true }));
    if (done) toast(done.reply);
    return;
  }
  if (log().querySelector(".chat-empty")) log().replaceChildren();
  bubble("user", `\`${text}\`\n\n${done.reply}`, [], { auto: "gestao" });
  markChoices();
  refreshChatList();
}

function readOptions() {
  const f = form();
  if (!f) return undefined;
  const value = (name) => f.querySelector(`[name="${name}"]`).value;
  return {
    cwd: value("cwd"),
    mode: value("mode"),
    effort: value("effort"),
    models: { claude: value("model-claude"), antigravity: value("model-antigravity") },
    project: value("project"),
    dirs: extraDirs,
  };
}

// Modo e capacidade num só seletor: os dois <select> escondidos guardam o valor.
const EFFORT_LEVEL = { "": 0, low: 1, medium: 2, high: 3, xhigh: 4, max: 5 };
// O modo global vem das Configurações; muda ao vivo quando ele troca lá.
("remote" in document.documentElement.dataset ? Promise.resolve({ ok: false }) : fetch("/api/ai/permissoes"))
  .then((r) => (r.ok ? r.json() : null))
  .then((p) => {
    window.globalAgentMode = p?.mode ?? "";
    syncModePicker();
  })
  .catch(() => {});
document.addEventListener("agent-mode-global", () => syncModePicker());

function syncModePicker() {
  const f = form();
  const box = f?.querySelector("[data-mode-picker]");
  if (!box) return;
  const chosen = f.querySelector("[name=mode]");
  const effort = f.querySelector("[name=effort]");
  // Com o modo global (Configurações › Permissões), a conversa roda nele, menos no Planejar.
  const global = window.globalAgentMode && chosen.value !== "plan" ? window.globalAgentMode : "";
  const able = abilities();
  // Quem não mexe em arquivos só conhece dois modos: normal e planejar (que só lê).
  const wanted = global || chosen.value;
  const mode = { value: able.files || wanted === "plan" ? wanted : "" };
  box.querySelectorAll("[data-pick-mode]").forEach((b) => (b.hidden = !able.files && ["edit", "auto"].includes(b.dataset.pickMode)));
  box.querySelector("[data-effort-part]").hidden = !able.effort;
  box.querySelectorAll("[data-pick-effort]").forEach((b) => (b.hidden = Boolean(b.dataset.pickEffort && able.levels.size && !able.levels.has(b.dataset.pickEffort))));
  const power = able.effort ? effort.value : "";
  box.querySelectorAll("[data-mode-icon]").forEach((s) => (s.hidden = s.dataset.modeIcon !== mode.value));
  const modeName = [...chosen.options].find((o) => o.value === mode.value)?.text ?? "Padrão";
  box.title = global ? "Modo definido para todas as conversas em Configurações › Permissões" : "";
  const effortName = effort.selectedOptions[0]?.text ?? "";
  box.querySelector("[data-mode-label]").textContent = power ? `${modeName} · ${effortName}` : modeName;
  const level = EFFORT_LEVEL[power] ?? 0;
  box.querySelectorAll("[data-effort-bars] i").forEach((bar, n) => bar.classList.toggle("on", n < level));
  box.querySelector("[data-effort-bars]").hidden = !level;
  box.querySelector("[data-mode-toggle]").classList.toggle("auto", mode.value === "auto");
  box.querySelectorAll("[data-pick-mode]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.pickMode === mode.value)));
  box.querySelectorAll("[data-pick-effort]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.pickEffort === effort.value)));
}

function closeModeMenu() {
  document.querySelectorAll("[data-mode-menu]:not([hidden])").forEach((menu) => {
    menu.hidden = true;
    menu.parentElement.querySelector("[data-mode-toggle]")?.setAttribute("aria-expanded", "false");
  });
}

document.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-mode-toggle]");
  if (toggle) {
    const menu = toggle.parentElement.querySelector("[data-mode-menu]");
    const open = menu.hidden;
    closeModeMenu();
    menu.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) menu.querySelector('[aria-checked="true"]')?.focus();
    return;
  }
  const pick = event.target.closest("[data-pick-mode], [data-pick-effort]");
  if (pick) {
    const name = "pickMode" in pick.dataset ? "mode" : "effort";
    const select = pick.closest("[data-mode-picker]").querySelector(`[name=${name}]`);
    select.value = pick.dataset.pickMode ?? pick.dataset.pickEffort;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    syncModePicker();
    if (name === "mode") closeModeMenu(); // a capacidade costuma vir logo depois: o menu fica
    return;
  }
  if (!event.target.closest("[data-mode-menu]")) closeModeMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.querySelector("[data-mode-menu]:not([hidden])")) {
    closeModeMenu();
    form()?.querySelector("[data-mode-toggle]")?.focus();
  }
});

function setSelect(select, value) {
  if (![...select.options].some((o) => o.value === value)) select.append(new Option(value, value));
  select.value = value;
}

function fillOptions(options = {}) {
  const f = form();
  if (!f) return;
  setFolder(f.querySelector("[data-folder-chip]"), options.cwd ?? "");
  setSelect(f.querySelector("[name=mode]"), options.mode ?? "");
  setSelect(f.querySelector("[name=effort]"), options.effort ?? "medium"); // conversa nova: médio
  setSelect(f.querySelector("[name=model-claude]"), options.models?.claude ?? "");
  setSelect(f.querySelector("[name=model-antigravity]"), options.models?.antigravity ?? "");
  syncModePicker();
  const project = f.querySelector("[name=project]");
  project.dataset.wanted = options.project ?? "";
  project.value = options.project ?? "";
  extraDirs = [...(options.dirs ?? [])];
  markStart();
}

// -- projeto da sessão -------------------------------------------------------------

async function loadProjects() {
  projects ??= await api("GET", "/api/ai/projects").catch(() => []);
  const select = form()?.querySelector("[name=project]");
  if (select && select.options.length <= 1) {
    select.append(...projects.map((p) => new Option(p.name, p.id)));
    select.value = select.dataset.wanted ?? "";
  }
  return projects;
}

const projectOf = (id) => projects?.find((p) => p.id === id);

// Projeto e pasta andam juntos, e quem acerta o par é o servidor (ao gravar): entrar
// numa pasta de um projeto liga a sessão a ele; escolher o projeto numa pasta solta faz
// dela uma pasta do projeto. Sem sessão ainda, só adianta a pasta principal do projeto.
function applyProject() {
  const f = form();
  const project = projectOf(f.elements.project.value);
  f.elements.project.dataset.wanted = project?.id ?? "";
  markStart();
  const chip = f.querySelector("[data-folder-chip]");
  const folder = f.querySelector("[data-folder-value]").value;
  // Geral (sem projeto): sai da pasta de um projeto, senão a sessão volta para ele.
  const inside = (base) => base && (folder === base || folder.startsWith(`${base}\\`) || folder.startsWith(`${base}/`));
  if (!project && folder && projects?.some((p) => (p.folders ?? [p.folder]).some(inside))) return setFolder(chip, "");
  if (!chatId && project?.folder && !folder) setFolder(chip, project.folder);
}

function markStart() {
  const current = form()?.elements.project?.value ?? "";
  document.querySelectorAll("[data-start-project]").forEach((b) => {
    b.classList.toggle("on", b.dataset.startProject === current);
    b.setAttribute("aria-pressed", b.dataset.startProject === current);
  });
}

// O turno que esta tela recebe ao vivo: { chat, abort, release }. Só existe entre o envio
// e o fim da resposta; quem troca de conversa nesse meio larga o acompanhamento.
let stream = null;
let openSeq = 0; // cada pedido de abrir conversa; só o último desenha

// Trocar de conversa no meio de uma resposta: esta tela para de acompanhar e o turno
// segue no app (a resposta fica guardada na sessão dele). Sem isto, as respostas da
// conversa antiga continuavam caindo na que foi aberta.
function leaveStream() {
  if (!stream) return;
  const left = stream;
  stream = null;
  left.release();
  left.abort.abort();
}

// Pelo celular a conversa leva um instante para chegar: o toque responde na hora, com o
// nome dela no topo e um aviso no lugar da conversa. Devolve o que desfaz o aviso.
function waitFor(id, current) {
  if (id === chatId && log().querySelector(".msg")) return () => current() && log().classList.remove("opening"); // só redesenhando a mesma
  const crumb = document.querySelector(".topbar .crumb > span:last-child");
  const title = chatsCache.find((c) => c.id === id)?.title;
  if (crumb && title) crumb.textContent = title;
  const note = element("p", "chat-loading", "Abrindo a conversa…");
  note.setAttribute("role", "status");
  const timer = setTimeout(() => {
    log().classList.add("opening");
    log().before(note);
  }, 120);
  return () => {
    clearTimeout(timer);
    note.remove();
    if (!current()) return;
    log().classList.remove("opening");
    showTitle();
  };
}

// Sem conexão na abertura: a conversa continua guardada no PC, e a tela diz isso em vez
// de mostrar uma sessão em branco, como se ela tivesse sumido.
function openFailed(id) {
  const card = stalledCard("A conversa não abriu", "A conexão com o computador falhou. Ela continua guardada.");
  const retry = card.querySelector("button");
  delete retry.dataset.chatRetry;
  retry.textContent = "Tentar de novo";
  retry.addEventListener("click", () => openChat(id, { keepDraft: true }).catch(() => null));
  fillOptions({ mode: "auto" });
  log().replaceChildren(card);
}

// Devolve se a conversa foi mesmo desenhada (outra pode ter sido pedida no meio).
// `keepDraft`: a página acabou de abrir, e o que está na caixa (um texto vindo de um
// link, por exemplo) é para a conversa que volta.
async function openChat(id, { keepDraft = false } = {}) {
  if (stream) {
    if (stream.chat === id) return false; // já está na tela, ao vivo: redesenhar apagaria a resposta
    leaveStream();
  }
  const seq = ++openSeq;
  const settle = waitFor(id, () => seq === openSeq);
  let chat;
  try {
    chat = await api("GET", `/api/ai/chats/${id}?leve=true`);
  } finally {
    settle();
  }
  if (seq !== openSeq) return false; // pediram outra conversa enquanto esta chegava
  chat.messages.forEach((m, at) => m.steps?.length && leanSteps(m.steps, () => api("GET", `/api/ai/chats/${id}/passos/${at}`)));
  if (!keepDraft) moveDraft(chatId, id);
  chatId = id;
  openTitle = chat.title ?? "";
  const corner = document.querySelector("[data-atom-corner]");
  if (corner) corner.hidden = !chat.messages.some((m) => m.role === "user" && m.voice);
  // Enquanto o turno roda, o rascunho guardado não aparece: a bolha ao vivo mostra o mesmo.
  const shown = chat.messages.filter((m) => !(m.partial && chat.running));
  let planShown = "";
  const sheet = (building = document.createDocumentFragment());
  let nodes;
  try {
    nodes = shown.map((m) => {
      if (m.role === "user" && !m.auto) planShown = "";
      if (m.auto === "divisao") {
        const plan = JSON.stringify(m.plan ?? m.text);
        if (plan === planShown) return null; // a mesma divisão, gravada de novo
        planShown = plan;
      }
      const body = bubble(m.role, m.text, m.attachments || [], m);
      if (m.role === "user" && m.first) firstNote(m.first);
      if (m.interrupted) body.append(stalledCard("A resposta parou no meio", "O app reiniciou ou fechou enquanto o agente escrevia. O que já tinha chegado ficou acima."));
      return body.closest(".msg") ?? body;
    });
    foldTrails(shown, nodes);
  } finally {
    building = null;
  }
  log().replaceChildren(sheet);
  markChoices();
  const last = chat.messages.at(-1);
  if (last?.role === "user" && !last.held && last.auto !== "divisao" && !chat.running) {
    if (chat.failure) log().append(stalledCard("O turno falhou", `O app encontrou um erro antes de o agente responder: ${chat.failure.error}`));
    else log().append(stalledCard("Esta mensagem ficou sem resposta", "O turno foi interrompido antes de o agente responder (o app reiniciou ou fechou)."));
  }
  if (!chat.messages.length) log().append(chat.parent ? subEmpty(chat) : emptyState());
  log().scrollTop = log().scrollHeight;
  watchEnd();
  const pill = document.querySelector("[data-chat-newer]");
  if (pill) pill.hidden = true;
  fillOptions(chat.options);
  if (chat.messages.length) followAgent(chat.messages);
  markActive();
  paintChildren();
  localStorage.setItem("ai-chat", id);
  history.replaceState(null, "", `/ia#${id}`);
  refreshPanel();
  // A conversa está no meio de um turno: a tela entra nele pelo mesmo caminho de quem
  // enviou, a partir dos eventos gravados.
  if (chat.running && chat.turn?.state === "running" && form()) followTurn(id, chat.turn.id, holdStream(id), true);
  return true;
}

// Sessão vazia: antes de escrever, ligar a um projeto (e, por ele, a uma pasta).
// Sub-sessão nova: já tem projeto e pasta (os da mãe), só falta o pedido.
function subEmpty(chat) {
  const mother = chatsCache.find((c) => c.id === chat.parent);
  const box = element("div", "chat-empty");
  box.append(element("h2", "", "Sub-sessão"), element("p", "", `Mesmo projeto e pasta de “${mother?.title ?? "sessão mãe"}”. Os agentes podem ler a conversa de lá. Escreva o pedido.`));
  return box;
}

// Sessão nova: a saudação fica na conversa vazia; projetos e recentes, embaixo da caixa.
function emptyState() {
  const hour = new Date().getHours();
  const hello = hour < 12 ? "Bom dia" : hour < 18 ? "Boa tarde" : "Boa noite";
  const box = element("div", "chat-empty chat-start");
  const title = element("h2");
  const mark = document.querySelector(".workspace .workspace-mark")?.cloneNode();
  if (mark) title.append(mark);
  title.append(element("span", "", `${hello}. O que vamos fazer?`));
  box.append(title);
  drawStartProjects();
  drawStartRecent();
  return box;
}

async function drawStartProjects() {
  const row = document.querySelector("[data-start-projects]");
  const list = await loadProjects();
  const chip = (id, name, about) => {
    const b = element("button", "start-chip", name);
    b.type = "button";
    b.dataset.startProject = id;
    b.title = about;
    return b;
  };
  const current = form()?.elements.project?.value ?? "";
  const active = list.filter((p) => p.status === "ativo" || p.id === current);
  const add = element("button", "start-chip start-new", "+ Novo projeto");
  add.type = "button";
  add.dataset.projectNew = "";
  add.title = "Ficha, notas e pasta juntas";
  row.replaceChildren(
    chip("", "Geral", "Sem projeto: o índice geral do sistema"),
    ...(active.length ? active : list).slice(0, 11).map((p) => chip(p.id, p.name, p.folder ? `Trabalha na pasta ${folderLabel(p.folder)}` : "Sem pasta: você escolhe ao clicar")),
    add,
  );
  markStart();
}

async function drawStartRecent() {
  const answer = await fetch("/ia/recentes").catch(() => null);
  if (!answer?.ok) return; // é um atalho: sem ele a tela funciona igual
  const cards = document.querySelector("[data-start-cards]");
  cards.innerHTML = await answer.text();
  document.querySelector("[data-start-recent]").hidden = !cards.querySelector("a");
}

function markActive() {
  document.querySelectorAll("[data-chat-open]").forEach((b) => b.classList.toggle("active", b.dataset.chatOpen === chatId));
  showTitle();
}

// O topo mostra o nome da sessão aberta, não "Sessões": no celular é o único título à vista.
let openTitle = "";
function showTitle() {
  const crumb = document.querySelector(".topbar .crumb > span:last-child");
  if (!crumb || location.pathname !== "/ia") return;
  const title = chatId ? chatsCache.find((c) => c.id === chatId)?.title || openTitle || "Sessão" : "Nova sessão";
  crumb.textContent = title;
  crumb.title = title;
}

async function send(f) {
  const text = f.elements.text.value.trim();
  const answers = replyTo;
  replyTo = "";
  const again = retrying;
  if (isCommand(text) && !pending.length) return runCommand(f, text);
  if (page.dataset.busy) {
    if (!text) return;
    if (pending.length) return toast("Anexos vão na próxima mensagem; escreva só o recado agora.");
    return sendToMesa(f, text);
  }
  const agents = [...f.querySelectorAll("input[name=agents]:checked")].map((box) => box.value);
  if (!text && !pending.length) return;
  if (!agents.length) return toast("Marque ao menos um agente.");
  const files = pending;
  const options = readOptions();
  if (starting) return; // segundo Enter enquanto a sessão nova ainda está sendo criada
  if (!chatId) {
    starting = true;
    try {
      chatId = (await api("POST", "/api/ai/chats", { options })).id;
    } finally {
      starting = false;
    }
    localStorage.setItem("ai-chat", chatId);
    history.replaceState(null, "", `/ia#${chatId}`);
  }
  const mine = chatId; // a conversa deste turno: `chatId` muda se a pessoa abrir outra
  if (log().querySelector(".chat-empty")) log().replaceChildren();
  f.elements.text.value = "";
  pending = [];
  renderPending();
  // Repetindo: a mensagem já está na tela. Somem os avisos de falha depois dela, e ela
  // mesma serve de ponto de partida para a resposta nova.
  const before = again ? [...log().querySelectorAll(".msg-user")].at(-1) : null;
  if (before?.parentElement === log()) while (before.nextElementSibling) before.nextElementSibling.remove();
  const sent = before ?? bubble("user", text || "(veja os anexos)", files);
  markChoices();
  const hold = holdStream(mine);
  // Até o app responder (alguns segundos), a tela já mostra que o pedido foi.
  const waiting = element("div", "msg-body thinking");
  place(waiting);
  page.dataset.sending = text; // se o PC desligar agora, o texto segue para a nuvem (pc-away.js)

  const response = await fetch(`/api/ai/chats/${mine}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    // O envio só abre o turno; a resposta chega pelos eventos gravados, como em quem
    // recarrega a página ou reconecta.
    body: JSON.stringify({ text, agents, options, attachments: files, answers, stream: false }),
    signal: hold.abort.signal,
  }).catch(() => null);
  delete page.dataset.sending;
  waiting.remove();
  if (!hold.still()) return; // a pessoa abriu outra conversa
  if (!response) {
    stream = null;
    hold.release();
    toast("O app não respondeu. Ele pode estar reiniciando; tente de novo em instantes.");
    return openChat(mine).catch(() => null);
  }
  if (!response.ok) {
    // O servidor recusou (a sessão já está trabalhando, por exemplo): nada foi enviado.
    // A mensagem volta para a caixa em vez de ficar na tela como se tivesse ido.
    stream = null;
    hold.release();
    if (!before) sent.closest(".msg")?.remove();
    f.elements.text.value = before ? "" : text;
    pending = files;
    renderPending();
    f.elements.text.dispatchEvent(new Event("input", { bubbles: true }));
    return toast((await response.json().catch(() => ({}))).detail ?? "Erro ao enviar.");
  }
  const { turn: turnId, first, flash } = await response.json();
  if (flash) {
    // Conversa: o modelo rápido respondeu sozinho, sem turno de agente.
    stream = null;
    hold.release();
    bubble("flash", flash);
    return refreshChatList();
  }
  if (first) firstNote(first);
  return followTurn(mine, turnId, hold, false);
}

// -- o turno ao vivo: um só caminho --------------------------------------------------
// Depois de enviar, ao recarregar a página no meio de uma resposta e quando uma sessão
// continua sozinha em segundo plano, a tela faz a mesma coisa: lê os eventos gravados do
// turno (ai-turn.js) e desenha. Não há outro lugar que pinte uma resposta em andamento.

// A tela voltou depois de um tempo escondida (celular no bolso, outro app na frente): a
// conexão de antes pode ter morrido sem aviso.
function onWake(run) {
  let hidden = document.hidden ? Date.now() : 0;
  const changed = () => {
    if (document.hidden) hidden = Date.now();
    else if (hidden && Date.now() - hidden > 5000) run();
  };
  document.addEventListener("visibilitychange", changed);
  return () => document.removeEventListener("visibilitychange", changed);
}

let followed = ""; // o último turno que esta tela acompanhou (para não reabrir o mesmo)

// A tela fica com o turno desta conversa: caixa ocupada, e quem troca de conversa larga.
function holdStream(mine) {
  const f = form();
  const button = f.querySelector("[type=submit]");
  page.dataset.busy = "1";
  f.elements.text.dataset.placeholder ??= f.elements.text.placeholder;
  f.elements.text.placeholder = "Escreva para eles enquanto trabalham: o recado entra na mesa…";
  sending = true;
  const abort = new AbortController();
  const release = () => {
    clearInterval(mesaTimer);
    button.disabled = false;
    sending = false;
    delete page.dataset.busy;
    f.elements.text.placeholder = f.elements.text.dataset.placeholder ?? f.elements.text.placeholder;
  };
  stream = { chat: mine, abort, release };
  return { abort, release, still: () => stream?.abort === abort };
}

// `attach`: a tela chegou com o turno já andando (recarga, sessão em segundo plano). O
// que já terminou está na conversa guardada, que `openChat` acabou de desenhar; aqui só
// entram as respostas ainda em andamento, no ponto em que estão.
async function followTurn(mine, turnId, hold, attach) {
  followed = turnId;
  const base = `/api/ai/chats/${mine}/turnos/${turnId}/eventos`;
  const turn = blankTurn();
  const bodies = new Map(); // agente -> o corpo da bolha dele
  let duo = null; // o cartão da dupla, criado quando os dois começam na mesa
  let paintTimer = null;
  let pace = 80; // ms entre um desenho e outro
  const draw = (board) => {
    const el = bodies.get(board.agent);
    if (!el?.isConnected) return;
    el.classList.toggle("thinking", board.live && !board.text);
    paint(el, board.agent, board.text, board.live, board.work.steps);
    paintWork(el.closest(".msg").querySelector(":scope > .msg-work"), board.work, board.live);
  };
  const flush = () => {
    paintTimer = null;
    const began = performance.now();
    const box = log();
    const stick = nearEnd(); // só acompanha se já está no fim
    for (const board of turn.boards.values()) {
      draw(board);
      const step = board.live && board.work.steps.at(-1);
      if (step) agentTouched(step); // a aba PC acompanha quando ele mexe no computador
    }
    markChoices();
    if (stick) box.scrollTop = box.scrollHeight;
    // Resposta longa num celular custa mais a cada desenho: o intervalo cresce junto, para
    // sobrar tempo de rolar e tocar.
    pace = Math.min(Math.max((performance.now() - began) * 4, 80), 1000);
  };
  const later = () => (paintTimer ??= setTimeout(flush, pace));
  const tick = setInterval(() => turn.boards.size && later(), 5000); // o "há N min" anda sozinho
  const show = (board) => {
    const el = bubble(board.agent, "", [], board.work);
    if (board.work.phase === "mesa") {
      if (!duo?.card.isConnected) {
        duo = duoCard();
        watchMesa(duo.board, mine);
      }
      duo.lanes.append(el.closest(".msg"));
    }
    el.classList.add("thinking");
    bodies.set(board.agent, el);
  };
  const react = (effect) => {
    if (effect.kind === "debate") debateNote(effect.by, effect.text);
    else if (effect.kind === "plan") planNote(effect.plan);
    else if (effect.kind === "followup") duo = null; // o recado já está na tela; a resposta a ele começa um cartão novo
    else if (effect.kind === "start") show(effect.board);
    else if (effect.kind === "paint") later();
    else if (effect.kind === "done") {
      clearTimeout(paintTimer);
      flush();
      draw(effect.board);
      const el = bodies.get(effect.agent);
      bodies.delete(effect.agent);
      if (!el?.isConnected) return;
      el.classList.remove("thinking");
      if (effect.error) el.closest(".msg").replaceWith(errorNote(effect.agent, effect.note));
      else if (!effect.board.text.trim()) el.textContent = effect.stopped ? "(interrompido)" : "(sem resposta)";
    }
  };
  try {
    if (attach) {
      // O passado, de uma vez e sem desenhar: só para saber quem ainda está respondendo.
      const past = await fetch(`${base}?seguir=false`, { signal: hold.abort.signal });
      if (past.ok) for await (const event of readLines(past.body)) applyEvent(turn, event);
      if (hold.still() && !turn.ended) {
        for (const board of turn.boards.values()) show(board);
        flush();
      }
    }
    if (!turn.ended) {
      for await (const event of followEvents((since) => `${base}?desde=${since}`, turn, { signal: hold.abort.signal, onWake })) {
        if (!hold.still()) break; // o resto deste turno não é mais desta tela
        const effect = applyEvent(turn, event);
        if (effect) react(effect);
      }
    }
  } catch (error) {
    // Um evento não pôde ser desenhado (ou a pessoa saiu da conversa): a conversa
    // guardada é mostrada, logo abaixo; o erro fica no console.
    if (hold.still()) console.error("chat: o acompanhamento do turno parou", error);
    turn.ended = "";
  }
  clearInterval(tick);
  clearTimeout(paintTimer);
  if (!hold.still()) return void refreshChatList().catch(() => null); // a tela já é de outra conversa
  stream = null;
  hold.release();
  // Sem fim limpo (o app não voltou, o turno falhou ou foi interrompido), com entrega,
  // ou para quem chegou no meio: mostra a conversa como ficou guardada.
  if (attach || turn.delivered || turn.failed || !["done", "stopped"].includes(turn.ended)) await openChat(mine).catch(() => null);
  refreshChatList();
  refreshUsage();
  workChanged();
  syncOptions();
}

// -- sessões em segundo plano: filhas, e a mãe continuando sozinha ----------------------

let chatsCache = [];
let bg = { running: {}, ended: {} };
let bgKey = "?"; // quem estava rodando na última consulta
let sending = false; // esta tela está recebendo um turno ao vivo
let starting = false; // a sessão da primeira mensagem está sendo criada
const STATE = { done: "terminou", stopped: "interrompida", failed: "falhou" };
const stateOf = (id) => (id in bg.running ? "rodando" : (STATE[bg.ended[id]?.state] ?? ""));

function paintRunning() {
  document.querySelectorAll("[data-chat-open]").forEach((b) => b.classList.toggle("running", b.dataset.chatOpen in bg.running));
}

function sessionChip(chat, prefix = "") {
  const chip = element("button", "child-chip");
  chip.type = "button";
  chip.dataset.chatOpen = chat.id;
  chip.title = "Abrir esta sessão";
  if (chat.agent) chip.append(element("span", `agent-dot agent-${chat.agent}`));
  chip.append(element("span", "child-title", `${prefix}${chat.title}`));
  const state = stateOf(chat.id);
  if (state) chip.append(element("small", "", state));
  return chip;
}

let childrenKey = "";

// A faixa acima da caixa de mensagem: as filhas desta sessão, ou a mãe dela.
function paintChildren() {
  const box = document.querySelector("[data-children]");
  if (!box) return;
  const me = chatsCache.find((c) => c.id === chatId);
  const mother = me?.parent ? chatsCache.find((c) => c.id === me.parent) : null;
  const kids = chatId ? chatsCache.filter((c) => c.parent === chatId) : [];
  // A consulta passa aqui a cada poucos segundos: refazer a faixa igual a jogava de volta
  // para o começo e engolia o toque.
  const key = JSON.stringify([chatId, ...[mother, ...kids].map((c) => c && [c.id, c.title, c.agent, stateOf(c.id)])]);
  if (key === childrenKey) return void (paintRunning(), markActive());
  childrenKey = key;
  const chips = [...(mother ? [sessionChip(mother, "Mãe: ")] : []), ...kids.map((c) => sessionChip(c))];
  box.hidden = !chips.length;
  box.replaceChildren(...(kids.length ? [element("span", "child-label", "Sessões filhas")] : []), ...chips);
  paintRunning();
  markActive();
}

let polling = false; // uma consulta por vez: com o app lento, elas não se empilham

async function pollSessions() {
  if (polling) return;
  polling = true;
  try {
    await pollOnce();
  } catch (error) {
    console.error("chat: a consulta das sessões falhou", error);
  } finally {
    polling = false;
  }
}

async function pollOnce() {
  if (!page || document.hidden || !log()) return;
  try {
    bg = await (await fetch("/api/ai/sessions/status")).json();
  } catch {
    return; // app reiniciando
  }
  const key = Object.keys(bg.running).sort().join(",");
  if (key !== bgKey) {
    await refreshChatList(); // uma filha apareceu ou terminou
    bgKey = key; // só depois de dar certo: se falhou, a próxima consulta tenta de novo
  }
  paintChildren();
  if (chatId) paintPreviews(chatId, bg.previews?.[chatId] ?? []);
  // A sessão aberta começou a trabalhar sem esta tela pedir (a mãe continuando com os
  // relatórios das filhas, um agendamento): reabrir a conversa liga o acompanhamento.
  // O polling não desenha resposta nenhuma; só percebe que há um turno novo.
  const live = chatId ? bg.running[chatId] : null;
  if (live?.id && !stream && live.id !== followed) {
    followed = live.id; // uma tentativa por turno: se não der para acompanhar, não fica redesenhando
    await openChat(chatId);
  }
}

if (page && log()) {
  // Encadeado, e não a cada 2,5 s cravados: a próxima só começa quando a anterior acabou.
  const pollForever = async () => {
    await pollSessions();
    setTimeout(pollForever, "remote" in document.documentElement.dataset ? 5000 : 2500); // pelo túnel, com mais folga
  };
  pollForever();
}

// Grupos (projetos) e sub-sessões abrem e fecham como pastas; o estado fica guardado.
const closedSet = (key) => new Set(JSON.parse(localStorage.getItem(key) || "[]"));
function toggleClosed(key, id) {
  const set = closedSet(key);
  set.has(id) ? set.delete(id) : set.add(id);
  localStorage.setItem(key, JSON.stringify([...set]));
  return set.has(id);
}

let listSeq = 0; // só a última consulta da lista desenha: uma antiga não volta por cima

async function refreshChatList() {
  const seq = ++listSeq;
  const chats = await api("GET", "/api/ai/chats");
  if (seq !== listSeq) return;
  drawChatList(chats);
}

// O único molde da lateral: a página chega com a lista em JSON e é esta função que a
// desenha, na abertura e a cada atualização. Antes o servidor desenhava uma versão e o
// JavaScript trocava por outra, diferente, logo depois.
function drawChatList(chats) {
  chatsCache = chats;
  const list = document.querySelector(".chat-list");
  if (!list) return;
  // Filhas ficam debaixo da mãe, em quantos níveis houver; se a mãe sumiu, a filha
  // aparece como sessão comum.
  const ids = new Set(chats.map((c) => c.id));
  const kidsOf = (id) => chats.filter((c) => c.parent === id).reverse();
  const closedGroups = closedSet("ai-groups-closed");
  const closedKids = closedSet("ai-kids-closed");
  const link = (c) => {
    const b = element("button", "chat-link");
    b.type = "button";
    b.dataset.chatOpen = c.id;
    b.title = c.manual ? "Sub-sessão aberta por você" : c.parent ? "Sessão filha aberta por um agente" : c.title;
    const name = element("span", "", c.title);
    if (c.atom) name.prepend(element("i", "atom-face"));
    b.append(name, element("small", "", `${c.updated.slice(8, 10)}/${c.updated.slice(5, 7)} ${c.updated.slice(11, 16)}`));
    return b;
  };
  const moreButton = (c) => {
    const more = element("button", "chat-more", "⋯");
    more.type = "button";
    more.dataset.chatMenu = c.id;
    more.setAttribute("aria-label", `Ações de ${c.title}`);
    return more;
  };
  const finish = () => {
    list.replaceChildren(...nodes);
    markActive();
    paintRunning();
  };
  const row = (c, seen = new Set()) => {
    const li = element("li", "chat-item");
    const line = element("div", "chat-row");
    const kids = seen.has(c.id) ? [] : kidsOf(c.id);
    if (kids.length) {
      const fold = element("button", `chat-fold${closedKids.has(c.id) ? " closed" : ""}`);
      fold.type = "button";
      fold.dataset.kidsToggle = c.id;
      fold.setAttribute("aria-label", "Mostrar ou esconder as sub-sessões");
      fold.setAttribute("aria-expanded", String(!closedKids.has(c.id)));
      line.append(fold);
    } else line.append(element("span", "chat-fold-space"));
    line.append(link(c), moreButton(c));
    li.append(line);
    if (kids.length) {
      const nested = element("ul", "chat-children");
      nested.hidden = closedKids.has(c.id);
      const next = new Set([...seen, c.id]);
      kids.forEach((kid) => nested.append(row(kid, next)));
      li.append(nested);
    }
    return li;
  };
  const nodes = [];
  // Fixadas primeiro, no PC e no celular.
  const pins = prefs.fixadas ?? [];
  const pinned = pins.map((id) => chats.find((c) => c.id === id)).filter(Boolean);
  const section = (title, items, extra) => {
    const head = element("p", "nav-label chat-section");
    head.append(element("span", "", title), ...(extra ? [extra] : []));
    const ul = element("ul");
    items.forEach((c) => {
      if (!narrow.matches) return ul.append(row(c)); // no PC, com as sub-sessões debaixo
      const li = element("li", "chat-item");
      const line = element("div", "chat-row");
      line.append(link(c), moreButton(c));
      li.append(line);
      ul.append(li);
    });
    nodes.push(head, ul);
  };
  const query = plain(document.querySelector("[data-chat-search]")?.value.trim() ?? "");
  if (query) {
    const found = chats.filter((c) => plain(c.title).includes(query));
    section(found.length ? "Resultados" : "Nada encontrado", found);
    return finish();
  }
  if (pinned.length) section("Fixadas", pinned);
  // No celular a lista é corrida, da mais recente para a mais antiga; o botão agrupa por projeto.
  const byProject = localStorage.getItem("ai-list-view") === "projeto";
  if (narrow.matches) {
    const swap = element("button", "chat-view");
    swap.type = "button";
    swap.dataset.listView = byProject ? "recentes" : "projeto";
    swap.setAttribute("aria-label", byProject ? "Ver por data" : "Agrupar por projeto");
    swap.append(document.querySelector("[data-list-view-icon]").content.cloneNode(true));
    const rest = chats.filter((c) => !pins.includes(c.id) && (!c.parent || !ids.has(c.parent)));
    section(byProject ? "Por projeto" : "Recentes", byProject ? [] : rest, swap);
    if (!byProject) return finish();
  }
  const groups = new Map();
  chats.filter((c) => !pins.includes(c.id) && (!c.parent || !ids.has(c.parent))).forEach((c) => groups.set(c.group ?? "", [...(groups.get(c.group ?? "") ?? []), c]));
  // Projetos primeiro, depois pastas soltas, e "Geral" (sem projeto nem pasta) por último.
  const rank = (key) => (!key ? 2 : key.startsWith("pasta:") ? 1 : 0);
  const order = [...groups.keys()].sort((a, b) => rank(a) - rank(b) || groups.get(a)[0].project.localeCompare(groups.get(b)[0].project));
  order.forEach((groupKey) => {
    const first = groups.get(groupKey)[0];
    const project = first.project;
    const projectId = first.project_id;
    const closed = closedGroups.has(groupKey || "geral");
    const label = element("p", `nav-label chat-group${closed ? " closed" : ""}`);
    const head = element("button", "chat-group-toggle");
    head.type = "button";
    head.dataset.groupToggle = groupKey || "geral";
    if (groupKey.startsWith("pasta:")) head.title = `Pasta sem projeto: ${first.cwd}`;
    head.setAttribute("aria-expanded", String(!closed));
    head.append(element("span", "", project), element("i", "chat-chevron"));
    if (projectId) {
      head.dataset.groupRename = projectId;
      head.title = "Duplo clique para renomear";
    }
    const add = element("button", "tree-add", "+");
    add.type = "button";
    add.dataset.chatNewIn = projectId;
    add.dataset.cwd = projectId ? "" : first.cwd;
    add.title = `Nova sessão em ${project}`;
    add.setAttribute("aria-label", add.title);
    label.append(head);
    if (projectId) {
      const more = element("button", "tree-add chat-group-more", "⋯");
      more.type = "button";
      more.dataset.groupMenu = projectId;
      more.title = `Editar ${project}`;
      more.setAttribute("aria-label", more.title);
      label.append(more);
    }
    label.append(add);
    nodes.push(label);
    const ul = element("ul");
    ul.hidden = closed;
    groups.get(groupKey).forEach((c) => ul.append(row(c)));
    nodes.push(ul);
  });
  if (!nodes.length) nodes.push(element("p", "hint", "Nenhuma sessão ainda."));
  finish();
}

const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
document.querySelector("[data-chat-search]")?.addEventListener("input", () => drawChatList(chatsCache));
narrow.addEventListener("change", () => drawChatList(chatsCache));

async function togglePin(id) {
  const pins = prefs.fixadas ?? [];
  const next = pins.includes(id) ? pins.filter((p) => p !== id) : [...pins, id];
  prefs = (await api("PATCH", "/api/preferencias", { fixadas: next })).values;
  drawChatList(chatsCache);
}

// No celular não há mouse para mostrar o ⋯: segurar a sessão abre as ações dela.
let holding = 0;
let held = false;
const sideList = document.querySelector(".chat-list");
sideList?.addEventListener("touchstart", (event) => {
  held = false;
  clearTimeout(holding);
  const more = event.target.closest(".chat-row")?.querySelector(".chat-more");
  if (more) holding = setTimeout(() => { held = true; chatMenu(more); }, 450);
}, { passive: true });
["touchend", "touchmove", "touchcancel"].forEach((name) => sideList?.addEventListener(name, () => clearTimeout(holding), { passive: true }));
// O toque que abriu o menu não pode abrir também a sessão.
sideList?.addEventListener("click", (event) => {
  if (!held) return;
  held = false;
  event.preventDefault();
  event.stopPropagation();
}, true);

// -- aba Notas: o que é da sessão no cofre -----------------------------------------

let notesVault = "";
let notesData = null;
const notesView = () => localStorage.getItem("ai-notes-view") || "list";

function noteButton(path, title, meta) {
  const b = element("button", "panel-row panel-link");
  b.type = "button";
  b.dataset.sessionNote = path;
  b.title = path;
  b.append(element("span", "", title), element("span", "panel-meta", meta));
  return b;
}

async function loadSessionNotes() {
  const list = document.querySelector("[data-notes-list]");
  if (!list) return;
  if (!chatId) {
    notesData = null;
    list.replaceChildren(element("p", "hint", "Abra ou comece uma sessão para ver as notas dela."));
    return setNotesView(notesView());
  }
  const id = chatId;
  let data;
  try {
    data = await api("GET", `/api/ai/chats/${id}/notes`);
  } catch (error) {
    return list.replaceChildren(element("p", "hint", error.message));
  }
  if (id !== chatId) return;
  notesData = data;
  notesVault = data.vault.replaceAll("\\", "/");
  document.querySelector("[data-notes-title]").textContent = data.project ? `Notas · ${data.project}` : "Notas da sessão";
  const projectId = readOptions()?.project ?? "";
  const sections = [projectBlock(data)];
  const section = (title, rows, empty) => {
    sections.push(element("p", "panel-sub", title));
    sections.push(...(rows.length ? rows : [element("p", "hint", empty)]));
  };
  section("Mexidas nesta sessão", data.touched.map((n) => noteButton(n.path, n.title, n.path.split("/").slice(-2, -1)[0] ?? "")), "Os agentes ainda não leram nem escreveram notas aqui.");
  if (data.base) {
    section(`Base de ${data.project || "projeto"}`, data.notes.map((n) => noteButton(n.path, n.title, `${n.modified.slice(8, 10)}/${n.modified.slice(5, 7)}`)), "A base do projeto ainda está vazia.");
  } else {
    sections.push(element("p", "panel-sub", "Base do projeto"));
    sections.push(element("p", "hint", data.project ? "Este projeto ainda não tem pasta de notas no cofre." : "Sessão sem projeto: escolha um projeto para ver a base de notas dele."));
  }
  if (data.code_docs?.length) section("No código", data.code_docs.map((d) => noteButton(d.path, d.title, d.where || "raiz")), "");
  if (data.conversation) section("Esta conversa", [noteButton(data.conversation, "Conversa em Markdown", "Chats")], "");
  if (projectId) {
    const card = element("a", "panel-row panel-link", "");
    card.href = `/c/projetos?open=${projectId}`;
    card.append(element("span", "", `Ficha de ${data.project} na Gestão`), element("span", "panel-meta", "tarefas, valores, contatos"));
    sections.push(element("p", "panel-sub", "Projeto"), card);
  }
  list.replaceChildren(...sections);
  setNotesView(notesView());
}

// Um projeto é uma coisa só: ficha na Gestão + base de notas + pasta do código.
function projectBlock(data) {
  const box = element("div", "project-unity");
  const projectId = readOptions()?.project ?? "";
  if (!projectId) {
    box.append(
      element("p", "unity-title", "Sessão sem projeto"),
      element("p", "hint", "Um projeto junta a ficha na Gestão, as notas no cofre e a pasta do código. Ligue a sessão a um projeto ou crie um completo."),
    );
    const row = element("div", "unity-actions");
    row.append(unityButton("Criar projeto completo", { projectNew: "" }), unityButton("Conferir projetos", { projectsCheck: "" }));
    box.append(row);
    return box;
  }
  const u = data.unity ?? {};
  const parts = element("div", "unity-parts");
  const part = (ok, label, detail) => {
    const p = element("span", `unity-part${ok ? " ok" : " missing"}`);
    p.title = detail || (ok ? "" : "Falta");
    p.append(element("i", "", ok ? "✓" : "!"), element("span", "", label));
    return p;
  };
  parts.append(part(true, "Ficha na Gestão", data.project), part(Boolean(u.base), "Notas", u.base), part(Boolean(u.code), "Código", u.code));
  box.append(element("p", "unity-title", data.project), parts);
  const folders = projectOf(projectId)?.folders ?? (u.code ? [u.code] : []);
  folders.forEach((path, i) => {
    const row = element("div", "unity-folder");
    row.title = path;
    row.append(element("span", "", `${i ? "" : "principal · "}${folderLabel(path)}`));
    const out = unityButton("tirar", { unify: "remove_folder", path, projectId });
    out.classList.add("unity-out");
    row.append(out);
    box.append(row);
  });
  if (u.code) box.append(unityButton("+ Outra pasta do projeto", { unify: "pick_code", projectId }));
  (u.suggestions ?? []).forEach((s) => {
    const b = unityButton(s.label, { unify: s.action, path: s.path, projectId });
    b.classList.add("unity-suggestion");
    box.append(b);
  });
  if (!u.code && !(u.suggestions ?? []).some((s) => s.action === "link_code")) {
    box.append(unityButton("Escolher a pasta do código", { unify: "pick_code", projectId }));
  }
  const more = element("div", "unity-actions");
  more.append(unityButton("Conferir todos os projetos", { projectsCheck: "" }));
  box.append(more);
  return box;
}

function unityButton(label, data) {
  const b = element("button", "text-btn unity-btn", label);
  b.type = "button";
  Object.entries(data).forEach(([k, v]) => (b.dataset[k] = v));
  return b;
}

async function unifyAction(button) {
  let { unify: action, path = "", projectId = "", name = "" } = button.dataset;
  if (action === "pick_code") {
    path = await pickFolder();
    if (!path) return;
    action = "link_code";
  }
  const ask = {
    link_code: `Guardar ${path} como pasta deste projeto? Sessões que entrarem nela ficam no projeto.`,
    remove_folder: `Tirar ${path} das pastas do projeto? A pasta continua no disco.`,
    move_note: `Levar “${path}” para a base de notas do projeto? As [[ligações]] continuam valendo.`,
    create_from_code: `Criar um projeto completo (ficha + notas) para a pasta ${path}?`,
    create_from_base: `Criar a ficha na Gestão para a pasta de notas ${path}?`,
  }[action];
  if (ask && !(await askUser(ask))) return;
  try {
    const done = await api("POST", "/api/ai/projects/unify", { action, path, project_id: projectId, name });
    toast(done.done ?? "Feito.");
  } catch (error) {
    return toast(error.message);
  }
  projects = null;
  await loadProjects();
  if (action === "link_code" && projectId === readOptions()?.project) {
    const chip = form().querySelector("[data-folder-chip]");
    setFolder(chip, path);
    await saveOptions();
    refreshChatList();
  }
  if (document.querySelector("[data-projects-report]")) return showProjectsCheck();
  loadSessionNotes();
}

// Todos os projetos: o que está inteiro, o que falta e as peças soltas.
async function showProjectsCheck() {
  showPane("notes", { reveal: true });
  setNotesView("list");
  const list = document.querySelector("[data-notes-list]");
  list.replaceChildren(element("p", "hint", "Conferindo…"));
  let r;
  try {
    r = await api("GET", "/api/ai/projects/check");
  } catch (error) {
    console.error("chat: a conferência dos projetos falhou", error);
    return list.replaceChildren(element("p", "hint", `Não deu para conferir os projetos: ${error.message}`));
  }
  const box = element("div", "projects-report");
  box.dataset.projectsReport = "";
  const back = unityButton("← Voltar às notas da sessão", {});
  back.addEventListener("click", () => loadSessionNotes());
  box.append(back, element("p", "panel-sub", "Projetos"));
  r.projects.forEach((p) => {
    const item = element("div", "report-item");
    const state = p.missing.length ? `falta ${p.missing.join(" e ")}` : "completo";
    item.append(element("b", "", p.name), element("span", `panel-meta${p.missing.length ? " warn" : ""}`, state));
    p.suggestions.forEach((s) => item.append(unityButton(s.label, { unify: s.action, path: s.path, projectId: p.id })));
    if (!p.code && !p.suggestions.some((s) => s.action === "link_code")) item.append(unityButton("Escolher a pasta do código", { unify: "pick_code", projectId: p.id }));
    box.append(item);
  });
  if (r.loose_code.length) {
    box.append(element("p", "panel-sub", "Pastas de código sem projeto"));
    r.loose_code.forEach((c) => {
      const item = element("div", "report-item");
      item.append(element("b", "", `${c.client}/${c.name}`), element("span", "panel-meta", c.near.length ? `parece ${c.near.join(", ")}` : ""));
      item.append(unityButton("Criar projeto completo com esta pasta", { unify: "create_from_code", path: c.path }));
      box.append(item);
    });
  }
  if (r.loose_bases.length) {
    box.append(element("p", "panel-sub", "Notas de projeto sem ficha na Gestão"));
    r.loose_bases.forEach((b) => {
      const item = element("div", "report-item");
      item.append(element("b", "", b.name), unityButton("Criar a ficha na Gestão", { unify: "create_from_base", path: b.path }));
      box.append(item);
    });
  }
  if (!r.loose_code.length && !r.loose_bases.length && r.projects.every((p) => !p.missing.length)) box.append(element("p", "hint", "Tudo junto: cada projeto tem ficha, notas e código."));
  list.replaceChildren(box);
}

// Projeto novo nasce completo: ficha, base de notas e pasta do código.
async function newProjectForm() {
  const answer = await askForm(
    "Novo projeto",
    [
      { name: "name", label: "Nome do projeto", required: true },
      { name: "client", label: "Cliente (vazio se for interno)" },
      {
        name: "folder",
        label: "Pasta do código",
        options: [
          ["create", "Criar uma pasta nova em Projetos"],
          ["pick", "Escolher uma pasta que já existe"],
        ],
      },
    ],
    { ok: "Criar projeto" },
  );
  if (!answer) return;
  const { name, client } = answer;
  let folder = "";
  let create = false;
  if (answer.folder === "pick") {
    folder = await pickFolder();
    if (!folder) return;
  } else create = true;
  let made;
  try {
    made = await api("POST", "/api/ai/projects/new", { name, client, folder, create_folder: create });
  } catch (error) {
    return toast(error.message);
  }
  projects = null;
  await loadProjects();
  const f = form();
  if (!f.elements.project.querySelector(`option[value="${made.id}"]`)) f.elements.project.append(new Option(made.name, made.id));
  f.elements.project.value = made.id;
  setFolder(f.querySelector("[data-folder-chip]"), made.folder);
  await saveOptions();
  toast(`Projeto ${made.name} criado: ficha na Gestão, notas em ${made.notes.split("/").slice(0, 2).join("/")} e pasta ${folderLabel(made.folder)}.`);
  refreshChatList();
  if (!chatId) log().replaceChildren(emptyState());
  loadSessionNotes();
}

async function setNotesView(view) {
  localStorage.setItem("ai-notes-view", view);
  document.querySelectorAll("[data-notes-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.notesView === view)));
  const list = document.querySelector("[data-notes-list]");
  const box = document.querySelector("[data-notes-graph]");
  if (!list || !box) return;
  list.hidden = view === "graph";
  box.hidden = view !== "graph";
  if (view !== "graph") return;
  if (!notesData) return drawGraph({ nodes: [], edges: [] }, box);
  // Com projeto: a base dele e os vizinhos. Sem projeto: só as notas que a sessão mexeu.
  const graph = await api("GET", `/api/vault/graph${notesData.base ? `?folder=${encodeURIComponent(notesData.base)}` : ""}`);
  if (!notesData.base) {
    const keep = new Set(notesData.touched.map((n) => n.path));
    const linked = new Set(keep);
    graph.edges.forEach((e) => (keep.has(e.source) || keep.has(e.target)) && (linked.add(e.source), linked.add(e.target)));
    graph.nodes = graph.nodes.filter((n) => linked.has(n.id));
  }
  drawGraph(graph, box);
}

document.addEventListener("work-notes", () => loadSessionNotes());

// Menu ⋯ de um projeto do acordeão: editar o projeto sem sair do chat.
async function projectRecord(id) {
  const all = await api("GET", "/api/c/projetos");
  return all.find((p) => p.id === id) ?? null;
}

async function renameProject(id) {
  document.querySelector(".chat-menu")?.remove();
  const project = await projectRecord(id).catch((error) => toast(error.message));
  if (!project) return;
  const values = await askForm("Editar projeto", [
    { name: "name", label: "Nome", value: project.name, required: true },
    { name: "client", label: "Cliente", value: project.client ?? "", placeholder: "Vazio se for interno" },
  ], { ok: "Salvar" });
  if (!values) return;
  try {
    await api("PATCH", `/api/c/projetos/${id}`, values);
  } catch (error) {
    return toast(error.message);
  }
  await refreshChatList();
  toast("Projeto atualizado.");
}

async function groupMenu(button) {
  document.querySelector(".chat-menu")?.remove();
  const id = button.dataset.groupMenu;
  const menu = element("div", "chat-menu");
  menu.setAttribute("role", "menu");
  const item = (label, data, tag = "button") => {
    const b = element(tag, "chat-menu-item", label);
    if (tag === "button") b.type = "button";
    b.setAttribute("role", "menuitem");
    Object.assign(b.dataset, data);
    return b;
  };
  const project = await projectRecord(id).catch(() => null);
  const icon = item("Trocar ícone", { iconPick: "icon", images: "", iconUrl: `/api/c/projetos/${id}`, value: project?.icon ?? "" });
  icon.addEventListener("icon-picked", () => {
    menu.remove();
    refreshChatList();
    toast("Ícone trocado.");
  });
  const open = item("Abrir ficha completa", {}, "a");
  open.href = `/c/projetos?open=${id}`;
  menu.append(item("Renomear e cliente", { groupEdit: id }), icon, open);
  document.body.append(menu);
  const box = button.getBoundingClientRect();
  menu.style.top = `${Math.min(box.bottom + 4, innerHeight - menu.offsetHeight - 8)}px`;
  menu.style.left = `${Math.max(8, box.right - menu.offsetWidth)}px`;
  menu.querySelector("button").focus();
}

// Menu ⋯ de uma sessão na barra lateral.
function chatMenu(button) {
  document.querySelector(".chat-menu")?.remove();
  const chat = chatsCache.find((c) => c.id === button.dataset.chatMenu);
  if (!chat) return;
  const menu = element("div", "chat-menu");
  menu.setAttribute("role", "menu");
  const item = (label, data, danger = false) => {
    const b = element("button", `chat-menu-item${danger ? " danger" : ""}`, label);
    b.type = "button";
    b.setAttribute("role", "menuitem");
    Object.assign(b.dataset, data);
    return b;
  };
  menu.append(item(prefs.fixadas?.includes(chat.id) ? "Desafixar" : "Fixar", { chatPin: chat.id }), item("Nova sub-sessão", { chatSub: chat.id }), item("Excluir", { chatDelete: chat.id }, true));
  document.body.append(menu);
  const box = button.getBoundingClientRect();
  menu.style.top = `${Math.min(box.bottom + 4, innerHeight - menu.offsetHeight - 8)}px`;
  menu.style.left = `${Math.max(8, box.right - menu.offsetWidth)}px`;
  menu.querySelector("button").focus();
}

async function newSubSession(parentId) {
  const kid = await api("POST", "/api/ai/chats", { parent: parentId });
  const closed = closedSet("ai-kids-closed");
  if (closed.delete(parentId)) localStorage.setItem("ai-kids-closed", JSON.stringify([...closed]));
  await refreshChatList();
  await openChat(kid.id);
  form()?.querySelector("textarea")?.focus();
}

async function deleteSession(id) {
  const chat = chatsCache.find((c) => c.id === id);
  if (!chat) return;
  if (bg?.running?.[id]) return toast("Esta sessão está trabalhando; pare o turno antes de excluir.");
  const kids = chatsCache.filter((c) => c.parent === id).length;
  const extra = kids ? ` As ${kids} sub-sessões dela continuam na lista.` : "";
  if (!(await askUser(`Excluir a sessão “${chat.title}”? Ela vai para a lixeira do cofre.${extra}`, { ok: "Excluir", danger: true }))) return;
  try {
    await api("DELETE", `/api/ai/chats/${id}`);
  } catch (error) {
    return toast(error.message);
  }
  drafts.drop(id);
  if (id === chatId) {
    chatId = null;
    localStorage.removeItem("ai-chat");
    history.replaceState(null, "", "/ia");
    log().replaceChildren(emptyState());
  }
  await refreshChatList();
  toast("Sessão excluída (está na lixeira do cofre).");
}

// -- painel: ambiente, contexto e conectores ----------------------------------------

function fileLink(path, title, meta) {
  const b = element("button", "panel-row panel-link");
  b.type = "button";
  b.dataset.openFile = path;
  b.title = path;
  b.append(element("span", "", title), element("span", "panel-meta", meta));
  return b;
}

let envSeq = 0;

async function refreshEnv() {
  const box = document.querySelector("[data-env]");
  if (!box) return;
  const cwd = readOptions()?.cwd ?? "";
  box.querySelector("[data-env-folder]").textContent = folderLabel(cwd);
  box.querySelector("[data-env-dirs]").replaceChildren(
    ...extraDirs.map((path) => {
      const row = element("div", "panel-row");
      row.title = path;
      const remove = element("button", "panel-meta text-btn", "tirar");
      remove.type = "button";
      remove.dataset.dirRemove = path;
      row.append(element("span", "", `+ ${folderLabel(path)}`), remove);
      return row;
    }),
  );
  if ("remote" in document.documentElement.dataset) return; // o PC não abre isto para o celular
  const seq = ++envSeq;
  let env;
  try {
    env = await api("GET", `/api/ai/env?cwd=${encodeURIComponent(cwd)}`);
  } catch (error) {
    return console.error("chat: o painel Ambiente não carregou", error);
  }
  if (seq !== envSeq) return; // a pasta mudou enquanto esta consulta chegava
  const instructions = box.querySelector("[data-env-instructions]");
  instructions.replaceChildren(...env.instructions.map((i) => fileLink(i.path, i.name, i.scope.includes("global") ? "global" : i.scope.split(/[\\/]/).pop())));
  if (!env.instructions.length) instructions.append(element("p", "hint", "Nenhum CLAUDE.md nesta pasta."));
  const memory = box.querySelector("[data-env-memory]");
  memory.replaceChildren(env.memory.exists ? fileLink(env.memory.path, "MEMORY.md", "desta pasta") : element("p", "hint", "O Claude Code ainda não guardou memória aqui."));
  paintConnectors(env);
}

// Conectores com o estado de verdade (`claude mcp list`): os que respondem, os que pedem
// atenção e, recolhidos, os que saíram do claude.ai.
const CONNECTOR_STATE = {
  ok: ["conectado", "ok"],
  auth: ["precisa login", "warn"],
  failed: ["não responde", "bad"],
  pending: ["falta aprovar", "warn"],
  off: ["desligado", "off"],
};
let connectorTimer = null;

function paintConnectors(env) {
  const box = document.querySelector("[data-env-connectors]");
  if (!box) return;
  const head = box.querySelector("h3");
  const checking = env.health?.running;
  const button = head.querySelector("[data-connectors-check]");
  if (button) {
    button.textContent = checking ? "testando…" : "testar";
    button.disabled = !!checking;
  }
  const row = (c) => {
    const item = element("div", "panel-row connector-row");
    const [label, tone] = CONNECTOR_STATE[c.status] ?? [checking ? "testando…" : c.scope, "unknown"];
    item.title = [c.name, c.scope, c.target && c.target !== "claude.ai" ? c.target : ""].filter(Boolean).join(" · ");
    const state = element("span", `panel-meta connector-state ${tone}`);
    state.append(element("i", "state-dot"), label);
    item.append(logoFor(c), element("span", "", c.name), state);
    return item;
  };
  const order = { failed: 0, auth: 1, pending: 2, ok: 3, "": 4 };
  const on = env.connectors.filter((c) => c.status !== "off").sort((a, b) => (order[a.status] ?? 4) - (order[b.status] ?? 4));
  const off = env.connectors.filter((c) => c.status === "off");
  const parts = on.map(row);
  if (off.length) {
    const more = element("details", "connector-off");
    more.append(element("summary", "panel-meta", `${off.length} desligado${off.length > 1 ? "s" : ""} no claude.ai`), ...off.map(row));
    parts.push(more);
  }
  const checked = env.health?.at ? new Date(env.health.at * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "";
  if (checked && !checking) parts.push(element("p", "hint", `Testados às ${checked} pelo Claude Code.`));
  box.replaceChildren(head, ...(parts.length ? parts : [element("p", "hint", "Nenhum conector.")]));
  clearTimeout(connectorTimer);
  if (checking) connectorTimer = setTimeout(refreshEnv, 3000); // acompanha até o teste acabar
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-connectors-check]");
  if (!button) return;
  button.disabled = true;
  button.textContent = "testando…";
  await api("POST", "/api/ai/connectors/check").catch((error) => toast(error.message));
  refreshEnv();
});

let usageTimer = null;
let usageTries = 0;

let usageSeq = 0;

async function refreshUsage() {
  const box = document.querySelector("[data-usage]");
  if (!box) return;
  clearTimeout(usageTimer);
  const cwd = readOptions()?.cwd ?? "";
  const seq = ++usageSeq;
  let data;
  try {
    data = await api("GET", `/api/ai/usage?chat=${chatId ?? ""}&cwd=${encodeURIComponent(cwd)}`);
  } catch (error) {
    return console.error("chat: o uso do contexto não carregou", error);
  }
  if (seq !== usageSeq) return; // é de outra conversa: a pessoa trocou no meio
  const head = box.querySelector("h3");
  const summary = element("div", "usage-summary");
  summary.append(element("b", "", `${data.percent.toLocaleString("pt-BR")}% usado`), element("span", "panel-meta", `${thousands(data.total)} / ${thousands(data.window)}`));
  const bar = element("div", "usage-bar");
  const rows = element("div", "usage-rows");
  data.parts.forEach((part, i) => {
    const seg = element("span", `usage-seg seg-${i}`);
    seg.style.width = `${Math.max(part.percent, part.tokens ? 0.6 : 0)}%`;
    seg.title = `${part.label}: ${thousands(part.tokens)}`;
    bar.append(seg);
    const row = element("div", "usage-row");
    row.title = part.detail;
    row.append(element("span", `usage-dot seg-${i}`), element("span", "usage-label", part.label), element("span", "panel-meta", thousands(part.tokens)), element("span", "usage-pct", `${part.percent.toLocaleString("pt-BR")}%`));
    rows.append(row);
  });
  const free = element("div", "usage-row");
  free.append(element("span", "usage-dot seg-free"), element("span", "usage-label", "Espaço livre"), element("span", "panel-meta", thousands(data.free)), element("span", "usage-pct", `${(100 - data.percent).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`));
  rows.append(free);
  const note = element("p", "hint", data.measured ? `Total medido pelo Claude Code na última resposta${data.at ? `, ${new Date(data.at).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}` : ""}. A divisão é aproximada.` : "Estimativa: esta conversa ainda não tem resposta do Claude Code para medir.");
  box.replaceChildren(head, summary, bar, rows, note);
  const measuring = data.parts.some((p) => p.detail.includes("medindo"));
  if (measuring && usageTries++ < 12) usageTimer = setTimeout(refreshUsage, 5000);
}

// Cota dos agentes: o que cada CLI informa sobre o limite da conta.
const QUOTA_WORD = { ok: "dentro do limite", perto: "perto do limite", bloqueado: "sem cota" };

function quotaWhen(iso) {
  if (!iso) return "";
  const at = new Date(iso);
  const sameDay = at.toDateString() === new Date().toDateString();
  const hour = at.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  return sameDay ? `renova às ${hour}` : `renova ${at.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })} às ${hour}`;
}

// A barra enche com o que já foi usado, em toda linha: barra cheia é cota no fim.
function quotaRow(label, state, value, when, percentUsed) {
  const row = element("div", `quota-row state-${state}`);
  const top = element("div", "quota-top");
  top.append(element("span", "quota-label", label), element("b", "", value));
  row.append(top);
  if (percentUsed != null) {
    const bar = element("div", "quota-bar");
    const fill = element("i");
    fill.style.width = `${Math.max(0, Math.min(100, percentUsed))}%`;
    bar.append(fill);
    row.append(bar);
  }
  if (when) row.append(element("span", "panel-meta", when));
  return row;
}

async function refreshQuota(fresh = false, tries = 0) {
  const box = document.querySelector("[data-quota]");
  if (!box) return;
  let data;
  try {
    data = await api("GET", `/api/ai/quota${fresh ? "?fresh=true" : ""}`);
  } catch (error) {
    return console.error("chat: os limites de uso não carregaram", error);
  }
  const head = box.querySelector("h3");
  const parts = [head, element("p", "panel-sub", "Claude Code")];
  data.claude.rows.forEach((row) => {
    const value = row.used_percent != null ? `${row.used_percent}% usado` : QUOTA_WORD[row.state];
    const seen = new Date(row.seen_at).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    const when = [row.renewed ? "janela renovada desde a leitura" : quotaWhen(row.resets_at), `lido às ${seen}`].filter(Boolean).join(" · ");
    parts.push(quotaRow(`Limite ${row.window}`, row.state, value, when, row.used_percent));
  });
  if (!data.claude.rows.length) parts.push(element("p", "hint", "Sem leitura ainda: o Claude informa o limite a cada turno que roda."));
  else parts.push(element("p", "hint", "O Claude só informa o percentual quando o limite está perto."));
  parts.push(element("p", "panel-sub", "Antigravity"));
  data.antigravity.rows.forEach((row) => {
    parts.push(quotaRow(`${row.group} · ${row.window}`, row.state, `${100 - row.left_percent}% usado`, quotaWhen(row.resets_at), 100 - row.left_percent));
  });
  if (data.antigravity.checking) {
    if (!data.antigravity.rows.length) parts.push(element("p", "hint", "Consultando o Antigravity…"));
    if (tries < 6) setTimeout(() => refreshQuota(false, tries + 1), 3000);
  }
  if (data.antigravity.error) parts.push(element("p", "hint", data.antigravity.error));
  if (data.gemini) {
    parts.push(element("p", "panel-sub", "Gemini (API)"));
    const ending = data.gemini.ending ? `chave …${data.gemini.ending}` : "";
    parts.push(quotaRow(ending || "Chave", data.gemini.state, data.gemini.label, "", null));
    const note = element("p", "hint", data.gemini.note);
    const link = element("a", "", data.gemini.billing ? "Ver o gasto" : "Abrir Integrações");
    link.href = data.gemini.billing || "/integracoes?aba=ia";
    if (data.gemini.billing) Object.assign(link, { target: "_blank", rel: "noopener" });
    note.append(" ", link);
    parts.push(note);
  }
  box.replaceChildren(...parts);
}

document.addEventListener("click", (event) => {
  if (event.target.closest?.("[data-quota-refresh]")) refreshQuota(true);
});

function refreshPanel() {
  refreshQuota();
  refreshEnv();
  usageTries = 0;
  refreshUsage();
  refreshWork();
}

async function saveOptions() {
  if (!chatId) return;
  const chat = await api("PATCH", `/api/ai/chats/${chatId}`, { options: readOptions() });
  // O servidor pode ter ligado o projeto da pasta, ou guardado a pasta no projeto.
  if (chat.settled?.length) {
    projects = null;
    await loadProjects();
    fillOptions(chat.options);
    toast(chat.settled.join(" "));
  }
}

// Um agente pode ter ligado a sessão a um projeto no meio do turno.
async function syncOptions() {
  if (!chatId) return;
  const chat = await api("GET", `/api/ai/chats/${chatId}`).catch(() => null);
  const f = form();
  if (!chat || !f || chat.options.project === f.elements.project.value) return;
  projects = null;
  await loadProjects();
  fillOptions(chat.options);
  refreshChatList();
  refreshPanel();
}

// Sessão nova em branco, já com o projeto e a pasta dados (ou os da sessão aberta).
function blankSession() {
  localStorage.removeItem("ai-chat");
  // Esta tela recebe uma resposta ao vivo: larga o acompanhamento. O turno continua no
  // app e a resposta fica guardada na sessão dela.
  leaveStream();
  openSeq += 1; // uma conversa que ainda estava chegando não desenha por cima da nova
  const { mode, effort, models } = readOptions();
  moveDraft(chatId, null);
  chatId = null;
  history.replaceState(null, "", "/ia#nova");
  fillOptions(freshOptions({ mode, effort, models }));
  log().replaceChildren(emptyState());
  markActive();
  paintChildren();
  refreshPanel();
  form()?.querySelector("textarea")?.focus();
}

async function startSession(options) {
  leaveStream();
  openSeq += 1; // uma conversa que ainda estava chegando não desenha por cima desta
  chatId = (await api("POST", "/api/ai/chats", { options })).id;
  fillOptions(options);
  log().replaceChildren(emptyState());
  localStorage.setItem("ai-chat", chatId);
  history.replaceState(null, "", `/ia#${chatId}`);
  form()?.querySelector("textarea")?.focus();
  refreshPanel();
  return refreshChatList();
}

async function loadAgyModels(tries = 0) {
  const select = document.querySelector("[data-agy-models]");
  if (!select) return;
  const current = select.value;
  const models = await api("GET", "/api/ai/models").catch(() => null);
  if (!models) return;
  select.replaceChildren(...Object.entries(models.antigravity).map(([value, label]) => new Option(label, value)));
  setSelect(select, current);
  if (models.checking && tries < 6) setTimeout(() => loadAgyModels(tries + 1), 2500);
}

// -- eventos ---------------------------------------------------------------------

document.addEventListener("click", async (event) => {
  if (!page) return;
  const on = (s) => event.target.closest(s);

  const copyMsg = on("[data-copy-msg]");
  if (copyMsg) {
    const body = copyMsg.closest(".msg")?.querySelector(".msg-body");
    const text = body?._source ?? body?.innerText ?? "";
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // Janela sem permissão de área de transferência: o caminho antigo ainda copia.
      const area = Object.assign(document.createElement("textarea"), { value: text });
      area.style.cssText = "position:fixed;opacity:0";
      document.body.append(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    copyMsg.textContent = "Copiado";
    return setTimeout(() => (copyMsg.textContent = "Copiar"), 1500);
  }

  // Gaveta do painel em tela estreita: tocar fora dela fecha.
  if (document.body.classList.contains("panel-open") && !on(".ai-panel") && !on("[data-panel-toggle]") && !on("dialog, .menu, .pop")) document.body.classList.remove("panel-open");

  if (on("[data-panel-toggle]")) {
    if (matchMedia("(width <= 1180px)").matches) return document.body.classList.toggle("panel-open");
    return window.tzLayout.hidden.set(!document.body.classList.contains("panel-hidden"));
  }

  if (!on(".chat-menu") && !on("[data-chat-menu]")) document.querySelector(".chat-menu")?.remove();
  const groupToggle = on("[data-group-toggle]");
  if (groupToggle) {
    const closed = toggleClosed("ai-groups-closed", groupToggle.dataset.groupToggle);
    groupToggle.setAttribute("aria-expanded", String(!closed));
    groupToggle.closest(".chat-group").classList.toggle("closed", closed);
    groupToggle.closest(".chat-group").nextElementSibling.hidden = closed;
    return;
  }
  const kidsToggle = on("[data-kids-toggle]");
  if (kidsToggle) {
    const closed = toggleClosed("ai-kids-closed", kidsToggle.dataset.kidsToggle);
    kidsToggle.classList.toggle("closed", closed);
    kidsToggle.setAttribute("aria-expanded", String(!closed));
    kidsToggle.closest(".chat-item").querySelector(":scope > .chat-children").hidden = closed;
    return;
  }
  const groupMore = on("[data-group-menu]");
  if (groupMore) {
    const open = document.querySelector(".chat-menu");
    if (open) return open.remove();
    return groupMenu(groupMore);
  }
  const groupEdit = on("[data-group-edit]");
  if (groupEdit) return renameProject(groupEdit.dataset.groupEdit);
  const menuButton = on("[data-chat-menu]");
  if (menuButton) {
    const open = document.querySelector(".chat-menu");
    if (open) return open.remove();
    return chatMenu(menuButton);
  }
  const pin = on("[data-chat-pin]");
  if (pin) {
    document.querySelector(".chat-menu")?.remove();
    return togglePin(pin.dataset.chatPin).catch((error) => toast(error.message));
  }
  const view = on("[data-list-view]");
  if (view) {
    localStorage.setItem("ai-list-view", view.dataset.listView);
    return drawChatList(chatsCache);
  }
  const sub = on("[data-chat-sub]");
  if (sub) {
    document.querySelector(".chat-menu")?.remove();
    return newSubSession(sub.dataset.chatSub).catch((error) => toast(error.message));
  }
  const remove = on("[data-chat-delete]");
  if (remove) {
    document.querySelector(".chat-menu")?.remove();
    return deleteSession(remove.dataset.chatDelete);
  }

  if (on("[data-chat-new]") && page.dataset.ai === "chat") {
    // Sessão nova: em branco, com a escolha do projeto. Só os modelos e o modo continuam.
    // Ela só é criada quando você manda a primeira mensagem.
    event.preventDefault();
    return blankSession();
  }
  const newIn = on("[data-chat-new-in]");
  if (newIn) {
    await loadProjects();
    const id = newIn.dataset.chatNewIn;
    return startSession({ ...freshOptions(readOptions()), project: id, cwd: id ? (projectOf(id)?.folder ?? "") : (newIn.dataset.cwd ?? ""), dirs: [] });
  }
  const start = on("[data-start-project]");
  if (start) {
    const select = form().elements.project;
    select.value = start.dataset.startProject;
    return select.dispatchEvent(new Event("change", { bubbles: true }));
  }
  if (on("[data-chat-stop]") && chatId) return api("POST", `/api/ai/chats/${chatId}/stop`);
  if (on("[data-dir-add]")) {
    const chosen = await pickFolder(readOptions().cwd);
    if (chosen && !extraDirs.includes(chosen)) {
      extraDirs.push(chosen);
      await saveOptions();
      refreshEnv();
    }
    return;
  }
  const dirRemove = on("[data-dir-remove]");
  if (dirRemove) {
    extraDirs = extraDirs.filter((d) => d !== dirRemove.dataset.dirRemove);
    await saveOptions();
    return refreshEnv();
  }
  const invite = on("[data-session-open]");
  if (invite) {
    // Convite de um agente para dividir o trabalho: sessão nova, no mesmo projeto, com o
    // agente e o modelo sugeridos e o pedido já escrito (você revisa e envia).
    const data = JSON.parse(invite.dataset.sessionOpen);
    const options = { ...readOptions(), models: { ...readOptions().models, ...(data.model ? { [data.agent]: data.model } : {}) } };
    await startSession(options);
    if (data.title) await api("PATCH", `/api/ai/chats/${chatId}`, { title: data.title });
    form().querySelectorAll("input[name=agents]").forEach((box) => !box.disabled && (box.checked = box.value === data.agent));
    const box = form().elements.text;
    box.value = data.prompt;
    box.dispatchEvent(new Event("input", { bubbles: true }));
    return refreshChatList();
  }

  // Agendados
  const scheduleRow = on("[data-schedule]");
  const schedule = scheduleRow ? JSON.parse(scheduleRow.dataset.schedule) : null;
  if (on("[data-schedule-new]")) return openScheduleForm();
  if (on("[data-schedule-edit]")) return openScheduleForm(schedule);
  if (on("[data-schedule-close]")) return document.querySelector("[data-schedule-dialog]").close();
  if (on("[data-schedule-run]")) {
    toast((await api("POST", `/api/ai/schedules/${schedule.id}/run`)).message);
    return setTimeout(() => location.reload(), 1500);
  }
  if (on("[data-schedule-delete]")) {
    if (!(await askUser(`Excluir o agendado “${schedule.title}”? A sessão dele continua na lista.`, { ok: "Excluir", danger: true }))) return;
    await api("DELETE", `/api/ai/schedules/${schedule.id}`);
    return location.reload();
  }
  const openChatLink = on("[data-open-chat]");
  if (openChatLink) {
    event.preventDefault();
    localStorage.setItem("ai-chat", openChatLink.dataset.openChat);
    return (location.href = `/ia#${openChatLink.dataset.openChat}`);
  }

  const chat = on("[data-chat-open]");
  if (chat) {
    const id = chat.dataset.chatOpen;
    return openChat(id).catch((error) => {
      if (chatId) toast(error.status === 404 ? "Esta conversa não existe mais." : "A conversa não abriu: sem conexão com o computador. Tente de novo.");
      else openFailed(id);
    });
  }

  const sessionNote = on("[data-notes-list] [data-session-note], [data-notes-graph] .graph-node");
  if (sessionNote) {
    event.preventDefault();
    const rel = sessionNote.dataset.sessionNote ?? sessionNote.dataset.note;
    const full = /^([A-Za-z]:|\/)/.test(rel) ? rel : `${notesVault}/${rel}`;
    return openFile(full).catch((error) => toast(error.message));
  }
  const unifyButton = on("[data-unify]");
  if (unifyButton) return unifyAction(unifyButton);
  if (on("[data-projects-check]")) return showProjectsCheck();
  if (on("[data-project-new]")) return newProjectForm();
  if (on("[data-project-link-session]")) {
    showPane("env", { reveal: true });
    return form()?.elements.project?.focus();
  }
  const notesView = on("[data-notes-view]");
  if (notesView) return setNotesView(notesView.dataset.notesView);
  if (on("[data-notes-refresh]")) return loadSessionNotes();
});

document.addEventListener("submit", async (event) => {
  const scheduleForm = event.target.closest("[data-schedule-form]");
  if (scheduleForm) {
    event.preventDefault();
    const f = scheduleForm.elements;
    const checked = (name) => [...scheduleForm.querySelectorAll(`[name=${name}]:checked`)].map((b) => b.value);
    const body = {
      title: f.title.value,
      prompt: f.prompt.value,
      days: checked("days").map(Number),
      time: f.time.value,
      agents: checked("agents"),
      options: { cwd: f.cwd.value, mode: f.mode.value },
      enabled: f.enabled.checked,
    };
    const id = f.id.value;
    await api(id ? "PATCH" : "POST", id ? `/api/ai/schedules/${id}` : "/api/ai/schedules", body);
    return location.reload();
  }
  const f = event.target.closest("[data-chat-form]");
  if (!f) return;
  event.preventDefault();
  send(f);
});

// A tela Criar traz um modelo no endereço: o agendado abre preenchido e só vale depois de Salvar.
const model = new URLSearchParams(location.search);
if (model.get("pedido") && document.querySelector("[data-schedule-dialog]")) {
  history.replaceState(null, "", location.pathname);
  openScheduleForm();
  const f = document.querySelector("[data-schedule-form]").elements;
  f.title.value = model.get("nome") ?? "";
  f.prompt.value = model.get("pedido");
  if (model.get("hora")) f.time.value = model.get("hora");
  const days = (model.get("dias") ?? "").split(",");
  if (model.get("dias")) f.days.forEach((box) => (box.checked = days.includes(box.value)));
}

function openScheduleForm(item = null) {
  const dialog = document.querySelector("[data-schedule-dialog]");
  const f = dialog.querySelector("form");
  f.reset();
  const el = f.elements;
  el.id.value = item?.id ?? "";
  setFolder(f.querySelector("[data-folder-chip]"), item?.options.cwd ?? "");
  if (item) {
    el.title.value = item.title;
    el.prompt.value = item.prompt;
    el.time.value = item.time;
    setSelect(el.mode, item.options.mode ?? "");
    el.enabled.checked = item.enabled;
    f.querySelectorAll("[name=days]").forEach((b) => (b.checked = item.days.includes(Number(b.value))));
    f.querySelectorAll("[name=agents]").forEach((b) => (b.checked = item.agents.includes(b.value)));
  }
  dialog.showModal();
  el.title.focus();
}

document.addEventListener("keydown", (event) => {
  // Na caixa do chat: Enter envia; Shift Enter ou Ctrl Enter quebram a linha. Com "Enviar
  // com Ctrl + Enter" é o contrário, e o Enter sozinho fica com o navegador.
  if (event.key === "Enter" && event.target.matches?.("[data-chat-form] textarea")) {
    if (event.isComposing || event.altKey || event.shiftKey) return; // Shift Enter: o navegador quebra a linha
    const ctrl = event.ctrlKey || event.metaKey;
    if (sendsWithCtrl() && !ctrl) return;
    event.preventDefault();
    const box = event.target;
    if (ctrl === sendsWithCtrl()) return box.closest("form").requestSubmit();
    box.setRangeText("\n", box.selectionStart, box.selectionEnd, "end");
    box.dispatchEvent(new Event("input", { bubbles: true })); // a caixa cresce
  }
});

document.addEventListener("input", (event) => {
  if (event.target.matches("[data-chat-form] textarea")) {
    // A caixa cresce com o texto, até 40% da tela.
    event.target.style.height = "auto";
    event.target.style.height = `${event.target.scrollHeight}px`;
    // Só rola quando passou do limite (sem setinhas sobrando na caixa vazia).
    event.target.style.overflowY = event.target.scrollHeight > event.target.clientHeight + 2 ? "auto" : "hidden";
  }
});

document.addEventListener("change", async (event) => {
  if (event.target.matches("[data-chat-form] [name=agents]")) return chooseAgent(event.target);
  if (event.target.closest("[data-chat-form]") && !event.target.matches("[name=agents], textarea, [data-chat-file-input]")) {
    if (event.target.matches("[name=project]")) applyProject();
    await saveOptions();
    if (event.target.matches("[data-folder-value], [name=project]")) {
      refreshChatList();
      return refreshPanel();
    }
    return;
  }
  if (event.target.matches("[data-schedule-toggle]")) {
    const item = JSON.parse(event.target.closest("[data-schedule]").dataset.schedule);
    await api("PATCH", `/api/ai/schedules/${item.id}`, { enabled: event.target.checked });
    return toast(event.target.checked ? "Agendado ligado." : "Agendado desligado.");
  }
});

// Abertura: o painel como ficou da última vez; a última sessão; a nota do endereço.
if (page?.dataset.ai === "chat") {
  // A lateral, já, com a lista que veio na página (sem esperar uma consulta).
  try {
    drawChatList(JSON.parse(document.querySelector("[data-chats]")?.textContent || "[]"));
  } catch (error) {
    console.error("chat: a lista de sessões da página não pôde ser desenhada", error);
    refreshChatList().catch(() => null);
  }
  // As pastas só dão o nome no botão: chegam em paralelo, sem segurar a conversa.
  loadFolders()
    .then(() => {
      const chip = form()?.querySelector("[data-folder-chip]");
      if (chip) setFolder(chip, chip.parentElement.querySelector("[data-folder-value]").value);
    })
    .catch(() => null);
  const last = location.hash.slice(1) || localStorage.getItem("ai-chat");
  loadProjects();
  const blank = () => {
    // Sem sessão aberta: no automático, os agentes já podem editar e rodar comandos.
    fillOptions(freshOptions({ mode: "auto" }));
    log().replaceChildren(emptyState());
    refreshPanel();
  };
  // Reabre a última sessão pelo servidor, não pela lista na tela: uma filha ou uma
  // sessão fora da lista visível também volta. Só uma sessão que não existe mais vira
  // tela em branco; falha de conexão avisa e oferece tentar de novo.
  if (/^[0-9a-f]{32}$/.test(last ?? "")) openChat(last, { keepDraft: true }).catch((error) => (error.status === 404 ? blank() : openFailed(last)));
  else blank();
  loadAgyModels();
}
if (page?.dataset.ai === "agendadas") loadFolders().catch(() => null);

document.addEventListener("dblclick", (event) => {
  const head = event.target.closest?.("[data-group-rename]");
  if (!head) return;
  event.preventDefault();
  renameProject(head.dataset.groupRename);
});
