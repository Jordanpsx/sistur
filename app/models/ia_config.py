# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Política de uso da IA — multiplicador por modelo e cota por função.

O controle de gasto é feito em **tokens ponderados**, não em reais:

    tokens_ponderados = tokens_reais × multiplicador_do_modelo

Cada função tem **uma única cota diária** e uma lista de modelos que pode
usar. Um teto separado por modelo seria burlável: bastaria esgotar a cota do
modelo barato e trocar para o caro para ganhar orçamento novo. Com cota única
+ multiplicador, trocar de modelo nunca devolve crédito já gasto — só muda a
velocidade com que o saldo restante queima.

Por que tokens e não reais: preço em dólar reajusta sem aviso e exigiria
manter uma tabela de câmbio correta para o limite não ficar silenciosamente
errado. O multiplicador é uma razão entre modelos (o mini vale 1, o pro vale
30), que só muda quando a OpenAI altera a relação de preços entre eles — bem
mais estável que o valor absoluto.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import JSONB

from app.extensions import db

# Testes rodam em SQLite in-memory, que não entende JSONB — mesmo padrão de
# app/models/landing.py: tipo nativo em Postgres, JSON genérico em SQLite.
_JSONB = db.JSON().with_variant(JSONB(), "postgresql")


class IAModelMultiplier(db.Model):
    """Peso de consumo de um modelo, relativo ao modelo base.

    Attributes:
        modelo: Identificador do modelo (ex.: ``gpt-4o-mini``), único.
        multiplicador: Quantos tokens de cota cada token real consome.
            Duas casas decimais. 1.00 = modelo base. 30.00 = queima a cota
            trinta vezes mais rápido.
        ativo: False esconde o modelo dos seletores sem apagar o histórico
            nem afetar o consumo já registrado.
    """

    __tablename__ = "sistur_ia_model_multipliers"

    id = db.Column(db.Integer, primary_key=True)
    modelo = db.Column(db.String(80), unique=True, nullable=False, index=True)

    multiplicador = db.Column(db.Numeric(6, 2), nullable=False, default=1)

    ativo = db.Column(db.Boolean, nullable=False, default=True)

    criado_em = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_em = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def __repr__(self) -> str:
        """Representação legível para logs e depuração."""
        return (
            f"<IAModelMultiplier modelo={self.modelo!r} x{self.multiplicador}"
            f" ativo={self.ativo}>"
        )


class IARoleConfig(db.Model):
    """Modelos liberados e cota diária de tokens de uma função (Role).

    Attributes:
        role_id: Função à qual esta política se aplica (1:1, CASCADE).
        modelos_permitidos: Lista de ids de modelo que os portadores desta
            função podem escolher no chat. Vazia/NULL = só o padrão global.
            O primeiro da lista é o padrão da função.
        limite_diario_tokens: Cota diária em **tokens ponderados** por
            operador (UTC). NULL = sem cota. É por pessoa, não por função
            somada: duas pessoas na mesma função têm cada uma seu orçamento.
    """

    __tablename__ = "sistur_ia_role_configs"

    id = db.Column(db.Integer, primary_key=True)
    role_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_roles.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )

    modelos_permitidos = db.Column(_JSONB, nullable=False, default=list)
    limite_diario_tokens = db.Column(db.Integer, nullable=True)

    criado_em = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_em = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    role = db.relationship("Role", lazy="joined")

    def __repr__(self) -> str:
        """Representação legível para logs e depuração."""
        return (
            f"<IARoleConfig role_id={self.role_id}"
            f" modelos={self.modelos_permitidos} limite={self.limite_diario_tokens}>"
        )
