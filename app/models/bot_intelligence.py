# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Modelo BotIntelligence — tabela de contexto dinâmico para o AI Bot (n8n/Gemini).

Cada linha representa uma categoria de conversa ('reserva', 'gastronomia', etc.)
e armazena a identidade do bot e as regras de negócio específicas para aquela
categoria.  O endpoint GET /api/v1/bot/context?category=<cat> consome esta tabela
e enriquece a resposta com dados em tempo real das tabelas de domínio (Reservas,
Estoque, etc.).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Text, UniqueConstraint, event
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
        category: Identificador único da categoria (ex: 'reserva', 'vinhedo').
        identity_json: JSON com a personalidade do bot para esta categoria
            (tom, nome, idioma, instruções de sistema, etc.).
        business_rules_text: Texto livre com regras de negócio (horários,
            restrições de idade, políticas de cancelamento, etc.).
        last_updated: Timestamp UTC da última atualização.
    """

    __tablename__ = "sistur_bot_intelligence"
    __table_args__ = (
        UniqueConstraint("category", name="uq_bot_intelligence_category"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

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

    def __repr__(self) -> str:
        return f"<BotIntelligence category={self.category!r}>"


# ---------------------------------------------------------------------------
# SQLAlchemy Event Listeners — n8n Push Sync
# ---------------------------------------------------------------------------


@event.listens_for(BotIntelligence, "after_insert")
def _bot_after_insert(mapper, connection, target):
    """Dispara ping n8n após inserção de nova categoria de contexto de bot.

    Args:
        mapper: SQLAlchemy mapper (não utilizado).
        connection: Conexão de banco de dados (não utilizada).
        target: Instância de BotIntelligence recém-inserida.
    """
    try:
        from app.services.n8n_sync import ping, serialize_context
        ping("create", "context", serialize_context(target))
    except Exception:
        pass  # nunca bloquear o save por falha de webhook


@event.listens_for(BotIntelligence, "after_update")
def _bot_after_update(mapper, connection, target):
    """Dispara ping n8n após atualização de uma categoria de contexto de bot.

    Args:
        mapper: SQLAlchemy mapper (não utilizado).
        connection: Conexão de banco de dados (não utilizada).
        target: Instância de BotIntelligence atualizada.
    """
    try:
        from app.services.n8n_sync import ping, serialize_context
        ping("update", "context", serialize_context(target))
    except Exception:
        pass


@event.listens_for(BotIntelligence, "after_delete")
def _bot_after_delete(mapper, connection, target):
    """Dispara ping n8n após remoção permanente de uma categoria de contexto de bot.

    Args:
        mapper: SQLAlchemy mapper (não utilizado).
        connection: Conexão de banco de dados (não utilizada).
        target: Instância de BotIntelligence removida.
    """
    try:
        from app.services.n8n_sync import ping
        ping("delete", "context", {"id": target.id, "category": target.category})
    except Exception:
        pass
