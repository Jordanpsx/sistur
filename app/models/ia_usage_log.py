# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Modelo de log de uso da IA interna do Sistur (LLMService).

Registra cada chamada à OpenAI feita pelo `LLMService` para controle de gasto e
observabilidade por módulo. Complementa a visão macro do billing da OpenAI (que
usa a chave própria do Sistur) com o detalhe interno: quem chamou, qual módulo,
quantos tokens, quanto tempo, e se houve erro.

Não possui FK para `ator_id` intencionalmente: a IA pode ser usada em operações
de sistema (ator None) e o log nunca deve falhar por integridade referencial.
"""

from datetime import datetime, timezone

from app.extensions import db


class IAUsageLog(db.Model):
    """Uma chamada à IA registrada para controle de custo e observabilidade.

    Attributes:
        operacao: Tipo da chamada — 'completion', 'tool_call' ou 'embedding'.
        modulo: Módulo de origem (ex.: 'reservas', 'rh', 'bot_context_author', 'geral').
        ator_id: ID do operador que disparou a ação. None em operações de sistema.
        modelo: Identificador do modelo usado (ex.: 'gpt-4o-mini').
        prompt_tokens / completion_tokens / total_tokens: Consumo informado pela API.
        latencia_ms: Tempo de resposta da chamada, em milissegundos.
        sucesso: True se a chamada concluiu sem erro.
        erro: Mensagem de erro resumida quando `sucesso` é False.
    """

    __tablename__ = "sistur_ia_usage_log"

    id = db.Column(db.Integer, primary_key=True)

    operacao = db.Column(db.String(20), nullable=False, index=True)
    modulo = db.Column(db.String(50), nullable=False, index=True)
    ator_id = db.Column(db.Integer, nullable=True, index=True)

    modelo = db.Column(db.String(80), nullable=False)

    prompt_tokens = db.Column(db.Integer, nullable=False, default=0)
    completion_tokens = db.Column(db.Integer, nullable=False, default=0)
    total_tokens = db.Column(db.Integer, nullable=False, default=0)

    latencia_ms = db.Column(db.Integer, nullable=True)

    sucesso = db.Column(db.Boolean, nullable=False, default=True, index=True)
    erro = db.Column(db.String(255), nullable=True)

    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    def __repr__(self) -> str:
        """Representação legível para logs e depuração."""
        return (
            f"<IAUsageLog id={self.id} op={self.operacao!r} modulo={self.modulo!r}"
            f" modelo={self.modelo!r} tokens={self.total_tokens} ok={self.sucesso}>"
        )
