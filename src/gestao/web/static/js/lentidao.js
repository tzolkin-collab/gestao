// Registro de lentidão das telas (services/slowness.py): cada vez que um trecho de
// JavaScript segura a tela por 200 ms ou mais, ou um clique ou tecla demora isso para
// responder, a janela anota a página e o que foi. Vai em lote a cada 5 s, sem pesar.
(() => {
  if (!("PerformanceObserver" in window)) return;
  const MIN = 200;
  const queue = [];
  const page = () => location.pathname + (location.search.length < 60 ? location.search : "");
  const describe = (el) => {
    if (!el || !el.tagName) return "";
    const data = [...(el.attributes || [])].find((a) => a.name.startsWith("data-"));
    const label = (el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 40);
    return [el.tagName.toLowerCase(), data ? `[${data.name}]` : "", label ? `"${label}"` : ""].join(" ").trim();
  };
  const watch = (type, handle, extra = {}) => {
    try {
      new PerformanceObserver((list) => list.getEntries().forEach(handle)).observe({ type, buffered: true, ...extra });
    } catch {
      // o navegador não mede este tipo
    }
  };
  watch("longtask", (entry) => {
    if (entry.duration >= MIN) queue.push({ pagina: page(), ms: Math.round(entry.duration), oque: "tarefa longa" });
  });
  watch(
    "event",
    (entry) => {
      if (entry.duration >= MIN) queue.push({ pagina: page(), ms: Math.round(entry.duration), oque: `${entry.name} em ${describe(entry.target)}` });
    },
    { durationThreshold: MIN },
  );
  setInterval(() => {
    if (!queue.length) return;
    const itens = queue.splice(0, 50);
    fetch("/api/sistema/lentidao", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ itens }),
      keepalive: true,
    }).catch(() => {});
  }, 5000);
})();
