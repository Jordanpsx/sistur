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
from datetime import date, datetime, timedelta, timezone

from app.core.audit import AuditService
from app.extensions import db
from app.models.tarefa import (
    ORDEM_NIVEL_TAREFA,
    NivelTarefa,
    PeriodoTarefa,
    PrioridadeTarefa,
    StatusTarefa,
    Tarefa,
    TarefaChecklistItem,
    TarefaComentario,
    TarefaNivel,
    TarefaResponsavel,
    TarefaSupervisao,
)
from app.services.base import BaseService

# Palavras consideradas após um `@` ao casar nome completo (2.10f). Cobre
# nomes brasileiros com partículas ("Alice Rodrigues de Araujo") sem deixar o
# regex varrer a frase inteira atrás de um nome que não existe.
_MAX_PALAVRAS_NOME = 5

_AUDIT_TAREFA = [
    "id", "titulo", "status", "prioridade", "prazo", "modulo",
    "source_id", "area_id", "equipe_id", "periodo_tipo",
    "periodo_referencia", "pessoal", "deleted_at",
]

_STATUS_LABELS = {
    StatusTarefa.ABERTA: "Não iniciada",
    StatusTarefa.EM_ANDAMENTO: "Em andamento",
    StatusTarefa.CONCLUIDA: "Concluída",
    StatusTarefa.CANCELADA: "Cancelada",
}


def _notificar(funcionario_id: int, titulo: str, mensagem: str,
               referencia_id: int, ator_id: int | None,
               referencia_tipo: str = "tarefa") -> None:
    """Aviso de tarefa ao funcionário (melhor esforço, nunca bloqueia).

    `referencia_tipo="tarefa_comentario"` faz o aviso apontar para o
    **comentário**, e não para a tarefa: é o que permite ao módulo de Avisos
    levar a pessoa direto ao trecho da conversa em que ela foi mencionada.
    """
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
        referencia_tipo=referencia_tipo,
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
        pessoal: bool = False,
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
            equipe_id: Equipe (2.1) — opcional. Incompatível com `pessoal=True`.
            periodo_tipo: DIA/SEMANA para checklists por período — opcional.
            periodo_referencia: O dia, ou a segunda-feira da semana — opcional.
            responsaveis_ids: Funcionários responsáveis (notificados via Aviso).
            pessoal: Tarefa de autogerenciamento (2.13b) — separada do quadro
                de equipe; visibilidade governada pela árvore de supervisão
                (2.13c), não pelo escopo do 2.10a. **Imutável após criação.**
            ator_id: ID do ator (auditoria) — também o dono, quando `pessoal=True`.

        Returns:
            Tarefa persistida.

        Raises:
            ValueError: Se título vazio, enum/valor inválido, ou `pessoal=True`
                com `equipe_id` preenchido.
        """
        titulo = (titulo or "").strip()
        BaseService._require(titulo, "titulo")
        if pessoal and equipe_id is not None:
            raise ValueError(
                "Tarefa pessoal não pode ter equipe — é para autogerenciamento, "
                "separada do quadro de equipe."
            )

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
            pessoal=pessoal,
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
            ValueError: Se tarefa não encontrada, título vazio, enum inválido,
                ou tentativa de vincular equipe a uma tarefa pessoal.
        """
        titulo = (titulo or "").strip()
        BaseService._require(titulo, "titulo")

        tarefa = TarefaService._get_ativa(tarefa_id)
        # `pessoal` é imutável (2.13b) — e por ser imutável, `equipe_id`
        # nunca pode ser reintroduzido aqui, senão a tarefa voltaria a
        # aparecer no quadro de equipe por baixo do capô.
        if tarefa.pessoal and equipe_id is not None:
            raise ValueError("Tarefa pessoal não pode ter equipe.")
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
        janela_inicio: date | None = None,
        janela_fim: date | None = None,
        pessoal: bool | None = None,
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

        **`pessoal` não é coberto pelo escopo acima** (2.13b) — é um filtro à
        parte. `visor_id=None` (`tarefas.view_all`) nunca deve ser combinado
        com `pessoal=True`/`None` para listar tarefas de terceiros: view_all é
        bypass de escopo de **equipe**, não de privacidade pessoal (D28/D29).
        Quem chama para montar "Minhas Tarefas" deve sempre passar o próprio
        id como `visor_id`, nunca `None`, mesmo que o ator tenha view_all.

        Args:
            status: Filtra por um status específico (opcional).
            modulo/area_id/equipe_id/responsavel_id: Filtros opcionais.
            incluir_encerradas: Se False (padrão), mostra só ABERTA/EM_ANDAMENTO,
                ocultando CONCLUIDA/CANCELADA/EXPIRADA (2.14b) —
                exceto quando `status` pede explicitamente uma delas.
            visor_id: Funcionário cujo escopo de visibilidade limita o resultado.
            janela_inicio/janela_fim: Recorte temporal (2.13a). A tarefa entra
                se a **periodicidade** (`periodo_referencia`) cair na janela,
                **ou** se o **prazo** cair nela, **ou** se ela não tiver
                **nenhum dos dois** (2.14g — terceiro ramo). Sem o terceiro
                ramo, aplicar um recorte de período faz tarefa sem período e
                sem prazo desaparecer do quadro sem nenhum lugar pra
                reaparecer — medido contra dados reais do staging: 3 das 7
                tarefas ativas não tinham nenhum dos dois campos. Ambos None
                (nenhuma janela escolhida) = sem recorte, comportamento
                inalterado.
            pessoal: True = só pessoais; False = só de equipe/gerais; None
                (padrão) = sem filtro. O quadro de equipe usa `False`; "Minhas
                Tarefas" usa `True` — as duas superfícies não se misturam.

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
        if pessoal is not None:
            q = q.filter(Tarefa.pessoal.is_(pessoal))

        if janela_inicio is not None and janela_fim is not None:
            q = q.filter(or_(
                db.and_(
                    Tarefa.periodo_referencia.isnot(None),
                    Tarefa.periodo_referencia >= janela_inicio,
                    Tarefa.periodo_referencia <= janela_fim,
                ),
                db.and_(
                    Tarefa.prazo.isnot(None),
                    Tarefa.prazo >= janela_inicio,
                    Tarefa.prazo <= janela_fim,
                ),
                # 2.14g — terceiro ramo: tarefa sem periodicidade e sem prazo
                # não tem como "cair" em janela nenhuma. Sem este ramo, ela
                # simplesmente some ao aplicar qualquer recorte de período —
                # não fica em nenhuma semana, não fica em nenhum mês, só
                # desaparece. Fica sempre visível até ser concluída/cancelada.
                db.and_(
                    Tarefa.periodo_referencia.is_(None),
                    Tarefa.prazo.is_(None),
                ),
            ))

        ordem_prioridade = db.case(
            (Tarefa.prioridade == PrioridadeTarefa.URGENTE, 0),
            (Tarefa.prioridade == PrioridadeTarefa.ALTA, 1),
            (Tarefa.prioridade == PrioridadeTarefa.NORMAL, 2),
            else_=3,
        )
        return q.order_by(ordem_prioridade, Tarefa.prazo.is_(None), Tarefa.prazo).all()

    @staticmethod
    def janela_periodo(tipo: str, referencia: date) -> tuple[date, date, str]:
        """Calcula a janela de datas de um período e seu rótulo (2.13a).

        Args:
            tipo: "DIA" | "SEMANA" | "MES". Valor desconhecido cai em DIA.
            referencia: Qualquer data dentro do período desejado.

        Returns:
            Tupla (inicio, fim, rotulo) — `fim` é inclusivo e o rótulo já vem
            pronto para o navegador ("Semana de 28/07 a 03/08").
        """
        import calendar as _cal

        tipo = (tipo or "DIA").upper()

        if tipo == "SEMANA":
            inicio = referencia - timedelta(days=referencia.weekday())  # segunda
            fim = inicio + timedelta(days=6)
            return inicio, fim, f"Semana de {inicio.strftime('%d/%m')} a {fim.strftime('%d/%m')}"

        if tipo == "MES":
            inicio = referencia.replace(day=1)
            fim = referencia.replace(day=_cal.monthrange(referencia.year, referencia.month)[1])
            meses = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
                     "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
            return inicio, fim, f"{meses[referencia.month]} de {referencia.year}"

        return referencia, referencia, referencia.strftime("%d/%m/%Y")

    @staticmethod
    def periodo_adjacente(tipo: str, referencia: date, passo: int) -> date:
        """Data de referência do período anterior/seguinte (navegação ◀ ▶).

        Args:
            tipo: "DIA" | "SEMANA" | "MES".
            referencia: Data de referência atual.
            passo: -1 para o anterior, +1 para o seguinte.

        Returns:
            Nova data de referência.
        """
        tipo = (tipo or "DIA").upper()
        if tipo == "SEMANA":
            return referencia + timedelta(weeks=passo)
        if tipo == "MES":
            # Anda pelas bordas do mês para não estourar em dia 29-31
            primeiro = referencia.replace(day=1)
            return (
                (primeiro + timedelta(days=32)).replace(day=1) if passo > 0
                else (primeiro - timedelta(days=1)).replace(day=1)
            )
        return referencia + timedelta(days=passo)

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
                comentario.id,
                autor_id,
                referencia_tipo="tarefa_comentario",
            )
            ja_avisados.add(pai.autor_id)

        for mencionado in TarefaService._mencionados(texto, excluir_id=autor_id):
            if mencionado.id in ja_avisados:
                continue
            _notificar(
                mencionado.id,
                "Você foi mencionado em uma tarefa",
                f"{autor.nome} mencionou você na tarefa '{tarefa.titulo}': \"{resumo}\"",
                comentario.id,
                autor_id,
                referencia_tipo="tarefa_comentario",
            )
            ja_avisados.add(mencionado.id)

        # Referência cruzada `#<id>` (2.10f): quem cuida da tarefa citada precisa
        # saber que ela foi puxada para outra discussão. O aviso aponta para a
        # tarefa CITADA — é o contexto dela que mudou.
        for citada in TarefaService._tarefas_referenciadas(texto, excluir_id=tarefa.id):
            interessados = {r.funcionario_id for r in citada.responsaveis}
            if citada.criado_por_id:
                interessados.add(citada.criado_por_id)
            for dest_id in sorted(interessados - ja_avisados):
                _notificar(
                    dest_id,
                    "Sua tarefa foi citada em outra",
                    f"{autor.nome} citou a tarefa '{citada.titulo}' "
                    f"em '{tarefa.titulo}': \"{resumo}\"",
                    citada.id,
                    autor_id,
                )
                ja_avisados.add(dest_id)

        db.session.commit()
        return comentario

    @staticmethod
    def arvore_comentarios(tarefa_id: int, visor_id: int | None = None) -> list[dict]:
        """Monta a árvore de comentários da tarefa, com poda de removidos.

        Regra de visibilidade (estilo Reddit): comentário ativo aparece;
        comentário removido **com respostas visíveis** vira placeholder
        (preserva a ramificação); removido sem respostas visíveis some.

        Args:
            tarefa_id: PK da tarefa.
            visor_id:  Escopo de quem lê (2.10a). Quando informado, o **nome**
                da tarefa/item citado só acompanha a menção se essa pessoa
                puder ver a tarefa citada — senão o link mostra apenas o
                token. Sem isso, uma citação vazaria títulos de quadros de
                outras equipes para dentro da conversa. None = enxerga tudo.

        Returns:
            Lista de nós raiz, cada um: {"c": TarefaComentario,
            "removido": bool, "respostas": [nós filhos...],
            "segmentos": [...]}.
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

        # Um índice para a thread inteira — resolver por comentário varreria os
        # funcionários ativos N vezes.
        indice = TarefaService.indice_mencoes() if comentarios else None

        def montar(c: TarefaComentario) -> dict | None:
            respostas = [
                no for filho in filhos.get(c.id, [])
                if (no := montar(filho)) is not None
            ]
            removido = c.deleted_at is not None
            if removido and not respostas:
                return None
            return {
                "c": c,
                "removido": removido,
                "respostas": respostas,
                "segmentos": [] if removido else TarefaService.segmentos_mencoes(c.texto, indice),
            }

        raizes = [
            no for raiz in filhos.get(None, [])
            if (no := montar(raiz)) is not None
        ]

        if visor_id is not None:
            TarefaService._ocultar_nomes_fora_do_escopo(raizes, visor_id)
        return raizes

    @staticmethod
    def _ocultar_nomes_fora_do_escopo(nos: list[dict], visor_id: int) -> None:
        """Apaga o `nome` das citações cujo alvo o leitor não pode ver.

        A visibilidade é consultada uma vez por tarefa distinta da thread, não
        por menção — uma thread que cita a mesma tarefa dez vezes faz uma
        consulta, não dez.
        """
        alvos: set[int] = set()

        def coletar(lista):
            for no in lista:
                for seg in no["segmentos"]:
                    if seg.get("tarefa_id"):
                        alvos.add(seg["tarefa_id"])
                coletar(no["respostas"])

        coletar(nos)
        if not alvos:
            return

        visivel = {
            tid: TarefaService.visivel_para(tid, visor_id) for tid in alvos
        }

        def aplicar(lista):
            for no in lista:
                for seg in no["segmentos"]:
                    tid = seg.get("tarefa_id")
                    if tid is not None and not visivel.get(tid):
                        seg["nome"] = None
                aplicar(no["respostas"])

        aplicar(nos)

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
    def indice_mencoes() -> dict:
        """Pré-carrega o índice de nomes usado por `resolver_mencoes`.

        Quem resolve vários textos (uma thread inteira, por exemplo) monta o
        índice **uma vez** e o injeta, em vez de varrer os funcionários ativos
        por comentário.

        Returns:
            Dict com `por_completo` e `por_parte` (nome normalizado → lista de
            Funcionario).
        """
        from app.models.funcionario import Funcionario

        por_completo: dict[str, list] = {}
        por_parte: dict[str, list] = {}
        for f in db.session.query(Funcionario).filter_by(ativo=True).all():
            partes = f.nome.split()
            if not partes:
                continue
            por_completo.setdefault(TarefaService._normalizar(f.nome), []).append(f)
            por_parte.setdefault(TarefaService._normalizar(partes[0]), []).append(f)
            if len(partes) > 1:
                por_parte.setdefault(TarefaService._normalizar(partes[-1]), []).append(f)
        return {"por_completo": por_completo, "por_parte": por_parte}

    @staticmethod
    def segmentos_mencoes(texto: str, indice: dict | None = None) -> list[dict]:
        """Fatia o texto em segmentos para renderização com menções destacadas.

        O template itera os segmentos e escapa cada `texto` normalmente — nada
        de HTML montado no service, então não há superfície de XSS.

        Args:
            texto:  Corpo do comentário.
            indice: Índice de `indice_mencoes()`, quando já pré-carregado.

        Returns:
            Lista de dicts em ordem, cada um com `tipo`
            ("texto" | "funcionario" | "tarefa"), `texto` (str) e, nas menções,
            `alvo_id` (int) — o id do funcionário ou da tarefa citada.
        """
        spans = TarefaService.resolver_mencoes(texto, indice=indice)
        if not spans:
            return [{"tipo": "texto", "texto": texto}] if texto else []

        segmentos: list[dict] = []
        cursor = 0
        for span in spans:
            if span["inicio"] < cursor:
                continue  # homônimo já coberto por um span anterior
            if span["inicio"] > cursor:
                segmentos.append({"tipo": "texto", "texto": texto[cursor:span["inicio"]]})
            seg = {
                "tipo": span["tipo"],
                "texto": span["rotulo"],
                "alvo_id": span["alvo"].id,
            }
            if span["tipo"] == "tarefa":
                # `#12` não diz nada na conversa — o nome é que informa.
                seg["nome"] = span["alvo"].titulo
                seg["tarefa_id"] = span["alvo"].id
            elif span["tipo"] == "item":
                seg["nome"] = span["alvo"].descricao
                # O link do item precisa da tarefa dona para poder navegar
                seg["tarefa_id"] = span["alvo"].tarefa_id
            segmentos.append(seg)
            cursor = span["fim"]

        if cursor < len(texto):
            segmentos.append({"tipo": "texto", "texto": texto[cursor:]})
        return segmentos

    @staticmethod
    def resolver_mencoes(texto: str, indice: dict | None = None) -> list[dict]:
        """Resolve `@pessoa` e `#tarefa` do texto, devolvendo os trechos casados (2.10f).

        **Fonte única** de menções: a notificação e a renderização consomem este
        mesmo resultado, para que o que é destacado na tela seja exatamente o que
        gerou aviso — antes, o parser vivia só no caminho da notificação e a tela
        não tinha como saber o que havia casado.

        Pessoas: aceita nome composto (`@Ana Gonçalves`), casando o token de duas
        palavras contra o nome completo antes de cair para uma palavra só
        (primeiro ou último nome). Sem acento e sem caixa. Token ambíguo casa
        todos os homônimos; token desconhecido é ignorado (vira texto comum).

        Tarefas: `#<id>` de tarefa existente e não deletada. Só o número é
        exposto — nunca o título — para que a referência não vaze o conteúdo de
        uma tarefa fora do escopo de quem lê.

        Args:
            texto:  Corpo do comentário.
            indice: Índice de `indice_mencoes()` já pré-carregado. None monta
                um por chamada — passe o índice ao resolver vários textos.

        Returns:
            Lista de dicts ordenada pela posição no texto, cada um com:
            `inicio` (int), `fim` (int), `tipo` ("funcionario" | "tarefa"),
            `alvo` (Funcionario | Tarefa) e `rotulo` (str, trecho casado).
        """
        if not texto:
            return []

        spans: list[dict] = []

        # ── Pessoas ────────────────────────────────────────────────────────
        # Captura o @ seguido de até _MAX_PALAVRAS_NOME palavras e casa o nome
        # MAIS LONGO possível: nomes reais têm partículas ("Alice Rodrigues de
        # Araujo"), então parar em duas palavras destacaria só o primeiro nome
        # enquanto o resto do que o usuário escolheu ficaria como texto solto.
        palavra = r"[^\W\d_]+(?:['’\-][^\W\d_]+)*"
        padrao_pessoa = re.compile(
            rf"@({palavra}(?:[ \t]+{palavra}){{0,{_MAX_PALAVRAS_NOME - 1}}})",
            re.UNICODE,
        )
        matches = list(padrao_pessoa.finditer(texto))
        if matches:
            idx = indice if indice is not None else TarefaService.indice_mencoes()
            por_completo = idx["por_completo"]
            por_parte = idx["por_parte"]

            for m in matches:
                # Recorta as palavras preservando as posições exatas no texto
                partes = [
                    (w.group(0), w.start() + m.start(1), w.end() + m.start(1))
                    for w in re.finditer(palavra, m.group(1), re.UNICODE)
                ]
                achados, fim = [], None

                # Do nome completo mais longo para o mais curto
                for k in range(len(partes), 0, -1):
                    tentativa = TarefaService._normalizar(
                        " ".join(p[0] for p in partes[:k])
                    )
                    if tentativa in por_completo:
                        achados, fim = por_completo[tentativa], partes[k - 1][2]
                        break

                # Sem nome completo: cai para primeiro/último nome (1 palavra)
                if not achados:
                    simples = TarefaService._normalizar(partes[0][0])
                    achados = por_parte.get(simples) or []
                    fim = partes[0][2]

                for alvo in achados:
                    spans.append({
                        "inicio": m.start(),
                        "fim": fim,
                        "tipo": "funcionario",
                        "alvo": alvo,
                        "rotulo": texto[m.start():fim],
                    })

        # ── Itens de checklist ─────────────────────────────────────────────
        # `#i<id>` — não colide com `#<id>` de tarefa, que exige dígito logo
        # após o `#`. Permite apontar para um subitem específico, não só para
        # a tarefa inteira.
        refs_item = list(re.finditer(r"#i(\d+)", texto))
        if refs_item:
            ids_item = {int(r.group(1)) for r in refs_item}
            itens = {
                i.id: i
                for i in db.session.query(TarefaChecklistItem)
                .filter(TarefaChecklistItem.id.in_(ids_item))
                .all()
            }
            for r in refs_item:
                alvo = itens.get(int(r.group(1)))
                if alvo is not None:
                    spans.append({
                        "inicio": r.start(),
                        "fim": r.end(),
                        "tipo": "item",
                        "alvo": alvo,
                        "rotulo": r.group(0),
                    })

        # ── Tarefas ────────────────────────────────────────────────────────
        refs = list(re.finditer(r"#(\d+)", texto))
        if refs:
            ids = {int(r.group(1)) for r in refs}
            encontradas = {
                t.id: t
                for t in db.session.query(Tarefa).filter(
                    Tarefa.id.in_(ids), Tarefa.deleted_at.is_(None)
                ).all()
            }
            for r in refs:
                alvo = encontradas.get(int(r.group(1)))
                if alvo is not None:
                    spans.append({
                        "inicio": r.start(),
                        "fim": r.end(),
                        "tipo": "tarefa",
                        "alvo": alvo,
                        "rotulo": r.group(0),
                    })

        spans.sort(key=lambda s: (s["inicio"], s["fim"]))
        return spans

    @staticmethod
    def _mencionados(texto: str, excluir_id: int | None = None) -> list:
        """Funcionários ativos mencionados via `@nome`, sem repetição.

        Args:
            texto:      Corpo do comentário.
            excluir_id: Não retorna este funcionário (tipicamente o autor).

        Returns:
            Lista de Funcionario, na ordem em que aparecem no texto.
        """
        vistos: set[int] = set()
        achados = []
        for span in TarefaService.resolver_mencoes(texto):
            if span["tipo"] != "funcionario":
                continue
            alvo = span["alvo"]
            if alvo.id == excluir_id or alvo.id in vistos:
                continue
            vistos.add(alvo.id)
            achados.append(alvo)
        return achados

    @staticmethod
    def _tarefas_referenciadas(texto: str, excluir_id: int | None = None) -> list:
        """Tarefas citadas via `#<id>`, sem repetição.

        Args:
            texto:      Corpo do comentário.
            excluir_id: Não retorna esta tarefa (a própria em que se comenta).

        Returns:
            Lista de Tarefa, na ordem em que aparecem no texto.
        """
        vistos: set[int] = set()
        achados = []
        for span in TarefaService.resolver_mencoes(texto):
            if span["tipo"] != "tarefa":
                continue
            alvo = span["alvo"]
            if alvo.id == excluir_id or alvo.id in vistos:
                continue
            vistos.add(alvo.id)
            achados.append(alvo)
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

    @staticmethod
    def pode_ver(tarefa_id: int, funcionario_id: int, visor_id: int | None) -> bool:
        """Guard de IDOR unificado (2.13b) — compõe escopo de equipe + firewall pessoal.

        Tarefa pessoal usa **sempre** `pode_ver_tarefas_pessoais`, mesmo para
        quem tem `tarefas.view_all` (`visor_id=None`): view_all é bypass de
        escopo de **equipe** (2.10a), nunca de conteúdo pessoal (D28/D29).
        Tarefa de equipe segue exatamente a regra existente do 2.10a, sem
        nenhuma mudança — `visor_id=None` continua enxergando tudo.

        Args:
            tarefa_id: PK da tarefa.
            funcionario_id: Quem está tentando ver.
            visor_id: `None` = bypass do escopo de equipe (`tarefas.view_all`);
                caso contrário, o próprio `funcionario_id` (escopo aplicado).

        Returns:
            True se `funcionario_id` pode ver a tarefa.
        """
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            return False
        if tarefa.pessoal:
            return TarefaService.pode_ver_tarefas_pessoais(funcionario_id, tarefa.criado_por_id)
        if visor_id is None:
            return True
        return TarefaService.visivel_para(tarefa_id, visor_id)

    @staticmethod
    def pode_gerenciar(tarefa_id: int, funcionario_id: int) -> bool:
        """Quem pode criar/editar/mudar status/excluir a tarefa (2.13b, D25).

        Tarefa pessoal: **só o dono** — nem quem está acima na árvore de
        supervisão pode gerenciar, só ver e comentar (D25). Tarefa de
        equipe: sem restrição adicional aqui — continua inteiramente
        governada pelo RBAC de `tarefas.*` já existente (2.10a).

        Args:
            tarefa_id: PK da tarefa.
            funcionario_id: Quem está tentando agir.

        Returns:
            True se `funcionario_id` pode gerenciar a tarefa.
        """
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            return False
        if tarefa.pessoal:
            return tarefa.criado_por_id == funcionario_id
        return True

    # ------------------------------------------------------------------
    # Árvore de supervisão (2.13c) — exclusiva de Tarefas, não é RBAC
    # ------------------------------------------------------------------

    @staticmethod
    def definir_nivel(funcionario_id: int, nivel, ator_id: int | None = None) -> TarefaNivel:
        """Atribui o nível hierárquico de um funcionário na árvore de Tarefas.

        Promover alguém a `SOCIO` remove automaticamente qualquer supervisor
        que já tivesse: Sócio nunca é subordinado nesta árvore — a
        visibilidade dele vem do bypass em `pode_ver_tarefas_pessoais`, não
        de posição na árvore (não há "vários chefes de Sócio" a representar).

        Restrito a super_admin no blueprint (D26/D28) — quem configura a
        estrutura não necessariamente vê o conteúdo que ela protege.

        Args:
            funcionario_id: Quem recebe o nível.
            nivel: "FUNCIONARIO" | "SUPERVISOR" | "GERENTE" | "SOCIO".
            ator_id: ID do ator (auditoria).

        Returns:
            TarefaNivel persistido (criado ou atualizado).

        Raises:
            ValueError: Funcionário inexistente/inativo ou nível inválido.
        """
        from app.models.funcionario import Funcionario

        nivel = _parse_enum(nivel, NivelTarefa, "nivel", obrigatorio=True)

        funcionario = db.session.get(Funcionario, funcionario_id)
        if not funcionario or not funcionario.ativo:
            raise ValueError("Funcionário não encontrado ou inativo.")

        existente = (
            db.session.query(TarefaNivel)
            .filter_by(funcionario_id=funcionario_id)
            .first()
        )
        if existente:
            snap = {"nivel": existente.nivel.value}
            existente.nivel = nivel
            db.session.flush()
            AuditService.log_update(
                "tarefas_nivel",
                entity_id=existente.id,
                previous_state=snap,
                new_state={"funcionario_id": funcionario_id, "nivel": nivel.value},
                actor_id=ator_id,
            )
            registro = existente
        else:
            registro = TarefaNivel(funcionario_id=funcionario_id, nivel=nivel)
            db.session.add(registro)
            db.session.flush()
            AuditService.log_create(
                "tarefas_nivel",
                entity_id=registro.id,
                new_state={"funcionario_id": funcionario_id, "nivel": nivel.value},
                actor_id=ator_id,
            )

        if nivel == NivelTarefa.SOCIO:
            edge = (
                db.session.query(TarefaSupervisao)
                .filter_by(funcionario_id=funcionario_id)
                .first()
            )
            if edge:
                AuditService.log_delete(
                    "tarefas_supervisao",
                    entity_id=edge.id,
                    previous_state={"funcionario_id": funcionario_id, "supervisor_id": edge.supervisor_id},
                    actor_id=ator_id,
                )
                db.session.delete(edge)

        db.session.commit()
        return registro

    @staticmethod
    def nivel_de(funcionario_id: int) -> NivelTarefa:
        """Nível hierárquico de um funcionário na árvore de Tarefas.

        Args:
            funcionario_id: PK do funcionário.

        Returns:
            NivelTarefa — `FUNCIONARIO` se não houver registro (padrão).
        """
        registro = (
            db.session.query(TarefaNivel)
            .filter_by(funcionario_id=funcionario_id)
            .first()
        )
        return registro.nivel if registro else NivelTarefa.FUNCIONARIO

    @staticmethod
    def mapa_niveis() -> dict[int, NivelTarefa]:
        """Carrega os níveis atribuídos em uma query: {funcionario_id: nivel}.

        Quem não aparece no dict é `NivelTarefa.FUNCIONARIO` (padrão).

        Returns:
            Dict funcionario_id → NivelTarefa.
        """
        return {
            row.funcionario_id: row.nivel
            for row in db.session.query(TarefaNivel).all()
        }

    @staticmethod
    def definir_supervisor(funcionario_id: int, supervisor_id: int, ator_id: int | None = None) -> TarefaSupervisao:
        """Atribui (ou substitui) o supervisor direto de um funcionário na árvore de Tarefas.

        Restrito a super_admin no blueprint (D26) — a árvore fica isolada do
        RBAC dos demais módulos por não existir permissão granular própria.

        Args:
            funcionario_id: Quem passa a ter este supervisor.
            supervisor_id:  O novo supervisor direto.
            ator_id:        ID do ator (auditoria).

        Returns:
            TarefaSupervisao persistida (criada ou atualizada).

        Raises:
            ValueError: Funcionário/supervisor inexistente ou inativo,
                auto-supervisão, Sócio como subordinado, nível do supervisor
                não maior que o do funcionário, áreas diferentes quando o
                funcionário é FUNCIONARIO (ou sem área definida), ou ciclo.
        """
        from app.models.funcionario import Funcionario

        if funcionario_id == supervisor_id:
            raise ValueError("Um funcionário não pode ser seu próprio supervisor.")

        funcionario = db.session.get(Funcionario, funcionario_id)
        if not funcionario or not funcionario.ativo:
            raise ValueError("Funcionário não encontrado ou inativo.")

        supervisor = db.session.get(Funcionario, supervisor_id)
        if not supervisor or not supervisor.ativo:
            raise ValueError("Supervisor não encontrado ou inativo.")

        nivel_funcionario = TarefaService.nivel_de(funcionario_id)
        nivel_supervisor = TarefaService.nivel_de(supervisor_id)

        if nivel_funcionario == NivelTarefa.SOCIO:
            raise ValueError(
                "Sócio não reporta a ninguém nesta hierarquia — a visibilidade dele "
                "já é total por definição de nível."
            )
        if ORDEM_NIVEL_TAREFA[nivel_supervisor] <= ORDEM_NIVEL_TAREFA[nivel_funcionario]:
            raise ValueError(
                "O supervisor precisa ter nível hierárquico maior que o do funcionário "
                f"({nivel_supervisor.value} não é maior que {nivel_funcionario.value})."
            )

        # Mesma área só é exigido na base (Funcionário↔Supervisor) — Gerência
        # supervisiona várias áreas ao mesmo tempo, por natureza do cargo.
        if nivel_funcionario == NivelTarefa.FUNCIONARIO:
            if funcionario.area_id is None or supervisor.area_id is None:
                raise ValueError(
                    "Funcionário e supervisor precisam ter área definida — a árvore de "
                    "supervisão é isolada por área na base."
                )
            if funcionario.area_id != supervisor.area_id:
                raise ValueError(
                    "Funcionário e supervisor precisam estar na mesma área — a árvore de "
                    "supervisão não atravessa áreas na base."
                )

        # Sem ciclo: se `funcionario_id` aparece subindo a partir do novo
        # supervisor, esta aresta fecharia um laço.
        mapa = TarefaService.mapa_supervisao()
        cursor = supervisor_id
        visitados = set()
        while cursor is not None:
            if cursor == funcionario_id:
                raise ValueError("Esta atribuição criaria um ciclo na árvore de supervisão.")
            if cursor in visitados:
                break  # ciclo pré-existente alheio a esta aresta — não é problema desta chamada
            visitados.add(cursor)
            cursor = mapa.get(cursor)

        existente = (
            db.session.query(TarefaSupervisao)
            .filter_by(funcionario_id=funcionario_id)
            .first()
        )
        if existente:
            snap = {"supervisor_id": existente.supervisor_id}
            existente.supervisor_id = supervisor_id
            db.session.flush()
            AuditService.log_update(
                "tarefas_supervisao",
                entity_id=existente.id,
                previous_state=snap,
                new_state={"funcionario_id": funcionario_id, "supervisor_id": supervisor_id},
                actor_id=ator_id,
            )
            registro = existente
        else:
            registro = TarefaSupervisao(funcionario_id=funcionario_id, supervisor_id=supervisor_id)
            db.session.add(registro)
            db.session.flush()
            AuditService.log_create(
                "tarefas_supervisao",
                entity_id=registro.id,
                new_state={"funcionario_id": funcionario_id, "supervisor_id": supervisor_id},
                actor_id=ator_id,
            )

        db.session.commit()
        return registro

    @staticmethod
    def remover_supervisor(funcionario_id: int, ator_id: int | None = None) -> None:
        """Remove o supervisor direto de um funcionário (ele vira raiz da própria árvore).

        Args:
            funcionario_id: Funcionário a desvincular.
            ator_id: ID do ator (auditoria).

        Raises:
            ValueError: Se não houver supervisor atribuído.
        """
        registro = (
            db.session.query(TarefaSupervisao)
            .filter_by(funcionario_id=funcionario_id)
            .first()
        )
        if not registro:
            raise ValueError("Este funcionário não tem supervisor atribuído.")

        AuditService.log_delete(
            "tarefas_supervisao",
            entity_id=registro.id,
            previous_state={"funcionario_id": funcionario_id, "supervisor_id": registro.supervisor_id},
            actor_id=ator_id,
        )
        db.session.delete(registro)
        db.session.commit()

    @staticmethod
    def mapa_supervisao() -> dict[int, int]:
        """Carrega a árvore de supervisão inteira em uma query: {funcionario_id: supervisor_id}.

        Quem verifica várias relações (uma tela de árvore, um filtro em lote)
        monta este mapa uma vez e o injeta em `supervisiona`, em vez de uma
        query por par verificado — mesmo padrão de `indice_mencoes` (2.10f).

        Returns:
            Dict funcionario_id → supervisor_id. Quem não está no dict é raiz
            (sem supervisor).
        """
        return {
            row.funcionario_id: row.supervisor_id
            for row in db.session.query(TarefaSupervisao).all()
        }

    @staticmethod
    def supervisiona(supervisor_id: int, alvo_id: int, mapa: dict[int, int] | None = None) -> bool:
        """True se `alvo_id` está no subgrupo de `supervisor_id` na árvore (transitivo).

        Sobe a cadeia a partir do alvo — se `supervisor_id` aparecer no
        caminho até a raiz, o alvo é descendente dele. Não é reflexivo: uma
        pessoa não "supervisiona" a si mesma por esta função (quem chama
        trata `F == eu` como caso à parte, conforme a regra do 2.13c).

        Args:
            supervisor_id: Quem está verificando.
            alvo_id:       Funcionário cuja posição na árvore se quer checar.
            mapa:          Resultado de `mapa_supervisao()`, se já carregado.

        Returns:
            True se `alvo_id` é descendente (direto ou transitivo) de `supervisor_id`.
        """
        if mapa is None:
            mapa = TarefaService.mapa_supervisao()

        cursor = mapa.get(alvo_id)
        visitados = set()
        while cursor is not None:
            if cursor == supervisor_id:
                return True
            if cursor in visitados:
                return False  # ciclo pré-existente — não trava, apenas não encontra
            visitados.add(cursor)
            cursor = mapa.get(cursor)
        return False

    @staticmethod
    def pode_ver_tarefas_pessoais(
        observador_id: int,
        alvo_id: int,
        mapa_supervisao: dict[int, int] | None = None,
        mapa_niveis: dict[int, "NivelTarefa"] | None = None,
    ) -> bool:
        """Fonte única de visibilidade de tarefas pessoais (2.13c/D28/D29).

        Regra:
            1. A própria pessoa sempre vê as suas.
            2. `SOCIO` vê todo mundo — bypass por **nível**, independente de
               posição na árvore (Sócios não precisam de aresta nenhuma).
            3. Do contrário, só quem está no subgrupo do observador
               (`supervisiona`, transitivo).

        **`is_super_admin` propositalmente NÃO entra aqui.** O firewall ético
        pedido é literal: acesso de sistema não confere acesso a conteúdo
        pessoal/estratégico — só o nível `SOCIO`, atribuído explicitamente,
        concede visão ampla. Um super_admin sem nível `SOCIO` vê exatamente
        o que um funcionário comum veria: só o que está no próprio subgrupo
        (nenhum, se ele não estiver na árvore de ninguém).

        Args:
            observador_id: Quem está tentando ver.
            alvo_id: Dono da tarefa pessoal.
            mapa_supervisao: `mapa_supervisao()` pré-carregado, opcional.
            mapa_niveis: `mapa_niveis()` pré-carregado, opcional.

        Returns:
            True se `observador_id` pode ver as tarefas pessoais de `alvo_id`.
        """
        if observador_id == alvo_id:
            return True

        niveis = mapa_niveis if mapa_niveis is not None else TarefaService.mapa_niveis()
        if niveis.get(observador_id, NivelTarefa.FUNCIONARIO) == NivelTarefa.SOCIO:
            return True

        return TarefaService.supervisiona(observador_id, alvo_id, mapa=mapa_supervisao)

    # ------------------------------------------------------------------
    # Acerto de contas (2.14f) — triagem não-bloqueante de pendências
    # ------------------------------------------------------------------

    @staticmethod
    def pendencias_acerto_de_contas(
        visor_id: int | None,
        pessoal: bool = False,
        dias_rotina: int = 14,
        hoje: date | None = None,
    ) -> dict:
        """Pendências que precisam de atenção humana, sem bloquear o quadro (2.14f).

        Duas categorias, tratadas de formas diferentes por decisão do usuário:

        - **Avulsas vencidas** (`molde_id IS NULL`, prazo no passado, ainda
          aberta): exigem **triagem humana** — não há job que resolva sozinho
          uma tarefa que nunca teve receita nenhuma. Aparecem para o usuário
          agir (estender ou descartar).
        - **Ocorrências de rotina que falharam recentemente** (`EXPIRADA`,
          `molde_id` presente): o job noturno **já resolveu** — a próxima
          ocorrência já nasceu (D30/D31). Aqui é só **informação**, sem ação;
          oferecer "estender"/"descartar" numa ocorrência que a rotina já
          substituiu confundiria sobre qual tarefa está valendo.

        Args:
            visor_id: Escopo de visibilidade (2.10a); None = `tarefas.view_all`.
                Nunca combine `None` com `pessoal=True` (D28/D29) — quem chama
                para "Minhas Tarefas" deve sempre passar o próprio id.
            pessoal: Mesma semântica de `listar()` — False = quadro de equipe,
                True = tarefas pessoais do próprio `visor_id`.
            dias_rotina: Janela de "recente" para falhas de rotina, em dias.
                Sem isso o painel acumularia falhas para sempre — o objetivo é
                avisar, não virar um segundo histórico (esse já existe no
                streak do painel de rotinas).
            hoje: Data de referência, para teste.

        Returns:
            `{"avulsas_vencidas": list[Tarefa], "rotinas_falhas": list[dict],
            "total": int}`. Cada item de `rotinas_falhas` é
            `{"tarefa": Tarefa, "molde_titulo": str}`.
        """
        ref = hoje or date.today()

        avulsas = [
            t for t in TarefaService.listar(visor_id=visor_id, pessoal=pessoal)
            if t.molde_id is None and t.prazo is not None and t.prazo < ref
        ]

        expiradas = TarefaService.listar(
            status=StatusTarefa.EXPIRADA, visor_id=visor_id, pessoal=pessoal,
        )
        recentes = [
            t for t in expiradas
            if t.atualizado_em is not None
            and t.atualizado_em.date() >= ref - timedelta(days=dias_rotina)
        ]

        # Título do molde em lote — uma query para a lista inteira, não uma
        # por ocorrência (mesmo cuidado do streak em `TarefaMoldeService`).
        molde_ids = {t.molde_id for t in recentes if t.molde_id is not None}
        titulos = {}
        if molde_ids:
            from app.models.tarefa import TarefaMolde
            titulos = dict(
                db.session.query(TarefaMolde.id, TarefaMolde.titulo)
                .filter(TarefaMolde.id.in_(molde_ids))
                .all()
            )
        rotinas_falhas = [
            {"tarefa": t, "molde_titulo": titulos.get(t.molde_id, "Rotina")}
            for t in recentes
        ]

        return {
            "avulsas_vencidas": avulsas,
            "rotinas_falhas": rotinas_falhas,
            "total": len(avulsas) + len(rotinas_falhas),
        }

    @staticmethod
    def estender_prazo(tarefa_id: int, novo_prazo: date, ator_id: int | None = None) -> Tarefa:
        """Adia o prazo de uma tarefa avulsa vencida (2.14f — ação "Estender").

        Só se aplica a tarefa **sem molde**: uma ocorrência de rotina que
        falhou já foi resolvida pelo job (D30) — mexer no prazo dela não a
        devolve ao quadro ativo, porque quem está lá é a ocorrência nova.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            novo_prazo: Nova data-limite. Deve ser hoje ou no futuro — estender
                para o passado não resolveria o atraso, só mudaria a data dele.
            ator_id: ID do ator (auditoria).

        Returns:
            Tarefa atualizada.

        Raises:
            ValueError: Tarefa não encontrada, pertence a uma rotina, ou
                `novo_prazo` no passado.
        """
        tarefa = TarefaService._get_ativa(tarefa_id)
        if tarefa.molde_id is not None:
            raise ValueError(
                "Esta tarefa pertence a uma rotina — o prazo dela é definido "
                "pelo período, não é editável diretamente."
            )
        if novo_prazo < date.today():
            raise ValueError("O novo prazo não pode ser no passado.")

        snap = BaseService._snapshot(tarefa, _AUDIT_TAREFA)
        tarefa.prazo = novo_prazo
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
    def descartar(tarefa_id: int, motivo: str, ator_id: int) -> Tarefa:
        """Arquiva uma tarefa avulsa vencida com justificativa (2.14f — "Descartar").

        Diferente de excluir: a tarefa vira `CANCELADA` (visível no histórico
        e nos relatórios) e a justificativa fica registrada como comentário —
        "por que isto não vai ser feito" é informação, não deve desaparecer.

        Args:
            tarefa_id: PK da tarefa (não deletada).
            motivo: Justificativa. Obrigatória — descartar sem dizer por quê
                defeata o propósito do acerto de contas, que é criar um rastro
                de decisão, não só limpar a tela.
            ator_id: Quem descartou — autor do comentário e ator da auditoria.

        Returns:
            Tarefa cancelada.

        Raises:
            ValueError: Tarefa não encontrada, pertence a uma rotina, ou
                motivo vazio.
        """
        tarefa = TarefaService._get_ativa(tarefa_id)
        if tarefa.molde_id is not None:
            raise ValueError(
                "Esta tarefa pertence a uma rotina — encerre ou pause a "
                "rotina em vez de descartar a ocorrência."
            )
        motivo = (motivo or "").strip()
        BaseService._require(motivo, "motivo")

        TarefaService.mudar_status(tarefa_id, StatusTarefa.CANCELADA, ator_id=ator_id)
        TarefaService.comentar(tarefa_id, f"Descartada: {motivo}", autor_id=ator_id)
        return tarefa

    # ------------------------------------------------------------------
    # Helpers privados
    # ------------------------------------------------------------------

    @staticmethod
    def _get_ativa(tarefa_id: int) -> Tarefa:
        tarefa = db.session.get(Tarefa, tarefa_id)
        if not tarefa or tarefa.deleted_at is not None:
            raise ValueError("Tarefa não encontrada.")
        return tarefa
