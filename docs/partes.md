# As partes do sistema

| Parte | Onde está | Precisa de |
|---|---|---|
| App local: tarefas, financeiro, notas, chat das IAs | `src/gestao` | Python 3.12 |
| Janela, bandeja e widgets | `src/gestao/desktop*.py` | Windows, extra `desktop` |
| Wallpaper e Atom (voz, câmera, quadro) | `desktop_wallpaper.py`, `desktop_voice.py`, `services/atom_*.py`, `/wallpaper` | Windows |
| Controle do computador | `services/desktop.py` | Windows, ligado à mão |
| Navegador para os agentes | `extensao-navegador` | Chrome ou Edge |
| Servidor MCP: o seu agente usa os dados do app | `src/gestao/mcp_server.py` | nada além do app |
| Nuvem e PWA: celular com o PC desligado, conector remoto | repositório `gestao-servidor` (Rust) | servidor e MySQL |
| Pacotes: listas e telas novas sem código | `src/gestao/packages` | nada |

Só a primeira linha é obrigatória. Sem Windows, rode `python -m gestao` e use pelo navegador.
