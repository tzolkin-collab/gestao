"""Conversas, mensagens e automações do WhatsApp, guardadas no banco do próprio app.

São tabelas locais (não são `Record`): não entram no log de mudanças nem vão para a
nuvem. A fonte é a Evolution; aqui fica a cópia que a tela lê. Tudo é separado por
`account`: "pessoal" (WhatsApp comum, por QR code) ou "oficial" (API da Meta).
"""

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Base, utcnow


class WaChat(Base):
    __tablename__ = "whatsapp_chats"

    account: Mapped[str] = mapped_column(String(20), primary_key=True)
    jid: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str] = mapped_column(default="")
    picture: Mapped[str] = mapped_column(Text, default="")
    last_text: Mapped[str] = mapped_column(Text, default="")
    last_from_me: Mapped[bool] = mapped_column(default=False)
    last_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, index=True
    )
    unread: Mapped[int] = mapped_column(default=0)
    # Tudo até aqui já foi visto: mensagem recebida depois disto conta como não lida.
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # O histórico desta conversa já foi puxado da Evolution ao abrir.
    filled: Mapped[bool] = mapped_column(default=False)


class WaMessage(Base):
    __tablename__ = "whatsapp_messages"

    account: Mapped[str] = mapped_column(String(20), primary_key=True)
    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    jid: Mapped[str] = mapped_column(String(120), index=True)
    from_me: Mapped[bool] = mapped_column(default=False)
    kind: Mapped[str] = mapped_column(String(20), default="text")
    text: Mapped[str] = mapped_column(Text, default="")
    mime: Mapped[str] = mapped_column(default="")
    file_name: Mapped[str] = mapped_column(default="")
    # Em grupo: quem mandou.
    sender: Mapped[str] = mapped_column(default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    # Caminho do arquivo já baixado, relativo à pasta de mídia.
    media_path: Mapped[str] = mapped_column(default="")
    # O que foi falado no áudio. Aceita vazio: é assim que entra num banco já criado.
    transcript: Mapped[str | None] = mapped_column(Text, default="")


class WaAccess(Base):
    """Uma conversa que o usuário liberou para os agentes lerem. Sem linha aqui, nenhum
    agente a vê. `seen_at`: até onde a triagem já olhou."""

    __tablename__ = "whatsapp_agent_access"

    account: Mapped[str] = mapped_column(String(20), primary_key=True)
    jid: Mapped[str] = mapped_column(String(120), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WaDraft(Base):
    """Uma resposta preparada por um agente. `state`: pending (espera o usuário), sent
    (ele aprovou e foi) ou ignored."""

    __tablename__ = "whatsapp_drafts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account: Mapped[str] = mapped_column(String(20))
    jid: Mapped[str] = mapped_column(String(120), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    why: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(40), default="")
    state: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class WaAutomation(Base):
    """Uma resposta automática: quando uma mensagem recebida bate com o gatilho, o app
    responde sozinho. `trigger`: any (toda mensagem), keyword (contém uma das palavras),
    first (primeira mensagem da pessoa) ou hours (fora do expediente `start`–`end`)."""

    __tablename__ = "whatsapp_automations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(default="")
    active: Mapped[bool] = mapped_column(default=False)
    trigger: Mapped[str] = mapped_column(String(20), default="keyword")
    words: Mapped[str] = mapped_column(Text, default="")
    start: Mapped[str] = mapped_column(String(5), default="09:00")
    end: Mapped[str] = mapped_column(String(5), default="18:00")
    reply: Mapped[str] = mapped_column(Text, default="")
    # Não responde de novo à mesma pessoa antes de passar este tempo.
    cooldown_minutes: Mapped[int] = mapped_column(default=60)
    runs: Mapped[int] = mapped_column(default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WaAutomationRun(Base):
    """Cada vez que uma automação respondeu (ou tentou): é o histórico dela e o que
    segura o intervalo por pessoa."""

    __tablename__ = "whatsapp_automation_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    automation_id: Mapped[int] = mapped_column(index=True)
    account: Mapped[str] = mapped_column(String(20))
    jid: Mapped[str] = mapped_column(String(120), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ok: Mapped[bool] = mapped_column(default=True)
    detail: Mapped[str] = mapped_column(default="")
