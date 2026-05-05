# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Modelo BotTranscriptionLog — registro de transcrições de áudio via Whisper.

Armazena métricas de cada transcrição para análise de qualidade e otimização
futura do modelo (latência, confiança por segmento, idioma detectado).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db


class BotTranscriptionLog(db.Model):
    """Registro de uma transcrição de áudio realizada pelo Whisper.

    Attributes:
        id: Chave primária.
        language: Idioma detectado pelo Whisper (ex: 'pt', 'en').
        duration_seconds: Duração do áudio em segundos.
        text_length: Número de caracteres do texto transcrito.
        avg_logprob: Log-probabilidade média dos segmentos (proxy de confiança).
            Varia de -∞ a 0; valores próximos de 0 indicam alta confiança.
        transcription_preview: Primeiros 100 caracteres da transcrição.
        criado_em: Timestamp UTC da transcrição.
    """

    __tablename__ = "sistur_bot_transcription_logs"

    id: Mapped[int] = mapped_column(primary_key=True)

    language: Mapped[str | None] = mapped_column(
        String(10),
        nullable=True,
        comment="Idioma detectado pelo Whisper (ISO 639-1)",
    )

    duration_seconds: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="Duração do áudio em segundos",
    )

    text_length: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Número de caracteres do texto transcrito",
    )

    avg_logprob: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        index=True,
        comment="Log-probabilidade média dos segmentos Whisper (proxy de confiança; 0=máximo)",
    )

    transcription_preview: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Primeiros 100 caracteres da transcrição para inspeção rápida",
    )

    criado_em: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
        comment="Timestamp UTC da transcrição",
    )

    def __repr__(self) -> str:
        return f"<BotTranscriptionLog id={self.id} lang={self.language!r} len={self.text_length}>"

    @property
    def confidence_pct(self) -> float | None:
        """Converte avg_logprob para percentual de confiança [0–100].

        Returns:
            Float entre 0 e 100, ou None se avg_logprob não disponível.
        """
        if self.avg_logprob is None:
            return None
        import math
        raw = math.exp(self.avg_logprob) * 100
        return round(min(100.0, max(0.0, raw)), 1)
