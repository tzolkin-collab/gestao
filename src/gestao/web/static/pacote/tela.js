// `gestao`: o que a tela de um pacote usa para falar com o gestão. Entra antes do html do
// pacote (services/package_page.py); do outro lado está js/package-page.js.
(() => {
  const waiting = new Map();
  const listeners = new Set();
  let last = 0;

  const ask = (op, parts) =>
    new Promise((resolve, reject) => {
      waiting.set(++last, { resolve, reject });
      parent.postMessage({ pedido: last, op, ...parts }, "*");
    });

  addEventListener("message", ({ source, data }) => {
    if (source !== parent || !data) return;
    if (data.tema) document.documentElement.dataset.theme = data.tema;
    if (data.mudou) for (const run of listeners) run();
    const one = waiting.get(data.pedido);
    if (!one) return;
    waiting.delete(data.pedido);
    if (data.erro) one.reject(new Error(data.erro));
    else one.resolve(data.resposta);
  });

  // A moldura não tem origem, então o navegador nega o localStorage. Este guarda por ela: o que
  // já havia chega depois do # do endereço, e cada mudança vai para a página em volta.
  let kept = new Map();
  try { kept = new Map(Object.entries(JSON.parse(decodeURIComponent(location.hash.slice(1)) || "{}"))); } catch { /* sem nada guardado */ }
  if (location.hash) location.replace("#"); // o endereço volta a ser da tela
  const shelf = (map, save) => ({
    getItem: (key) => map.get(String(key)) ?? null,
    setItem: (key, value) => { map.set(String(key), String(value)); save(); },
    removeItem: (key) => { map.delete(String(key)); save(); },
    clear: () => { map.clear(); save(); },
    key: (index) => [...map.keys()][index] ?? null,
    get length() { return map.size; },
  });
  const save = () => parent.postMessage({ guardar: Object.fromEntries(kept) }, "*");
  Object.defineProperty(window, "localStorage", { value: shelf(kept, save) });
  Object.defineProperty(window, "sessionStorage", { value: shelf(new Map(), () => {}) });

  // O clique aqui dentro não chega ao gestão: é ele que fecha a ficha e os menus abertos.
  addEventListener("pointerdown", () => parent.postMessage({ toque: true }, "*"));

  window.gestao = Object.freeze({
    listar: (lista, dados = {}) => ask("listar", { lista, dados }),
    criar: (lista, dados) => ask("criar", { lista, dados }),
    editar: (lista, registro, dados) => ask("editar", { lista, registro, dados }),
    chamar: (caminho, pedido = {}) => ask("chamar", { dados: { ...pedido, caminho } }),
    abrir: (lista, registro) => ask("abrir", { lista, registro }),
    avisar: (texto) => ask("avisar", { texto }),
    aoMudar: (run) => listeners.add(run),
  });
})();
