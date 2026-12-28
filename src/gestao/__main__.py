"""Ponto de entrada: `python -m gestao` ou o comando `gestao`."""

import argparse

import uvicorn

from gestao.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="gestao", description="Sobe o servidor local.")
    parser.add_argument("--reload", action="store_true", help="recarrega ao editar o código")
    args = parser.parse_args()

    settings = Settings()
    uvicorn.run(
        "gestao.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
