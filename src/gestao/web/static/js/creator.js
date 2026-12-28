// O cadastro de parceiro: criar em /marketplace/parceiro e mudar em Configurações.
import { api, toast } from "./core.js";

const form = document.querySelector("[data-creator]");
if (form) {
  const page = form.closest(".creator, section");
  const put = (name, text) => { const spot = page.querySelector(`[data-creator-${name}]`); if (spot) spot.textContent = text; };
  const links = () => [...form.querySelectorAll("[name=link]")];
  const more = form.querySelector("[data-creator-link]");
  const room = () => { more.hidden = links().length >= 5; };
  let photo = "";
  room();

  form.addEventListener("input", () => {
    const name = form.nome.value.trim();
    const user = form.usuario.value.trim().replace(/^@/, "").toLowerCase();
    put("name", name || `@${user || "seu-usuario"}`);
    put("user", name && user ? `@${user}` : "");
    put("bio", form.bio.value);
    for (const face of page.querySelectorAll("[data-creator-photo]")) if (!face.querySelector("img")) face.textContent = (name || user || "?")[0].toUpperCase();
  });

  more.addEventListener("click", () => {
    const extra = links()[0].cloneNode();
    extra.value = "";
    form.querySelector("[data-creator-links]").append(extra);
    extra.focus();
    room();
  });

  // A foto vira um quadrado pequeno aqui mesmo: o servidor recebe só o corte.
  form.querySelector("[data-creator-file]").addEventListener("change", async ({ target }) => {
    const [file] = target.files;
    target.value = "";
    if (!file) return;
    let image;
    try { image = await createImageBitmap(file); } catch { return toast("Esta imagem não abriu. Tente outra."); }
    const side = Math.min(image.width, image.height);
    const canvas = Object.assign(document.createElement("canvas"), { width: 384, height: 384 });
    const pen = canvas.getContext("2d");
    pen.fillStyle = "#fff"; // o JPEG não tem transparência
    pen.fillRect(0, 0, 384, 384);
    pen.drawImage(image, (image.width - side) / 2, (image.height - side) / 2, side, side, 0, 0, 384, 384);
    photo = canvas.toDataURL("image/jpeg", 0.88);
    for (const face of page.querySelectorAll("[data-creator-photo]")) face.replaceChildren(Object.assign(new Image(), { src: photo, alt: "" }));
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const send = form.querySelector("[type=submit]");
    const data = { nome: form.nome.value, usuario: form.usuario.value, bio: form.bio.value, links: links().map((l) => l.value), foto: photo, aceito: form.aceito?.checked ? form.aceito.value : "" };
    send.disabled = true;
    const saved = await api("PUT", "/api/packages/perfil", data).catch(() => null);
    send.disabled = false;
    if (!saved) return;
    photo = "";
    if (form.dataset.creatorDone) location.assign(form.dataset.creatorDone);
    else toast("Perfil salvo.");
  });
}
