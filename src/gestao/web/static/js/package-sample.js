// O gestão de faz de conta: responde à tela de um app que ainda não foi instalado, só com os
// registros de exemplo do pacote. Tudo fica na memória desta página e some ao fechar.
import { memory } from "../pacote/exemplo.js";
import { toast } from "./core.js";

export function sample(frame, lists) {
  const answer = memory(lists);
  const say = (message) => frame.contentWindow?.postMessage(message, "*");
  const hear = ({ source, data }) => {
    if (source !== frame.contentWindow || !data?.pedido) return;
    try {
      let said = null;
      if (data.op === "avisar") toast(String(data.texto).slice(0, 200));
      else if (data.op === "abrir") toast("Depois de instalar, isto abre o registro de verdade.");
      else if (data.op === "chamar") throw new Error("Depois de instalar e colar a chave, isto fala com o serviço de verdade.");
      else said = answer(data);
      say({ pedido: data.pedido, resposta: structuredClone(said ?? null) });
    } catch (error) {
      toast(error.message);
      say({ pedido: data.pedido, erro: error.message });
    }
  };
  addEventListener("message", hear);
  return () => removeEventListener("message", hear);
}
