const $ = (id) => document.getElementById(id);
const TEXT = {
  conectada: "Conectada ao app",
  pausada: "Pausada: os agentes não usam o navegador",
  recusada: "O app está pareado com outra extensão (na tela da IA, use “Esquecer extensão”)",
  "sem o app": "App da Gestão fechado ou em outra porta",
  iniciando: "Conectando…",
};

function list(target, items, empty, each) {
  target.replaceChildren();
  if (!items.length) {
    const li = document.createElement("li");
    li.innerHTML = `<small>${empty}</small>`;
    target.append(li);
  }
  for (const item of items) target.append(each(item));
}

async function paint() {
  const saved = await chrome.storage.local.get({ port: 8400, paused: false, allowed: [] });
  const state = await chrome.storage.session.get({ tabs: [], status: "iniciando", last: "" });
  const status = saved.paused ? "pausada" : state.status;
  $("dot").classList.toggle("on", status === "conectada");
  $("status").textContent = TEXT[status] ?? status;
  $("last").textContent = state.last ? `Última ação: ${state.last}` : "";
  $("pause").textContent = saved.paused ? "Retomar" : "Pausar";
  if (document.activeElement !== $("port")) $("port").value = saved.port;

  const tabs = [];
  for (const id of state.tabs) {
    try {
      tabs.push(await chrome.tabs.get(id));
    } catch {
      // fechada
    }
  }
  list($("tabs"), tabs, "Nenhuma. O agente abre as dele, ou compartilhe uma.", (tab) => {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = (tab.title || tab.url || "").slice(0, 38);
    const drop = document.createElement("button");
    drop.textContent = "tirar";
    drop.addEventListener("click", async () => {
      const now = await chrome.storage.session.get({ tabs: [] });
      await chrome.storage.session.set({ tabs: now.tabs.filter((id) => id !== tab.id) });
      chrome.tabs.ungroup(tab.id).catch(() => {});
    });
    li.append(name, drop);
    return li;
  });
  list($("sites"), saved.allowed, "Nenhum ainda. A extensão pergunta a cada site novo.", (host) => {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = host;
    const drop = document.createElement("button");
    drop.textContent = "remover";
    drop.addEventListener("click", async () => {
      const now = await chrome.storage.local.get({ allowed: [] });
      await chrome.storage.local.set({ allowed: now.allowed.filter((item) => item !== host) });
    });
    li.append(name, drop);
    return li;
  });
}

$("share").addEventListener("click", async () => {
  const reply = await chrome.runtime.sendMessage({ share: true });
  $("note").textContent = reply?.ok ? `Aba compartilhada. O agente pode usar ${reply.host} até você fechar o navegador.` : reply?.error || "Não deu para compartilhar esta aba.";
});

$("pause").addEventListener("click", async () => {
  const { paused } = await chrome.storage.local.get({ paused: false });
  await chrome.storage.local.set({ paused: !paused });
});

$("port").addEventListener("change", async () => {
  const port = Number($("port").value);
  if (port >= 1 && port <= 65535) await chrome.storage.local.set({ port });
});

chrome.storage.onChanged.addListener(paint);
chrome.runtime.sendMessage({ wake: true }).catch(() => {});
paint();
