import test from "node:test";
import assert from "node:assert/strict";

import { createNoteCache, fetchCached } from "../../src/gestao/web/static/js/note-cache.js";

function memoryStorage(limit = Infinity) {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => {
      if (map.size >= limit && !map.has(k)) throw new Error("QuotaExceededError");
      map.set(k, String(v));
    },
    removeItem: (k) => map.delete(k),
    size: () => map.size,
  };
}

test("guarda, devolve e limita o cache de notas por LRU", () => {
  const store = memoryStorage();
  const cache = createNoteCache(store, { maxNotes: 2 });
  cache.setNote("A.md", { path: "A.md", text: "a" }, '"e1"');
  cache.setNote("B.md", { path: "B.md", text: "b" }, '"e2"');
  cache.setNote("C.md", { path: "C.md", text: "c" }, '"e3"');

  assert.equal(cache.getNote("A.md"), null);
  assert.equal(cache.getNote("B.md").etag, '"e2"');
  assert.equal(cache.getNote("C.md").data.text, "c");

  cache.dropNote("B.md");
  assert.equal(cache.getNote("B.md"), null);
});

test("guarda e devolve o catálogo com ETag", () => {
  const cache = createNoteCache(memoryStorage());
  cache.setCatalog({ notes: [{ path: "A.md" }], records: [] }, '"cat1"');
  const got = cache.getCatalog();
  assert.equal(got.etag, '"cat1"');
  assert.equal(got.data.notes.length, 1);
});

test("fetchCached manda If-None-Match e trata 304 e 200", async () => {
  const calls = [];
  const fakeFetch = async (url, init) => {
    calls.push({ url, headers: init.headers });
    if (init.headers["If-None-Match"] === '"abc"') {
      return { status: 304, ok: false };
    }
    return {
      status: 200,
      ok: true,
      headers: new Map([["etag", '"abc"']]),
      json: async () => ({ path: "A.md", text: "oi" }),
    };
  };

  const first = await fetchCached("/api/vault/note?path=A.md", null, fakeFetch);
  assert.equal(first.status, 200);
  assert.equal(first.etag, '"abc"');
  assert.equal(first.data.text, "oi");

  const second = await fetchCached("/api/vault/note?path=A.md", first.etag, fakeFetch);
  assert.equal(second.status, 304);
  assert.equal(second.data, null);
  assert.equal(calls[1].headers["If-None-Match"], '"abc"');
});
