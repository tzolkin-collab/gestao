// Trazer uma página pronta: cada arquivo vira uma linha com a prévia, o que mudou e Instalar.
import { api, element, toast } from "./core.js";
import { sample } from "./package-sample.js";

const form = document.querySelector("[data-import]");
if (form) {
  const list = document.querySelector("[data-import-list]");
  const theme = () => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  const author = () => (form.meu?.checked ? form.meu.value : "");

  function row(name) {
    const item = element("li");
    item.append(element("b", "", name), element("p", "note", "Preparando a página…"));
    list.prepend(item);
    return item;
  }

  function button(text, kind, run) {
    const one = element("button", kind, text);
    one.type = "button";
    one.addEventListener("click", async () => {
      one.disabled = true;
      await run().catch(() => { one.disabled = false; });
    });
    return one;
  }

  function ready(item, { key, nome, notas = [] }) {
    const frame = element("iframe");
    frame.title = `Prévia de ${nome}`;
    frame.setAttribute("sandbox", "allow-scripts allow-forms");
    const stop = sample(frame, {});
    frame.src = `/marketplace/${key}/tela?tema=${theme()}`;
    const notes = element("ul", "import-notes");
    notes.append(...notas.map((text) => element("li", "", text)));
    const acts = element("div", "import-acts");
    acts.append(
      button("Instalar", "btn-primary", async () => {
        const said = await api("POST", `/api/packages/${key}/install`);
        toast(said.message);
        location.assign(`/pagina/${key}`);
      }),
      button("Descartar", "btn", async () => {
        await api("POST", `/api/packages/${key}/discard`);
        stop();
        item.remove();
      }),
    );
    item.replaceChildren(element("b", "", nome), ...(notas.length ? [notes] : []), frame, acts);
  }

  async function bring(text, file = "") {
    const name = file.replace(/\.[^.]+$/, "");
    const item = row(name || "Código colado");
    try {
      if (/\.json$/i.test(file)) {
        let spec;
        try { spec = JSON.parse(text); } catch { throw new Error("Este arquivo não é um pacote: o JSON não abre."); }
        const said = await api("POST", "/api/packages", spec);
        return ready(item, { key: said.key, nome: spec.nome });
      }
      // O título da página vale mais que o nome do arquivo.
      const titled = /<title[^>]*>\s*[^<\s]/i.test(text);
      ready(item, await api("POST", "/api/packages/importar", { html: text, nome: titled ? "" : name, autor: author() }));
      return true;
    } catch (error) {
      item.classList.add("wrong");
      item.lastChild.textContent = error.message;
    }
  }

  async function files(found) {
    for (const file of found) {
      if (file.size > 4_000_000) toast(`${file.name} é grande demais.`);
      else await bring(await file.text(), file.name);
    }
  }

  form.querySelector("[data-import-file]").addEventListener("change", async ({ target }) => {
    const found = [...target.files];
    target.value = ""; // escolher o mesmo arquivo de novo, já corrigido, precisa valer
    await files(found);
  });
  const drop = form.querySelector("[data-import-drop]");
  for (const kind of ["dragenter", "dragover"]) drop.addEventListener(kind, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const kind of ["dragleave", "drop"]) drop.addEventListener(kind, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); files([...e.dataTransfer.files]); });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.html.value.trim()) return toast("Cole o código da página.");
    if (await bring(form.html.value)) form.html.value = "";
  });
}
