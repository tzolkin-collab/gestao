"""O que os apps YouTube e Instagram guardam: vídeos, comentários, regras e a agenda."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from gestao.models.base import Base, utcnow

_When = DateTime(timezone=True)


class SocialMedia(Base):
    """Um vídeo ou post da conta, com os números da última leitura."""

    __tablename__ = "social_media"

    network: Mapped[str] = mapped_column(String(20), primary_key=True)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    thumb: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="")
    privacy: Mapped[str] = mapped_column(String(20), default="")
    published_at: Mapped[datetime | None] = mapped_column(_When, default=None)
    views: Mapped[int | None] = mapped_column(default=None)
    likes: Mapped[int | None] = mapped_column(default=None)
    comments: Mapped[int | None] = mapped_column(default=None)
    # Quantos comentários havia na última vez que os lemos: igual, não lê de novo.
    comments_read: Mapped[int | None] = mapped_column(default=None)
    retention: Mapped[float | None] = mapped_column(default=None)
    # Visualizações por dia ({"2026-12-29": 120}), para saber quanto cresceu na semana.
    history: Mapped[dict[str, int]] = mapped_column(JSON, default=dict)
    seen_at: Mapped[datetime] = mapped_column(_When, default=utcnow)


class SocialRule(Base):
    """Uma automação de comentários. `auto` desligado: ela só prepara, e a pessoa aprova."""

    __tablename__ = "social_rules"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    network: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    active: Mapped[bool] = mapped_column(default=False)
    auto: Mapped[bool] = mapped_column(default=False)
    words: Mapped[str] = mapped_column(Text, default="")
    public_text: Mapped[str] = mapped_column(Text, default="")
    # Só no Instagram: a mensagem privada e, se pede para seguir, o que vem depois.
    dm_text: Mapped[str] = mapped_column(Text, default="")
    ask_follow: Mapped[bool] = mapped_column(default=False)
    reply_words: Mapped[str] = mapped_column(Text, default="")
    link_text: Mapped[str] = mapped_column(Text, default="")
    remind_text: Mapped[str] = mapped_column(Text, default="")
    remind_button: Mapped[str] = mapped_column(String(20), default="")
    # Comentário mais velho que isto é histórico: não responde.
    since: Mapped[datetime | None] = mapped_column(_When, default=None)


class SocialComment(Base):
    """Um comentário lido e o que foi feito com ele. A chave única é o que impede de tratar
    o mesmo comentário duas vezes."""

    __tablename__ = "social_comments"
    __table_args__ = (UniqueConstraint("network", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    network: Mapped[str] = mapped_column(String(20), index=True)
    external_id: Mapped[str] = mapped_column(String(120))
    media_id: Mapped[str] = mapped_column(String(80), index=True, default="")
    author: Mapped[str] = mapped_column(String(120), default="")
    # Aceita vazio para entrar sozinha num banco que já existe (ver db.py).
    photo: Mapped[str | None] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(_When, default=utcnow)
    # new, pending, queued, sending, waiting, done, ignored, failed, unsure, expired
    state: Mapped[str] = mapped_column(String(20), index=True, default="new")
    rule_id: Mapped[int | None] = mapped_column(default=None)
    dm_text: Mapped[str] = mapped_column(Text, default="")
    public_text: Mapped[str] = mapped_column(Text, default="")
    # O que já saiu: "dm", "public", "link". Uma queda no meio não repete o que foi.
    sent: Mapped[list[str]] = mapped_column(JSON, default=list)
    person_id: Mapped[str] = mapped_column(String(80), default="")
    last_message: Mapped[str] = mapped_column(String(300), default="")
    tries: Mapped[int] = mapped_column(default=0)
    next_try: Mapped[datetime | None] = mapped_column(_When, default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(_When, default=None)


class SocialPost(Base):
    """Uma publicação da agenda. Nada sai sem `approved`, que só a tela marca."""

    __tablename__ = "social_posts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    network: Mapped[str] = mapped_column(String(20), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    # YouTube: o nome do arquivo em data/media/redes. Instagram: um endereço público.
    media: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    publish_at: Mapped[datetime | None] = mapped_column(_When, default=None)
    # draft, approved, sending, scheduled, done, failed, late, unsure
    state: Mapped[str] = mapped_column(String(20), default="draft")
    external_id: Mapped[str] = mapped_column(String(80), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(_When, default=utcnow)
