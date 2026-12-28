// Vídeo dos quadros (painel_video). A moldura do quadro é isolada e não alcança a rede,
// nem a do próprio app. Quem abre a moldura (o wallpaper, o modo câmera) busca o arquivo e
// entrega à página, que o toca como blob. Só os vídeos guardados nas conversas passam.

const ADDRESS = /^\/api\/atom\/quadro\/video\/[0-9a-f]{8}\/[a-z0-9-]+$/;
const kept = new Map(); // endereço -> promessa do arquivo (os dois últimos)

addEventListener("message", async (event) => {
  const asked = event.data || {};
  if (asked.gestao !== "video" || !ADDRESS.test(asked.url || "") || !event.source) return;
  if (!kept.has(asked.url)) {
    kept.set(
      asked.url,
      fetch(asked.url)
        .then((response) => (response.ok ? response.blob() : null))
        .catch(() => null),
    );
    if (kept.size > 2) kept.delete(kept.keys().next().value);
  }
  const blob = await kept.get(asked.url);
  if (!blob) kept.delete(asked.url);
  event.source.postMessage({ gestao: "video", url: asked.url, blob }, "*");
});
