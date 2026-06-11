# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Rastreamento de contextos ativos por conversa do bot."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db


class BotConversationContext(db.Model):
    """Associação entre conversa e versão de contexto selecionada pelo seletor.

    Cada registro representa uma seleção de contexto em um momento da conversa.
    O ciclo de vida de um contexto vai de ``active`` → ``historical`` (quando
    outro é promovido) ou → ``expired`` (quando invalidado por mudança de
    modalidade, datas ou encerramento de reserva).

    Attributes:
        id: PK.
        conversation_state_id: Conversa à qual o contexto pertence.
        topic_id: Versão exata do BotContextTopic selecionado.
        reserva_id: Reserva associada ao ciclo de contexto, quando aplicável.
        state: ``active``, ``historical`` ou ``expired``.
        origin: Como foi selecionado — ``selector``, ``fallback``, ``rule`` ou ``manual``.
        confidence: Score retornado pelo seletor (0.0–1.0).
        expiry_reason: Motivo da expiração, quando state=expired.
        selected_at: Quando o contexto foi ativado.
        expired_at: Quando o contexto foi invalidado.
        raw_selection_json: JSON bruto retornado pelo seletor para auditoria.
    """

    __tablename__ = "sistur_bot_conversation_contexts"

    id: Mapped[int] = mapped_column(primary_key=True)

    conversation_state_id: Mapped[int] = mapped_column(
        ForeignKey("sistur_bot_conversation_states.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("sistur_bot_context_topics.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reserva_id: Mapped[int | None] = mapped_column(
        ForeignKey("sistur_reservas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    state: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        index=True,
    )
    origin: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="selector",
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    expiry_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    raw_selection_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    feedback: Mapped[str | None] = mapped_column(String(30), nullable=True)
    feedback_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    selected_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    expired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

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

    conversation_state = relationship("BotConversationState", lazy="joined")
    topic = relationship("BotContextTopic", lazy="joined")

    def __repr__(self) -> str:
        return (
            f"<BotConversationContext conv={self.conversation_state_id}"
            f" topic={self.topic_id} state={self.state!r}>"
        )
