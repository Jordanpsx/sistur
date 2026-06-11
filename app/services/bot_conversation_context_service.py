# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Serviço de gerenciamento de contextos ativos por conversa."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.extensions import db
from app.models.bot_context_topic import BotContextTopic
from app.models.bot_conversation_context import BotConversationContext
from app.models.bot_conversation_state import BotConversationState

logger = logging.getLogger(__name__)

_VALID_STATES = {"active", "historical", "expired"}
_VALID_ORIGINS = {"selector", "fallback", "rule", "manual"}
_VALID_EXPIRY_REASONS = {
    "modality_changed",
    "dates_changed",
    "checkin",
    "cancellation",
    "completion",
    "manual",
    "new_selection",
}


class BotConversationContextService:
    """CRUD e ciclo de vida de BotConversationContext."""

    # ------------------------------------------------------------------
    # Consulta
    # ------------------------------------------------------------------

    @staticmethod
    def ativos(*, conversation_state_id: int) -> list[BotConversationContext]:
        """Retorna todos os contextos com state=active para uma conversa."""
        return (
            db.session.query(BotConversationContext)
            .filter_by(conversation_state_id=conversation_state_id, state="active")
            .order_by(BotConversationContext.selected_at.desc())
            .all()
        )

    @staticmethod
    def historico(*, conversation_state_id: int) -> list[BotConversationContext]:
        """Retorna todos os contextos (ativos + histórico + expirados) ordenados."""
        return (
            db.session.query(BotConversationContext)
            .filter_by(conversation_state_id=conversation_state_id)
            .order_by(BotConversationContext.selected_at.desc())
            .all()
        )

    # ------------------------------------------------------------------
    # Seleção e persistência
    # ------------------------------------------------------------------

    @classmethod
    def selecionar(
        cls,
        *,
        conversation_state_id: int,
        topic_ids: list[int],
        origin: str = "selector",
        confidences: dict[int, float] | None = None,
        reserva_id: int | None = None,
        raw_selection_json: str | None = None,
        invalidar_anteriores: bool = True,
    ) -> list[BotConversationContext]:
        """Persiste uma nova seleção multilabel de contextos.

        Invalida os contextos ativos anteriores (state → historical) antes de
        criar os novos registros como ``active``.

        Args:
            conversation_state_id: ID do BotConversationState da conversa.
            topic_ids: IDs dos BotContextTopic selecionados.
            origin: Origem da seleção (selector / fallback / rule / manual).
            confidences: Score por topic_id retornado pelo seletor.
            reserva_id: Reserva vinculada ao ciclo de contexto, quando aplicável.
            raw_selection_json: JSON bruto do seletor para auditoria.
            invalidar_anteriores: Se True, marca ativos anteriores como historical.

        Returns:
            Lista de BotConversationContext criados.
        """
        if origin not in _VALID_ORIGINS:
            raise ValueError(f"origin inválido: {origin!r}")

        if invalidar_anteriores:
            cls._arquivar_ativos(
                conversation_state_id=conversation_state_id,
                reason="new_selection",
            )

        agora = datetime.now(timezone.utc)
        novos: list[BotConversationContext] = []

        for topic_id in topic_ids:
            confidence = (confidences or {}).get(topic_id)
            ctx = BotConversationContext(
                conversation_state_id=conversation_state_id,
                topic_id=topic_id,
                reserva_id=reserva_id,
                state="active",
                origin=origin,
                confidence=confidence,
                raw_selection_json=raw_selection_json,
                selected_at=agora,
            )
            db.session.add(ctx)
            novos.append(ctx)

        db.session.commit()
        logger.info(
            "selecionar: conv=%s topics=%s origin=%s",
            conversation_state_id,
            topic_ids,
            origin,
        )
        return novos

    # ------------------------------------------------------------------
    # Invalidação
    # ------------------------------------------------------------------

    @classmethod
    def expirar(
        cls,
        *,
        conversation_state_id: int,
        reason: str,
        reserva_id: int | None = None,
    ) -> int:
        """Expira todos os contextos ativos de uma conversa.

        Usar quando a reserva é concluída, cancelada, ou há mudança de
        modalidade/datas que invalida os contextos selecionados.

        Args:
            conversation_state_id: Conversa alvo.
            reason: Um dos valores em _VALID_EXPIRY_REASONS.
            reserva_id: Se fornecido, expira somente contextos ligados a esta reserva.

        Returns:
            Número de registros expirados.
        """
        if reason not in _VALID_EXPIRY_REASONS:
            raise ValueError(f"expiry_reason inválido: {reason!r}")

        query = db.session.query(BotConversationContext).filter_by(
            conversation_state_id=conversation_state_id,
            state="active",
        )
        if reserva_id is not None:
            query = query.filter_by(reserva_id=reserva_id)

        agora = datetime.now(timezone.utc)
        count = 0
        for ctx in query.all():
            ctx.state = "expired"
            ctx.expiry_reason = reason
            ctx.expired_at = agora
            count += 1

        if count:
            db.session.commit()
            logger.info(
                "expirar: conv=%s reason=%s count=%s",
                conversation_state_id,
                reason,
                count,
            )
        return count

    # ------------------------------------------------------------------
    # Helpers internos
    # ------------------------------------------------------------------

    @classmethod
    def _arquivar_ativos(cls, *, conversation_state_id: int, reason: str) -> None:
        """Move contextos active → historical (não expirados, apenas substituídos)."""
        agora = datetime.now(timezone.utc)
        ativos = (
            db.session.query(BotConversationContext)
            .filter_by(conversation_state_id=conversation_state_id, state="active")
            .all()
        )
        for ctx in ativos:
            ctx.state = "historical"
            ctx.expiry_reason = reason
            ctx.expired_at = agora

    # ------------------------------------------------------------------
    # Serialização
    # ------------------------------------------------------------------

    @staticmethod
    def to_dict(ctx: BotConversationContext) -> dict:
        topic = ctx.topic
        return {
            "id": ctx.id,
            "conversation_state_id": ctx.conversation_state_id,
            "topic_id": ctx.topic_id,
            "topic_slug": topic.slug if topic else None,
            "topic_title": topic.title if topic else None,
            "topic_priority": topic.priority if topic else None,
            "reserva_id": ctx.reserva_id,
            "state": ctx.state,
            "origin": ctx.origin,
            "confidence": ctx.confidence,
            "expiry_reason": ctx.expiry_reason,
            "selected_at": ctx.selected_at.isoformat() if ctx.selected_at else None,
            "expired_at": ctx.expired_at.isoformat() if ctx.expired_at else None,
        }
