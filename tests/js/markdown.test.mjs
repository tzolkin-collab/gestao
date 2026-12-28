// O Markdown das respostas: o endereço de um link não é mexido pelo itálico nem pelo riscado.
import assert from "node:assert/strict";
import { test } from "node:test";

import { renderMarkdown } from "../../src/gestao/web/static/js/markdown.js";

test("link com sublinhados no endereço continua inteiro", () => {
  const html = renderMarkdown("Veja [o doc](https://exemplo.com/a_b_c/d_e) e _isto_ também.");
  assert.match(html, /href="https:\/\/exemplo\.com\/a_b_c\/d_e"/);
  assert.match(html, /<em>isto<\/em>/);
  assert.doesNotMatch(html, /a<em>/);
});

test("dois links na mesma linha, com asterisco e til no endereço", () => {
  const html = renderMarkdown("[um](https://x.com/a*b*c) e [dois](https://x.com/~~y~~z)");
  assert.match(html, /href="https:\/\/x\.com\/a\*b\*c"/);
  assert.match(html, /href="https:\/\/x\.com\/~~y~~z"/);
  assert.doesNotMatch(html, /<del>|<em>/);
});

test("o texto do link ainda aceita negrito, e o HTML continua escapado", () => {
  const html = renderMarkdown('[**forte**](https://x.com/p) <script>alert("x")</script>');
  assert.match(html, /<a href="https:\/\/x\.com\/p"[^>]*><strong>forte<\/strong><\/a>/);
  assert.doesNotMatch(html, /<script>/);
});

test("numa resposta que chega aos poucos, só o último bloco muda", async () => {
  const { renderBlocks } = await import("../../src/gestao/web/static/js/markdown.js");
  const full = ["# Título", "", "Primeiro parágrafo com **negrito**.", "", "- um", "- dois", "", "```js", "const a = 1;", "```", "", "| a | b |", "|---|---|", "| 1 | 2 |", "", "Fim do texto."].join("\n");
  assert.equal(renderBlocks(full).join(""), renderMarkdown(full));
  let before = [];
  let early = 0; // mudou um bloco que já tinha dois depois dele: não pode
  let merged = 0; // o penúltimo mudou: só quando duas linhas viram uma tabela
  for (let size = 1; size <= full.length; size++) {
    const now = renderBlocks(full.slice(0, size));
    for (let at = 0; at < before.length - 1; at++) {
      if (now[at] === before[at]) continue;
      if (at < before.length - 2) early++;
      else merged++;
    }
    before = now;
  }
  assert.equal(early, 0);
  assert.ok(merged <= 2, `o penúltimo bloco mudou ${merged} vezes`);
  assert.equal(before.length, 6);
});

test("link para arquivo da máquina abre no leitor, com o caminho inteiro", () => {
  const html = renderMarkdown("Veja [a copy](file:///D:/tzolkin_ estrutura/meu%20doc_v2.md) e [o deck](C:\\obras\\deck_final.html), _ok_?");
  assert.match(html, /<a class="file-ref" data-work-open="D:\/tzolkin_ estrutura\/meu doc_v2\.md"[^>]*>a copy<\/a>/);
  assert.match(html, /data-work-open="C:\\obras\\deck_final\.html"[^>]*>o deck<\/a>/);
  assert.match(html, /<em>ok<\/em>/);
  assert.doesNotMatch(html, /href="file:|_<em>|<em> estrutura/);
});

test("a linha Para falar vira fala, sem o rótulo", () => {
  const html = renderMarkdown("Criei a tarefa.\n**Para falar:** Pronto, criei a tarefa.\n\nE o resto.");
  assert.match(html, /<p>Criei a tarefa\.<\/p><p class="spoken"[^>]*>Pronto, criei a tarefa\.<\/p><p>E o resto\.<\/p>/);
  assert.doesNotMatch(html, /Para falar/);
  assert.match(renderMarkdown("Isso é para falar: com calma."), /para falar/); // no meio da frase fica
});
