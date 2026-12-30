// Integrações: a chave do Gemini (testada no servidor antes de ser guardada) e a
// ligação com a Alexa. O campo é limpo na hora, para o segredo não ficar na tela.
import { api, toast } from "./core.js";

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-gemini-form]");
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector("button[type=submit]");
  const input = form.elements.key;
  const key = input.value.trim();
  if (key.length < 10) return toast("Cole a chave inteira.");
  button.disabled = true;
  button.textContent = "Testando…";
  try {
    const result = await api("POST", "/api/integrations/gemini/key", { key, paid: form.elements.paid.checked });
    input.value = "";
    toast(result.message);
    setTimeout(() => location.reload(), 900);
  } catch (error) {
    // Erro do servidor já virou aviso no api(); sem resposta nenhuma, avisa aqui.
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
    button.disabled = false;
    button.textContent = "Testar e salvar";
  }
});

// Se o chat da nuvem (o do celular com o PC desligado) já tem a chave. A pergunta
// vai à nuvem, então a página não espera por ela.
let cloudSaid = null; // a última resposta, para a tela redesenhada não voltar ao "conferindo"

function paintCloud() {
  const line = document.querySelector("[data-gemini-cloud]");
  if (!line || !cloudSaid) return;
  line.textContent = cloudSaid.ready
    ? `Nuvem: pronta, chave terminada em ${cloudSaid.ending} com ${cloudSaid.model}.`
    : `Nuvem: ${cloudSaid.reason || "sem resposta."}`;
  line.classList.toggle("warn", !cloudSaid.ready);
}

async function showCloud() {
  if (!document.querySelector("[data-gemini-cloud]")) return;
  paintCloud();
  try {
    cloudSaid = await (await fetch("/api/integrations/gemini/cloud")).json();
  } catch {
    cloudSaid = { ready: false, reason: "sem resposta agora." };
  }
  paintCloud();
}

// -- Ligar o PC pela Alexa (integrations/wake.py) --------------------------------
document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-wake-form]");
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector("button[type=submit]");
  const { token, trigger } = form.elements;
  button.disabled = true;
  try {
    const result = await api("POST", "/api/integrations/wake/key", { token: token.value.trim(), trigger: trigger.value.trim() });
    token.value = "";
    form.closest("details").open = false;
    toast(result.message);
    await showWake();
  } catch (error) {
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
  } finally {
    button.disabled = false;
  }
});

/** O engano comum: colar o Skill ID, que também tem cara de código, no lugar do Client Id. */
function skillMistake(id) {
  if (id.startsWith("amzn1.application-oa2-client.")) return "";
  return /^(amzn1\.ask\.skill\.)?[0-9a-f]{8}-[0-9a-f]{4}-/i.test(id)
    ? "Este é o Skill ID. Aqui vai o Alexa Client Id, que fica em Permissions, no fim da página."
    : "Este não parece o Alexa Client Id. Ele começa com amzn1.application-oa2-client e fica em Permissions.";
}

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-skill-form]");
  if (!form) return;
  event.preventDefault();
  const wrong = form.querySelector("[data-skill-error]");
  wrong.textContent = skillMistake(form.elements.client_id.value.trim());
  wrong.hidden = !wrong.textContent;
  if (!wrong.hidden) return form.elements.client_id.focus();
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const result = await api("POST", "/api/integrations/wake/skill", Object.fromEntries(new FormData(form)));
    form.elements.client_secret.value = "";
    const box = form.parentElement.querySelector("[data-skill-code]");
    box.querySelector("[data-copy-text]").dataset.copyText = result.code;
    box.hidden = false;
    box.scrollIntoView({ block: "nearest" });
    toast(result.message);
    await showWake();
  } catch (error) {
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
  } finally {
    button.disabled = false;
  }
});

let wakeSaid = null;

/** Pergunta à nuvem e à placa de rede; a página não espera por isso. */
async function showWake() {
  if (!document.querySelector("[data-wake]")) return;
  paintWake();
  let info = { ready: false, reason: "O app não respondeu." };
  try {
    const response = await fetch("/api/integrations/wake/status");
    info = response.ok ? await response.json() : { ...info, reason: (await response.json()).detail };
  } catch {
    /* fica o motivo de cima */
  }
  wakeSaid = info;
  paintWake();
}

function paintWake() {
  // A linha é procurada na hora: a página pode ter sido redesenhada durante a pergunta.
  const wakeRow = document.querySelector("[data-wake]");
  if (!wakeRow || !wakeSaid) return;
  const info = wakeSaid;
  const find = (name) => wakeRow.querySelector(`[data-wake-${name}]`);
  const asked = info.asked_at && new Date(info.asked_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
  find("tag").textContent = info.ready ? "Pronto" : info.reason ? "Sem resposta" : "Falta configurar";
  find("tag").className = `tag ${info.ready ? "tag-green" : info.reason ? "tag-gray" : "tag-yellow"}`;
  const last = asked ? ` Último pedido: ${asked}, por ${info.asked_by}.` : "";
  find("line").textContent = info.skill_linked
    ? `Pela sua skill. Diga: Alexa, ligar ${info.skill_name}.`
    : info.skill && !info.ready ? "Skill guardada. Falta ativar no app da Alexa."
    : info.ready
    ? `Token terminado em ${info.ending}, gatilho ${info.trigger}.${last}`
    : info.reason || "Falta ligar a Alexa. Escolha um dos dois caminhos, uma vez só.";
  find("mac").textContent = info.mac || "não achei placa com cabo ligada";
  for (const button of wakeRow.querySelectorAll("[data-wake-on]")) button.hidden = !info.ready;
  wakeRow.querySelector("[data-monkey-on]").hidden = !info.trigger;
  wakeRow.querySelector("[data-skill-on]").hidden = !info.skill;
  const { mac } = wakeRow.querySelector("[data-skill-form]").elements;
  if (!mac.value && info.mac) mac.value = info.mac;
}

// Com um acordeão aberto a tela não se redesenha sozinha (live.js): fecharia no meio
// da leitura e apagaria o que já foi digitado.
document.addEventListener("toggle", ({ target }) => {
  if (target.matches?.("[data-acc]")) target.toggleAttribute("data-busy", target.open);
}, true);

function showStates() {
  showCloud();
  showWake();
  document.querySelectorAll("[data-add-switch]").forEach(switchParts);
}
showStates();
// Quando um dado muda, a página é redesenhada e estas linhas voltam vazias do servidor.
document.addEventListener("records-changed", showStates);

// -- Outras IAs e webhooks (api/integrations.py) ----------------------------------

/** Mostra só os campos do tipo escolhido; os escondidos não são enviados nem exigidos. */
function switchParts(select) {
  const addForm = select.closest("[data-add-form]");
  for (const part of addForm.querySelectorAll("[data-add-when]")) {
    part.hidden = part.dataset.addWhen !== select.value;
    for (const field of part.querySelectorAll("input, select, textarea")) field.disabled = part.hidden;
  }
  const { keys, example } = select.selectedOptions[0].dataset;
  const link = addForm.querySelector("[data-add-keys]");
  if (link) {
    link.hidden = !keys;
    if (keys) link.href = keys;
    addForm.elements.model.placeholder = example || "O nome como o serviço chama";
  }
}

document.addEventListener("change", ({ target }) => target.matches("[data-add-switch]") && switchParts(target));

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-add-form]");
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector("button[type=submit]");
  const label = button.textContent;
  const sent = new FormData(form);
  const body = Object.fromEntries(sent);
  for (const box of form.querySelectorAll("input[type=checkbox]")) body[box.name] = sent.getAll(box.name);
  button.disabled = true;
  button.textContent = label.startsWith("Testar") ? "Testando…" : label === "Guardar" ? "Guardando…" : "Criando…";
  try {
    const result = await api("POST", form.getAttribute("action"), body);
    form.reset(); // o segredo não fica na tela
    toast(result.message);
    setTimeout(() => location.reload(), 1200);
  } catch (error) {
    if (error instanceof TypeError) toast("O app não respondeu. Confira se ele está aberto e tente de novo.");
    button.disabled = false;
    button.textContent = label;
  }
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-text]");
  if (!button) return;
  await navigator.clipboard.writeText(button.dataset.copyText);
  toast("Copiado.");
});
