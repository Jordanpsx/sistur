# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
TarefaService — CRUD, responsáveis e transição de status de tarefas (2.10).

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com
Cython. Toda mutação chama AuditService; notificações de atribuição/conclusão
reaproveitam o módulo Avisos (melhor esforço — nunca bloqueiam a operação).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timezone

from app.core.audit import AuditService
from app.extensions import db
from app.models.tarefa import (
    PeriodoTarefa,
    PrioridadeTarefa,
    StatusTarefa,
    Tarefa,
    TarefaChecklistItem,
    TarefaComentario,
    TarefaResponsavel,
)
from app.services.base import BaseService

_AUDIT_TAREFA = [
    "id", "titulo", "status", "prioridade", "prazo", "modulo",
    "source_id", "area_id", "equipe_id", "periodo_tipo",
    "periodo_referencia", "deleted_at",
]

_STATUS_LABELS = {
    StatusTarefa.ABERTA: "Não iniciada",
    StatusTarefa.EM_ANDAMENTO: "Em andamento",
    StatusTarefa.CONCLUIDA: "Concluída",
    StatusTarefa.CANCELADA: "Cancelada",
}


def _notificar(funcionario_id: int, titulo: str, mensagem: str,
               referencia_id: int, ator_id: int | None) -> None:
    """Aviso de tarefa ao funcionário (melhor esforço, nunca bloqueia)."""
    from app.models.avisos import Aviso, TipoAviso
    from app.models.funcionario import Funcionario

    destinatario = db.session.get(Funcionario, funcionario_id)
    if not destinatario or not destinatario.ativo:
        return
    db.session.add(Aviso(
        destinatario_id=funcionario_id,
        remetente_id=ator_id,
        titulo=titulo,
        mensagem=mensagem,
        tipo=TipoAviso.SISTEMA,
        referencia_tipo="tarefa",
        referencia_id=referencia_id,
    ))


def _parse_enum(valor, enum_cls, nome_campo: str, obrigatorio: bool = False):
    """Normaliza string→Enum com mensagem pt-BR; None passa se opcional."""
    if valor is None or valor == "":
        if obrigatorio:
            raise ValueError(f"Campo obrigatório: {nome_campo}.")
        return None
    if isinstance(valor, enum_cls):
        return valor
    try:
        return enum_cls((valor or "").strip().upper())
    except ValueError:
        validos = ", ".join(e.value for e in enum_cls)
        raise ValueError(f"{nome_campo} inválido. Use: {validos}.")


class TarefaService(BaseService):
    """Gerencia tarefas operacionais: CRUD, responsáveis e status."""

    @staticmethod
    def criar(
        titulo: str,
        descricao: str | None = None,
        prioridade=PrioridadeTarefa.NORMAL,
        prazo: date | None = None,
        modulo: str | None = None,
        source_id: int | None = None,
        area_id: int | None = None,
        equipe_id: int | None = None,
        periodo_tipo=None,
        periodo_referencia: date | None = None,
        responsaveis_ids: list[int] | None = None,
        ator_id: int | None = None,
    ) -> Tarefa:
        """Cria uma tarefa com vínculos opcionais e responsáveis iniciais.

        Args:
            titulo: Obrigatório.
            descricao: Texto livre (opcional).
            prioridade: BAIXA/NORMAL/ALTA/URGENTE (padrão NORMAL).
            prazo: Data limite (opcional).
            modulo: Módulo de origem (ex.: "rh", "reservas") — opcional.
            source_id: Venue (ReservaSource) — opcional.
            area_id: Área — opcional.
            equipe_id: Equipe (2.1) — opcional.
            periodo_tipo: DIA/SEMANA para checklists por período — opcional.
            periodo_referencia: O dia, ou a segunda-feira da semana — opcional.
            responsaveis_ids: Funcionários responsáveis (notificados via Aviso).
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa persistida.

        Raises:
            ValueError: Se título vazio ou enum/valor inválido.
        """
        titulo = (titulo or "").strip()
        BaseService._require(titulo, "titulo")

        tarefa = Tarefa(
            titulo=titulo,
            descricao=(descricao or "").strip() or None,
            prioridade=_parse_enum(prioridade, PrioridadeTarefa, "prioridade") or PrioridadeTarefa.NORMAL,
            prazo=prazo,
            modulo=(modulo or "").strip() or None,
            source_id=source_id,
            area_id=area_id,
            equipe_id=equipe_id,
            periodo_tipo=_parse_enum(periodo_tipo, PeriodoTarefa, "periodo_tipo"),
            periodo_referencia=periodo_referencia,
            criado_por_id=ator_id,
        )
        db.session.add(tarefa)
        db.session.flush()

        AuditService.log_create(
            "tarefas",
            entity_id=tarefa.id,
            new_state=BaseService._snapshot(tarefa, _AUDIT_TAREFA),
            actor_id=ator_id,
        )

        for fid in dict.fromkeys(responsaveis_ids or []):
            TarefaService._vincular_responsavel(tarefa, fid, ator_id)

        db.session.commit()
        return tarefa

    @staticmethod
    def atualizar(
        tarefa_id: int,
        titulo: str,
        descricao: str | None = None,
        prioridade=None,
        prazo: date | None = None,
        area_id: int | None = None,
        equipe_id: int | None = None,
        periodo_tipo=None,
        periodo_referencia: date | None = None,
        ator_id: int | None = None,
    ) -> Tarefa:
        """Atualiza os campos editáveis de uma tarefa (status tem método próprio).

        Args:
            tarefa_id: PK da tarefa (não deletada).
            titulo: Obrigatório.
            (demais campos: novos valores; None limpa os opcionais)
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Se tarefa não encontrada, título vazio ou enum inválido.
        """
        titulo = (titulo or "").strip()
        BaseService._require(titulo, "titulo")

        tarefa = TarefaService._get_ativa(tarefa_id)
        snap = BaseService._snapshot(tarefa, _AUDIT_TAREFA)

        tarefa.titulo = titulo
        tarefa.descricao = (descricao or "").strip() or None
        if prioridade is not None:
            tarefa.prioridade = _parse_enum(prioridade, PrioridadeTarefa, "prioridade")
        tarefa.prazo = prazo
        tarefa.area_id = area_id
        tarefa.equipe_id = equipe_id
        tarefa.periodo_tipo = _parse_enum(periodo_tipo, PeriodoTarefa, "periodo_tipo")
        tarefa.periodo_referencia = periodo_referencia
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa.id,
            previous_state=snap,
            new_state=BaseService._snapshot(tarefa, _AUDIT_TAREFA),
            actor_id=ator_id,
        )
        db.session.commit()
        return tarefa

    @staticmethod
    def mudar_status(tarefa_id: int, novo_status, ator_id: int | None = None) -> Tarefa:
        """Move a tarefa no quadro (Não iniciada → Em andamento → Concluída…).

        Ao concluir, o criador é notificado (se não for quem concluiu).

        Args:
            tarefa_id: PK da tarefa (não deletada).
            novo_status: ABERTA/EM_ANDAMENTO/CONCLUIDA/CANCELADA.
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Se tarefa não encontrada, status inválido ou igual ao atual.
        """
        novo = _parse_enum(novo_status, StatusTarefa, "status", obrigatorio=True)
        tarefa = TarefaService._get_ativa(tarefa_id)

        if tarefa.status == novo:
            raise ValueError(f"A tarefa já está em '{_STATUS_LABELS[novo]}'.")

        snap = BaseService._snapshot(tarefa, _AUDIT_TAREFA)
        tarefa.status = novo
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa.id,
            previous_state=snap,
            new_state=BaseService._snapshot(tarefa, _AUDIT_TAREFA),
            actor_id=ator_id,
        )

        if novo == StatusTarefa.CONCLUIDA and tarefa.criado_por_id and tarefa.criado_por_id != ator_id:
            _notificar(
                tarefa.criado_por_id,
                "Tarefa concluída",
                f"A tarefa '{tarefa.titulo}' foi concluída.",
                tarefa.id,
                ator_id,
            )
        db.session.commit()
        return tarefa

    @staticmethod
    def registrar_observacao(tarefa_id: int, texto: str, ator_id: int | None = None) -> Tarefa:
        """Acrescenta uma observação do coordenador à tarefa (com data).

        As observações são acumuladas (uma por linha, prefixadas com a data)
        para preservar o histórico que alimenta os relatórios (2.6).

        Args:
            tarefa_id: PK da tarefa (não deletada).
            texto: Observação — obrigatória e não vazia.
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Se tarefa não encontrada ou texto vazio.
        """
        texto = (texto or "").strip()
        BaseService._require(texto, "observacao")

        tarefa = TarefaService._get_ativa(tarefa_id)
        snap = BaseService._snapshot(tarefa, _AUDIT_TAREFA + ["observacoes_coordenacao"])

        carimbo = datetime.now(timezone.utc).strftime("%d/%m/%Y")
        linha = f"[{carimbo}] {texto}"
        tarefa.observacoes_coordenacao = (
            f"{tarefa.observacoes_coordenacao}\n{linha}"
            if tarefa.observacoes_coordenacao else linha
        )
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa.id,
            previous_state=snap,
            new_state=BaseService._snapshot(tarefa, _AUDIT_TAREFA + ["observacoes_coordenacao"]),
            actor_id=ator_id,
        )
        db.session.commit()
        return tarefa

    # ------------------------------------------------------------------
    # Responsáveis
    # ------------------------------------------------------------------

    @staticmethod
    def _vincular_responsavel(tarefa: Tarefa, funcionario_id: int, ator_id: int | None) -> None:
        """Cria o vínculo + audit + aviso (uso interno; não faz commit)."""
        from app.models.funcionario import Funcionario

        funcionario = db.session.get(Funcionario, funcionario_id)
        if not funcionario or not funcionario.ativo:
            raise ValueError(f"Funcionário {funcionario_id} não encontrado ou inativo.")

        vinculo = TarefaResponsavel(tarefa_id=tarefa.id, funcionario_id=funcionario_id)
        db.session.add(vinculo)
        db.session.flush()

        AuditService.log_create(
            "tarefas",
            entity_id=tarefa.id,
            new_state={"responsavel_adicionado": funcionario_id},
            actor_id=ator_id,
        )
        if funcionario_id != ator_id:
            _notificar(
                funcionario_id,
                "Nova tarefa atribuída a você",
                f"Você é responsável pela tarefa '{tarefa.titulo}'"
                + (f" (prazo {tarefa.prazo.strftime('%d/%m/%Y')})" if tarefa.prazo else "")
                + ".",
                tarefa.id,
                ator_id,
            )

    @staticmethod
    def atribuir_responsavel(tarefa_id: int, funcionario_id: int, ator_id: int | None = None) -> Tarefa:
        """Adiciona um responsável à tarefa e o notifica via Aviso.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            funcionario_id: PK do funcionário (ativo).
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Se tarefa/funcionário não encontrados ou vínculo duplicado.
        """
        tarefa = TarefaService._get_ativa(tarefa_id)

        ja_existe = db.session.query(TarefaResponsavel).filter_by(
            tarefa_id=tarefa_id, funcionario_id=funcionario_id
        ).first()
        if ja_existe:
            raise ValueError("Este funcionário já é responsável pela tarefa.")

        TarefaService._vincular_responsavel(tarefa, funcionario_id, ator_id)
        db.session.commit()
        return tarefa

    @staticmethod
    def remover_responsavel(tarefa_id: int, funcionario_id: int, ator_id: int | None = None) -> Tarefa:
        """Remove um responsável da tarefa.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            funcionario_id: PK do funcionário vinculado.
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Se tarefa não encontrada ou vínculo inexistente.
        """
        tarefa = TarefaService._get_ativa(tarefa_id)

        vinculo = db.session.query(TarefaResponsavel).filter_by(
            tarefa_id=tarefa_id, funcionario_id=funcionario_id
        ).first()
        if not vinculo:
            raise ValueError("Este funcionário não é responsável pela tarefa.")

        db.session.delete(vinculo)
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa.id,
            previous_state={"responsavel": funcionario_id},
            new_state={"responsavel_removido": funcionario_id},
            actor_id=ator_id,
        )
        db.session.commit()
        return tarefa

    # ------------------------------------------------------------------
    # Consulta / exclusão
    # ------------------------------------------------------------------

    @staticmethod
    def listar(
        status=None,
        modulo: str | None = None,
        area_id: int | None = None,
        equipe_id: int | None = None,
        responsavel_id: int | None = None,
        incluir_encerradas: bool = False,
        visor_id: int | None = None,
    ) -> list[Tarefa]:
        """Lista tarefas ativas com filtros combináveis e escopo por visor.

        Isolamento de visibilidade (2.10a): quando `visor_id` é fornecido, o
        resultado é restrito ao que aquele funcionário pode ver —
          1. tarefas de equipes em que ele é **membro**;
          2. tarefas em que ele é **responsável** (mesmo de outra equipe);
          3. tarefas que ele **criou**.
        Com `visor_id=None` (supervisão com `tarefas.view_all` / uso interno),
        nenhum escopo é aplicado. A policy vive aqui no service — o blueprint
        só decide se passa o visor conforme o RBAC.

        Args:
            status: Filtra por um status específico (opcional).
            modulo/area_id/equipe_id/responsavel_id: Filtros opcionais.
            incluir_encerradas: Se False (padrão), oculta CONCLUIDA/CANCELADA —
                exceto quando `status` pede explicitamente uma delas.
            visor_id: Funcionário cujo escopo de visibilidade limita o resultado.

        Returns:
            Lista ordenada por prioridade (URGENTE primeiro) e prazo.
        """
        from sqlalchemy import or_
        from sqlalchemy.orm import joinedload, selectinload

        q = (
            db.session.query(Tarefa)
            .options(
                joinedload(Tarefa.responsaveis).joinedload(TarefaResponsavel.funcionario),
                joinedload(Tarefa.area),
                joinedload(Tarefa.equipe),
                selectinload(Tarefa.comentarios),
                selectinload(Tarefa.checklist_itens),
            )
            .filter(Tarefa.deleted_at.is_(None))
        )

        if visor_id is not None:
            from app.models.organizacao import EquipeMembro

            minhas_equipes = (
                db.session.query(EquipeMembro.equipe_id)
                .filter(EquipeMembro.funcionario_id == visor_id)
                .scalar_subquery()
            )
            minhas_responsabilidades = (
                db.session.query(TarefaResponsavel.tarefa_id)
                .filter(TarefaResponsavel.funcionario_id == visor_id)
                .scalar_subquery()
            )
            q = q.filter(or_(
                Tarefa.equipe_id.in_(minhas_equipes),
                Tarefa.id.in_(minhas_responsabilidades),
                Tarefa.criado_por_id == visor_id,
            ))

        status_filtro = _parse_enum(status, StatusTarefa, "status")
        if status_filtro is not None:
            q = q.filter(Tarefa.status == status_filtro)
        elif not incluir_encerradas:
            q = q.filter(Tarefa.status.in_([StatusTarefa.ABERTA, StatusTarefa.EM_ANDAMENTO]))

        if modulo:
            q = q.filter(Tarefa.modulo == modulo)
        if area_id is not None:
            q = q.filter(Tarefa.area_id == area_id)
        if equipe_id is not None:
            q = q.filter(Tarefa.equipe_id == equipe_id)
        if responsavel_id is not None:
            q = q.join(TarefaResponsavel).filter(
                TarefaResponsavel.funcionario_id == responsavel_id
            )

        ordem_prioridade = db.case(
            (Tarefa.prioridade == PrioridadeTarefa.URGENTE, 0),
            (Tarefa.prioridade == PrioridadeTarefa.ALTA, 1),
            (Tarefa.prioridade == PrioridadeTarefa.NORMAL, 2),
            else_=3,
        )
        return q.order_by(ordem_prioridade, Tarefa.prazo.is_(None), Tarefa.prazo).all()

    @staticmethod
    def deletar(tarefa_id: int, ator_id: int | None = None) -> Tarefa:
        """Exclui (soft-delete) uma tarefa.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa com deleted_at preenchido.

        Raises:
            ValueError: Se tarefa não encontrada.
        """
        tarefa = TarefaService._get_ativa(tarefa_id)
        snap = BaseService._snapshot(tarefa, _AUDIT_TAREFA)
        tarefa.deleted_at = datetime.now(timezone.utc)
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa.id,
            previous_state=snap,
            new_state=BaseService._snapshot(tarefa, _AUDIT_TAREFA),
            actor_id=ator_id,
        )
        db.session.commit()
        return tarefa

    # ------------------------------------------------------------------
    # Comentários + @menções (2.10b)
    # ------------------------------------------------------------------

    @staticmethod
    def comentar(
        tarefa_id: int,
        texto: str,
        autor_id: int,
        parent_id: int | None = None,
    ) -> TarefaComentario:
        """Adiciona um comentário (ou resposta) à tarefa e notifica os envolvidos.

        Threads: com `parent_id`, o comentário vira **resposta** de outro —
        ramificações com N níveis (estilo Reddit). O autor do comentário-pai
        recebe Aviso de resposta (exceto se respondeu a si mesmo).

        Menção: `@nome` no texto (primeiro ou último nome, sem distinção de
        acentos/caixa). Cada colaborador ativo mencionado recebe um Aviso —
        exceto o próprio autor e quem já foi avisado da resposta.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            texto: Corpo do comentário — obrigatório e não vazio.
            autor_id: Funcionário autor (ativo).
            parent_id: Comentário respondido (mesma tarefa, não deletado).

        Returns:
            TarefaComentario persistido.

        Raises:
            ValueError: Se tarefa/autor/pai não encontrados, pai de outra
                tarefa ou texto vazio.
        """
        from app.models.funcionario import Funcionario

        texto = (texto or "").strip()
        BaseService._require(texto, "comentario")

        tarefa = TarefaService._get_ativa(tarefa_id)
        autor = db.session.get(Funcionario, autor_id)
        if not autor or not autor.ativo:
            raise ValueError("Autor não encontrado ou inativo.")

        pai = None
        if parent_id is not None:
            pai = db.session.get(TarefaComentario, parent_id)
            if not pai or pai.deleted_at is not None:
                raise ValueError("Comentário respondido não encontrado.")
            if pai.tarefa_id != tarefa.id:
                raise ValueError("O comentário respondido pertence a outra tarefa.")

        comentario = TarefaComentario(
            tarefa_id=tarefa.id, autor_id=autor_id, texto=texto, parent_id=parent_id
        )
        db.session.add(comentario)
        db.session.flush()

        AuditService.log_create(
            "tarefas",
            entity_id=tarefa.id,
            new_state={
                "comentario_id": comentario.id,
                "autor_id": autor_id,
                "parent_id": parent_id,
            },
            actor_id=autor_id,
        )

        resumo = texto if len(texto) <= 120 else f"{texto[:117]}..."
        ja_avisados = {autor_id}

        # Aviso de resposta ao autor do comentário-pai (estilo Reddit)
        if pai is not None and pai.autor_id and pai.autor_id not in ja_avisados:
            _notificar(
                pai.autor_id,
                "Responderam seu comentário",
                f"{autor.nome} respondeu seu comentário na tarefa "
                f"'{tarefa.titulo}': \"{resumo}\"",
                tarefa.id,
                autor_id,
            )
            ja_avisados.add(pai.autor_id)

        for mencionado in TarefaService._mencionados(texto, excluir_id=autor_id):
            if mencionado.id in ja_avisados:
                continue
            _notificar(
                mencionado.id,
                "Você foi mencionado em uma tarefa",
                f"{autor.nome} mencionou você na tarefa '{tarefa.titulo}': \"{resumo}\"",
                tarefa.id,
                autor_id,
            )
            ja_avisados.add(mencionado.id)

        db.session.commit()
        return comentario

    @staticmethod
    def arvore_comentarios(tarefa_id: int) -> list[dict]:
        """Monta a árvore de comentários da tarefa, com poda de removidos.

        Regra de visibilidade (estilo Reddit): comentário ativo aparece;
        comentário removido **com respostas visíveis** vira placeholder
        (preserva a ramificação); removido sem respostas visíveis some.

        Args:
            tarefa_id: PK da tarefa.

        Returns:
            Lista de nós raiz, cada um: {"c": TarefaComentario,
            "removido": bool, "respostas": [nós filhos...]}.
        """
        comentarios = (
            db.session.query(TarefaComentario)
            .filter_by(tarefa_id=tarefa_id)
            .order_by(TarefaComentario.criado_em)
            .all()
        )
        filhos: dict[int | None, list[TarefaComentario]] = {}
        for c in comentarios:
            filhos.setdefault(c.parent_id, []).append(c)

        def montar(c: TarefaComentario) -> dict | None:
            respostas = [
                no for filho in filhos.get(c.id, [])
                if (no := montar(filho)) is not None
            ]
            removido = c.deleted_at is not None
            if removido and not respostas:
                return None
            return {"c": c, "removido": removido, "respostas": respostas}

        return [
            no for raiz in filhos.get(None, [])
            if (no := montar(raiz)) is not None
        ]

    @staticmethod
    def deletar_comentario(
        comentario_id: int,
        ator_id: int,
        pode_moderar: bool = False,
    ) -> TarefaComentario:
        """Exclui (soft-delete) um comentário.

        O autor pode excluir o próprio comentário; terceiros precisam de
        moderação (`pode_moderar=True`, decidido pelo blueprint via RBAC).

        Args:
            comentario_id: PK do comentário (não deletado).
            ator_id: Quem está excluindo.
            pode_moderar: True permite excluir comentário de outra pessoa.

        Returns:
            TarefaComentario com deleted_at preenchido.

        Raises:
            ValueError: Se não encontrado ou sem permissão.
        """
        comentario = db.session.get(TarefaComentario, comentario_id)
        if not comentario or comentario.deleted_at is not None:
            raise ValueError("Comentário não encontrado.")
        if comentario.autor_id != ator_id and not pode_moderar:
            raise ValueError("Sem permissão para excluir este comentário.")

        comentario.deleted_at = datetime.now(timezone.utc)
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=comentario.tarefa_id,
            previous_state={"comentario_id": comentario.id, "texto": comentario.texto},
            new_state={"comentario_excluido": comentario.id},
            actor_id=ator_id,
        )
        db.session.commit()
        return comentario

    @staticmethod
    def _normalizar(texto: str) -> str:
        """Remove acentos e baixa a caixa para comparação de menções."""
        return "".join(
            c for c in unicodedata.normalize("NFD", texto)
            if unicodedata.category(c) != "Mn"
        ).lower()

    @staticmethod
    def _mencionados(texto: str, excluir_id: int | None = None) -> list:
        """Resolve os tokens `@nome` do texto em funcionários ativos.

        Compara cada token (sem acentos/caixa) com o primeiro e o último
        nome de cada colaborador ativo. Tokens ambíguos notificam todos os
        correspondentes; tokens sem correspondência são ignorados.
        """
        from app.models.funcionario import Funcionario

        tokens = {
            TarefaService._normalizar(t)
            for t in re.findall(r"@([A-Za-zÀ-ÖØ-öø-ÿ]+)", texto)
        }
        if not tokens:
            return []

        achados = []
        for f in db.session.query(Funcionario).filter_by(ativo=True).all():
            if f.id == excluir_id:
                continue
            partes = f.nome.split()
            candidatos = {TarefaService._normalizar(partes[0])}
            if len(partes) > 1:
                candidatos.add(TarefaService._normalizar(partes[-1]))
            if candidatos & tokens:
                achados.append(f)
        return achados

    # ------------------------------------------------------------------
    # Checklist de subitens (2.10c)
    # ------------------------------------------------------------------

    @staticmethod
    def adicionar_item_checklist(tarefa_id: int, descricao: str, ator_id: int | None = None) -> TarefaChecklistItem:
        """Adiciona um subitem ao checklist da tarefa.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            descricao: Texto do item — obrigatório e não vazio.
            ator_id: ID do ator (auditoria).

        Returns:
            TarefaChecklistItem persistido (ao fim da lista).

        Raises:
            ValueError: Se tarefa não encontrada ou descrição vazia.
        """
        descricao = (descricao or "").strip()
        BaseService._require(descricao, "descricao")

        tarefa = TarefaService._get_ativa(tarefa_id)
        ultima_ordem = (
            db.session.query(db.func.coalesce(db.func.max(TarefaChecklistItem.ordem), 0))
            .filter_by(tarefa_id=tarefa.id)
            .scalar()
        )
        item = TarefaChecklistItem(
            tarefa_id=tarefa.id, descricao=descricao, ordem=ultima_ordem + 1
        )
        db.session.add(item)
        db.session.flush()

        AuditService.log_create(
            "tarefas",
            entity_id=tarefa.id,
            new_state={"checklist_item_id": item.id, "descricao": descricao},
            actor_id=ator_id,
        )
        db.session.commit()
        return item

    @staticmethod
    def alternar_item_checklist(item_id: int, ator_id: int | None = None) -> TarefaChecklistItem:
        """Alterna o estado concluído de um item do checklist (idempotência: inverte).

        Args:
            item_id: PK do item.
            ator_id: ID do ator (auditoria).

        Returns:
            TarefaChecklistItem atualizado.

        Raises:
            ValueError: Se item não encontrado.
        """
        item = db.session.get(TarefaChecklistItem, item_id)
        if not item:
            raise ValueError("Item de checklist não encontrado.")

        antes = item.concluido
        item.concluido = not antes
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=item.tarefa_id,
            previous_state={"checklist_item_id": item.id, "concluido": antes},
            new_state={"checklist_item_id": item.id, "concluido": item.concluido},
            actor_id=ator_id,
        )
        db.session.commit()
        return item

    @staticmethod
    def remover_item_checklist(item_id: int, ator_id: int | None = None) -> None:
        """Remove um item do checklist (exclusão real; conteúdo preservado no audit).

        Args:
            item_id: PK do item.
            ator_id: ID do ator (auditoria).

        Raises:
            ValueError: Se item não encontrado.
        """
        item = db.session.get(TarefaChecklistItem, item_id)
        if not item:
            raise ValueError("Item de checklist não encontrado.")

        snapshot = {
            "checklist_item_id": item.id,
            "descricao": item.descricao,
            "concluido": item.concluido,
        }
        tarefa_id = item.tarefa_id
        db.session.delete(item)
        db.session.flush()

        AuditService.log_update(
            "tarefas",
            entity_id=tarefa_id,
            previous_state=snapshot,
            new_state={"checklist_item_removido": snapshot["checklist_item_id"]},
            actor_id=ator_id,
        )
        db.session.commit()

    @staticmethod
    def visivel_para(tarefa_id: int, funcionario_id: int) -> bool:
        """Verifica se a tarefa está no escopo de visibilidade do funcionário (2.10a).

        Mesma regra do escopo de `listar`: criador, responsável ou membro da
        equipe vinculada. Usada como guard de IDOR nas mutações — quem não vê
        a tarefa também não pode agir sobre ela.

        Args:
            tarefa_id: PK da tarefa.
            funcionario_id: Funcionário a verificar.

        Returns:
            True se visível; False se fora do escopo, inexistente ou deletada.
        """
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            return False
        if tarefa.criado_por_id == funcionario_id:
            return True
        if any(r.funcionario_id == funcionario_id for r in tarefa.responsaveis):
            return True
        if tarefa.equipe_id is not None:
            from app.models.organizacao import EquipeMembro

            return db.session.query(EquipeMembro).filter_by(
                equipe_id=tarefa.equipe_id, funcionario_id=funcionario_id
            ).first() is not None
        return False

    # ------------------------------------------------------------------
    # Helpers privados
    # ------------------------------------------------------------------

    @staticmethod
    def _get_ativa(tarefa_id: int) -> Tarefa:
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            raise ValueError("Tarefa não encontrada.")
        return tarefa
