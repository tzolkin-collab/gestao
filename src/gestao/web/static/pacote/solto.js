// O `gestao` de um app exportado: um arquivo só, sem servidor. Começa com os exemplos do pacote
// e guarda o que a pessoa mudar no navegador dela. Depende de `memory` (exemplo.js) e do JSON
// em #gestao-dados, que vêm antes no mesmo arquivo.
(() => {
  const root = document.documentElement;
  if (!root.dataset.theme) root.dataset.theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  const { chave, listas } = JSON.parse(document.getElementById("gestao-dados").textContent);
  const shelf = `gestao:${chave}`;
  const kept = () => { try { return JSON.parse(localStorage.getItem(shelf)); } catch { return null; } };
  const keep = () => { try { localStorage.setItem(shelf, JSON.stringify(Object.fromEntries(Object.entries(listas).map(([k, l]) => [k, l.registros])))); } catch { /* sem lugar para guardar: vale só nesta visita */ } };
  const before = kept();
  for (const [name, list] of Object.entries(listas)) if (Array.isArray(before?.[name])) list.registros = before[name];

  const listeners = new Set();
  const answer = memory(listas, () => setTimeout(() => { keep(); for (const run of listeners) run(); }));
  const ask = async (data) => structuredClone(answer(data));
  const say = (text) => {
    const note = Object.assign(document.createElement("div"), { textContent: String(text).slice(0, 200) });
    note.setAttribute("role", "status");
    note.style.cssText = "position:fixed;left:50%;bottom:24px;z-index:99;max-width:90vw;padding:10px 16px;border-radius:8px;background:var(--text);color:var(--bg);transform:translateX(-50%)";
    document.body.append(note);
    setTimeout(() => note.remove(), 3500);
  };
  window.gestao = Object.freeze({
    listar: (lista, dados = {}) => ask({ op: "listar", lista, dados }),
    criar: (lista, dados) => ask({ op: "criar", lista, dados }),
    editar: (lista, registro, dados) => ask({ op: "editar", lista, registro, dados }),
    chamar: async () => { throw new Error("Este app só fala com a internet dentro do gestão."); },
    abrir: async () => say("A ficha do registro só abre dentro do gestão."),
    avisar: async (texto) => say(texto),
    aoMudar: (run) => listeners.add(run),
  });

  addEventListener("DOMContentLoaded", () => { // o aviso vem depois da tela, no fim do arquivo
    const note = document.querySelector("[data-exemplos]");
    note.hidden = Boolean(before) || !Object.values(listas).some((l) => l.registros.length);
    note.querySelector("button").addEventListener("click", () => {
      for (const list of Object.values(listas)) list.registros = [];
      keep();
      location.reload();
    });
  });
})();
