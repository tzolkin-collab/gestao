# Segurança

Achou uma falha? Não abra uma issue pública. Use **Security › Report a vulnerability** neste repositório e diga a versão, os passos e o que dá para fazer com a falha.

## O que o app supõe

- O servidor escuta só em `127.0.0.1` e **não tem login**. Não exponha a porta na rede; o acesso de fora passa pelo servidor em nuvem, que tem conta e aparelhos pareados.
- Os agentes de IA rodam com as permissões do seu usuário. O controle do computador vem desligado e pede aprovação por programa.
- Chaves ficam no `.env` ou no banco local (`data/`), fora do Git.
