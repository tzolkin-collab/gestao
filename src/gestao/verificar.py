"""O que está pronto e o que falta nesta instalação: `python -m gestao.verificar`."""

import re
import sys

from gestao.config import Settings
from gestao.services import setup

_MARKS = {setup.READY: "ok   ", setup.MISSING: "falta", setup.WAITING: "espera"}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings()
    print(f"Tzolkin Gestão com Python {sys.version.split()[0]}\n")
    for row in setup.overview(settings):
        part = row["part"]
        print(f"[{_MARKS[row['state']]:<6}] {part.title}: {row['said']}")
        if row["state"] == setup.MISSING:
            for number, step in enumerate(part.steps, 1):
                print(f"         {number}. {re.sub(r'<[^>]+>', '', step)}")
            if part.command:
                print(f"         {part.command}")
    print(f"\nCom o app aberto: http://127.0.0.1:{settings.port}/configurar")


if __name__ == "__main__":
    main()
