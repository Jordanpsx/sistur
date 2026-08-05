# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Configuração comercial da IA — preço por modelo e política por função.

Duas tabelas complementares:

`IAModelPrice`
    Preço em **reais por 1 milhão de tokens**, editável na tela — não
    hardcoded. A OpenAI divulga preços em dólar e reajusta sem aviso; manter
    isso em código significaria um deploy a cada mudança de tabela e um número
    silenciosamente errado no intervalo. O operador informa o valor já
    convertido para BRL, que é a moeda em que o limite de gasto é expresso.

`IARoleConfig`
    Modelo e teto de gasto diário por função (`Role`). É o que permite dar
    modelo mais capaz a quem lida com dado financeiro/RH e manter as demais
    funções num modelo econômico, com orçamento distinto por perfil.

Sem linha de preço para um modelo, o custo estimado é gravado como NULL em
`IAUsageLog` — o uso continua funcionando e sendo registrado; apenas o valor
monetário fica indisponível, e o limite diário não pode ser aplicado sobre
aquele modelo (ver `IAConfigService.verificar_limite`).
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.extensions import db


class IAModelPrice(db.Model):
    """Preço em BRL por 1 milhão de tokens de um modelo de IA.

    Attributes:
        modelo: Identificador do modelo (ex.: ``gpt-4o-mini``), único.
        preco_input_por_milhao: R$ por 1M de tokens de entrada (prompt).
        preco_output_por_milhao: R$ por 1M de tokens de saída (completion).
        ativo: False esconde o modelo dos seletores sem apagar o histórico
            de preço nem quebrar o cálculo de custo de chamadas passadas.
    """

    __tablename__ = "sistur_ia_model_prices"

    id = db.Column(db.Integer, primary_key=True)
    modelo = db.Column(db.String(80), unique=True, nullable=False, index=True)

    preco_input_por_milhao = db.Column(db.Numeric(12, 4), nullable=False, default=0)
    preco_output_por_milhao = db.Column(db.Numeric(12, 4), nullable=False, default=0)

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
            f"<IAModelPrice modelo={self.modelo!r} in={self.preco_input_por_milhao}"
            f" out={self.preco_output_por_milhao} ativo={self.ativo}>"
        )


class IARoleConfig(db.Model):
    """Modelo de IA e teto de gasto diário atribuídos a uma função (Role).

    Attributes:
        role_id: Função à qual esta política se aplica (1:1, CASCADE).
        modelo: Modelo usado pelos portadores desta função. NULL herda o
            padrão global (`SystemSetting ia.modelo` → env → padrão do
            `LLMService`).
        limite_diario_brl: Teto de gasto em R$ por operador **por dia** (UTC).
            NULL = sem teto. O limite é por pessoa, não por função somada:
            duas pessoas na mesma função têm cada uma o seu orçamento.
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

    modelo = db.Column(db.String(80), nullable=True)
    limite_diario_brl = db.Column(db.Numeric(10, 2), nullable=True)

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
            f"<IARoleConfig role_id={self.role_id} modelo={self.modelo!r}"
            f" limite={self.limite_diario_brl}>"
        )
