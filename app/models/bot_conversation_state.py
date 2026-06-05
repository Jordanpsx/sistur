# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Estado estruturado de conversas atendidas pelo bot."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class BotConversationState(db.Model):
    """Estado persistido de uma conversa externa, normalmente Chatwoot.

    Esta tabela é a primeira camada para tirar decisões críticas do LLM:
    o n8n passa fatos observáveis da conversa e o Sistur mantém um estado
    consultável, versionável por conversa e próprio para evoluir para drafts.
    """

    __tablename__ = "sistur_bot_conversation_states"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "conversation_id",
            name="uq_bot_conversation_state_provider_conversation",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)

    provider: Mapped[str] = mapped_column(String(50), nullable=False, default="chatwoot")
    conversation_id: Mapped[str] = mapped_column(String(100), nullable=False)
    inbox_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    contact_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    customer_phone: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    customer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    customer_document: Mapped[str | None] = mapped_column(String(30), nullable=True)

    current_intent: Mapped[str | None] = mapped_column(String(80), nullable=True)
    current_step: Mapped[str | None] = mapped_column(String(80), nullable=True)

    draft_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_quote_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    last_reservation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    awaiting_confirmation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    awaiting_payment_method: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    handoff_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    completion_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)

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
        index=True,
    )

    def __repr__(self) -> str:
        return f"<BotConversationState provider={self.provider!r} conversation_id={self.conversation_id!r}>"
