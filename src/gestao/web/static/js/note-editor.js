// Editor das Notas com pré-visualização ao vivo, como o do Obsidian: o Markdown aparece
// formatado e as marcas (#, **, [[ ]], - [ ]) só voltam a aparecer na linha do cursor.
// CodeMirror 6 empacotado em static/vendor/codemirror.js (licença MIT).

import {
  Decoration,
  EditorView,
  HighlightStyle,
  ViewPlugin,
  WidgetType,
  EditorState,
  StateField,
  Transaction,
  Annotation,
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
  defaultKeymap,
  drawSelection,
  dropCursor,
  highlightSelectionMatches,
  history,
  historyKeymap,
  indentOnInput,
  indentWithTab,
  keymap,
  markdown,

  markdownLanguage,
  placeholder,
  search,
  searchKeymap,
  syntaxHighlighting,
  syntaxTree,
  tags,
} from "../vendor/codemirror.js";

const WIKILINK = /\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]/g;
const TAG = /(^|\s)(#[\p{L}\p{N}_\-/]+)/gu;
const HIDE = Decoration.replace({});

class Bullet extends WidgetType {
  toDOM() {
    const span = document.createElement("span");
    span.className = "cm-bullet";
    span.textContent = "•";
    return span;
  }
}

class Checkbox extends WidgetType {
  constructor(checked, at) {
    super();
    this.checked = checked;
    this.at = at; // posição do "[" da marca de tarefa
  }
  eq(other) {
    return other.checked === this.checked && other.at === this.at;
  }
  toDOM(view) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "cm-task";
    box.checked = this.checked;
    box.setAttribute("aria-label", this.checked ? "Tarefa feita" : "Tarefa a fazer");
    box.addEventListener("mousedown", (event) => event.preventDefault());
    box.addEventListener("click", (event) => {
      event.preventDefault();
      view.dispatch({ changes: { from: this.at + 1, to: this.at + 2, insert: this.checked ? " " : "x" } });
    });
    return box;
  }
  ignoreEvent() {
    return false;
  }
}

// Ícone e status de uma página de registro: o HTML vem do servidor (ícone gerado lá).
class ChipPart extends WidgetType {
  constructor(html, className) {
    super();
    this.html = html;
    this.className = className;
  }
  eq(other) {
    return other.html === this.html;
  }
  toDOM() {
    const span = document.createElement("span");
    span.className = this.className;
    span.innerHTML = this.html;
    return span;
  }
}

class Rule extends WidgetType {
  toDOM() {
    const hr = document.createElement("span");
    hr.className = "cm-rule";
    return hr;
  }
}

// Linhas tocadas pela seleção: nelas o Markdown aparece cru, para editar.
function activeLines(state) {
  const lines = new Set();
  for (const range of state.selection.ranges) {
    const first = state.doc.lineAt(range.from).number;
    const last = state.doc.lineAt(range.to).number;
    for (let n = first; n <= last; n++) lines.add(n);
  }
  return lines;
}

function build(view, known, chipFor) {
  const { state } = view;
  const active = view.hasFocus ? activeLines(state) : new Set();
  const isActive = (pos) => active.has(state.doc.lineAt(pos).number);
  const out = [];
  const listed = new Set(); // linhas de lista já marcadas
  const lineClass = (pos, cls) => out.push(Decoration.line({ class: cls }).range(state.doc.lineAt(pos).from));

  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from,
      to,
      enter(node) {
        const name = node.name;
        const heading = /^(ATX|Setext)Heading(\d)$/.exec(name);
        if (heading) {
          lineClass(node.from, `cm-h cm-h${heading[2]}`);
          return;
        }
        switch (name) {
          case "HeaderMark": {
            if (isActive(node.from)) return;
            const line = state.doc.lineAt(node.from);
            const end = state.doc.sliceString(node.to, node.to + 1) === " " ? node.to + 1 : node.to;
            if (node.from === line.from) out.push(HIDE.range(node.from, end));
            return;
          }
          case "EmphasisMark":
          case "CodeMark":
          case "StrikethroughMark":
          case "LinkMark":
          case "QuoteMark":
            if (name === "CodeMark" && node.node.parent?.name === "FencedCode") return;
            if (!isActive(node.from)) {
              const end = name === "QuoteMark" && state.doc.sliceString(node.to, node.to + 1) === " " ? node.to + 1 : node.to;
              out.push(HIDE.range(node.from, end));
            }
            return;
          case "URL":
            if (node.node.parent?.name === "Link" && !isActive(node.from)) out.push(HIDE.range(node.from, node.to));
            return;
          case "Link":
            out.push(Decoration.mark({ class: "cm-link" }).range(node.from, node.to));
            return;
          case "StrongEmphasis":
            out.push(Decoration.mark({ class: "cm-strong" }).range(node.from, node.to));
            return;
          case "Emphasis":
            out.push(Decoration.mark({ class: "cm-em" }).range(node.from, node.to));
            return;
          case "Strikethrough":
            out.push(Decoration.mark({ class: "cm-strike" }).range(node.from, node.to));
            return;
          case "InlineCode":
            out.push(Decoration.mark({ class: "cm-inline-code" }).range(node.from, node.to));
            return;
          case "Blockquote":
            for (let pos = node.from; pos <= node.to; ) {
              const line = state.doc.lineAt(pos);
              lineClass(line.from, "cm-quote");
              pos = line.to + 1;
            }
            return;
          case "FencedCode":
            for (let pos = node.from; pos <= node.to; ) {
              const line = state.doc.lineAt(pos);
              const edge = line.from === state.doc.lineAt(node.from).from ? " cm-code-first" : line.to >= node.to ? " cm-code-last" : "";
              lineClass(line.from, `cm-codeblock${edge}`);
              pos = line.to + 1;
            }
            return false;
          case "HorizontalRule":
            if (!isActive(node.from)) out.push(Decoration.replace({ widget: new Rule() }).range(node.from, node.to));
            return;
          case "CommentBlock": // <!-- comentário -->: some fora do cursor, como no Obsidian
            if (!isActive(node.from) && state.doc.lineAt(node.from).number === state.doc.lineAt(node.to).number) {
              out.push(HIDE.range(node.from, node.to));
            }
            return false;
          case "ListItem": {
            const first = state.doc.lineAt(node.from);
            const indent = node.from - first.from;
            for (let pos = first.from; pos <= node.to; ) {
              const line = state.doc.lineAt(pos);
              pos = line.to + 1;
              if (listed.has(line.from)) continue;
              // Daqui em diante é a lista de dentro, que se marca com o recuo dela.
              if (line.from !== first.from && /^\s*([-*+]|\d+[.)])\s/.test(line.text)) break;
              const space = /^\s*/.exec(line.text)[0].length;
              if (line.from !== first.from && inCode(state, line.from + space)) continue;
              listed.add(line.from);
              const cls = line.from === first.from ? "cm-li cm-li-first" : "cm-li";
              out.push(Decoration.line({ class: cls, attributes: { style: `--li:${indent}` } }).range(line.from));
              const extra = Math.min(space, indent + 2);
              if (line.from !== first.from && extra && !isActive(line.from)) out.push(HIDE.range(line.from, line.from + extra));
            }
            return;
          }
          case "ListMark": {
            if (isActive(node.from)) return;
            const mark = state.doc.sliceString(node.from, node.to);
            const task = node.node.nextSibling?.name === "Task" ? node.node.nextSibling.firstChild : null;
            if (task?.name === "TaskMarker") {
              const checked = /x/i.test(state.doc.sliceString(task.from, task.to));
              const end = state.doc.sliceString(task.to, task.to + 1) === " " ? task.to + 1 : task.to;
              out.push(Decoration.replace({ widget: new Checkbox(checked, task.from) }).range(node.from, end));
              if (checked) {
                const line = state.doc.lineAt(node.from);
                if (end < line.to) out.push(Decoration.mark({ class: "cm-done" }).range(end, line.to));
              }
            } else if (/^[-*+]$/.test(mark)) {
              out.push(Decoration.replace({ widget: new Bullet() }).range(node.from, node.to));
            }
            return;
          }
        }
      },
    });

    // [[ligações]] e #etiquetas não fazem parte do Markdown padrão: vêm por expressão.
    const text = state.doc.sliceString(from, to);
    for (const m of text.matchAll(WIKILINK)) {
      const start = from + m.index;
      const end = start + m[0].length;
      if (inCode(state, start)) continue;
      const target = m[1].trim();
      const missing = !known().has(target.toLowerCase());
      const cls = `cm-wikilink${missing ? " missing" : ""}`;
      if (isActive(start)) {
        out.push(Decoration.mark({ class: `${cls} raw` }).range(start, end));
        continue;
      }
      const labelFrom = m[2] ? start + 2 + m[1].length + 1 : start + 2;
      const labelTo = end - 2;
      const chip = missing ? null : chipFor?.(target);
      out.push(HIDE.range(start, labelFrom));
      if (chip?.icon) out.push(Decoration.widget({ widget: new ChipPart(chip.icon, "cm-chip-icon"), side: -1 }).range(labelFrom));
      out.push(Decoration.mark({ class: chip ? `${cls} cm-chip` : cls, attributes: { "data-note": target } }).range(labelFrom, labelTo));
      if (chip?.status) {
        const pill = `<i></i>${chip.status.label.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" })[c])}`;
        out.push(Decoration.widget({ widget: new ChipPart(pill, `tag pill tag-${chip.status.color} cm-chip-status`), side: 1 }).range(labelTo));
      }
      out.push(HIDE.range(labelTo, end));
    }
    for (const m of text.matchAll(TAG)) {
      const start = from + m.index + m[1].length;
      if (inCode(state, start) || /^#\d+$/.test(m[2])) continue;
      out.push(Decoration.mark({ class: "cm-tag" }).range(start, start + m[2].length));
    }
  }
  return Decoration.set(out, true);
}

function inCode(state, pos) {
  for (let node = syntaxTree(state).resolveInner(pos, 1); node; node = node.parent) {
    if (/Code|URL/.test(node.name)) return true;
  }
  return false;
}

const livePreview = (known, chipFor) =>
  ViewPlugin.fromClass(
    class {
      constructor(view) {
        this.decorations = build(view, known, chipFor);
      }
      update(update) {
        if (update.docChanged || update.viewportChanged || update.selectionSet || update.focusChanged || syntaxTree(update.startState) !== syntaxTree(update.state)) {
          this.decorations = build(update.view, known, chipFor);
        }
      }
    },
    { decorations: (plugin) => plugin.decorations },
  );

// -- tarefas no texto -----------------------------------------------------------------
// A marca `^t-<id>` no fim de uma caixa liga a linha à tarefa da Gestão. Ela fica sempre
// escondida (e atômica: o cursor passa por cima e o apagar leva a marca inteira); no
// lugar aparece um atalho para a tarefa.

const TASK_REF = /[ \t]+\^t-([0-9a-f-]{36})(?=[ \t]*$)/gm;
const OPEN_TASK = /^\s*[-*+]\s+\[[ xX]\]\s+\S/;
// Transações que vêm do servidor (as marcas novas): não contam como edição da pessoa.
export const fromServer = Annotation.define();

class TaskRef extends WidgetType {
  constructor(id, onOpenTask) {
    super();
    this.id = id;
    this.onOpenTask = onOpenTask;
  }
  eq(other) {
    return other.id === this.id;
  }
  toDOM() {
    const link = document.createElement("a");
    link.className = "cm-task-ref";
    link.href = `/c/tarefas?open=${this.id}`;
    link.title = "Tarefa na Gestão: abrir";
    link.textContent = "↗";
    link.addEventListener("mousedown", (event) => event.preventDefault());
    link.addEventListener("click", (event) => {
      event.preventDefault();
      this.onOpenTask?.(this.id, event);
    });
    return link;
  }
  ignoreEvent() {
    return true;
  }
}

const taskRefs = (onOpenTask) =>
  ViewPlugin.fromClass(
    class {
      constructor(view) {
        this.decorations = this.build(view);
      }
      update(update) {
        if (update.docChanged || update.viewportChanged) this.decorations = this.build(update.view);
      }
      build(view) {
        const out = [];
        for (const { from, to } of view.visibleRanges) {
          const start = view.state.doc.lineAt(from).from;
          const text = view.state.doc.sliceString(start, view.state.doc.lineAt(to).to);
          for (const m of text.matchAll(TASK_REF)) {
            const at = start + m.index;
            if (inCode(view.state, at + m[0].length - 1)) continue;
            out.push(Decoration.replace({ widget: new TaskRef(m[1], onOpenTask) }).range(at, at + m[0].length));
          }
        }
        return Decoration.set(out, true);
      }
    },
    {
      decorations: (plugin) => plugin.decorations,
      provide: (plugin) => EditorView.atomicRanges.of((view) => view.plugin(plugin)?.decorations ?? Decoration.none),
    },
  );

/** Põe no texto as marcas que o servidor deu às caixas novas, sem entrar no desfazer. */
export function applyMarkers(view, markers) {
  const changes = [];
  const used = new Set();
  for (const { line, suffix } of markers) {
    for (let n = 1; n <= view.state.doc.lines; n++) {
      const current = view.state.doc.line(n);
      if (used.has(n) || current.text.replace(/\r$/, "") !== line.replace(/\r$/, "")) continue;
      used.add(n);
      const end = current.from + current.text.replace(/\s+$/, "").length;
      changes.push({ from: end, to: current.to, insert: suffix });
      break;
    }
  }
  if (!changes.length) return;
  view.dispatch({ changes, annotations: [Transaction.addToHistory.of(false), fromServer.of(true)] });
}

/** Troca o texto pelo que está salvo (mudou pela Gestão), fora do desfazer. */
export function replaceFromServer(view, text) {
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: text },
    annotations: [Transaction.addToHistory.of(false), fromServer.of(true)],
  });
}

// -- blocos ```gestao``` --------------------------------------------------------------
// Fora do cursor, o bloco vira a lista viva (o HTML vem do servidor). Com o cursor
// dentro, aparece o texto da consulta para editar.

class GestaoBlock extends WidgetType {
  constructor(query, from, blockFor) {
    super();
    this.query = query;
    this.from = from;
    this.blockFor = blockFor;
  }
  eq(other) {
    return other.query === this.query && other.from === this.from;
  }
  toDOM(view) {
    const host = document.createElement("div");
    host.className = "gestao-block-host";
    host.dataset.gestaoQuery = this.query;
    host.innerHTML = '<div class="gestao-block gb-loading">Carregando a lista…</div>';
    this.blockFor?.(this.query, host);
    const edit = document.createElement("button");
    edit.type = "button";
    edit.className = "gb-edit text-btn";
    edit.textContent = "Editar consulta";
    edit.addEventListener("mousedown", (event) => event.preventDefault());
    edit.addEventListener("click", () => {
      const line = view.state.doc.lineAt(this.from);
      const inner = Math.min(line.to + 1, view.state.doc.length);
      view.dispatch({ selection: { anchor: inner } });
      view.focus();
    });
    host.append(edit);
    return host;
  }
  ignoreEvent() {
    return true; // cliques na lista (concluir, abrir) não mexem no cursor
  }
}

function gestaoBlocks(state, blockFor) {
  const out = [];
  const touched = (from, to) => state.selection.ranges.some((r) => r.from <= to && r.to >= from);
  syntaxTree(state).iterate({
    enter(node) {
      if (node.name !== "FencedCode") return;
      const info = node.node.getChild("CodeInfo");
      if (!info || state.doc.sliceString(info.from, info.to).trim().toLowerCase() !== "gestao") return false;
      const first = state.doc.lineAt(node.from);
      const last = state.doc.lineAt(node.to);
      if (touched(first.from, last.to)) return false;
      const bodyFrom = Math.min(first.to + 1, last.from);
      const query = state.doc.sliceString(bodyFrom, last.from).trim();
      out.push(Decoration.replace({ widget: new GestaoBlock(query, first.from, blockFor), block: true }).range(first.from, last.to));
      return false;
    },
  });
  return Decoration.set(out, true);
}

const liveBlocks = (blockFor) =>
  StateField.define({
    create: (state) => gestaoBlocks(state, blockFor),
    update(value, tr) {
      if (tr.docChanged || tr.selection || syntaxTree(tr.startState) !== syntaxTree(tr.state)) return gestaoBlocks(tr.state, blockFor);
      return value;
    },
    provide: (field) => EditorView.decorations.from(field),
  });

// Cores do código e das marcas que continuam visíveis.
const highlight = HighlightStyle.define([
  { tag: tags.processingInstruction, color: "var(--text-3)" },
  { tag: tags.monospace, fontFamily: "var(--font-mono)" },
  { tag: tags.url, color: "var(--text-3)" },
  { tag: [tags.keyword, tags.operator], color: "var(--md-purple)" },
  { tag: [tags.string, tags.special(tags.string)], color: "var(--md-green)" },
  { tag: [tags.number, tags.bool, tags.atom], color: "var(--md-orange)" },
  { tag: tags.comment, color: "var(--text-3)", fontStyle: "italic" },
  { tag: [tags.function(tags.variableName), tags.propertyName], color: "var(--md-blue)" },
  { tag: tags.meta, color: "var(--text-3)" },
]);

// [[ completa com as notas do cofre e os registros da Gestão (projetos, contatos…).
// Um registro sem página ganha a página na hora (`createPage` devolve o caminho).
function wikiCompletion(entries, createPage) {
  return (context) => {
    const before = context.matchBefore(/\[\[[^\]\n]*/);
    if (!before) return null;
    const after = context.state.doc.sliceString(context.pos, context.pos + 2);
    return {
      from: before.from + 2,
      filter: true,
      options: entries().map((entry) => ({
        label: entry.title,
        detail: entry.hint || "",
        boost: entry.record ? 1 : 0,
        apply: async (view, completion, from, to) => {
          const close = after === "]]" ? 2 : after.startsWith("]") ? 1 : 0;
          let name = completion.label;
          if (entry.record && !entry.path) {
            const path = await createPage(entry.record);
            name = path.split("/").pop().replace(/\.md$/, "");
          }
          const insert = `${name}]]`;
          view.dispatch({ changes: { from, to: to + close, insert }, selection: { anchor: from + insert.length } });
        },
      })),
    };
  };
}

/**
 * Cria o editor. `notes()` devolve [{title, folder, path}] do cofre; `entries()` o que o
 * [[ sugere (notas e registros); `chipFor(nome)` o ícone e o status de uma página de
 * registro; `createPage(registro)` cria a página; `onChange(text)` a cada edição;
 * `onOpen(nome)` ao clicar numa [[ligação]]; `onSave()` com Ctrl+S.
 */
export function createEditor({ parent, doc, notes, entries, chipFor, createPage, onChange, onOpen, onSave, onOpenTask, onTaskLine, blockFor }) {
  // Conhecido: nota do cofre ou registro da Gestão (este ganha a página ao ser aberto).
  const known = () => new Set((entries ?? notes)().map((n) => n.title.toLowerCase()));
  return new EditorView({
    parent,
    state: EditorState.create({
      doc,
      extensions: [
        history(),
        drawSelection(),
        dropCursor(),
        indentOnInput(),
        closeBrackets(),
        highlightSelectionMatches(),
        search({ top: true }),
        EditorView.lineWrapping,
        markdown({ base: markdownLanguage, addKeymap: true }),
        syntaxHighlighting(highlight),
        livePreview(known, chipFor),
        taskRefs(onOpenTask),
        liveBlocks(blockFor),
        autocompletion({ override: [wikiCompletion(entries ?? notes, createPage)], icons: false }),
        placeholder("Escreva aqui. [[ liga outra nota, # marca uma etiqueta, - [ ] cria uma tarefa."),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => (onSave?.(), true) },
          ...closeBracketsKeymap,
          ...completionKeymap,
          ...searchKeymap,
          ...historyKeymap,
          ...defaultKeymap,
          indentWithTab,
        ]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            const remote = update.transactions.some((tr) => tr.annotation(fromServer));
            onChange?.(update.state.doc.toString(), { remote });
          }
          // Caixa nova sem marca: vira tarefa quando o cursor sai da linha (ou do editor).
          const before = update.startState;
          const lineBefore = before.doc.lineAt(Math.min(before.selection.main.head, before.doc.length));
          const moved = update.selectionSet && update.state.doc.lineAt(update.state.selection.main.head).number !== lineBefore.number;
          const left = update.focusChanged && !update.view.hasFocus;
          if ((moved || left) && OPEN_TASK.test(lineBefore.text) && !/\^t-[0-9a-f-]{36}\s*$/.test(lineBefore.text)) onTaskLine?.();
        }),
        EditorView.domEventHandlers({
          mousedown(event) {
            const link = event.target.closest(".cm-wikilink[data-note]");
            if (!link || event.button !== 0) return false;
            event.preventDefault();
            onOpen?.(link.dataset.note, { newTab: event.ctrlKey || event.metaKey });
            return true;
          },
        }),
        EditorView.contentAttributes.of({ spellcheck: "true", "aria-label": "Texto da nota" }),
      ],
    }),
  });
}
