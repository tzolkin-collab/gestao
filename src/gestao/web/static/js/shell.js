// Casca do app: tema claro/escuro e menu lateral no celular.

import { api, element } from "./core.js";

document.addEventListener("click", (event) => {
  const on = (selector) => event.target.closest(selector);

  if (on("[data-theme-toggle]")) {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    return localStorage.setItem("theme", root.dataset.theme);
  }

  // Celular: a folha de busca e filtros de uma lista. A lupa já abre com o cursor na busca.
  const sheet = on("[data-sheet-open]");
  if (sheet) {
    document.body.classList.add("sheet-open");
    if (sheet.dataset.sheetOpen === "search") document.querySelector("[data-sheet] input[type=search]")?.focus();
    return;
  }
  if (on("[data-sheet-close]")) return document.body.classList.remove("sheet-open");

  // Celular: a aba tocada acende na hora e o marcador desliza até ela enquanto a
  // página nova carrega (small.css), em vez de esperar a página chegar.
  const tab = on(".dock-pill a");
  if (tab && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    tab.parentElement.querySelector("[aria-current]")?.removeAttribute("aria-current");
    tab.setAttribute("aria-current", "page");
  }

  if (on("[data-sidebar-open]")) document.body.classList.add("sidebar-open");
  else if (on("[data-sidebar-close]")) document.body.classList.remove("sidebar-open");
  // Celular: escolher uma sessão ou uma nota (ou abrir uma nova) no menu fecha a gaveta, como um
  // link faz ao trocar de página (a sessão abre na mesma página, sem recarregar).
  else if (on(".sidebar :is([data-chat-open], [data-chat-new], [data-chat-new-in], [data-note-link], [data-note-new])")) document.body.classList.remove("sidebar-open");
});

// Filtros: o formulário envia sozinho quando uma opção muda.
document.addEventListener("change", (event) => {
  const form = event.target.closest?.("form[data-autosubmit]");
  if (!form) return;
  // Trocar o projeto zera o subprojeto: o de antes era de outro projeto.
  const clears = event.target.dataset?.clears;
  if (clears && form.elements[clears]) form.elements[clears].value = "";
  form.requestSubmit();
});

// Links para fora (Drive, Google) abrem no navegador do sistema; a janela do app fica onde está.
document.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[data-external]");
  if (!link) return;
  event.preventDefault();
  api("POST", "/api/open", { url: link.href }).catch(() => {});
});

// Avisos do app (cota perto do fim, Google desconectado): uma faixa sob a barra do topo.
// Dispensar vale para aquele aviso nesta sessão da janela; um aviso novo volta a aparecer.
// O aviso de um fato (keep: dado de contato encontrado) fica dispensado de vez.
const noticeStore = (n) => (n.keep ? localStorage : sessionStorage);
const noticeBox = document.querySelector("[data-notices]");
let noticesOpen = false;
async function drawNotices() {
  if (!noticeBox) return;
  const list = await api("GET", "/api/avisos").catch(() => null);
  if (!list) return;
  // O mais grave primeiro, depois a novidade (dado achado), depois o aviso que se repete.
  // Com mais de um, só o primeiro ocupa a tela; os outros abrem no "+N".
  const rank = { stop: 0, info: 1 };
  const shown = list
    .filter((n) => noticeStore(n).getItem(`aviso:${n.key}`) !== "1")
    .sort((a, b) => (rank[a.level] ?? 2) - (rank[b.level] ?? 2));
  const visible = noticesOpen ? shown : shown.slice(0, 1);
  noticeBox.replaceChildren(
    ...visible.map((notice, index) => {
      const row = element("div", `notice notice-${notice.level}`);
      row.append(element("span", "notice-text", notice.text));
      if (notice.href) {
        const link = element("a", "notice-action", notice.action || "Abrir");
        link.href = notice.href;
        row.append(link);
      }
      if (index === 0 && shown.length > 1) {
        const more = element("button", "notice-more", noticesOpen ? "Mostrar menos" : `+${shown.length - 1}`);
        more.type = "button";
        more.title = noticesOpen ? "Mostrar só o primeiro aviso" : "Ver os outros avisos";
        more.addEventListener("click", () => {
          noticesOpen = !noticesOpen;
          drawNotices();
        });
        row.append(more);
      }
      const close = element("button", "notice-close", "Dispensar");
      close.type = "button";
      close.addEventListener("click", () => {
        noticeStore(notice).setItem(`aviso:${notice.key}`, "1");
        drawNotices();
      });
      row.append(close);
      return row;
    }),
  );
  noticeBox.hidden = shown.length === 0;
}
drawNotices();
setInterval(drawNotices, 60_000);

// Foto de contato ou logo que não abriu: um círculo neutro no lugar do ícone de imagem
// quebrada. O erro não sobe na página, por isso a captura; as que falharam antes deste
// módulo são conferidas uma vez.
const brokenGlyph = (img) => {
  if (!img.matches?.("img.glyph:not(.broken)")) return;
  img.classList.add("broken");
  img.src = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
};
document.addEventListener("error", (event) => brokenGlyph(event.target), true);
document.querySelectorAll("img.glyph").forEach((img) => img.complete && !img.naturalWidth && img.getAttribute("src") && brokenGlyph(img));

// Celular: a caixa da conversa cresce ao ganhar o foco, e o botão tocado (anexar,
// microfone, enviar) saía de baixo do dedo antes do clique, que caía em outro. Com ela
// recolhida, tocar num botão não leva o foco.
document.addEventListener("mousedown", (event) => {
  const composer = event.target.closest?.("button") && event.target.closest(".composer");
  if (composer && !composer.contains(document.activeElement)) event.preventDefault();
});
