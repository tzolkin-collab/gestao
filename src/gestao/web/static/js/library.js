// Biblioteca: as abas, a busca e os filtros escondem linhas que já vieram na página. O estado das
// conversas se atualiza sozinho e as mudanças no código chegam depois, porque perguntar ao Git demora.
const page = document.querySelector("[data-library]");
const plain = (text) => text.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

if (page) {
  const one = (name) => page.querySelector(`[data-library-${name}]`);
  const rows = [...page.querySelectorAll("li[data-kind]")].map((li) => ({ li, text: plain(li.textContent) }));
  const STEP = 60;
  let kind = "";
  let limit = STEP;

  function paint() {
    const words = plain(one("search").value).split(/\s+/).filter(Boolean);
    const project = one("project").value;
    const state = one("state").value;
    let found = 0;
    for (const { li, text } of rows) {
      const fits =
        (!kind || li.dataset.kind === kind) &&
        (!project || li.dataset.project === project) &&
        (!state || (state === "git" ? "git" in li.dataset : li.dataset.state === state)) &&
        words.every((word) => text.includes(word));
      li.hidden = !fits || ++found > limit;
    }
    for (const day of page.querySelectorAll("[data-library-day]")) day.hidden = !day.querySelector("li:not([hidden])");
    one("empty").hidden = found > 0;
    one("more").hidden = found <= limit;
  }

  const restart = () => {
    limit = STEP;
    paint();
  };

  function open(next) {
    kind = next;
    for (const tab of page.querySelectorAll("[data-library-kind]")) tab.setAttribute("aria-selected", String(tab.dataset.libraryKind === kind));
    history.replaceState(null, "", kind ? `#${kind}` : location.pathname);
    restart();
  }

  page.addEventListener("click", ({ target }) => {
    const tab = target.closest("[data-library-kind]");
    if (tab) open(tab.dataset.libraryKind);
    if (target.closest("[data-library-more]")) {
      limit += STEP;
      paint();
    }
  });
  document.addEventListener("click", ({ target }) => {
    const menu = page.querySelector(".library-new[open]");
    if (menu && !menu.contains(target)) menu.open = false;
  });
  page.addEventListener("input", restart);
  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && !event.shiftKey && event.key.toLowerCase() === "f") {
      event.preventDefault();
      one("search").select();
    }
  });

  async function states() {
    const now = await fetch("/api/ai/sessions/status").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (!now) return;
    for (const { li } of rows) {
      if (!li.dataset.chat) continue;
      const ended = now.ended?.[li.dataset.chat]?.state;
      const [text, tone] = now.running?.[li.dataset.chat] ? ["Trabalhando", "green"] : ended === "done" ? ["Respondeu", "blue"] : ["error", "failed"].includes(ended) ? ["Falhou", "red"] : ["", ""];
      if (li.dataset.state === text) continue;
      li.dataset.state = text;
      const label = li.querySelector("[data-state-text]");
      label.textContent = text;
      label.dataset.tone = tone;
    }
    if (one("state").value) paint();
  }

  async function code() {
    const folders = await fetch("/api/ai/library/folders").then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
    for (const { li } of rows) {
      const { changed = 0, ahead = 0 } = folders[li.dataset.folder] ?? {};
      if (!changed && !ahead) continue;
      li.dataset.git = "";
      const parts = [changed && `${changed} sem commit`, ahead && `${ahead} para enviar`].filter(Boolean);
      const label = li.querySelector("[data-git]");
      label.textContent = parts.join(" · ");
      label.title = "Mudanças na pasta de trabalho desta conversa";
    }
    if (one("state").value === "git") paint();
  }

  const hash = location.hash.slice(1);
  open(page.querySelector(`[data-library-kind="${CSS.escape(hash)}"]`) ? hash : "");
  code();
  setInterval(() => document.hidden || states(), 5000);
}
