# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""IAChatSession — histórico persistente de conversas do Assistente de IA.

Diferente de `IAUsageLog` (telemetria de sistema, sem FK por design), uma
sessão de chat pertence a um operador específico — por isso tem FK real com
`ondelete="CASCADE"`: se o funcionário for removido, seu histórico de
conversas vai junto, sem lixo órfão no banco.

Retenção (aplicada por `IAChatSessionService`, não por constraint de banco):
- Máx. 10 conversas recentes (não favoritas) por operador — a mais antiga é
  descartada automaticamente ao ultrapassar o limite.
- Máx. 5 conversas favoritas por operador — tentar favoritar uma 6ª é
  rejeitado (ValueError → 400 na rota).
- O array `historico` é truncado nas mensagens mais recentes na gravação
  (ver `IAChatSessionService._MAX_MENSAGENS_POR_SESSAO`), para a tabela não
  crescer sem limite com conversas muito longas.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import JSONB

from app.extensions import db

# Testes rodam em SQLite in-memory (TestingConfig), que não entende JSONB —
# mesmo padrão já usado em app/models/landing.py: tipo nativo em Postgres,
# JSON genérico em SQLite (suficiente para os testes de serviço).
_JSONB = db.JSON().with_variant(JSONB(), "postgresql")


class IAChatSession(db.Model):
    """Uma conversa salva com o Assistente de IA.

    Attributes:
        funcionario_id: Dono da conversa. FK real (CASCADE) — histórico de
            chat é dado pessoal do operador, não telemetria de sistema.
        titulo: Rótulo curto exibido na barra lateral (derivado da primeira
            mensagem do operador quando não informado explicitamente).
        historico: Lista de mensagens [{"role": "user"|"assistant", "content": str}],
            no mesmo formato aceito por `LLMService.chamar_com_ferramentas`.
        favorito: Fixa a conversa na lista de favoritos (limite de 5).
    """

    __tablename__ = "sistur_ia_chat_sessions"

    __table_args__ = (
        db.Index("ix_ia_chat_sessions_funcionario_favorito", "funcionario_id", "favorito"),
    )

    id = db.Column(db.Integer, primary_key=True)
    funcionario_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    titulo = db.Column(db.String(120), nullable=False)
    historico = db.Column(_JSONB, nullable=False, default=list)
    favorito = db.Column(db.Boolean, nullable=False, default=False)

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
            f"<IAChatSession id={self.id} funcionario_id={self.funcionario_id}"
            f" favorito={self.favorito} titulo={self.titulo!r}>"
        )
