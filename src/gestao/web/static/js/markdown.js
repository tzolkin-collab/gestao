// Markdown das respostas dos agentes. Escapa todo o HTML antes de formatar, então
// nada do texto vira tag: só títulos, listas, código, citações, tabelas e links http.

import { highlight, langLabel } from "./code-colors.js";

const escapeHtml = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const unescapeHtml = (s) => s.replace(/&quot;/g, '"').replace(/&gt;/g, ">").replace(/&lt;/g, "<").replace(/&amp;/g, "&");

/** Um bloco de código: o nome da linguagem e Copiar no topo, e o código com cores. */
function codeBlock(lang, escapedLines) {
  const label = langLabel(lang);
  const code = highlight(unescapeHtml(escapedLines.join("\n")), lang);
  return `<pre data-lang="${lang}"><div class="code-head"><span>${escapeHtml(label)}</span><button type="button" class="copy-code" data-copy-code>Copiar</button></div><code>${code}</code></pre>`;
}

// O caminho de um link de arquivo, pronto para um atributo: sem os %20 do endereço.
function filePath(raw) {
  let path = raw;
  try {
    path = decodeURIComponent(raw);
  } catch {
    // um "%" solto no nome do arquivo: fica como veio
  }
  return path.replace(/"/g, "&quot;");
}

function inline(text) {
  const codes = [];
  let out = text.replace(/`([^`\n]+)`/g, (_, c) => `\u0000${codes.push(c) - 1}\u0000`);
  // O endereço do link sai do texto antes do itálico e do riscado: senão um
  // "a_b_c" ou "~~" dentro da URL virava <em>/<del> e o link quebrava.
  const urls = [];
  out = out.replace(/\]\((https?:\/\/[^\s)]+)\)/g, (_, url) => `](\u0001${urls.push(url) - 1}\u0001)`);
  // Link para arquivo da máquina (file:///… ou C:\…): o clique abre o arquivo no leitor da
  // aba Arquivos. O caminho também sai do texto antes do itálico (pastas têm "_").
  const files = [];
  out = out.replace(/\]\((?:file:\/\/\/?([^)\n]+)|([A-Za-z]:[\\/][^)\n]+))\)/g, (_, uri, plain) => `](\u0002${files.push(filePath(uri ?? plain)) - 1}\u0002)`);
  out = out
    // Negrito pode ter itálico dentro (**texto *assim* aqui**).
    .replace(/\*\*((?:[^*\n]|\*(?!\*))+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/(^|\W)_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>")
    .replace(/~~([^~\n]+)~~/g, "<del>$1</del>")
    .replace(/\[([^\]\n]+)\]\(\u0001(\d+)\u0001\)/g, (_, label, i) => `<a href="${urls[Number(i)]}" target="_blank" rel="noopener noreferrer">${label}</a>`)
    .replace(/\[([^\]\n]+)\]\(\u0002(\d+)\u0002\)/g, (_, label, i) => `<a class="file-ref" data-work-open="${files[Number(i)]}" title="${files[Number(i)]}">${label}</a>`)
    .replace(/\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]/g, (_, target, label) => `<a class="wikilink" data-note="${target}.md">${label ?? target}</a>`);
  return out.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[Number(i)]}</code>`);
}

function table(rows) {
  const cells = (row) => row.replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
  const head = cells(rows[0]);
  const body = rows.slice(2).map(cells);
  return `<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${body
    .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
    .join("")}</tbody></table>`;
}

const SPOKEN = /^[\s*_]*Para falar[\s*_]*:[\s*_]*(.*)$/i;

export const renderMarkdown =(source) => renderBlocks(source).join("");

/** O mesmo HTML, um item por bloco (parágrafo, lista, código, tabela…). Quem desenha
 * uma resposta que ainda chega compara bloco a bloco e só troca o que mudou. */
export function renderBlocks(source) {
  const lines = escapeHtml(source.replace(/\r\n/g, "\n")).split("\n");
  const html = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^```(\S*)/);
    if (fence) {
      const code = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
      i++;
      html.push(codeBlock(fence[1], code));
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = Math.min(heading[1].length + 1, 5);
      html.push(`<h${level}>${inline(heading[2])}</h${level}>`);
      i++;
      continue;
    }
    if (/^\s*([-*_])\s*\1\s*\1[\s\1]*$/.test(line)) {
      html.push("<hr>");
      i++;
      continue;
    }
    if (line.startsWith("|") && lines[i + 1]?.match(/^\|?\s*:?-{2,}/)) {
      const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(lines[i++]);
      html.push(table(rows));
      continue;
    }
    if (line.startsWith("&gt;")) {
      const quote = [];
      while (i < lines.length && lines[i].startsWith("&gt;")) quote.push(lines[i++].replace(/^&gt;\s?/, ""));
      html.push(`<blockquote>${inline(quote.join("<br>"))}</blockquote>`);
      continue;
    }
    const item = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
    if (item) {
      const ordered = /\d/.test(item[2]);
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (m) {
          const task = m[3].match(/^\[( |x)\]\s+(.*)$/i);
          items.push(task ? `<li class="task"><input type="checkbox" disabled${task[1] !== " " ? " checked" : ""}> ${inline(task[2])}</li>` : `<li${m[1].length >= 2 ? ' class="sub"' : ""}>${inline(m[3])}</li>`);
          i++;
        } else if (lines[i].match(/^\s{2,}\S/) && items.length) {
          items[items.length - 1] = items[items.length - 1].replace(/<\/li>$/, ` ${inline(lines[i].trim())}</li>`);
          i++;
        } else break;
      }
      html.push(ordered ? `<ol>${items.join("")}</ol>` : `<ul>${items.join("")}</ul>`);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    // "Para falar: …" é a linha que a voz lê: sai sem o rótulo, marcada como fala.
    const spoken = line.match(SPOKEN);
    if (spoken) {
      if (spoken[1].trim()) html.push(`<p class="spoken" title="O que foi dito em voz alta">${inline(spoken[1].trim())}</p>`);
      i++;
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !SPOKEN.test(lines[i]) &&!/^(```|#{1,4}\s|\s*([-*+]|\d+[.)])\s|&gt;|\|)/.test(lines[i])) para.push(lines[i++]);
    if (!para.length) para.push(lines[i++]);
    html.push(`<p>${inline(para.join("<br>"))}</p>`);
  }
  return html;
}
