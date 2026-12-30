// Os apps YouTube e Instagram: formulários, chave das regras, envio do vídeo e aprovação.
// Os botões simples usam data-run (database.js).
import { api, ask, element, toast } from "./core.js";
import { refresh } from "./database.js";

/** Manda o arquivo com o andamento no botão: um vídeo grande leva minutos. */
async function sendCover(address, file) {
  const answer = await fetch(`${address}/capa`, { method: "PUT", body: file });
  if (answer.ok) return;
  const said = await answer.json().catch(() => ({}));
  const why = typeof said.detail === "string" ? said.detail : "Não consegui trocar a capa.";
  toast(why);
  throw new Error(why);
}

function upload(file, tell) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", `/api/redes/youtube/arquivo?nome=${encodeURIComponent(file.name)}`);
    request.upload.addEventListener("progress", ({ loaded, total }) => tell(`Enviando ${Math.floor((loaded * 100) / total)}%`));
    request.addEventListener("load", () => {
      let said = {};
      try { said = JSON.parse(request.responseText); } catch { /* sem texto */ }
      if (request.status < 300) return resolve(said.media);
      const why = typeof said.detail === "string" ? said.detail : "Não consegui receber o arquivo.";
      toast(why);
      reject(new Error(why));
    });
    request.addEventListener("error", () => { toast("O envio parou. Tente de novo."); reject(new Error("rede")); });
    request.send(file);
  });
}

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-social]");
  if (!form) return;
  event.preventDefault();
  const button = event.submitter || form.querySelector("button[type=submit]");
  const label = button.textContent;
  const body = Object.fromEntries([...new FormData(form)].filter(([, value]) => typeof value === "string"));
  for (const box of form.querySelectorAll("input[type=checkbox]")) body[box.name] = box.checked;
  if (button.name) body[button.name] = true;
  // Editar vídeo e responder mudam algo que os outros veem: um toque só por vez.
  button.disabled = true;
  try {
    const file = form.elements.file?.files[0];
    if (file) body.media = await upload(file, (text) => { button.textContent = text; });
    const cover = form.elements.cover?.files[0];
    if (cover) await sendCover(form.dataset.social, cover);
    const said = await api("POST", form.dataset.social, body);
    toast(said.message);
    if (said.go) {
      location.href = said.go;
      return;
    }
    form.closest("dialog")?.close();
    for (const open of document.querySelectorAll("[data-acc][open]")) open.removeAttribute("data-busy");
    await refresh();
  } catch (error) {
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
});

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-social-try]");
  if (!form) return;
  event.preventDefault();
  const said = await api("POST", form.dataset.socialTry, { text: form.elements.text.value }).catch(() => null);
  if (!said) return;
  const out = form.querySelector("output");
  out.replaceChildren(element("p", "", said.message), ...said.steps.map((step) => {
    const row = element("div");
    row.append(element("span", "", step.label), element("q", "", step.text));
    return row;
  }));
  out.hidden = false;
  document.querySelectorAll(".auto").forEach((rule) => rule.classList.toggle("is-hit", rule.id === `regra-${said.rule}`));
});

// Só preenche o formulário: nada é guardado até a pessoa tocar em Guardar.
function useSample() {
  const box = document.querySelector(".social-new");
  box.open = true;
  const form = box.querySelector("form");
  for (const text of document.querySelectorAll("[data-sample]")) form.elements[text.dataset.sample].value = text.textContent;
  const follow = form.elements.ask_follow;
  if (follow && form.elements.link_text.value) {
    follow.checked = true;
    follow.dispatchEvent(new Event("change", { bubbles: true }));
  }
  form.elements.words.focus({ preventScroll: true });
  box.scrollIntoView({ block: "start", behavior: "smooth" });
}
// "Criar a primeira automação", no Resumo, chega aqui com o exemplo já no formulário.
if (location.hash === "#exemplo" && document.querySelector("[data-social-sample]")) {
  history.replaceState(null, "", location.pathname + location.search);
  setTimeout(useSample, 0);
}

// Com as automações à vista, os números andam sozinhos. Só esse pedaço da tela é trocado, e
// nunca enquanto a pessoa edita, escolhe ou testa.
setInterval(async () => {
  const live = document.querySelector("[data-live]");
  const busy = () => document.hidden || live.contains(document.activeElement) || live.querySelector("details[open], output:not([hidden])");
  if (!live || busy()) return;
  const page = await fetch(location.href).then((r) => (r.ok ? r.text() : "")).catch(() => "");
  const next = page && new DOMParser().parseFromString(page, "text/html").querySelector("[data-live]");
  if (next && live.isConnected && !busy()) {
    live.replaceWith(next);
    start();
  }
}, 30_000);

document.addEventListener("change", async ({ target }) => {
  if (target.matches("[data-social-mode]")) {
    const said = await api("POST", target.dataset.socialMode, { auto: Boolean(target.value) }).catch(() => null);
    if (said) toast(said.message);
    return refresh();
  }
  if (target.matches("[data-social-follow]")) return follow(target);
  if (!target.matches("[data-social-switch]")) return;
  target.disabled = true;
  try {
    const said = await api("POST", target.dataset.socialSwitch, { on: target.checked });
    toast(said.message);
    await refresh();
  } catch {
    target.checked = !target.checked;
  } finally {
    target.disabled = false;
  }
});

const follow = (box) => { box.closest("form").querySelector(".social-follow").hidden = !box.checked; };
const start = () => document.querySelectorAll("[data-social-follow]").forEach(follow);
start();
document.addEventListener("records-changed", start);

document.addEventListener("click", async ({ target }) => {
  const approve = target.closest("[data-social-approve]");
  if (approve) {
    const { what, when } = approve.dataset;
    if (!(await ask(`Publicar ${what} ${when === "agora" ? "agora" : `em ${when}`}?`, { ok: "Publicar" }))) return;
    approve.disabled = true;
    const said = await api("POST", approve.dataset.socialApprove).catch(() => null);
    if (said) toast(said.message);
    return refresh();
  }
  const all = target.closest("[data-social-all]");
  if (all) {
    // Vai o que está escrito na tela, inclusive o que a pessoa acabou de mudar.
    const items = [...document.querySelectorAll("form[data-ready]")].map((form) => ({ ...Object.fromEntries(new FormData(form)), id: Number(form.dataset.ready) }));
    if (!(await ask(`Enviar ${items.length} respostas agora?`, { ok: "Enviar" }))) return;
    all.disabled = true;
    const said = await api("POST", all.dataset.socialAll, { items }).catch(() => null);
    all.disabled = false;
    if (!said) return;
    toast(said.message);
    for (const open of document.querySelectorAll("[data-acc][open]")) open.removeAttribute("data-busy");
    return refresh();
  }
  const decide = target.closest("[data-decide]");
  if (decide) {
    const both = decide.parentElement.querySelectorAll("button");
    both.forEach((button) => { button.disabled = true; });
    const said = await api("POST", `/api/acoes/pedidos/${decide.dataset.decide}`, { yes: "yes" in decide.dataset }).catch(() => null);
    if (said) toast(said.message);
    both.forEach((button) => { button.disabled = false; });
    return refresh();
  }
  const edit = target.closest("[data-social-edit]");
  if (edit) {
    edit.disabled = true;
    const address = edit.dataset.socialEdit;
    const now = await api("GET", address).catch(() => null);
    edit.disabled = false;
    const dialog = document.querySelector("[data-social-video]");
    if (!now || !dialog) return;
    const form = dialog.querySelector("form");
    form.reset();
    form.dataset.social = address;
    for (const name of ["title", "text", "privacy"]) form.elements[name].value = now[name];
    dialog.showModal();
  }
  if (target.closest("[data-social-token]")) document.querySelector("[data-social-tokens]")?.showModal();
  if (target.closest("[data-social-sample]")) useSample();
  const step = target.closest("[data-flow]");
  if (step) {
    // O passo leva ao campo que o muda.
    const box = step.closest(".auto").querySelector("[data-rule-edit]");
    box.open = true;
    const field = box.querySelector("form").elements[step.dataset.flow];
    field.focus({ preventScroll: true });
    field.scrollIntoView({ block: "center", behavior: "smooth" });
  }
  if (target.closest("[data-social-close]")) target.closest("dialog").close();
});
