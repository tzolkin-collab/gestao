// As listas de um pacote na memória da página, com as mesmas respostas do gestão. Serve a quem
// experimenta no Marketplace e ao arquivo que roda fora daqui (services/package_page.py).
export function memory(lists, changed = () => {}) {
  const plain = (text) => String(text ?? "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const cents = (value) => Math.round((typeof value === "number" ? value : parseFloat(String(value).replace(/[R$\s.]/g, "").replace(",", ".")) || 0) * 100);

  function cell(field, value) {
    if (value === null || value === undefined || value === "") return [null, ""];
    const option = field.opcoes.find((o) => [plain(o.valor), plain(o.nome)].includes(plain(value)));
    if (option) return [option.valor, option.nome];
    if (field.tipo === "money") return [cents(value), (cents(value) / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" })];
    return [value, String(value)];
  }

  function write(list, record, data) {
    for (const [name, value] of Object.entries(data || {})) {
      const field = list.campos.find((f) => f.chave === name || plain(f.nome) === plain(name));
      if (!field) throw new Error(`Não existe o campo “${name}”.`);
      [record.valores[field.chave], record.textos[field.chave]] = cell(field, value);
      if (field.tipo === "title") record.titulo = String(value);
    }
    changed();
    return record;
  }

  return ({ op, lista, registro, dados }) => {
    const list = lista === "*" ? Object.values(lists)[0] : lists[lista];
    if (!list) throw new Error(`O app não tem permissão para “${lista}”.`);
    if (op === "listar") {
      const closed = ["concluida", "concluido", "pago"];
      const found = list.registros.filter((r) => (!dados?.abertos || !closed.includes(r.valores.status)) && plain(r.titulo).includes(plain(dados?.texto)));
      return { nome: list.nome, campos: list.campos, registros: found };
    }
    if (op === "criar") {
      const id = `novo-${Date.now().toString(36)}-${list.registros.length}`;
      const record = { id, titulo: "", criado: new Date().toISOString(), valores: {}, textos: {} };
      for (const field of list.campos) [record.valores[field.chave], record.textos[field.chave]] = cell(field, field.tipo === "status" ? field.opcoes[0]?.valor : null);
      list.registros.push(record);
      return write(list, record, dados);
    }
    const record = list.registros.find((r) => r.id === registro);
    if (op !== "editar" || !record) throw new Error("Registro não encontrado.");
    return write(list, record, dados);
  };
}
