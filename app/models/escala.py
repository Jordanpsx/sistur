# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Models de Escala mensal de turnos e folgas."""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa

from app.extensions import db


class EscalaEntrada(db.Model):
    """Registro de escala de um funcionário em uma data específica.

    Uma linha por (funcionario_id, data). Ausência de linha significa dia
    não definido (não é folga implícita — apenas sem escala registrada).

    Modelo de dados:
        - `tipo` (obrigatório): estado base do dia — NORMAL (trabalha) ou FOLGA.
        - `labels` (opcional, multivalor): rótulos extras de turno aplicáveis a
          um dia NORMAL — MANHA, TARDE, NOITE, PLANTAO. Um mesmo dia pode ter
          mais de um (ex.: ["MANHA", "TARDE"] para quem dobra). FOLGA não usa labels.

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
    # Estado base do dia: trabalha (NORMAL) ou descansa (FOLGA).
    tipo = db.Column(
        db.Enum("NORMAL", "FOLGA", native_enum=False),
        nullable=False,
        default="NORMAL",
        server_default="NORMAL",
    )
    # Rótulos opcionais de turno (lista). Vazio/None = sem rótulo. Só para NORMAL.
    labels = db.Column(db.JSON, nullable=True)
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

    # Estado base do dia
    TIPOS = ("NORMAL", "FOLGA")
    TIPO_LABELS = {"NORMAL": "Normal", "FOLGA": "Folga"}
    TIPO_CORES = {
        "NORMAL": "#d1fae5",   # verde claro — dia de trabalho
        "FOLGA": "#f1f5f9",    # cinza claro — descanso
    }
    TIPO_TEXTO = {
        "NORMAL": "#065f46",
        "FOLGA": "#64748b",
    }

    # Rótulos opcionais de turno (multivalor) aplicáveis a um dia NORMAL
    LABELS = ("MANHA", "TARDE", "NOITE", "PLANTAO")
    LABEL_LABELS = {
        "MANHA": "Manhã",
        "TARDE": "Tarde",
        "NOITE": "Noite",
        "PLANTAO": "Plantão",
    }
    LABEL_ABBR = {"MANHA": "M", "TARDE": "T", "NOITE": "N", "PLANTAO": "P"}
    LABEL_CORES = {
        "MANHA": "#fef9c3",      # amarelo claro
        "TARDE": "#fed7aa",      # laranja claro
        "NOITE": "#e0e7ff",      # índigo claro
        "PLANTAO": "#fce7f3",    # rosa claro
    }
    LABEL_TEXTO = {
        "MANHA": "#713f12",
        "TARDE": "#9a3412",
        "NOITE": "#3730a3",
        "PLANTAO": "#9d174d",
    }
