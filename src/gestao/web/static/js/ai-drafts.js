// O que está na caixa de mensagem pertence à conversa em que foi escrito: o texto e os
// anexos esperando o envio. Trocar de conversa guarda o que estava na caixa e traz o
// que a outra tinha. Sem DOM de propósito: roda em `node --test`.
//
// Com um `storage` (o localStorage), o texto guardado sobrevive a recarregar a página;
// os anexos não, porque são arquivos já enviados para uma pasta temporária.

const KEY = "ai-rascunhos";

export function createDrafts(storage = null) {
  const kept = new Map(); // conversa ("" é a sessão nova, ainda sem id) -> { text, files }
  const key = (chat) => chat ?? "";
  try {
    for (const [chat, text] of Object.entries(JSON.parse(storage?.getItem(KEY) || "{}"))) {
      if (typeof text === "string" && text.trim()) kept.set(chat, { text, files: [] });
    }
  } catch {
    // rascunho ilegível: começa sem nenhum
  }
  const persist = () => {
    if (!storage) return;
    const texts = {};
    for (const [chat, draft] of kept) if (draft.text.trim()) texts[chat] = draft.text;
    try {
      storage.setItem(KEY, JSON.stringify(texts));
    } catch {
      // armazenamento cheio ou bloqueado: o rascunho segue só na memória
    }
  };
  return {
    /** Sai de `from` deixando lá o que está na caixa (`current`); devolve o que `to`
     * tinha guardado. Na mesma conversa, devolve o próprio `current`. */
    swap(from, to, current) {
      if (key(from) === key(to)) return current;
      if (current.text.trim() || current.files.length) kept.set(key(from), { text: current.text, files: [...current.files] });
      else kept.delete(key(from));
      const back = kept.get(key(to)) ?? { text: "", files: [] };
      kept.delete(key(to));
      persist();
      return back;
    },
    /** A conversa foi excluída: o que estava guardado para ela some junto. */
    drop(chat) {
      kept.delete(key(chat));
      persist();
    },
  };
}
