// A ponte entre a tela de um pacote (moldura isolada) e o gestão. A moldura só manda
// mensagens; quem decide se o pacote pode é o servidor (services/package_page.py).
import { api, toast } from "./core.js";
import { openPeek } from "./database.js";

const theme = () => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
const frame = document.querySelector("[data-package-page]");

if (frame && !frame.src) { // com endereço próprio (outro site) não há ponte
  const key = frame.dataset.packagePage;
  const say = (message) => frame.contentWindow.postMessage(message, "*");
  const asks = {
    abrir: ({ lista, registro }) => {
      if (![lista, registro].every((part) => /^[\w-]+$/.test(part))) throw new Error("Registro desconhecido.");
      return openPeek({ collection: lista, id: registro });
    },
    avisar: ({ texto }) => toast(String(texto).slice(0, 200)),
  };

  window.addEventListener("message", async ({ source, data }) => {
    if (source !== frame.contentWindow || !data) return;
    if (data.toque) return frame.click();
    if (data.guardar) { // o localStorage da tela, só neste aparelho
      const text = JSON.stringify(data.guardar);
      if (text.length > 500_000) return toast("Esta tela guardou coisa demais neste aparelho.");
      try { localStorage.setItem(`tela:${key}`, text); } catch { toast("Não há espaço para guardar neste aparelho."); }
      return;
    }
    if (!data.pedido) return;
    const { pedido, op, lista, registro, dados } = data;
    try {
      const said = Object.hasOwn(asks, op)
        ? await asks[op](data)
        : await api("POST", `/api/telas/${key}`, { op, lista, id: registro, dados });
      say({ pedido, resposta: ["abrir", "avisar"].includes(op) ? null : said });
    } catch (error) {
      say({ pedido, erro: error.message });
    }
  });

  document.addEventListener("records-changed", () => say({ mudou: true }));
  new MutationObserver(() => say({ tema: theme() })).observe(document.documentElement, { attributeFilter: ["data-theme"] });
  const kept = localStorage.getItem(`tela:${key}`);
  frame.src = `/pagina/${key}/tela?tema=${theme()}${kept ? `#${encodeURIComponent(kept)}` : ""}`;
}
