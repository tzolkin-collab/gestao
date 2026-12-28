# Como contribuir

1. Abra uma issue contando o problema antes de uma mudança grande.
2. Faça um fork, crie um ramo e mude uma coisa por pull request.
3. Rode o que o CI roda:

```
python -m ruff format --check src tests
python -m ruff check src tests
python -m pytest
python scripts/fiscalizar.py
```

4. Mudou uma tela? Rode também `node scripts/verificar-celular.mjs` com o app aberto e veja as imagens que ele grava.

Mudança de comportamento vem com teste. Código, comentários e textos da tela são em português do Brasil. Nunca use dados reais em testes ou exemplos: nomes, e-mails e telefones são inventados (`example.com`).

Sua contribuição entra sob a mesma licença do projeto, a AGPL-3.0.

## Onde mexer

| Quero | Onde |
|---|---|
| Trocar nome, logo ou cores | `data/marca.json` e `data/tema.css`, sem tocar no código (`docs/personalizar.md`) |
| Criar uma lista ou uma tela nova | um pacote, sem tocar no código (`docs/pacotes.md`) |
| Mudar uma regra | `src/gestao/services/` |
| Mudar uma tela | `src/gestao/web/templates/` e `src/gestao/web/static/` |
