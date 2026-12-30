# O que as IAs podem fazer no gestão

As IAs têm todas as ações da tela. Você escolhe, por ação, em
**IA › Configurações › Permissões**:

| Modo | O que acontece |
|---|---|
| Perguntar antes | vira um pedido em **Pedidos da IA**, com o que vai sair escrito; roda quando você toca em **Fazer** |
| Fazer direto | roda na hora e fica no histórico de pedidos |
| Desligado | a IA ouve que não pode |

De fábrica, excluir, enviar, publicar, instalar e mudar o que está no ar perguntam. Criar
nota, rascunho ou regra desligada vai direto.

- O sim vale só para o que estava escrito. Se o texto mudou depois, a IA pede de novo.
- Cada pedido roda uma vez e vence em 7 dias.
- **Pedidos de fora do PC** (o conector no claude.ai) perguntam sempre, até você mudar.
- Os modos só mudam na tela do PC. Os pedidos você decide no PC ou no celular.

Ficam só com você: chaves e senhas, conectar contas e as próprias permissões.

> **Fazer direto** tem um risco: a IA lê textos de estranhos (comentários, mensagens, páginas)
> e um deles pode tentar mandá-la agir. Deixe direto só o que você não se importa de desfazer.

## Para quem programa

As ações ficam em `services/agent_actions.py`. Cada uma aponta para a rota que o botão da tela
usa, então vale a mesma conferência. No MCP são três ferramentas: `acoes` (lista, campos e no
que deu um pedido), `agir` (faz) e `redes_ler` (YouTube e Instagram).
