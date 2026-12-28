// Tzolkin Agentes: liga os agentes da Tzolkin Gestão a este navegador.
//
// A extensão pergunta ao app (127.0.0.1) se há um pedido, executa na aba e devolve o
// resultado. Não usa depuração nem automação do navegador: só as APIs comuns de extensão.
// Travas: só mexe em abas que o agente abriu ou que o usuário compartilhou; cada site
// precisa da aprovação do usuário; senhas, cartões e códigos ficam com o usuário.

import { act } from "./page.js";

const VERSION = chrome.runtime.getManifest().version;
const APPROVAL_SECONDS = 60;
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

class Refused extends Error {}

// -- o que fica guardado -------------------------------------------------------------
// local: porta do app, pausa e sites sempre liberados. session: some ao fechar o navegador.

async function settings() {
  const saved = await chrome.storage.local.get({ port: 8400, paused: false, allowed: [] });
  return saved;
}

async function session() {
  // owners: aba -> agentes que já agiram nela; groups: agente -> grupo de abas dele.
  return chrome.storage.session.get({ tabs: [], owners: {}, hosts: [], groups: {}, status: "iniciando", last: "" });
}

const AGENTS = {
  claude: { title: "Claude", color: "orange" },
  antigravity: { title: "Antigravity", color: "blue" },
};
const agentOf = (params) => (AGENTS[params?.agent] ? params.agent : "claude");

async function setStatus(status, last) {
  const patch = { status };
  if (last !== undefined) patch.last = last;
  await chrome.storage.session.set(patch);
  chrome.action.setBadgeBackgroundColor({ color: status === "conectada" ? "#2e9e5b" : "#9a9a9a" });
  chrome.action.setBadgeText({ text: status === "conectada" ? "on" : status === "pausada" ? "II" : "" });
}

// O navegador encerra a extensão se ela ficar parada; enquanto espera algo longo
// (a aprovação do usuário), uma chamada leve a mantém acordada.
async function awake(promise) {
  const timer = setInterval(() => chrome.runtime.getPlatformInfo(), 20000);
  try {
    return await promise;
  } finally {
    clearInterval(timer);
  }
}

// -- abas do agente ------------------------------------------------------------------

// Cada agente abre as abas no próprio grupo (Claude laranja, Antigravity azul). Uma aba
// pode ser usada pelos dois: aí os dois cursores aparecem nela.
async function adopt(tabId, agent, group = true) {
  const state = await session();
  const owners = { ...state.owners };
  const key = String(tabId);
  owners[key] = [...new Set([...(owners[key] || []), agent])];
  const tabs = state.tabs.includes(tabId) ? state.tabs : [...state.tabs, tabId];
  await chrome.storage.session.set({ tabs, owners });
  if (!group) return;
  try {
    let groupId = state.groups[agent] ?? null;
    try {
      if (groupId !== null) await chrome.tabGroups.get(groupId);
    } catch {
      groupId = null;
    }
    const id = await chrome.tabs.group(groupId === null ? { tabIds: [tabId] } : { tabIds: [tabId], groupId });
    if (groupId === null) {
      await chrome.tabGroups.update(id, AGENTS[agent]);
      await chrome.storage.session.set({ groups: { ...state.groups, [agent]: id } });
    }
  } catch {
    // Navegador sem grupos de abas: a aba segue sendo do agente, só sem o grupo.
  }
}

chrome.tabs.onRemoved.addListener(async (tabId) => {
  const state = await session();
  if (!state.tabs.includes(tabId)) return;
  const owners = { ...state.owners };
  delete owners[String(tabId)];
  await chrome.storage.session.set({ tabs: state.tabs.filter((id) => id !== tabId), owners });
});

async function agentTab(tabId, agent) {
  const state = await session();
  const id = Number(tabId);
  if (!state.tabs.includes(id)) {
    throw new Refused(
      state.tabs.length
        ? `A aba ${tabId} não é dos agentes. Abas disponíveis: ${state.tabs.join(", ")}.`
        : "Nenhuma aba dos agentes aberta. Abra uma com navegador_abrir.",
    );
  }
  let tab;
  try {
    tab = await chrome.tabs.get(id);
  } catch {
    throw new Refused(`A aba ${tabId} foi fechada.`);
  }
  // Agir na aba do outro agente vale: ela passa a ser dos dois (sem mudar de grupo).
  if (!(state.owners[String(id)] || []).includes(agent)) await adopt(id, agent, false);
  return tab;
}

function loaded(tabId, ms = 20000) {
  return new Promise((done) => {
    const finish = () => {
      chrome.tabs.onUpdated.removeListener(watch);
      clearTimeout(timer);
      done();
    };
    const watch = (id, change) => {
      if (id === tabId && change.status === "complete") finish();
    };
    const timer = setTimeout(finish, ms);
    chrome.tabs.onUpdated.addListener(watch);
    chrome.tabs.get(tabId).then((tab) => tab.status === "complete" && finish(), finish);
  });
}

// -- aprovação por site --------------------------------------------------------------

function hostOf(url) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    throw new Refused(`Endereço inválido: ${url}`);
  }
  if (!["http:", "https:"].includes(parsed.protocol)) {
    throw new Refused("O agente só usa páginas http e https (não páginas internas do navegador nem arquivos).");
  }
  return parsed.host.toLowerCase();
}

const asking = new Map(); // site -> promessa da resposta (um pedido por site de cada vez)
const answers = new Map(); // id da janela de aprovação -> função que recebe a escolha

async function approved(url, action) {
  const host = hostOf(url);
  const [saved, state] = await Promise.all([settings(), session()]);
  if (saved.allowed.includes(host) || state.hosts.includes(host)) return host;
  if (!asking.has(host)) asking.set(host, ask(host, action).finally(() => asking.delete(host)));
  const choice = await awake(asking.get(host));
  if (choice === "always") {
    const now = await settings();
    if (!now.allowed.includes(host)) await chrome.storage.local.set({ allowed: [...now.allowed, host].sort() });
  } else if (choice === "once") {
    const now = await session();
    if (!now.hosts.includes(host)) await chrome.storage.session.set({ hosts: [...now.hosts, host] });
  } else {
    throw new Refused(
      choice === "timeout"
        ? `O usuário não respondeu ao pedido de acesso a ${host}. Avise-o e tente de novo quando ele estiver olhando.`
        : `O usuário negou o acesso a ${host}. Não tente de novo sem ele pedir.`,
    );
  }
  return host;
}

async function ask(host, action) {
  const id = crypto.randomUUID();
  const page = `approve.html?id=${id}&host=${encodeURIComponent(host)}&action=${encodeURIComponent(action)}`;
  const win = await chrome.windows.create({ url: chrome.runtime.getURL(page), type: "popup", width: 440, height: 330, focused: true });
  return new Promise((done) => {
    const finish = (choice) => {
      if (!answers.delete(id)) return;
      clearTimeout(timer);
      chrome.windows.onRemoved.removeListener(closed);
      chrome.windows.remove(win.id).catch(() => {});
      done(choice);
    };
    const closed = (windowId) => windowId === win.id && finish("deny");
    const timer = setTimeout(() => finish("timeout"), APPROVAL_SECONDS * 1000);
    answers.set(id, finish);
    chrome.windows.onRemoved.addListener(closed);
  });
}

// -- ações ---------------------------------------------------------------------------

// Uma injeção só por ação (cursor, ação, espera e leitura juntos). Se a ação trocou de
// página, o script antigo morre com ela: espera a nova carregar e lê os elementos dela.
async function inPage(tab, spec) {
  await approved(tab.url, "usar");
  let result;
  try {
    const [frame] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: act, args: [spec] });
    result = frame?.result;
  } catch (error) {
    const gone = /removed|closed|navigat|No frame|back\/forward/i.test(error.message);
    if (!gone) throw new Refused(`O navegador não deixa extensões agirem nesta página (${error.message}).`);
  }
  if (result?.erro) throw new Refused(result.erro);
  const now = await chrome.tabs.get(tab.id);
  if (result === undefined || result === null || now.status !== "complete") {
    await loaded(tab.id, 15000);
    const fresh = await chrome.tabs.get(tab.id);
    await approved(fresh.url, "usar");
    const [frame] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: act,
      args: [{ agent: spec.agent, kind: "elements", limit: 80 }],
    });
    return { feito: result?.feito || "Feito; a página trocou.", ...(frame?.result ?? {}) };
  }
  return result;
}

async function describe(tabId) {
  const tab = await chrome.tabs.get(tabId);
  return { aba: tab.id, url: tab.url, titulo: tab.title };
}

const AGENT_NAMES = { claude: "Claude Code", antigravity: "Antigravity" };

const actions = {
  async tabs(params) {
    const me = agentOf(params);
    const state = await session();
    const tabs = [];
    for (const id of state.tabs) {
      try {
        const tab = await chrome.tabs.get(id);
        const owners = state.owners[String(id)] || [];
        const dono = owners.length ? owners.map((a) => (a === me ? "você" : AGENT_NAMES[a] || a)).join(" e ") : "compartilhada pelo usuário";
        tabs.push({ aba: tab.id, url: tab.url, titulo: tab.title, ativa: tab.active, dono });
      } catch {
        // fechada
      }
    }
    return { abas: tabs };
  },

  async open(params) {
    const agent = agentOf(params);
    const target = /^[a-z]+:\/\//i.test(String(params.url)) ? String(params.url) : `https://${params.url}`;
    await approved(target, "abrir");
    const tab = await chrome.tabs.create({ url: target, active: true });
    await adopt(tab.id, agent);
    await loaded(tab.id);
    const page = await inPage(await chrome.tabs.get(tab.id), { agent, thought: params.thought, kind: "elements", limit: 80 });
    return { ...(await describe(tab.id)), ...page };
  },

  async navigate(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    const target = /^[a-z]+:\/\//i.test(String(params.url)) ? String(params.url) : `https://${params.url}`;
    await approved(target, "abrir");
    await chrome.tabs.update(tab.id, { url: target });
    await sleep(150);
    await loaded(tab.id);
    const page = await inPage(await chrome.tabs.get(tab.id), { agent, thought: params.thought, kind: "elements", limit: 80 });
    return { ...(await describe(tab.id)), ...page };
  },

  async read(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    const elementos = params.mode === "elementos";
    const limit = elementos ? Math.min(Number(params.limit) || 150, 400) : Math.min(Number(params.limit) || 12000, 60000);
    return { aba: tab.id, ...(await inPage(tab, { agent, thought: params.thought, kind: elementos ? "elements" : "text", limit })) };
  },

  async click(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    const spec = { agent, thought: params.thought, kind: "click", ref: Number(params.ref) || 0, target: params.target || "" };
    return { aba: tab.id, ...(await inPage(tab, spec)) };
  },

  async type(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    const spec = { agent, thought: params.thought, kind: "type", ref: Number(params.ref) || 0, target: params.target || "", text: String(params.text ?? ""), submit: Boolean(params.submit) };
    return { aba: tab.id, ...(await inPage(tab, spec)) };
  },

  async key(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    return { aba: tab.id, ...(await inPage(tab, { agent, thought: params.thought, kind: "key", key: String(params.key) })) };
  },

  async scroll(params) {
    const agent = agentOf(params);
    const tab = await agentTab(params.tab, agent);
    return { aba: tab.id, ...(await inPage(tab, { agent, thought: params.thought, kind: "scroll", direction: String(params.direction || "baixo") })) };
  },

  async screenshot(params) {
    const tab = await agentTab(params.tab, agentOf(params));
    await approved(tab.url, "ver");
    await chrome.tabs.update(tab.id, { active: true });
    await sleep(250);
    try {
      const image = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "png" });
      return { ...(await describe(tab.id)), image };
    } catch (error) {
      throw new Refused(`Não consegui capturar a aba (${error.message}). A janela precisa estar aberta, não minimizada.`);
    }
  },

  async close(params) {
    const tab = await agentTab(params.tab, agentOf(params));
    await chrome.tabs.remove(tab.id);
    return { feito: `Aba ${tab.id} fechada.` };
  },
};

async function run(command) {
  const action = actions[command.action];
  if (!action) throw new Refused(`Ação desconhecida: ${command.action}`);
  if ((await settings()).paused) throw new Refused("O usuário pausou o acesso dos agentes ao navegador.");
  return action(command.params || {});
}

// -- conversa com o app --------------------------------------------------------------

async function post(port, path, body) {
  return fetch(`http://127.0.0.1:${port}/api/browser/${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function answer(port, command) {
  let reply;
  try {
    reply = { id: command.id, ok: true, data: await run(command) };
  } catch (error) {
    reply = { id: command.id, ok: false, data: error instanceof Refused ? error.message : `Falha na extensão: ${error.message}` };
  }
  await setStatus("conectada", `${command.action}: ${reply.ok ? "feito" : reply.data}`.slice(0, 160));
  await post(port, "result", reply).catch(() => {});
}

let looping = false;

async function loop() {
  if (looping) return;
  looping = true;
  try {
    for (;;) {
      const { port, paused } = await settings();
      if (paused) {
        await setStatus("pausada");
        return;
      }
      let response;
      try {
        response = await post(port, "poll", { version: VERSION });
      } catch {
        await setStatus("sem o app");
        await sleep(4000);
        continue;
      }
      if (response.status === 403) {
        await setStatus("recusada");
        await sleep(10000);
        continue;
      }
      if (!response.ok) {
        await setStatus("sem o app");
        await sleep(4000);
        continue;
      }
      await setStatus("conectada");
      const { command } = await response.json();
      // O pedido roda sem segurar a fila: enquanto um espera aprovação, outros andam.
      if (command) answer(port, command);
    }
  } finally {
    looping = false;
  }
}

// -- mensagens do popup e da janela de aprovação -------------------------------------

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (message.approval) {
    answers.get(message.approval)?.(["always", "once"].includes(message.choice) ? message.choice : "deny");
    return false;
  }
  if (message.share) {
    (async () => {
      const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
      try {
        const host = hostOf(tab?.url ?? "");
        const state = await session();
        if (!state.hosts.includes(host)) await chrome.storage.session.set({ hosts: [...state.hosts, host] });
        await adopt(tab.id, "claude", false);
        // Compartilhada pelo usuário: vale para os dois agentes.
        const now = await session();
        await chrome.storage.session.set({ owners: { ...now.owners, [String(tab.id)]: [] } });
        respond({ ok: true, host });
      } catch (error) {
        respond({ ok: false, error: error.message });
      }
    })();
    return true;
  }
  if (message.wake) loop();
  return false;
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && (changes.paused || changes.port)) loop();
});

chrome.alarms.create("acordar", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => loop());
chrome.runtime.onStartup.addListener(() => loop());
chrome.runtime.onInstalled.addListener(() => loop());
loop();
