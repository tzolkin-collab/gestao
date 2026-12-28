// Funções que rodam dentro da página (chrome.scripting.executeScript). Cada uma é
// autocontida: o navegador copia só o corpo da função para a aba, sem o resto do arquivo.

// Tudo o que o agente faz numa aba passa por aqui, numa injeção só: o cursor dele (cor e
// nome) desliza até o alvo com o balão do que ele está pensando, o alvo fica destacado, a
// ação acontece, a página assenta e a resposta já traz os elementos novos (o agente não
// precisa de outra leitura para o próximo passo).
//
// spec: { agent, thought, kind, ref, target, text, submit, key, direction, limit }
// kind: "text" | "elements" | "click" | "type" | "key" | "scroll" | "idle"
export async function act(spec) {
  const AGENTS = {
    claude: { name: "Claude Code", color: "#d97757" },
    antigravity: { name: "Antigravity", color: "#3b82f6" },
  };
  const me = AGENTS[spec.agent] || { name: spec.agent || "Agente", color: "#8b5cf6" };
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const clean = (value) => String(value ?? "").replace(/\s+/g, " ").trim().slice(0, 90);

  // -- o cursor e o balão ----------------------------------------------------------
  const root = (() => {
    let host = document.getElementById("tz-agentes");
    if (!host) {
      host = document.createElement("div");
      host.id = "tz-agentes";
      host.style.cssText = "position:fixed;inset:0;z-index:2147483647;pointer-events:none";
      host.attachShadow({ mode: "open" }).innerHTML = `<style>
        .cur{position:fixed;left:0;top:0;transition:transform .38s cubic-bezier(.2,.7,.2,1);will-change:transform}
        .cur svg{display:block;filter:drop-shadow(0 1px 2px rgba(0,0,0,.35))}
        .tag{position:absolute;left:16px;top:18px;width:max-content;max-width:280px;padding:4px 9px;border-radius:9px;color:#fff;font:600 12px/1.35 system-ui,sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.25);white-space:normal}
        .tag small{display:block;font-weight:500;opacity:.92}
        .sel{position:fixed;border:2px solid;border-radius:6px;transition:all .3s ease;box-sizing:border-box}
        .badge{position:fixed;left:50%;bottom:10px;transform:translateX(-50%);display:flex;gap:6px}
        .badge span{padding:3px 10px;border-radius:12px;color:#fff;font:600 12px system-ui,sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.25)}
        .click{position:fixed;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;border:2px solid;animation:pulse .5s ease-out forwards}
        @keyframes pulse{from{transform:scale(.4);opacity:1}to{transform:scale(1.6);opacity:0}}
      </style><div class="badge"></div>`;
      document.documentElement.append(host);
    }
    return host.shadowRoot;
  })();
  window.__tzAgents = window.__tzAgents || {};
  const state = (window.__tzAgents[spec.agent] = window.__tzAgents[spec.agent] || {
    x: innerWidth * 0.5,
    y: innerHeight * 0.35,
  });
  const piece = (cls) => {
    let el = root.querySelector(`.${cls}[data-agent="${spec.agent}"]`);
    if (!el) {
      el = document.createElement("div");
      el.className = cls;
      el.dataset.agent = spec.agent;
      root.append(el);
    }
    return el;
  };
  const cursor = piece("cur");
  if (!cursor.firstChild) {
    cursor.innerHTML = `<svg width="22" height="24" viewBox="0 0 22 24"><path d="M2 2l7.5 19 2.6-7.9L20 10.6z" fill="${me.color}" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg><div class="tag" style="background:${me.color}"></div>`;
  }
  const tag = cursor.querySelector(".tag");
  const say = (doing) => {
    tag.innerHTML = "";
    tag.append(me.name);
    const line = document.createElement("small");
    line.textContent = spec.thought ? `${doing ? `${doing} · ` : ""}${spec.thought}` : doing || "";
    if (line.textContent) tag.append(line);
  };
  const moveTo = (x, y) => {
    state.x = Math.max(4, Math.min(innerWidth - 24, x));
    state.y = Math.max(4, Math.min(innerHeight - 24, y));
    cursor.style.transform = `translate(${state.x}px, ${state.y}px)`;
  };
  // Quem está nesta aba aparece no rodapé, um selo por agente, na cor de cada um.
  const badge = root.querySelector(".badge");
  if (!badge.querySelector(`[data-agent="${spec.agent}"]`)) {
    const chip = document.createElement("span");
    chip.dataset.agent = spec.agent;
    chip.style.background = me.color;
    chip.textContent = `${me.name} nesta aba`;
    badge.append(chip);
  }
  moveTo(state.x, state.y);
  const select = (el) => {
    const sel = piece("sel");
    if (!el) {
      sel.style.display = "none";
      return;
    }
    const box = el.getBoundingClientRect();
    sel.style.cssText = `display:block;left:${box.left - 3}px;top:${box.top - 3}px;width:${box.width + 6}px;height:${box.height + 6}px;border-color:${me.color};background:${me.color}1a`;
  };
  const ripple = () => {
    const dot = document.createElement("div");
    dot.className = "click";
    dot.style.cssText = `left:${state.x + 3}px;top:${state.y + 3}px;border-color:${me.color}`;
    root.append(dot);
    setTimeout(() => dot.remove(), 600);
  };

  // -- elementos (inclusive dentro de shadow DOM) ------------------------------------
  const SELECTOR =
    'a[href],button,input:not([type=hidden]),select,textarea,summary,label[for],[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=radio],[role=switch],[role=option],[role=combobox],[role=textbox],[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
  const roots = () => {
    const found = [document];
    const walk = (node) => {
      for (const el of node.querySelectorAll("*")) {
        if (el.shadowRoot && el.id !== "tz-agentes") {
          found.push(el.shadowRoot);
          walk(el.shadowRoot);
        }
      }
    };
    walk(document);
    return found;
  };
  const all = (selector) => roots().flatMap((r) => [...r.querySelectorAll(selector)]);
  const visible = (el) => {
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height || el.disabled) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && style.opacity !== "0";
  };
  const labelOf = (el) =>
    clean(
      el.labels?.[0]?.innerText ||
        el.getAttribute("aria-label") ||
        el.placeholder ||
        el.title ||
        el.innerText ||
        el.value ||
        el.alt ||
        el.name ||
        "",
    );
  const secretField = (el) =>
    (el.tagName === "INPUT" && el.type === "password") || /cc-|one-time-code|password/.test(el.autocomplete || "");
  const elements = (limit) => {
    let next = Math.max(0, ...all("[data-tz-ref]").map((el) => Number(el.dataset.tzRef) || 0));
    const items = [];
    for (const el of all(SELECTOR)) {
      if (!visible(el)) continue;
      if (!el.dataset.tzRef) el.dataset.tzRef = String(++next);
      const tag = el.tagName.toLowerCase();
      const type = tag === "input" ? el.type : "";
      const role = el.getAttribute("role");
      const kind =
        tag === "a" || role === "link"
          ? "link"
          : tag === "button" || role === "button" || ["submit", "button"].includes(type)
            ? "botão"
            : tag === "select" || role === "combobox"
              ? "lista"
              : tag === "textarea" || el.isContentEditable || role === "textbox"
                ? "texto"
                : tag === "input"
                  ? `campo ${type}`
                  : role || tag;
      const item = { ref: Number(el.dataset.tzRef), tipo: kind, nome: labelOf(el) };
      if (secretField(el)) item.valor = "(campo protegido: só o usuário preenche)";
      else if (["checkbox", "radio"].includes(type)) item.valor = el.checked ? "marcado" : "desmarcado";
      else if (tag === "select") item.valor = clean(el.selectedOptions[0]?.text);
      else if (tag === "input" || tag === "textarea") item.valor = clean(el.value);
      const box = el.getBoundingClientRect();
      if (box.bottom < 0 || box.top > innerHeight) item.fora = true;
      items.push(item);
      if (items.length >= limit) break;
    }
    return items;
  };
  const find = () => {
    if (spec.ref) {
      const el = all(`[data-tz-ref="${spec.ref}"]`)[0];
      if (el) return el;
    }
    if (spec.target) {
      // Pelo texto do botão, link ou campo (rótulo, aria-label, placeholder, título ou o
      // texto dele): igual ganha de "começa com", que ganha de "contém"; depois, o mais curto.
      const want = clean(spec.target).toLowerCase();
      let best = null;
      // Campo recolhido (busca que só abre ao clicar na lupa) também vale: o rótulo dele
      // está visível e é clicado antes de digitar.
      const shown = (el) => visible(el) || (/^(INPUT|TEXTAREA)$/.test(el.tagName) && el.closest("label") && visible(el.closest("label")));
      for (const el of all(SELECTOR)) {
        if (!shown(el)) continue;
        const names = [el.labels?.[0]?.innerText, el.getAttribute("aria-label"), el.placeholder, el.title, el.innerText, el.value, el.alt, el.name]
          .map((n) => clean(n).toLowerCase())
          .filter(Boolean);
        for (const name of names) {
          const rank = name === want ? 0 : name.startsWith(want) ? 1 : name.includes(want) ? 2 : -1;
          if (rank < 0) continue;
          const score = rank * 1000 + name.length;
          if (!best || score < best.score) best = { el, score };
        }
      }
      if (best) return best.el;
    }
    return null;
  };
  // Espera a página parar de mudar (até 1,5 s): menus abrem, listas carregam.
  const quiet = () =>
    new Promise((done) => {
      let timer;
      const stop = () => {
        observer.disconnect();
        clearTimeout(cap);
        done();
      };
      const observer = new MutationObserver(() => {
        clearTimeout(timer);
        timer = setTimeout(stop, 180);
      });
      observer.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
      timer = setTimeout(stop, 220);
      const cap = setTimeout(stop, 1500);
    });
  const after = async (feito) => {
    await quiet();
    select(null);
    say("");
    return { feito, url: location.href, titulo: document.title, elementos: elements(80) };
  };
  const reach = async (el, doing) => {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    await sleep(30);
    const box = el.getBoundingClientRect();
    say(doing);
    select(el);
    moveTo(box.left + Math.min(box.width / 2, 40), box.top + box.height / 2);
    await sleep(400); // o tempo de você ver o cursor chegar
  };
  const missing = () => ({
    erro: spec.ref
      ? `Não achei o elemento ${spec.ref}: a página mudou. Use os elementos da última resposta ou leia de novo.`
      : `Não achei nada com o texto “${spec.target}”. Leia os elementos.`,
  });

  // -- ações -------------------------------------------------------------------------
  switch (spec.kind) {
    case "idle":
      say(spec.thought ? "" : "");
      return { ok: true };
    case "text": {
      say("lendo a página");
      moveTo(innerWidth * 0.3, innerHeight * 0.25);
      const limit = spec.limit || 12000;
      const text = (document.body?.innerText ?? "").replace(/\n{3,}/g, "\n\n").trim();
      setTimeout(() => say(""), 900);
      return { url: location.href, titulo: document.title, texto: text.slice(0, limit), cortado: text.length > limit };
    }
    case "elements": {
      say("vendo o que dá para clicar");
      const items = elements(spec.limit || 150);
      setTimeout(() => say(""), 900);
      return { url: location.href, titulo: document.title, elementos: items };
    }
    case "click": {
      const el = find();
      if (!el) return missing();
      await reach(el, "clicando");
      ripple();
      const box = el.getBoundingClientRect();
      const at = { bubbles: true, cancelable: true, composed: true, view: window, clientX: box.left + box.width / 2, clientY: box.top + box.height / 2, button: 0 };
      for (const name of ["pointerover", "mouseover", "pointerdown", "mousedown"]) el.dispatchEvent(new (name.startsWith("pointer") ? PointerEvent : MouseEvent)(name, at));
      el.focus?.({ preventScroll: true });
      for (const name of ["pointerup", "mouseup"]) el.dispatchEvent(new (name.startsWith("pointer") ? PointerEvent : MouseEvent)(name, at));
      el.click();
      return after(`Cliquei em “${labelOf(el) || el.tagName.toLowerCase()}”.`);
    }
    case "type": {
      const el = find();
      if (!el) return missing();
      const tag = el.tagName.toLowerCase();
      const type = tag === "input" ? el.type : "";
      // Senhas, cartões e códigos de verificação ficam com o usuário.
      if (secretField(el)) return { erro: "Este campo é de senha, cartão ou código de verificação. O agente não preenche: peça ao usuário para digitar." };
      if (!visible(el) && el.closest("label")) {
        el.closest("label").click();
        await sleep(200);
      }
      await reach(el.closest("label") && !visible(el) ? el.closest("label") : el, "digitando");
      const text = String(spec.text ?? "");
      el.focus();
      if (tag === "select") {
        const option = [...el.options].find((o) => o.text.trim().toLowerCase() === text.trim().toLowerCase() || o.value === text);
        if (!option) return { erro: `A lista não tem a opção “${text}”. Opções: ${[...el.options].map((o) => o.text.trim()).slice(0, 30).join(", ")}` };
        el.value = option.value;
      } else if (["checkbox", "radio"].includes(type)) {
        const want = !/^(n[aã]o|false|0|desmarc)/i.test(text);
        if (el.checked !== want) el.click();
        return after(el.checked ? "Marcado." : "Desmarcado.");
      } else if (el.isContentEditable || el.getAttribute("role") === "textbox") {
        document.execCommand("selectAll", false);
        document.execCommand("insertText", false, text);
      } else if (tag === "input" || tag === "textarea") {
        // O valor entra pelo setter nativo para frameworks (React e afins) perceberem.
        const proto = tag === "input" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
        Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
        el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      } else return { erro: "Este elemento não aceita texto." };
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      if (spec.submit) {
        const key = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
        const went = el.dispatchEvent(new KeyboardEvent("keydown", key));
        el.dispatchEvent(new KeyboardEvent("keyup", key));
        if (went && el.form) el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit();
      }
      return after(spec.submit ? "Texto digitado e enviado." : "Texto digitado.");
    }
    case "key": {
      const keys = { enter: ["Enter", 13], esc: ["Escape", 27], escape: ["Escape", 27], tab: ["Tab", 9], espaco: [" ", 32], cima: ["ArrowUp", 38], baixo: ["ArrowDown", 40], esquerda: ["ArrowLeft", 37], direita: ["ArrowRight", 39], apagar: ["Backspace", 8] };
      const found = keys[String(spec.key).toLowerCase()];
      if (!found) return { erro: `Tecla desconhecida. Use uma de: ${Object.keys(keys).join(", ")}.` };
      const el = document.activeElement || document.body;
      say(`tecla ${found[0]}`);
      const key = { key: found[0], code: found[0] === " " ? "Space" : found[0], keyCode: found[1], which: found[1], bubbles: true, cancelable: true };
      const went = el.dispatchEvent(new KeyboardEvent("keydown", key));
      el.dispatchEvent(new KeyboardEvent("keyup", key));
      if (went && found[0] === "Enter" && el.form) el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit();
      return after(`Tecla ${found[0]} enviada.`);
    }
    case "scroll": {
      const step = Math.round(innerHeight * 0.85);
      const moves = { baixo: step, cima: -step, fim: 1e7, topo: -1e7 };
      const move = moves[String(spec.direction || "baixo").toLowerCase()];
      if (move === undefined) return { erro: "Direção desconhecida. Use: baixo, cima, topo ou fim." };
      say("rolando");
      moveTo(innerWidth - 60, move > 0 ? innerHeight * 0.75 : innerHeight * 0.2);
      scrollBy({ top: move, behavior: "instant" });
      const total = Math.max(1, document.documentElement.scrollHeight - innerHeight);
      return after(`Rolagem em ${Math.round((scrollY / total) * 100)}% da página.`);
    }
    default:
      return { erro: `Ação desconhecida: ${spec.kind}` };
  }
}
