// Balão dos gráficos: qualquer elemento com data-tip mostra título e linhas ao
// passar o mouse ou receber foco. O conteúdo vem pronto do servidor.

import { element } from "./core.js";

const GAP = 10;
const tip = element("div", "tip");
tip.hidden = true;
tip.setAttribute("role", "tooltip");
document.body.append(tip);

function show(target) {
  const { title, rows } = JSON.parse(target.dataset.tip);
  tip.replaceChildren(
    element("p", "tip-title", title),
    ...rows.map(([label, value, series]) => {
      const row = element("p", "tip-row");
      if (series) row.append(element("i", `key ${series}`));
      row.append(element("span", "", label), element("b", "", value));
      return row;
    }),
  );
  tip.hidden = false;

  const box = target.getBoundingClientRect();
  const { width, height } = tip.getBoundingClientRect();
  let left, top;
  if (box.height < 40) {
    // marca baixa (segmento de barra): balão acima, centralizado
    left = box.left + box.width / 2 - width / 2;
    top = box.top - height - GAP;
    if (top < GAP) top = box.bottom + GAP;
  } else {
    // coluna do gráfico: balão ao lado, para não cobrir a marca
    left = box.right + GAP;
    if (left + width > innerWidth - GAP) left = box.left - width - GAP;
    top = box.top + GAP;
  }
  tip.style.left = `${Math.max(GAP, Math.min(left, innerWidth - width - GAP))}px`;
  tip.style.top = `${Math.max(GAP, Math.min(top, innerHeight - height - GAP))}px`;
}

const hide = () => (tip.hidden = true);
const marked = (event) => event.target.closest?.("[data-tip]");

document.addEventListener("pointerover", (event) => (marked(event) ? show(marked(event)) : hide()));
document.addEventListener("focusin", (event) => (marked(event) ? show(marked(event)) : hide()));
document.addEventListener("focusout", hide);
document.addEventListener("scroll", hide, true);
