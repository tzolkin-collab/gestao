"""O arquivo de configuração da instalação (.env): ler e trocar uma variável, sem mostrar nada.

É um lugar só para gravar chaves: a tela Configurar, `python -m gestao.sync` e o instalador da
voz passam por aqui. O app da área de trabalho vê a mudança e religa o servidor sozinho.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from gestao.config import PROJECT_ROOT

FILE = PROJECT_ROOT / ".env"
_NAME = re.compile(r"GESTAO_[A-Z0-9_]+")


def variable(field: str) -> str:
    """O nome da variável de um campo de `config.Settings`."""
    return f"GESTAO_{field.upper()}"


def read(name: str, path: Path | None = None) -> str | None:
    path = path or FILE
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == name and value.strip():
            return value.strip()
    return None


def write(values: dict[str, str], path: Path | None = None) -> None:
    """Troca as variáveis dadas e preserva o resto, comentários inclusive. Valor vazio tira a linha.

    Grava num arquivo ao lado e troca de uma vez: uma queda no meio não perde as outras chaves.
    """
    path = path or FILE
    for name, value in values.items():
        if not _NAME.fullmatch(name) or any(char in value for char in "\r\n\0"):
            raise ValueError(f"{name} não pode ser gravada.")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    left = dict(values)
    kept = []
    for line in lines:
        name = line.partition("=")[0].strip()
        if name not in values:
            kept.append(line)
        elif value := left.pop(name, ""):
            kept.append(f"{name}={_quoted(value)}")
    kept += [f"{name}={_quoted(value)}" for name, value in left.items() if value]
    temp = path.with_name(path.name + ".novo")
    temp.write_text("\n".join(kept) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _quoted(value: str) -> str:
    """Aspas só quando o valor precisa: espaço, # ou aspas mudariam a leitura."""
    if not re.search(r"[\s#'\"\\]", value):
        return value
    # Entre aspas simples nada é interpretado, salvo a própria aspa e a barra.
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
