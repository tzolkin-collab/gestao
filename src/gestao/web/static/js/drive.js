// Prévia de um arquivo do Drive dentro do app: imagem, vídeo, áudio, PDF e os
// documentos do Google (que chegam em PDF). O conteúdo vem pelo próprio app, com a
// conexão do Google; nada sai da janela. Ctrl+clique continua abrindo no Google.

import { api, element } from "./core.js";

const media = (id) => `/api/meet/recordings/${encodeURIComponent(id)}/video`;
const pdf = (id) => `/api/drive/files/${encodeURIComponent(id)}/pdf`;
let opened = null; // { box, links, at }

function body(kind, id, name, fail) {
  if (kind === "image") {
    const img = element("img", "drive-view-media");
    img.alt = name;
    img.addEventListener("error", fail);
    img.src = media(id);
    return img;
  }
  if (kind === "video" || kind === "audio") {
    const player = element(kind, "drive-view-media");
    player.controls = true;
    player.autoplay = true;
    player.addEventListener("error", fail);
    player.src = media(id);
    return player;
  }
  const frame = element("iframe", "drive-view-frame");
  frame.title = name;
  if (kind === "pdf") {
    frame.src = media(id);
    // Um PDF que não veio: o app responde JSON com o motivo, e o quadro ficaria em branco.
    fetch(frame.src, { headers: { Range: "bytes=0-0" } }).then((r) => r.ok || fail(), fail);
    return frame;
  }
  // Documento do Google: convertido uma vez só, e o quadro mostra o que chegou.
  const wait = element("p", "drive-view-wait", "Convertendo o documento…");
  fetch(pdf(id))
    .then((r) => (r.ok ? r.blob() : Promise.reject(new Error("sem prévia"))))
    .then((blob) => {
      if (!wait.isConnected) return; // já fecharam ou foram para outro arquivo
      frame.src = URL.createObjectURL(blob);
      wait.replaceWith(frame);
    })
    .catch(() => wait.isConnected && fail());
  return wait;
}

function show(at) {
  const { box, links } = opened;
  opened.at = (at + links.length) % links.length;
  const link = links[opened.at];
  const { driveOpen: kind, driveId: id, driveName: name } = link.dataset;
  const stage = box.querySelector(".drive-view-stage");
  box.querySelector(".drive-view-name").textContent = name;
  box.querySelector(".drive-view-count").textContent = links.length > 1 ? `${opened.at + 1} de ${links.length}` : "";
  box.querySelector("a[data-external]").href = link.href;
  const fail = () => {
    const note = element("div", "drive-view-problem");
    note.append(element("p", "", "Não consegui mostrar este arquivo aqui."), element("p", "hint", "Ele pode ser grande demais para a prévia ou a conexão com o Google pode ter expirado. Abra no Google pelo botão acima."));
    stage.replaceChildren(note);
  };
  stage.replaceChildren(body(kind, id, name, fail));
}

function close() {
  if (!opened) return;
  opened.box.remove();
  opened = null;
}

function open(link) {
  close();
  const links = [...document.querySelectorAll("a[data-drive-open]")];
  const box = element("div", "drive-view");
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.setAttribute("aria-label", "Prévia do arquivo");
  const bar = element("header", "drive-view-bar");
  const out = element("a", "btn", "Abrir no Google");
  out.dataset.external = "";
  const shut = element("button", "btn", "Fechar");
  shut.type = "button";
  shut.dataset.driveClose = "";
  bar.append(element("b", "drive-view-name"), element("span", "drive-view-count"), out, shut);
  const prev = element("button", "drive-view-step prev", "‹");
  const next = element("button", "drive-view-step next", "›");
  for (const [button, label, by] of [[prev, "Arquivo anterior", -1], [next, "Próximo arquivo", 1]]) {
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.dataset.driveStep = by;
    button.hidden = links.length < 2;
  }
  box.append(bar, prev, element("div", "drive-view-stage"), next);
  document.body.append(box);
  opened = { box, links, at: 0 };
  show(links.indexOf(link));
  shut.focus();
}

document.addEventListener("click", (event) => {
  const on = (selector) => event.target.closest?.(selector);
  const link = on("a[data-drive-open]");
  if (link) {
    event.preventDefault();
    if (event.ctrlKey || event.metaKey || event.shiftKey) return void api("POST", "/api/open", { url: link.href }).catch(() => {});
    return open(link);
  }
  if (!opened) return;
  const step = on("[data-drive-step]");
  if (step) return show(opened.at + Number(step.dataset.driveStep));
  // Fechar: pelo botão ou clicando no fundo escuro, fora do arquivo.
  if (on("[data-drive-close]") || event.target === opened.box || event.target.classList.contains("drive-view-stage")) close();
});

document.addEventListener("keydown", (event) => {
  if (!opened) return;
  if (event.key === "Escape") return close();
  if (opened.links.length < 2 || event.target.matches?.("video, audio")) return;
  if (event.key === "ArrowRight") show(opened.at + 1);
  if (event.key === "ArrowLeft") show(opened.at - 1);
});
