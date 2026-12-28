// Cache local das notas e do catálogo (stale-while-revalidate com ETag).
// No celular pelo túnel, a nota abre na hora pelo cache e confere em segundo plano
// com If-None-Match (304 não trafega o corpo de novo).

const INDEX_KEY = "tz-note-cache-index:v1";
const NOTE_PREFIX = "tz-note-cache:v1:";
const CATALOG_KEY = "tz-note-catalog:v1";

function safeParse(raw, fallback) {
  try {
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

export function createNoteCache(storage, { maxNotes = 30 } = {}) {
  const readIndex = () => {
    const list = safeParse(storage?.getItem?.(INDEX_KEY), []);
    return Array.isArray(list) ? list.filter((p) => typeof p === "string") : [];
  };

  const writeIndex = (list) => {
    try {
      storage?.setItem?.(INDEX_KEY, JSON.stringify(list));
    } catch {
      // Sem espaço ou modo privado: segue sem cache.
    }
  };

  const dropNote = (path) => {
    if (!storage || !path) return;
    try {
      storage.removeItem(NOTE_PREFIX + path);
    } catch {
      // ignore
    }
    writeIndex(readIndex().filter((p) => p !== path));
  };

  const getNote = (path) => {
    if (!storage || !path) return null;
    const entry = safeParse(storage.getItem(NOTE_PREFIX + path), null);
    if (!entry || !entry.data) return null;
    return entry;
  };

  const setNote = (path, data, etag = null) => {
    if (!storage || !path || !data) return;
    const payload = JSON.stringify({ etag, data, at: Date.now() });
    let index = readIndex().filter((p) => p !== path);
    index.push(path);
    while (index.length > maxNotes) {
      const oldest = index.shift();
      try {
        storage.removeItem(NOTE_PREFIX + oldest);
      } catch {
        // ignore
      }
    }
    // Se bater a cota do navegador, descarta as notas mais antigas até caber.
    for (;;) {
      try {
        storage.setItem(NOTE_PREFIX + path, payload);
        writeIndex(index);
        return;
      } catch {
        const oldest = index.shift();
        if (!oldest || oldest === path) return;
        try {
          storage.removeItem(NOTE_PREFIX + oldest);
        } catch {
          // ignore
        }
      }
    }
  };

  const getCatalog = () => {
    if (!storage) return null;
    const entry = safeParse(storage.getItem(CATALOG_KEY), null);
    return entry?.data ? entry : null;
  };

  const setCatalog = (data, etag = null) => {
    if (!storage || !data) return;
    try {
      storage.setItem(CATALOG_KEY, JSON.stringify({ etag, data, at: Date.now() }));
    } catch {
      // ignore
    }
  };

  return { getNote, setNote, dropNote, getCatalog, setCatalog };
}

export async function fetchCached(url, etag, fetchImpl = globalThis.fetch) {
  const headers = etag ? { "If-None-Match": etag } : {};
  const response = await fetchImpl(url, { method: "GET", headers });
  if (response.status === 304) return { status: 304, etag, data: null };
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const message = typeof error.detail === "string" ? error.detail : `Erro ${response.status}`;
    throw new Error(message);
  }
  return {
    status: response.status,
    etag: response.headers?.get?.("etag") ?? null,
    data: await response.json(),
  };
}

export const noteCache = createNoteCache(globalThis.localStorage ?? null);
