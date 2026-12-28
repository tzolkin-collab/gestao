# O app local em Rust

A passagem é por partes: cada rota só troca de lado quando responde igual ao app em Python e mais rápido. O servidor da nuvem (`gestao-servidor`) já é em Rust.

| Parte | Estado |
|---|---|
| Busca dentro das notas (`GET /api/vault/text`) | pronta, ainda não ligada ao app |
| Lista de notas e ligações | próxima |
| Leitura das coleções (`GET /api/c/...`) | depois |
| Escrita com log de mudanças | depois |
| Agentes, voz e área de trabalho | por último |

```
cd rust
cargo test
cargo run --release -- ../data/cofre        # http://127.0.0.1:8410
python ../scripts/comparar-rust.py          # compara com o Python num cofre de exemplo
```

Regras: atende só em `127.0.0.1`, sem `unsafe`, e um caso no comparador para cada rota.

Diferença conhecida: as expressões regulares usam o motor do Rust, que não aceita `(?=...)` nem `\1`. Nesses casos a busca volta vazia.
