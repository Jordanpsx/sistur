# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Modelo BotIntelligence — tabela de contexto dinâmico para o AI Bot (n8n/Gemini).

Cada linha representa uma categoria de conversa pertencente a um ReservaSource
e armazena a identidade do bot e as regras de negócio específicas daquele local.
O endpoint de contexto resolve o source por inbox_id/source_id antes de consultar
esta tabela.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


# ---------------------------------------------------------------------------
# Tabela de associação Many-to-Many — BotIntelligence ↔ ReservaSource
# ---------------------------------------------------------------------------

bot_intelligence_locations = db.Table(
    "sistur_bot_intelligence_locations",
    db.Column(
        "bot_intelligence_id",
        db.Integer,
        db.ForeignKey("sistur_bot_intelligence.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "source_id",
        db.Integer,
        db.ForeignKey("sistur_reserva_sources.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class BotIntelligence(db.Model):
    """Contexto dinâmico de IA por categoria de conversa.

    Cada linha define a personalidade e as regras do bot para um domínio
    específico (ex: reservas, gastronomia, vinhedo, geral).  O campo
    ``identity_json`` é armazenado como Text contendo JSON puro — lido e
    escrito pelo serviço; o banco não precisa de suporte nativo a JSON.

    Attributes:
        id: Chave primária.
        source_id: Local proprietário da categoria.
        category: Identificador único dentro do local.
        identity_json: JSON com a personalidade do bot para esta categoria
            (tom, nome, idioma, instruções de sistema, etc.).
        business_rules_text: Texto livre com regras de negócio (horários,
            restrições de idade, políticas de cancelamento, etc.).
        last_updated: Timestamp UTC da última atualização.
    """

    __tablename__ = "sistur_bot_intelligence"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "category",
            name="uq_bot_intelligence_source_category",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sistur_reserva_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Local proprietário desta categoria do Bot Intelligence",
    )

    category: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
        comment="Slug único da categoria (letras minúsculas, dígitos, hífen, underscore — máx. 100 chars)",
    )

    identity_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="JSON com personalidade do bot para esta categoria (nome, tom, instruções de sistema)",
    )

    business_rules_text: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Regras de negócio em texto livre (horários, restrições, políticas)",
    )

    last_updated: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        comment="Timestamp UTC da última atualização do registro",
    )

    # Venues/inboxes vinculados a este contexto (Many-to-Many via tabela de associação).
    # ReservaSource é referenciado por string para evitar import circular entre módulos.
    locations = db.relationship(
        "ReservaSource",
        secondary=bot_intelligence_locations,
        lazy="select",
    )
    source = db.relationship(
        "ReservaSource",
        foreign_keys=[source_id],
        lazy="joined",
    )

    def __repr__(self) -> str:
        return f"<BotIntelligence category={self.category!r}>"
