// Chamadas à API e avisos. Todo o resto da interface passa por aqui.

let toastTimer;

function hideToast(el) {
  if (el.matches(":popover-open")) el.hidePopover();
  el.hidden = true;
}

// `action`: { label, run } põe um botão no aviso ("Desfazer"), que então fica mais tempo.
export function toast(message, action) {
  const el = document.getElementById("toast");
  hideToast(el);
  el.textContent = message;
  if (action) {
    const button = element("button", "toast-action", action.label);
    button.type = "button";
    button.addEventListener("click", () => {
      hideToast(el);
      action.run();
    });
    el.append(button);
  }
  el.hidden = false;
  // Com um diálogo aberto, só outra camada de cima fica à frente dele: sem isso, o erro
  // de uma gaveta aparecia escondido atrás dela.
  if (document.querySelector("dialog:modal")) {
    el.popover = "manual";
    el.showPopover();
  } else el.removeAttribute("popover");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => hideToast(el), action ? 7000 : 4000);
}

export async function api(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const message = typeof error.detail === "string" ? error.detail : `Erro ${response.status}`;
    toast(message);
    throw Object.assign(new Error(message), { status: response.status });
  }
  return response.status === 204 ? null : response.json();
}

export function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

// Perguntas na própria tela, no lugar de confirm() e prompt(): a janela do app
// (e alguns navegadores embutidos) não mostra as caixas do navegador.
function sheet(title, build, { ok = "OK", cancel = "Cancelar", danger = false } = {}) {
  return new Promise((resolve) => {
    const dialog = element("dialog", "ask-dialog");
    const form = element("form", "ask-form");
    form.method = "dialog";
    if (title) form.append(element("p", "ask-title", title));
    const read = build(form);
    const row = element("div", "ask-actions");
    const no = element("button", "btn", cancel);
    no.type = "button";
    const yes = element("button", `btn primary${danger ? " danger" : ""}`, ok);
    yes.type = "submit";
    row.append(no, yes);
    form.append(row);
    dialog.append(form);
    document.body.append(dialog);
    let answer = null;
    no.addEventListener("click", () => dialog.close());
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const value = read();
      if (value === undefined) return; // o build recusou (campo obrigatório vazio)
      answer = value;
      dialog.close();
    });
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(answer);
    });
    dialog.showModal();
    (form.querySelector("input, select, textarea") || yes).focus();
  });
}

// Sim ou não. Devolve true ou false.
export async function ask(message, options = {}) {
  const answer = await sheet("", (form) => {
    message.split("\n").filter(Boolean).forEach((line) => form.append(element("p", "ask-text", line)));
    return () => true;
  }, options);
  return answer === true;
}

// Formulário curto. fields: [{ name, label, value, placeholder, required, options }]
// (options: [[valor, rótulo], ...] vira uma escolha). Devolve {name: valor} ou null.
export function askForm(title, fields, options = {}) {
  return sheet(title, (form) => {
    const inputs = fields.map((field) => {
      const label = element("label", "ask-field");
      label.append(element("span", "", field.label));
      let input;
      if (field.options) {
        input = element("div", "ask-choices");
        field.options.forEach(([value, text], index) => {
          const choice = element("label", "ask-choice");
          const radio = element("input");
          radio.type = "radio";
          radio.name = field.name;
          radio.value = value;
          radio.checked = field.value ? field.value === value : index === 0;
          choice.append(radio, element("span", "", text));
          input.append(choice);
        });
      } else {
        input = element("input");
        input.name = field.name;
        input.value = field.value ?? "";
        input.placeholder = field.placeholder ?? "";
        input.autocomplete = "off";
      }
      label.append(input);
      form.append(label);
      return [field, input];
    });
    return () => {
      const values = {};
      for (const [field, input] of inputs) {
        const value = field.options
          ? input.querySelector("input:checked")?.value ?? ""
          : input.value.trim();
        if (field.required && !value) {
          input.focus?.();
          return undefined;
        }
        values[field.name] = value;
      }
      return values;
    };
  }, options);
}
