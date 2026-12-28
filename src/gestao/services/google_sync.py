"""O que roda depois da agenda do Google, sozinho a cada sincronização e no botão:
contatos, convidados que viram contatos, chamadas do Meet e as páginas que ligam
pessoas e reuniões no cofre. Uma parte que falha não impede as outras."""

from __future__ import annotations

import logging
import threading

from sqlalchemy.orm import Session

from gestao.integrations.google import GoogleConnector
from gestao.services import contact_identity, contact_links, contact_mail, meet_sync
from gestao.services.vault import Vault

log = logging.getLogger(__name__)
# A sincronização automática e o botão não rodam juntos (o SQLite aceita um escritor).
_RUNNING = threading.Lock()


def after_calendar(google: GoogleConnector, session: Session, vault: Vault) -> str:
    """Roda tudo e devolve uma frase curta para o aviso."""
    with _RUNNING:
        return _after_calendar(google, session, vault)


def _after_calendar(google: GoogleConnector, session: Session, vault: Vault) -> str:
    parts: list[str] = []
    try:
        parts.append(f"Contatos: {google.import_contacts(session).message}")
        session.commit()
    except Exception as error:  # a API de contatos fora do ar não para o resto
        session.rollback()
        log.warning("contatos do Google: %s", error)
        parts.append("Contatos: não deu para buscar agora.")
    try:
        created = contact_links.link(session, google.account(session) or "")
        contact_identity.tidy(session)  # o mesmo nome chegando por dois lados
        session.commit()
        if created:
            parts.append(f"{created} convidado(s) das reuniões virou(aram) contato.")
    except Exception as error:
        session.rollback()
        log.warning("convidados como contatos: %s", error)
    try:  # quem ficou sem e-mail: o endereço pode estar na caixa de entrada
        parts.append(contact_mail.run(google, session))
        session.commit()
    except Exception as error:
        session.rollback()
        log.warning("e-mails no Gmail: %s", error)
    parts.append(meet_sync.run(google, session, vault))
    try:
        contact_links.refresh_pages(session, vault)
        session.commit()
    except Exception as error:
        session.rollback()
        log.warning("páginas dos contatos: %s", error)
    return " ".join(parts)
