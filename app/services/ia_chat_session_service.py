# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""IAChatSessionService — histórico persistente de conversas do Assistente de IA.

Regras de retenção (não são preferências de UI, são invariantes de negócio):
    Regra A (recentes): no máximo `MAX_RECENTES` (10) conversas não-favoritas
        por operador. Ao criar/atualizar uma conversa, a mais antiga
        não-favorita é descartada automaticamente se o total ultrapassar o
        limite.
    Regra B (favoritos): no máximo `MAX_FAVORITOS` (5) conversas favoritas
        por operador. Tentar favoritar uma 6ª levanta ValueError — a rota
        traduz isso em HTTP 400.

Todo acesso a uma sessão específica (atualizar, favoritar) verifica
`funcionario_id` do dono antes de agir — fora do escopo do ator responde a
mesma mensagem de "não encontrada" que um ID inexistente, para não vazar a
existência do registro de outro operador (mesmo padrão IDOR-safe já usado em
`AIToolsService._resolver_funcionario`).
"""

from __future__ import annotations

from typing import Any

from app.core.audit import AuditService
from app.extensions import db
from app.models.ia_chat_session import IAChatSession
from app.services.base import BaseService

# Metadados apenas — o array `historico` fica de fora do snapshot de auditoria
# de propósito, para o AuditLog não duplicar o mesmo bloat que a Regra A e o
# truncamento de mensagens já existem para evitar na própria tabela de sessões.
_AUDIT_FIELDS = ["id", "funcionario_id", "titulo", "favorito", "atualizado_em"]


class IAChatSessionService(BaseService):
    """Gerencia conversas salvas do Assistente de IA, com limites de retenção."""

    MAX_RECENTES = 10
    MAX_FAVORITOS = 5

    # Mensagens por sessão armazenadas — trunca as mais antigas na gravação.
    # 60 mensagens (~30 trocas) é generoso para reabrir o contexto de uma
    # conversa sem deixar uma sessão única crescer sem limite no banco.
    _MAX_MENSAGENS_POR_SESSAO = 60
    _MAX_CHARS_POR_MENSAGEM = 4000

    # ------------------------------------------------------------------
    # Criar / atualizar
    # ------------------------------------------------------------------

    @classmethod
    def criar_ou_atualizar(
        cls,
        *,
        funcionario_id: int,
        historico: list[dict[str, Any]],
        titulo: str | None = None,
        session_id: int | None = None,
        ator_id: int | None = None,
    ) -> IAChatSession:
        """Cria uma nova sessão de chat ou atualiza uma existente do mesmo operador.

        Args:
            funcionario_id: Dono da sessão (operador logado).
            historico: Lista de mensagens [{"role": "user"|"assistant", "content": str}].
            titulo: Título explícito, opcional. Sem ele, é derivado da primeira
                mensagem do operador.
            session_id: Quando informado, atualiza a sessão existente (deve
                pertencer a `funcionario_id`). Ausente, cria uma nova.
            ator_id: Operador que disparou a ação, para o log de auditoria.

        Returns:
            A `IAChatSession` criada ou atualizada.

        Raises:
            ValueError: `historico` vazio/inválido, ou `session_id` não
                encontrado / pertencente a outro operador.
        """
        historico_limpo = cls._validar_historico(historico)

        if session_id is not None:
            sessao = db.session.get(IAChatSession, int(session_id))
            if not sessao or sessao.funcionario_id != funcionario_id:
                raise ValueError("Sessão de chat não encontrada.")

            anterior = BaseService._snapshot(sessao, _AUDIT_FIELDS)
            sessao.historico = historico_limpo
            if titulo:
                sessao.titulo = titulo.strip()[:120]
            db.session.flush()
            AuditService.log_update(
                "ia_chat_sessions",
                entity_id=sessao.id,
                previous_state=anterior,
                new_state=BaseService._snapshot(sessao, _AUDIT_FIELDS),
                actor_id=ator_id,
            )
        else:
            sessao = IAChatSession(
                funcionario_id=funcionario_id,
                titulo=cls._derivar_titulo(historico_limpo, titulo),
                historico=historico_limpo,
                favorito=False,
            )
            db.session.add(sessao)
            db.session.flush()
            AuditService.log_create(
                "ia_chat_sessions",
                entity_id=sessao.id,
                new_state=BaseService._snapshot(sessao, _AUDIT_FIELDS),
                actor_id=ator_id,
            )

        cls._aplicar_limite_recentes(funcionario_id, ator_id=ator_id)
        db.session.commit()
        return sessao

    # ------------------------------------------------------------------
    # Favoritar / desfavoritar
    # ------------------------------------------------------------------

    @classmethod
    def favoritar(
        cls,
        *,
        session_id: int,
        funcionario_id: int,
        ator_id: int | None = None,
    ) -> IAChatSession:
        """Alterna o status de favorito de uma sessão (Regra B).

        Desfavoritar nunca é bloqueado. Favoritar é rejeitado quando o
        operador já tem `MAX_FAVORITOS` conversas fixadas.

        Args:
            session_id: ID da sessão.
            funcionario_id: Dono esperado da sessão (operador logado).
            ator_id: Operador que disparou a ação, para o log de auditoria.

        Returns:
            A `IAChatSession` com o novo estado de `favorito`.

        Raises:
            ValueError: Sessão não encontrada/não pertence ao operador, ou
                limite de favoritos atingido ("Limite de favoritos atingido.").
        """
        sessao = db.session.get(IAChatSession, int(session_id))
        if not sessao or sessao.funcionario_id != funcionario_id:
            raise ValueError("Sessão de chat não encontrada.")

        anterior = BaseService._snapshot(sessao, _AUDIT_FIELDS)

        if sessao.favorito:
            sessao.favorito = False
        else:
            total_favoritos = (
                db.session.query(IAChatSession)
                .filter_by(funcionario_id=funcionario_id, favorito=True)
                .count()
            )
            if total_favoritos >= cls.MAX_FAVORITOS:
                raise ValueError("Limite de favoritos atingido.")
            sessao.favorito = True

        db.session.flush()
        AuditService.log_update(
            "ia_chat_sessions",
            entity_id=sessao.id,
            previous_state=anterior,
            new_state=BaseService._snapshot(sessao, _AUDIT_FIELDS),
            actor_id=ator_id,
        )
        db.session.commit()
        return sessao

    # ------------------------------------------------------------------
    # Renomear
    # ------------------------------------------------------------------

    @classmethod
    def renomear(
        cls,
        *,
        session_id: int,
        funcionario_id: int,
        titulo: str,
        ator_id: int | None = None,
    ) -> IAChatSession:
        """Renomeia uma conversa salva — não altera o `historico`.

        Args:
            session_id: ID da sessão.
            funcionario_id: Dono esperado da sessão (operador logado).
            titulo: Novo título (não pode ser vazio).
            ator_id: Operador que disparou a ação, para o log de auditoria.

        Returns:
            A `IAChatSession` com o novo título.

        Raises:
            ValueError: Sessão não encontrada/não pertence ao operador, ou
                `titulo` vazio.
        """
        sessao = db.session.get(IAChatSession, int(session_id))
        if not sessao or sessao.funcionario_id != funcionario_id:
            raise ValueError("Sessão de chat não encontrada.")

        titulo_limpo = (titulo or "").strip()
        if not titulo_limpo:
            raise ValueError("Título não pode ser vazio.")

        anterior = BaseService._snapshot(sessao, _AUDIT_FIELDS)
        sessao.titulo = titulo_limpo[:120]
        db.session.flush()
        AuditService.log_update(
            "ia_chat_sessions",
            entity_id=sessao.id,
            previous_state=anterior,
            new_state=BaseService._snapshot(sessao, _AUDIT_FIELDS),
            actor_id=ator_id,
        )
        db.session.commit()
        return sessao

    # ------------------------------------------------------------------
    # Listagem (barra lateral)
    # ------------------------------------------------------------------

    @classmethod
    def listar_sidebar(cls, *, funcionario_id: int) -> dict[str, list[IAChatSession]]:
        """Lista as conversas do operador para a barra lateral.

        Returns:
            Dict {"favoritos": [...], "recentes": [...]}, cada lista já
            ordenada da mais recente para a mais antiga e limitada ao teto
            da respectiva regra (5 favoritos, 10 recentes — 15 no total).
        """
        favoritos = (
            db.session.query(IAChatSession)
            .filter_by(funcionario_id=funcionario_id, favorito=True)
            .order_by(IAChatSession.atualizado_em.desc())
            .limit(cls.MAX_FAVORITOS)
            .all()
        )
        recentes = (
            db.session.query(IAChatSession)
            .filter_by(funcionario_id=funcionario_id, favorito=False)
            .order_by(IAChatSession.atualizado_em.desc())
            .limit(cls.MAX_RECENTES)
            .all()
        )
        return {"favoritos": favoritos, "recentes": recentes}

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------

    @classmethod
    def _aplicar_limite_recentes(cls, funcionario_id: int, *, ator_id: int | None) -> None:
        """Descarta as conversas não-favoritas mais antigas além de `MAX_RECENTES` (Regra A)."""
        recentes = (
            db.session.query(IAChatSession)
            .filter_by(funcionario_id=funcionario_id, favorito=False)
            .order_by(IAChatSession.atualizado_em.desc())
            .all()
        )
        excedentes = recentes[cls.MAX_RECENTES:]
        if not excedentes:
            return
        for sessao in excedentes:
            AuditService.log_delete(
                "ia_chat_sessions",
                entity_id=sessao.id,
                previous_state=BaseService._snapshot(sessao, _AUDIT_FIELDS),
                actor_id=ator_id,
            )
            db.session.delete(sessao)
        db.session.flush()

    @classmethod
    def _validar_historico(cls, historico: Any) -> list[dict[str, str]]:
        """Normaliza e valida o array de mensagens recebido do cliente.

        Raises:
            ValueError: `historico` vazio, do tipo errado, ou sem nenhuma
                mensagem válida após a limpeza.
        """
        if not isinstance(historico, list) or not historico:
            raise ValueError("historico deve ser uma lista não vazia de mensagens.")

        limpo: list[dict[str, str]] = []
        for item in historico:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = str(item.get("content") or "").strip()[: cls._MAX_CHARS_POR_MENSAGEM]
            if role in ("user", "assistant") and content:
                limpo.append({"role": role, "content": content})

        if not limpo:
            raise ValueError("historico não contém mensagens válidas.")

        return limpo[-cls._MAX_MENSAGENS_POR_SESSAO :]

    @staticmethod
    def _derivar_titulo(historico: list[dict[str, str]], titulo: str | None) -> str:
        """Deriva um título curto da primeira mensagem do operador, se não informado."""
        if titulo and titulo.strip():
            return titulo.strip()[:120]

        primeira_pergunta = next(
            (m["content"] for m in historico if m["role"] == "user"), ""
        )
        palavras = primeira_pergunta.split()
        curto = " ".join(palavras[:8])
        if len(palavras) > 8 or len(curto) > 60:
            curto = curto[:57].rstrip() + "..."
        return curto or "Nova conversa"
