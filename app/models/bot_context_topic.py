# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Modelo do catálogo versionado de contextos selecionáveis pelo bot."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class BotContextTopic(db.Model):
    """Bloco de conhecimento selecionável para composição do prompt do bot.

    O conteúdo completo fica separado dos metadados compactos usados pelo
    seletor. Campos com sufixo ``_json`` armazenam arrays JSON em texto para
    manter compatibilidade entre MySQL/MariaDB e SQLite.

    Attributes:
        id: Chave primária da versão usada nas referências da conversa.
        slug: Identificador legível compartilhado pelas versões do contexto.
        title: Nome de exibição do contexto.
        selector_summary: Resumo curto enviado ao seletor.
        content: Regras e informações completas injetadas no prompt.
        topics_json: Tópicos cobertos pelo contexto.
        negative_topics_json: Tópicos que não pertencem ao contexto.
        sample_questions_json: Exemplos de perguntas compatíveis.
        applies_to_json: Modalidades às quais o contexto se aplica.
        dependencies_json: Slugs que devem acompanhar este contexto.
        conflicts_json: Slugs incompatíveis com este contexto.
        priority: Severidade do conteúdo no prompt.
        version: Versão do conteúdo para rastreabilidade.
        is_active: Indica se o contexto pode ser selecionado.
        source_category: Categoria legada de origem, quando aplicável.
        valid_from: Início opcional da vigência.
        valid_until: Fim opcional da vigência.
        created_at: Data UTC de criação.
        updated_at: Data UTC da última alteração.
    """

    __tablename__ = "sistur_bot_context_topics"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "slug",
            "version",
            name="uq_bot_context_topics_source_slug_version",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sistur_reserva_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slug: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    selector_summary: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    topics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    negative_topics_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    sample_questions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    applies_to_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    dependencies_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    conflicts_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="informational",
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        index=True,
    )
    source_category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        index=True,
    )
    valid_from: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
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
    source = db.relationship("ReservaSource", lazy="joined")

    def __repr__(self) -> str:
        return f"<BotContextTopic slug={self.slug!r} version={self.version}>"
