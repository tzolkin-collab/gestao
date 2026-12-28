# Deixar o app com a sua cara

Tudo fica em `data/`, que o Git ignora: atualizar o app não apaga a sua marca. Dá para editar à mão ou pedir à IA do próprio app. A mudança aparece na próxima tela aberta.

## Nome, logo e dono

`data/marca.json`:

```json
{ "nome": "Minha Empresa", "dono": "Ana", "logo": "logo.svg", "assistente": "Atom" }
```

O logo vai em `data/marca/logo.svg` (também aceita png, jpg e webp). `dono` é como os agentes chamam você. `assistente` é o nome que chama a voz, numa palavra só. O título da janela e o nome da voz mudam ao reabrir o app.

## Tema

`data/tema.css` é lido por último, então vence as folhas do app. As cores são tokens, listados em `src/gestao/web/static/css/tokens.css`:

```css
:root { --accent: #6b2fd9; --accent-hover: #5a22bd; --link: #6b2fd9; }
[data-theme="dark"] { --accent: #b794ff; --accent-fg: #1a1a1a; }
```

Para voltar ao original, apague o arquivo.

## O que fica

O crédito, com o logo e o nome Tzolkin, no pé do menu e em `/sobre`, é o aviso de autoria. A licença pede que versões modificadas o preservem em `/sobre`.
