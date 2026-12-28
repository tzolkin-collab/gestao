// Central de comunicações, canal WhatsApp: lista de conversas, chat e a conexão por
// QR code. As mensagens moram no banco do app; a tela pergunta a cada 2 segundos se o
// número de versão mudou e só então busca de novo.

import { api, element, toast } from "./core.js";

const root = document.querySelector("[data-wa]");
// A conta aberta: "pessoal" (QR code) ou "oficial" (API da Meta). Cada uma tem as suas
// conversas; a página recarrega ao trocar.
const account = root?.dataset.account || "pessoal";
const official = account === "oficial";
const base = `/api/whatsapp/${account}`;
const $ = (name) => root.querySelector(`[data-wa-${name}]`);
const state = { version: -1, open: "", query: "", tab: "chats", book: [], bookTotal: 0, chats: [], people: [], count: 0, connected: false, files: [] };
// A conversa aberta: uma da lista ou uma pessoa com quem ainda não há conversa.
const current = () => state.chats.find((c) => c.jid === state.open) || state.people.find((c) => c.jid === state.open) || state.book.find((c) => c.jid === state.open) || state.fresh;

const quiet = (url) => fetch(url).then((r) => (r.ok ? r.json() : null), () => null);

function hour(iso) {
  return new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

function day(iso) {
  const date = new Date(iso);
  const today = new Date();
  const days = Math.round((new Date(today.toDateString()) - new Date(date.toDateString())) / 864e5);
  if (days === 0) return "Hoje";
  if (days === 1) return "Ontem";
  return date.toLocaleDateString("pt-BR", { day: "2-digit", month: "short", year: days > 300 ? "numeric" : undefined });
}

function avatar(holder, chat) {
  holder.replaceChildren();
  holder.classList.toggle("group", chat.group);
  // Só o número, sem nome: um boneco, e não dois dígitos soltos no lugar das iniciais.
  holder.classList.toggle("unnamed", !/\p{L}/u.test(chat.name));
  if (chat.picture) {
    const img = element("img");
    img.alt = "";
    img.referrerPolicy = "no-referrer";
    img.addEventListener("error", () => holder.replaceChildren(document.createTextNode(initials(chat.name))));
    img.src = chat.picture;
    holder.append(img);
  } else holder.textContent = initials(chat.name);
}

function initials(name) {
  if (!/\p{L}/u.test(name)) return "";
  const words = name.replace(/[^\p{L}\p{N} ]/gu, "").trim().split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] || "#") + (words.length > 1 ? words.at(-1)[0] : "")).toUpperCase();
}

// -- lista --------------------------------------------------------------------------

function drawChats() {
  const list = $("chats");
  if (state.tab === "auto") return; // a lista é das automações (whatsapp-automations.js)
  if (state.tab !== "chats") return drawBook(list);
  const fresh = state.people.map(personRow);
  if (fresh.length) fresh.unshift(element("p", "wa-label", "Iniciar conversa"));
  if (!state.chats.length) {
    const text = state.query ? (fresh.length ? "" : `Nenhuma conversa com "${state.query}".`) : state.connected ? "Nenhuma conversa ainda. Busque um contato ou digite um número para começar." : "";
    list.replaceChildren(...(text ? [element("p", "hint", text)] : []), ...fresh);
    return;
  }
  list.replaceChildren(
    ...fresh,
    ...(fresh.length ? [element("p", "wa-label", "Conversas")] : []),
    ...state.chats.map((chat) => {
      const row = element("button", "wa-row" + (chat.jid === state.open ? " active" : ""));
      row.type = "button";
      row.dataset.jid = chat.jid;
      const face = element("span", "wa-avatar");
      avatar(face, chat);
      const body = element("span", "wa-row-body");
      const top = element("span", "wa-row-top");
      top.append(element("b", "", chat.name), element("time", "", chat.last_at ? (day(chat.last_at) === "Hoje" ? hour(chat.last_at) : day(chat.last_at)) : ""));
      const bottom = element("span", "wa-row-bottom");
      bottom.append(element("span", "", (chat.last_from_me ? "Você: " : "") + chat.last_text));
      if (chat.draft) bottom.append(element("i", "wa-ready", "Resposta pronta"));
      if (chat.unread) bottom.append(element("i", "wa-unread", String(chat.unread)));
      body.append(top, bottom);
      row.append(face, body);
      return row;
    }),
  );
}

function personRow(person) {
  const row = element("button", "wa-row" + (person.jid === state.open ? " active" : ""));
  row.type = "button";
  row.dataset.jid = person.jid;
  const face = element("span", "wa-avatar");
  avatar(face, person);
  const body = element("span", "wa-row-body");
  const top = element("span", "wa-row-top");
  top.append(element("b", "", person.name));
  const bottom = element("span", "wa-row-bottom");
  const note = person.group ? "Grupo" : person.contact?.company ? `${person.phone} · ${person.contact.company}` : person.phone || "Número não mostrado pelo WhatsApp";
  bottom.append(element("span", "", note));
  body.append(top, bottom);
  row.append(face, body);
  return row;
}

// A agenda do WhatsApp conectado (abas Contatos e Grupos).
function drawBook(list) {
  if (!state.book.length) {
    const what = state.tab === "grupos" ? "grupo" : "contato";
    list.replaceChildren(element("p", "hint", state.bookError || (state.query ? `Nenhum ${what} com "${state.query}".` : `Nenhum ${what} na agenda do WhatsApp.`)));
    return;
  }
  const shown = state.book.length;
  const count = shown < state.bookTotal ? `${shown} de ${state.bookTotal}: use a busca para achar os outros` : `${shown} ${state.tab === "grupos" ? "grupos" : "contatos"}`;
  list.replaceChildren(...(state.tab === "grupos" ? groupsOff() : []), element("p", "wa-label", count), ...state.book.map(personRow));
}

// Com os grupos desligados na Evolution, a agenda aparece mas nenhuma mensagem chega.
function groupsOff() {
  if (!state.groups || state.groups.on !== false) return [];
  const box = element("div", "wa-groups-off");
  box.append(element("p", "hint", "As mensagens de grupo estão desligadas na Evolution: nada do que escrevem nos grupos chega aqui."));
  if (state.groups.listeners?.length) box.append(element("p", "hint", `Ao ligar, elas também vão para: ${state.groups.listeners.join(", ")}.`));
  const button = element("button", "btn", "Receber mensagens de grupo");
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    const data = await api("POST", `${base}/groups`, { on: true }).catch(() => null);
    button.disabled = false;
    if (!data?.on) return toast(data?.message || "Não consegui ligar os grupos.");
    state.groups = data;
    toast("Grupos ligados. As mensagens novas entram a partir de agora.");
    drawChats();
  });
  box.append(button);
  return [box];
}

async function loadBook() {
  const tab = state.tab;
  const response = await fetch(`${base}/contacts?tipo=${tab}&q=${encodeURIComponent(state.query)}`).catch(() => null);
  const data = response ? await response.json().catch(() => ({})) : {};
  if (state.tab !== tab) return;
  state.book = data.people || [];
  state.bookTotal = data.total || 0;
  state.bookError = response?.ok ? "" : data.message || "Não consegui ler a agenda do WhatsApp.";
  drawChats();
  if (tab === "grupos" && !state.groups) {
    state.groups = await quiet(`${base}/groups`);
    if (state.tab === tab) drawChats();
  }
}

const reload = () => {
  if (state.tab === "auto") return root.dispatchEvent(new CustomEvent("wa:auto", { detail: { query: state.query } }));
  return state.tab === "chats" ? loadChats() : loadBook();
};

async function loadChats() {
  const data = await quiet(`${base}/chats?q=${encodeURIComponent(state.query)}`);
  if (!data) return;
  state.chats = data.chats;
  state.people = data.people || [];
  drawChats();
}

// -- conversa -----------------------------------------------------------------------

function zoom(src) {
  const box = $("zoom");
  box.querySelector("img").src = src;
  box.showModal();
}

// O áudio vira texto no Whisper do PC, só quando pedido.
function reader(message) {
  const button = element("button", "wa-read", "Ler em texto");
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "Transcrevendo…";
    const data = await api("POST", `${base}/media/${encodeURIComponent(message.id)}/transcrever`).catch(() => null);
    if (data?.text) return button.replaceWith(element("p", "wa-said", data.text));
    button.disabled = false;
    button.textContent = "Ler em texto";
    if (data) toast(data.message || "Não entendi nada no áudio.");
  });
  return button;
}

function bubble(message, group) {
  const box = element("div", "wa-msg" + (message.from_me ? " mine" : ""));
  if (group && !message.from_me && message.sender) box.append(element("b", "wa-sender", message.sender));
  const src = `${base}/media/${encodeURIComponent(message.id)}`;
  if (message.kind === "image" || message.kind === "sticker") {
    const img = element("img", "wa-media" + (message.kind === "sticker" ? " sticker" : ""));
    img.loading = "lazy";
    img.alt = message.kind === "image" ? "Foto" : "Figurinha";
    img.addEventListener("error", () => img.replaceWith(element("p", "wa-lost", "Arquivo indisponível")));
    img.src = src;
    if (message.kind === "sticker") box.append(img);
    else {
      const open = element("button", "wa-photo");
      open.type = "button";
      open.title = "Ampliar foto";
      open.append(img);
      open.addEventListener("click", () => img.isConnected && zoom(src));
      box.append(open);
    }
  } else if (message.kind === "video" || message.kind === "audio") {
    const player = element(message.kind, "wa-media");
    player.controls = true;
    player.preload = "none";
    player.playsInline = true;
    // iPhone mais antigo não toca o formato do áudio do WhatsApp: pede a cópia em MP3.
    const opus = message.kind === "audio" && /ogg|opus/.test(message.mime) && !player.canPlayType("audio/ogg; codecs=opus");
    player.src = opus ? `${src}?formato=mp3` : src;
    player.addEventListener("error", () => player.replaceWith(element("p", "wa-lost", "Arquivo indisponível")));
    box.append(player);
    if (message.transcript) box.append(element("p", "wa-said", message.transcript));
    else if (message.kind === "audio") box.append(reader(message));
  } else if (message.kind === "document") {
    const link = element("a", "wa-doc", message.file_name || "Documento");
    link.href = src;
    link.download = message.file_name || "";
    box.append(link);
  } else if (message.kind !== "text") {
    if (message.kind === "location" && /^-?[\d.]+,-?[\d.]+$/.test(message.file_name)) {
      const link = element("a", "wa-doc", "Abrir localização no mapa");
      link.href = `https://www.google.com/maps?q=${message.file_name}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      box.append(link);
    } else box.append(element("p", "wa-lost", { contact: "Contato", location: "Localização" }[message.kind] || "Mensagem que o app ainda não mostra"));
  }
  if (message.text) box.append(element("p", "wa-text", message.text));
  box.append(element("time", "", hour(message.at)));
  return box;
}

function drawMessages(messages, keep) {
  const log = $("log");
  const chat = current();
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const nodes = [];
  let last = "";
  for (const message of messages) {
    const label = day(message.at);
    if (label !== last) nodes.push(element("p", "wa-day", label));
    last = label;
    nodes.push(bubble(message, chat?.group));
  }
  if (!nodes.length) nodes.push(element("p", "hint wa-none", "Nenhuma mensagem ainda. Escreva a primeira abaixo."));
  log.replaceChildren(...nodes);
  state.count = messages.length;
  if (!keep || atEnd) {
    log.scrollTop = log.scrollHeight;
    // A foto só ganha altura quando carrega: segura a conversa no fim.
    let end = log.scrollTop;
    for (const img of log.querySelectorAll("img"))
      img.addEventListener("load", () => {
        if (Math.abs(log.scrollTop - end) < 4) log.scrollTop = log.scrollHeight;
        end = Math.max(end, log.scrollTop);
      }, { once: true });
  }
}

function drawHead() {
  const chat = current();
  if (!chat) return;
  avatar($("avatar"), chat);
  $("name").textContent = chat.name;
  $("sub").textContent = [chat.group ? "Grupo" : chat.phone, chat.contact?.company].filter(Boolean).join(" · ");
  const link = $("contact");
  link.hidden = !chat.contact;
  if (chat.contact) link.href = `/c/contatos?open=${chat.contact.id}`;
}

async function openChat(jid, keep = false) {
  // Quem veio de "Iniciar conversa" continua aberto depois que a busca é limpa.
  if (jid !== state.open) state.fresh = state.people.find((c) => c.jid === jid) || state.book.find((c) => c.jid === jid) || null;
  if (jid !== state.open) {
    drawDraft(null);
    drawFiles([]); // o anexo escolhido era para a outra pessoa
    stopRecording(false);
  }
  state.open = jid;
  $("empty").hidden = true;
  $("chat").hidden = false;
  drawHead();
  drawChats();
  const data = await quiet(`${base}/chats/${encodeURIComponent(jid)}/messages`);
  if (!data || state.open !== jid) return;
  if (!keep || data.messages.length !== state.count) drawMessages(data.messages, keep);
  drawAgents(data.agents);
  drawDraft(data.draft);
  if (data.problem && !keep) toast(data.problem);
  if (!keep) $("text").focus();
}

// -- envio --------------------------------------------------------------------------

// Pelo celular o arquivo passa pela nuvem, que aceita menos.
const LOCAL = ["127.0.0.1", "localhost"].includes(location.hostname);
const MAX_MB = LOCAL ? 64 : 22;

function drawFiles(files) {
  state.files.forEach((item) => item.url && !files.includes(item) && URL.revokeObjectURL(item.url));
  state.files = files;
  const box = $("files");
  box.hidden = !files.length;
  box.replaceChildren(
    ...files.map((item) => {
      const chip = element("button", "wa-file");
      chip.type = "button";
      chip.title = `Tirar ${item.file.name}`;
      if (item.url) {
        const img = element("img");
        img.alt = "";
        img.src = item.url;
        chip.append(img);
      }
      chip.append(element("span", "", item.file.name), "×");
      chip.addEventListener("click", () => drawFiles(state.files.filter((other) => other !== item)));
      return chip;
    }),
  );
}

function addFiles(list) {
  const fit = [];
  for (const file of list) {
    if (file.size > MAX_MB * 1024 * 1024) toast(`${file.name} passa de ${MAX_MB} MB.`);
    else if (!file.size) toast(`${file.name} está vazio.`);
    else fit.push({ file, url: file.type.startsWith("image/") ? URL.createObjectURL(file) : "" });
  }
  if (fit.length) drawFiles([...state.files, ...fit]);
  $("file").value = "";
}

// -- áudio de voz -------------------------------------------------------------------

let recording = null;

async function startRecording() {
  if (recording || !state.open) return;
  const mine = (recording = { jid: state.open, chunks: [], keep: false });
  try {
    mine.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    if (recording === mine) recording = null;
    return toast("Sem acesso ao microfone. Libere nas permissões do app ou do navegador.");
  }
  if (recording !== mine) return mine.stream.getTracks().forEach((track) => track.stop());
  mine.recorder = new MediaRecorder(mine.stream);
  mine.recorder.ondataavailable = (event) => event.data.size && mine.chunks.push(event.data);
  mine.recorder.onstop = () => finishRecording(mine);
  mine.recorder.start();
  const since = Date.now();
  const show = () => {
    const seconds = Math.floor((Date.now() - since) / 1000);
    $("rec-time").textContent = `Gravando ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  };
  show();
  mine.timer = setInterval(show, 500);
  $("compose").classList.add("recording");
  $("rec").hidden = false;
  $("rec-send").focus();
}

function stopRecording(keep) {
  if (!recording) return;
  if (!recording.recorder) recording = null; // ainda pedia o microfone
  else if (recording.recorder.state !== "inactive") {
    recording.keep = keep;
    recording.recorder.stop();
  }
}

async function finishRecording(mine) {
  clearInterval(mine.timer);
  mine.stream.getTracks().forEach((track) => track.stop());
  recording = null;
  $("compose").classList.remove("recording");
  $("rec").hidden = true;
  if (!mine.keep || !mine.chunks.length) return;
  const button = $("mic");
  button.disabled = true;
  const blob = new Blob(mine.chunks, { type: mine.chunks[0].type });
  const sent = await post(mine.jid, { voice: true, base64: await asBase64(blob), mime: blob.type, name: "audio" });
  button.disabled = false;
  // Não deixa perder o que foi falado: o áudio volta como anexo para tentar de novo.
  if (!sent && state.open === mine.jid) drawFiles([...state.files, { file: new File([blob], "Áudio gravado", { type: blob.type }), url: "", voice: true }]);
}

async function post(jid, body) {
  let data = {};
  try {
    const response = await fetch(`${base}/chats/${encodeURIComponent(jid)}/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const text = await response.text();
    try {
      data = JSON.parse(text);
    } catch {
      data = { message: response.status === 413 ? text : "" };
    }
    if (!response.ok) data.ok = false;
  } catch {
    data = { ok: false, message: "Sem conexão com o app." };
  }
  if (!data.ok) {
    toast(data.message || (typeof data.detail === "string" && data.detail) || "Não consegui enviar.");
    return false;
  }
  if (state.open === jid) {
    drawMessages(data.messages, false);
    drawDraft(null);
  }
  loadChats();
  return true;
}

const asBase64 = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });

// -- agentes ------------------------------------------------------------------------

function drawAgents(on) {
  const button = $("agents");
  button.setAttribute("aria-pressed", String(Boolean(on)));
  button.title = on ? "Os agentes leem esta conversa e preparam respostas. Toque para fechar." : "Deixar os agentes lerem esta conversa, avisarem você e prepararem respostas.";
}

async function toggleAgents() {
  const button = $("agents");
  const jid = state.open;
  const on = button.getAttribute("aria-pressed") !== "true";
  button.disabled = true;
  const data = await api("POST", `${base}/chats/${encodeURIComponent(jid)}/agentes`, { on }).catch(() => null);
  button.disabled = false;
  if (!data || state.open !== jid) return;
  drawAgents(data.on);
  if (!data.on) drawDraft(null);
  toast(!data.on ? "Os agentes não veem mais esta conversa." : data.triage ? "Liberada. O que precisar de você vira aviso no celular, com a resposta pronta para aprovar." : "Liberada para leitura. Para os avisos sozinhos, falta uma chave paga do Gemini em Integrações.");
}

function drawDraft(draft) {
  state.draft = draft || null;
  $("draft").hidden = !draft;
  $("draft-why").textContent = draft?.why || "";
  $("draft-text").textContent = draft?.text || "";
}

async function ignoreDraft() {
  if (!state.draft) return;
  const done = await api("POST", `${base}/chats/${encodeURIComponent(state.open)}/rascunho/ignorar`).catch(() => null);
  if (done) drawDraft(null);
}

// Leva o texto para o campo de escrever: dali ele sai pelo Enviar de sempre.
function editDraft() {
  const field = $("text");
  field.value = state.draft?.text || "";
  drawDraft(null);
  field.dispatchEvent(new Event("input"));
  field.focus();
}

async function sendDraft() {
  const draft = state.draft;
  if (!draft) return;
  const jid = state.open;
  const button = $("draft-send");
  button.disabled = true;
  const data = await api("POST", `${base}/chats/${encodeURIComponent(jid)}/send`, { text: draft.text }).catch((error) => ({ ok: false, message: error.status ? "" : "Sem conexão com o app." }));
  button.disabled = false;
  if (!data.ok) return data.message && toast(data.message);
  if (state.open !== jid) return;
  drawDraft(null);
  drawMessages(data.messages, false);
  loadChats();
}

async function send() {
  const field = $("text");
  const text = field.value.trim();
  const jid = state.open;
  if ((!text && !state.files.length) || !jid) return;
  const button = $("send");
  button.disabled = true;
  try {
    if (!state.files.length && !(await post(jid, { text }))) return;
    // Um por vez, na ordem; a legenda vai no primeiro. O que falhar continua aqui.
    let caption = text;
    for (const item of [...state.files]) {
      // Áudio de voz não leva legenda no WhatsApp: o texto sai antes dele.
      if (item.voice && caption) {
        if (!(await post(jid, { text: caption }))) return;
        caption = "";
        if (state.open === jid) field.value = "";
      }
      const body = { text: caption, base64: await asBase64(item.file), mime: item.file.type, name: item.file.name, voice: Boolean(item.voice) };
      if (!(await post(jid, body))) return;
      caption = "";
      if (state.open !== jid) return;
      field.value = "";
      drawFiles(state.files.filter((other) => other !== item));
    }
    if (state.open !== jid) return;
    field.value = "";
    field.style.height = "";
    if (state.fresh) {
      $("find").value = "";
      state.query = "";
      loadChats();
    }
  } finally {
    button.disabled = false;
    field.focus();
  }
}

// -- conexão ------------------------------------------------------------------------

const GATES = {
  config: ["Falta ligar a Evolution", "Defina o endereço e a chave da Evolution API no cofre de variáveis (GESTAO_EVOLUTION_URL e GESTAO_EVOLUTION_API_KEY) e reinicie o app."],
  missing: ["WhatsApp ainda não conectado", "O app cria a instância na sua Evolution e mostra um QR code para você ler com o celular."],
  close: ["WhatsApp desconectado", "Gere um QR code e leia com o celular em WhatsApp › Aparelhos conectados."],
  connecting: ["Leia o QR code", "No celular: WhatsApp › Aparelhos conectados › Conectar um aparelho."],
};

function gate(status) {
  const open = status.state === "open";
  state.connected = open;
  $("state").textContent = open ? "Conectado" : status.state === "config" ? "" : "Desconectado";
  $("state").classList.toggle("on", open);
  const box = $("gate");
  // Com conversas já guardadas, o histórico continua à vista mesmo sem conexão.
  box.hidden = open || (state.chats.length > 0 && Boolean(state.open));
  $("empty").hidden = !box.hidden || Boolean(state.open);
  if (open) return;
  let [title, text] = status.state === "problem" ? ["A Evolution não respondeu", status.message] : GATES[status.state] || GATES.close;
  const lacking = status.missing || [];
  if (official && status.state !== "problem" && status.state !== "config") {
    title = "Conta oficial ainda não ligada";
    text = lacking.length
      ? `Faltam os dados da Meta no cofre de variáveis: ${lacking.join(", ")}. Depois de salvar, reinicie o app. As automações já podem ser cadastradas na aba Automações.`
      : `Os dados da Meta estão salvos. O app cria a instância "${status.instance}" na sua Evolution com eles.`;
  }
  $("gate-title").textContent = title;
  $("gate-text").textContent = text;
  $("connect").hidden = status.state === "config" || status.state === "problem" || (official && lacking.length > 0);
  $("connect").textContent = official ? "Criar a conta oficial na Evolution" : $("qr").hidden ? "Conectar WhatsApp" : "Gerar outro QR code";
}

async function connect() {
  const button = $("connect");
  button.disabled = true;
  try {
    const data = await api("POST", `${base}/connect`).catch(() => null);
    if (!data) return;
    if (data.ok === false) return toast(data.message);
    $("qr").hidden = !data.image;
    if (data.image) $("qr").src = data.image;
    $("pairing").hidden = !data.pairing;
    $("pairing").textContent = data.pairing ? `Ou digite no celular o código ${data.pairing}` : "";
    if (official) toast(data.state === "open" ? "Conta oficial ligada." : "Instância criada. A Evolution ainda não a mostra como conectada.");
    else if (!data.image && !data.pairing && data.state !== "open") toast("A Evolution não devolveu o QR code. Tente de novo.");
    tick(true);
  } finally {
    button.disabled = false;
  }
}

// -- laço ---------------------------------------------------------------------------

let turn = 0;
async function tick(force = false) {
  if (document.hidden && !force) return;
  // O estado da conexão custa uma ida à Evolution: a cada 5 voltas, ou enquanto espera o QR.
  if (force || turn % 5 === 0 || !state.connected) {
    const status = await quiet(`${base}/status`);
    if (status) {
      if (status.state === "open" && !state.connected) {
        $("qr").hidden = true;
        $("pairing").hidden = true;
      }
      gate(status);
    }
  }
  turn += 1;
  const changes = await quiet("/api/whatsapp/changes");
  if (!changes || changes.version === state.version) return;
  state.version = changes.version;
  await loadChats();
  if (state.open) openChat(state.open, true);
}

if (root) {
  $("chats").addEventListener("click", (event) => {
    const row = event.target.closest("[data-jid]");
    if (row) openChat(row.dataset.jid);
  });
  let wait;
  $("find").addEventListener("input", (event) => {
    clearTimeout(wait);
    wait = setTimeout(() => {
      state.query = event.target.value.trim();
      reload();
    }, 180);
  });
  root.querySelectorAll("[data-wa-tab]").forEach((button) =>
    button.addEventListener("click", () => {
      state.tab = button.dataset.waTab;
      root.dataset.tab = state.tab;
      root.querySelectorAll("[data-wa-tab]").forEach((b) => b.classList.toggle("on", b === button));
      $("find").placeholder = { chats: "Buscar conversa", pessoas: "Buscar contato", grupos: "Buscar grupo", auto: "Buscar automação" }[state.tab];
      $("chats").replaceChildren(element("p", "hint", "Carregando…"));
      reload();
    }),
  );
  $("compose").addEventListener("submit", (event) => {
    event.preventDefault();
    send();
  });
  $("text").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send();
    }
  });
  $("text").addEventListener("input", (event) => {
    event.target.style.height = "";
    event.target.style.height = Math.min(event.target.scrollHeight, 160) + "px";
  });
  $("file").addEventListener("change", (event) => addFiles([...event.target.files]));
  $("text").addEventListener("paste", (event) => {
    const files = [...(event.clipboardData?.files || [])];
    if (!files.length) return;
    event.preventDefault();
    addFiles(files);
  });
  const chat = $("chat");
  chat.addEventListener("dragover", (event) => {
    if (!event.dataTransfer?.types.includes("Files")) return;
    event.preventDefault();
    chat.classList.add("dropping");
  });
  chat.addEventListener("dragleave", (event) => !chat.contains(event.relatedTarget) && chat.classList.remove("dropping"));
  chat.addEventListener("drop", (event) => {
    chat.classList.remove("dropping");
    if (!event.dataTransfer?.files.length) return;
    event.preventDefault();
    addFiles([...event.dataTransfer.files]);
  });
  $("mic").addEventListener("click", startRecording);
  $("rec-cancel").addEventListener("click", () => stopRecording(false));
  $("rec-send").addEventListener("click", () => stopRecording(true));
  $("zoom").addEventListener("click", () => $("zoom").close());
  $("connect").addEventListener("click", connect);
  $("back").addEventListener("click", () => {
    state.open = "";
    drawDraft(null);
    drawFiles([]);
    stopRecording(false);
    $("chat").hidden = true;
    $("empty").hidden = false;
    drawChats();
  });
  $("agents").addEventListener("click", toggleAgents);
  $("draft-send").addEventListener("click", sendDraft);
  $("draft-edit").addEventListener("click", editDraft);
  $("draft-ignore").addEventListener("click", ignoreDraft);
  // O aviso do celular abre direto na conversa (?conversa=).
  const wanted = new URLSearchParams(location.search).get("conversa");
  loadChats().then(() => {
    if (wanted && state.chats.some((c) => c.jid === wanted)) openChat(wanted);
    tick(true);
  });
  setInterval(tick, 2000);
}
