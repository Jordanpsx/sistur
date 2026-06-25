# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Models de Escala mensal de turnos e folgas."""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa

from app.extensions import db


class EscalaEntrada(db.Model):
    """Registro de turno ou folga de um funcionário em uma data específica.

    Uma linha por (funcionario_id, data). Ausência de linha significa turno
    não definido (não é folga implícita — apenas sem escala registrada).

    UniqueConstraint garante idempotência: upsert via delete+insert ou update.
    """

    __tablename__ = "sistur_escala_entradas"

    id = db.Column(db.Integer, primary_key=True)
    funcionario_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    data = db.Column(db.Date, nullable=False, index=True)
    turno = db.Column(
        db.Enum(
            "MANHA", "TARDE", "NOITE", "PLANTAO", "FOLGA",
            native_enum=False,
        ),
        nullable=False,
    )
    equipe_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_equipes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    observacao = db.Column(db.String(255), nullable=True)
    criado_por_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="SET NULL"),
        nullable=True,
    )
    criado_em = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    atualizado_em = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint("funcionario_id", "data", name="uq_escala_func_data"),
    )

    funcionario = db.relationship(
        "Funcionario",
        foreign_keys=[funcionario_id],
        backref=db.backref("escala_entradas", lazy="dynamic"),
    )
    equipe = db.relationship("Equipe", foreign_keys=[equipe_id])

    TURNO_LABELS = {
        "MANHA": "Manhã",
        "TARDE": "Tarde",
        "NOITE": "Noite",
        "PLANTAO": "Plantão",
        "FOLGA": "Folga",
    }
    TURNO_CORES = {
        "MANHA": "#d1fae5",      # verde claro
        "TARDE": "#fef9c3",      # amarelo claro
        "NOITE": "#e0e7ff",      # índigo claro
        "PLANTAO": "#fce7f3",    # rosa claro
        "FOLGA": "#f1f5f9",      # cinza claro
    }
    TURNO_TEXTO = {
        "MANHA": "#065f46",
        "TARDE": "#713f12",
        "NOITE": "#3730a3",
        "PLANTAO": "#9d174d",
        "FOLGA": "#64748b",
    }
