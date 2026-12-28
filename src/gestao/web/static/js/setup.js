// Configurar (setup.html): guarda as chaves, gera o comando do servidor e espera o app religar.
import { api, toast } from "./core.js";

/** O app da área de trabalho religa o servidor ao ver a chave nova: espera ele voltar. */
async function whenBack() {
  await new Promise((done) => setTimeout(done, 2500));
  for (let i = 0; i < 40; i++) {
    try {
      if ((await fetch("/api/version")).ok) return location.reload();
    } catch {
      /* ainda religando */
    }
    await new Promise((done) => setTimeout(done, 700));
  }
  toast("O app demorou a voltar. Feche e abra o gestão.");
}

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-setup-form], [data-setup-server]");
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector("[type=submit]");
  const body = Object.fromEntries(new FormData(form));
  button.disabled = true;
  try {
    if (form.matches("[data-setup-server]")) {
      const { command } = await api("POST", "/api/setup/nuvem/comando", body);
      const box = document.querySelector("[data-setup-command]");
      box.querySelector("code").textContent = command;
      box.querySelector("[data-copy-text]").dataset.copyText = command;
      box.hidden = false;
      const next = document.querySelector("[name=endereco]");
      if (!next.value) next.value = `https://${body.dominio.trim().replace(/^https:\/\//, "")}`;
    } else {
      const said = await api("POST", form.getAttribute("action"), body);
      for (const input of form.querySelectorAll("[type=password]")) input.value = "";
      toast(said.message);
      if (said.restarts) await whenBack();
    }
  } catch (error) {
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
  }
  button.disabled = false;
});

const wanted = document.getElementById(location.hash.slice(1));
if (wanted?.classList.contains("setup-part")) wanted.open = true;
