// Rascunho e anexos por conversa: o que foi escrito numa não aparece na outra.
import assert from "node:assert/strict";
import { test } from "node:test";

import { createDrafts } from "../../src/gestao/web/static/js/ai-drafts.js";

test("trocar de conversa guarda o rascunho e volta com ele", () => {
  const drafts = createDrafts();
  const file = { path: "anexos/a.png" };
  assert.deepEqual(drafts.swap("a", "b", { text: "pela metade", files: [file] }), { text: "", files: [] });
  assert.deepEqual(drafts.swap("b", "a", { text: "da b", files: [] }), { text: "pela metade", files: [file] });
  assert.deepEqual(drafts.swap("a", "b", { text: "", files: [] }), { text: "da b", files: [] });
  // A caixa da "a" saiu vazia: não sobra rascunho velho dela.
  assert.deepEqual(drafts.swap("b", "a", { text: "", files: [] }), { text: "", files: [] });
});

test("a sessão nova tem o rascunho dela; a mesma conversa não troca nada", () => {
  const drafts = createDrafts();
  const current = { text: "ideia", files: [] };
  assert.equal(drafts.swap("a", "a", current), current);
  assert.equal(drafts.swap(null, undefined, current), current);
  drafts.swap(null, "a", current);
  assert.deepEqual(drafts.swap("a", null, { text: " ", files: [] }), { text: "ideia", files: [] });
});

test("a lista de anexos guardada não muda com a da caixa, e conversa excluída perde o rascunho", () => {
  const drafts = createDrafts();
  const files = [{ path: "um" }];
  drafts.swap("a", "b", { text: "", files });
  files.push({ path: "dois" });
  assert.equal(drafts.swap("b", "a", { text: "", files: [] }).files.length, 1);
  drafts.swap("a", "b", { text: "some", files: [] });
  drafts.drop("a");
  assert.deepEqual(drafts.swap("b", "a", { text: "", files: [] }), { text: "", files: [] });
});

test("com armazenamento, o texto de outra conversa volta depois de recarregar", () => {
  const data = new Map();
  const storage = { getItem: (k) => data.get(k) ?? null, setItem: (k, v) => data.set(k, v) };
  const first = createDrafts(storage);
  first.swap("a", "b", { text: "meio escrito", files: [{ name: "x.png" }] });
  const reloaded = createDrafts(storage); // a página recarregou
  assert.deepEqual(reloaded.swap("b", "a", { text: "", files: [] }), { text: "meio escrito", files: [] });
  assert.equal(data.get("ai-rascunhos"), "{}"); // devolvido à caixa, sai do guardado
});
