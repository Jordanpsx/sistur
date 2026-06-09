# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Configuração independente do Bot Intelligence por local."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db


class BotVenueConfig(db.Model):
    """Configuração global da instância do bot associada a um ReservaSource.

    Attributes:
        id: Chave primária.
        source_id: Local ao qual esta instância pertence.
        identity_json: JSON com personalidade global do bot (nome, idioma, tom, persona, etc.).
        tools_json: JSON com configuração de ferramentas (active_tools, temperature, memory_ttl_hours).
        global_rules_json: Seções JSON do bloco global do local.
        agent_routing_json: Regras JSON de encaminhamento humano do local.
        is_active: Liga ou desliga somente esta instância.
        created_at: Data UTC de criação.
        updated_at: Data UTC da última alteração.
    """

    __tablename__ = "sistur_bot_venue_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sistur_reserva_sources.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    identity_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="JSON com personalidade global do bot para este local (nome, tom, persona, etc.)",
    )
    tools_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="JSON com configuração global de ferramentas (active_tools, temperature, memory_ttl_hours)",
    )
    global_rules_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_routing_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    source = relationship("ReservaSource", lazy="joined")

    def __repr__(self) -> str:
        return f"<BotVenueConfig source_id={self.source_id} active={self.is_active}>"
