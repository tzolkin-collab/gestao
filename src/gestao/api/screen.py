"""O que só a tela do app pode pedir à API."""

from urllib.parse import urlparse

from fastapi import HTTPException, Request


def from_screen(request: Request) -> None:
    """Apagar é só pela tela. O navegador manda `Origin` em todo DELETE; um agente que chama
    a API pelo terminal não manda. Sem isto a regra "não há exclusão" valia nas ferramentas
    e não na API: um agente apagou 18 conversas por ela, outro deixou duplicatas por achar
    que não podia. Agora os dois recebem a mesma resposta."""
    origin = request.headers.get("origin")
    if not origin or urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(
            403,
            "Apagar é só pela tela do app. Se algo deve ser apagado, diga ao usuário o quê "
            "e por quê; ele apaga.",
        )
