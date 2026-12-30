#!/bin/sh
# Instala ou atualiza o Tzolkin Gestão no macOS e no Linux. Rode na pasta do projeto:
#
#     ./instalar.sh [--exemplos]
#
# Fora do Windows o app abre no navegador: a janela própria, os widgets, o wallpaper e o Atom
# dependem do Windows. Pode ser repetido: seus dados, em data/, não são tocados.
set -eu
cd "$(dirname "$0")"

base=""
for tentativa in python3.13 python3.12 python3; do
    if command -v "$tentativa" >/dev/null 2>&1 &&
        "$tentativa" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
        base=$tentativa
        break
    fi
done
if [ ! -x .venv/bin/python ]; then
    if [ -z "$base" ]; then
        echo "Falta o Python 3.12 ou mais novo: https://www.python.org/downloads/" >&2
        exit 1
    fi
    echo "1/2 Preparando a pasta do app"
    "$base" -m venv .venv || {
        echo "No Debian e no Ubuntu, instale também o pacote python3-venv." >&2
        exit 1
    }
fi
echo "2/2 Baixando as bibliotecas"
.venv/bin/python -m pip install --quiet --disable-pip-version-check -e .
if [ "${1:-}" = "--exemplos" ]; then .venv/bin/python -m gestao.seed; fi

echo
echo "Pronto. Para abrir:  .venv/bin/python -m gestao"
echo "Depois, no navegador: http://127.0.0.1:8400"
