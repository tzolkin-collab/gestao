"""Log do app: o que acontece nos turnos dos agentes e nos laços de fundo.

Sai na saída de erro, que no aplicativo de desktop vai para `data/server.log`. O
uvicorn só configura os próprios loggers; sem isto, um `log.info` do app se perde.
"""

import logging
import sys
import time
from pathlib import Path

_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup() -> None:
    """Liga o logger `gestao` uma vez (o app é montado de novo a cada teste)."""
    logger = logging.getLogger("gestao")
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def to_file(log: Path) -> None:
    """O logger `gestao` num arquivo (o app de desktop roda no pythonw, sem saída de erro:
    sem isto, o que a janela, a bandeja, o wallpaper e a voz registram se perde)."""
    logger = logging.getLogger("gestao")
    if any(isinstance(h, logging.FileHandler) for h in logger.handlers):
        return
    rotate(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log, encoding="utf-8")
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def rotate(log: Path, keep: int = 5, days: int = 7, cap: int = 60) -> None:
    """Antes de começar um log novo, guarda os anteriores: `server.log` vira
    `server.1.log`, o `.1` vira `.2`. Ficam sempre os `keep` mais recentes e, além deles,
    tudo o que tem menos de `days` dias (até `cap` arquivos): num dia de muitos reinícios,
    seis aberturas cobriam poucas horas e o que aconteceu de manhã já não dava para conferir."""
    if not log.is_file() or log.stat().st_size == 0:
        return

    def old(number: int) -> Path:
        return log.with_name(f"{log.stem}.{number}{log.suffix}")

    limit = time.time() - days * 86400
    try:
        numbers = sorted(
            int(f.name[len(log.stem) + 1 : -len(log.suffix)])
            for f in log.parent.glob(f"{log.stem}.*{log.suffix}")
            if f.name[len(log.stem) + 1 : -len(log.suffix)].isdigit()
        )
        for number in reversed(numbers):
            aged = number >= keep and old(number).stat().st_mtime < limit
            if number >= cap or aged:
                old(number).unlink(missing_ok=True)
            else:
                old(number).replace(old(number + 1))
        log.replace(old(1))
    except OSError:
        return  # outro processo segura o arquivo: segue com o log atual
