# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Modelos do módulo de Tarefas (planning 2.10).

Sistema de tarefas leve e genérico: os vínculos (módulo, venue, área, equipe,
responsáveis) são todos opcionais e combináveis — nunca obrigatórios. Uma
tarefa pode ser solta, de um módulo, de um venue, de uma área, de uma equipe
ou de responsáveis específicos, sem ramificar o schema por "tipo de tarefa".

Tabelas:
    sistur_tarefas             — tarefa com status/prioridade/prazo/vínculos
    sistur_tarefa_responsaveis — associação N:N Tarefa ↔ Funcionario
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from app.extensions import db


class StatusTarefa(str, enum.Enum):
    """Fluxo do quadro visual: Não iniciada → Em andamento → Concluída."""

    ABERTA       = "ABERTA"        # Não iniciada
    EM_ANDAMENTO = "EM_ANDAMENTO"
    CONCLUIDA    = "CONCLUIDA"
    CANCELADA    = "CANCELADA"


class PrioridadeTarefa(str, enum.Enum):
    """Prioridade atribuída e gerida pelo coordenador."""

    BAIXA   = "BAIXA"
    NORMAL  = "NORMAL"
    ALTA    = "ALTA"
    URGENTE = "URGENTE"


class PeriodoTarefa(str, enum.Enum):
    """Periodicidade da tarefa — o "balde" de tempo a que ela pertence (2.13a).

    Não é motor de recorrência: nada é gerado automaticamente. É o rótulo que
    diz "esta tarefa é do dia/semana/mês de `periodo_referencia`", e é o que a
    visão temporal do quadro usa para agrupar e navegar.

    `MES` cabe no schema sem migration: a coluna é `Enum(native_enum=False)`
    sem CHECK constraint no banco — VARCHAR puro.
    """

    DIA    = "DIA"
    SEMANA = "SEMANA"
    MES    = "MES"


class Tarefa(db.Model):
    """Tarefa operacional com vínculos opcionais e observações do coordenador.

    `observacoes_coordenacao` é persistido de forma estruturada justamente
    para alimentar o motor de relatórios (2.6) — não é anotação solta.
    """

    __tablename__ = "sistur_tarefas"

    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(200), nullable=False)
    descricao = db.Column(db.Text, nullable=True)

    status = db.Column(
        db.Enum(StatusTarefa, native_enum=False),
        nullable=False,
        default=StatusTarefa.ABERTA,
        index=True,
    )
    prioridade = db.Column(
        db.Enum(PrioridadeTarefa, native_enum=False),
        nullable=False,
        default=PrioridadeTarefa.NORMAL,
    )
    prazo = db.Column(db.Date, nullable=True)

    # Vínculo genérico — todos opcionais e combináveis (anti-engessamento)
    modulo = db.Column(db.String(50), nullable=True, index=True)
    source_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_reserva_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    area_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_areas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    equipe_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_equipes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Tarefa pessoal (2.13b): autogerenciamento, separado do quadro de
    # equipe. Imutável após criação — igual `criado_por_id`. `pessoal=True`
    # exige `equipe_id=None` (validado no service); a visibilidade não usa
    # o escopo do 2.10a, usa `TarefaService.pode_ver_tarefas_pessoais`
    # (árvore de supervisão, 2.13c).
    pessoal = db.Column(db.Boolean, nullable=False, default=False, index=True)

    # Checklist por período (brainstorming jul/2026)
    periodo_tipo = db.Column(db.Enum(PeriodoTarefa, native_enum=False), nullable=True)
    periodo_referencia = db.Column(db.Date, nullable=True)

    # Observações intrínsecas do coordenador — alimenta relatórios (2.6)
    observacoes_coordenacao = db.Column(db.Text, nullable=True)

    criado_por_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="SET NULL"),
        nullable=True,
    )
    deleted_at = db.Column(db.DateTime, nullable=True)
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    atualizado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    area = db.relationship("Area", foreign_keys=[area_id], lazy="select")
    equipe = db.relationship("Equipe", foreign_keys=[equipe_id], lazy="select")
    criado_por = db.relationship("Funcionario", foreign_keys=[criado_por_id], lazy="select")
    responsaveis = db.relationship(
        "TarefaResponsavel",
        back_populates="tarefa",
        cascade="all, delete-orphan",
        lazy="select",
    )
    comentarios = db.relationship(
        "TarefaComentario",
        back_populates="tarefa",
        cascade="all, delete-orphan",
        order_by="TarefaComentario.criado_em",
        lazy="select",
    )
    checklist_itens = db.relationship(
        "TarefaChecklistItem",
        back_populates="tarefa",
        cascade="all, delete-orphan",
        order_by="TarefaChecklistItem.ordem",
        lazy="select",
    )


class TarefaResponsavel(db.Model):
    """Associação N:N entre Tarefa e Funcionario (um ou mais responsáveis)."""

    __tablename__ = "sistur_tarefa_responsaveis"

    id = db.Column(db.Integer, primary_key=True)
    tarefa_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_tarefas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    funcionario_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    tarefa = db.relationship("Tarefa", back_populates="responsaveis")
    funcionario = db.relationship("Funcionario", foreign_keys=[funcionario_id], lazy="select")

    __table_args__ = (
        db.UniqueConstraint("tarefa_id", "funcionario_id", name="uq_tarefa_responsavel"),
    )


class TarefaComentario(db.Model):
    """Comentário de uma tarefa (2.10b) — detalhes profundos ficam no modal.

    Suporta @menções no texto (mencionado recebe Aviso) e **threads**: um
    comentário pode ter N respostas via `parent_id`, organizadas em
    ramificações (estilo Reddit). Soft-delete preserva o histórico — um
    comentário removido com respostas ativas vira placeholder na árvore.
    """

    __tablename__ = "sistur_tarefa_comentarios"

    id = db.Column(db.Integer, primary_key=True)
    tarefa_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_tarefas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Threading: NULL = comentário raiz; preenchido = resposta a outro comentário
    parent_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_tarefa_comentarios.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    autor_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="SET NULL"),
        nullable=True,
    )
    texto = db.Column(db.Text, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True)
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    tarefa = db.relationship("Tarefa", back_populates="comentarios")
    autor = db.relationship("Funcionario", foreign_keys=[autor_id], lazy="select")
    respostas = db.relationship(
        "TarefaComentario",
        backref=db.backref("parent", remote_side=[id]),
        order_by="TarefaComentario.criado_em",
        lazy="select",
    )


class TarefaChecklistItem(db.Model):
    """Subitem marcável de uma tarefa (2.10c) — checklist dentro do modal."""

    __tablename__ = "sistur_tarefa_checklist_itens"

    id = db.Column(db.Integer, primary_key=True)
    tarefa_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_tarefas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    descricao = db.Column(db.String(300), nullable=False)
    concluido = db.Column(db.Boolean, nullable=False, default=False)
    ordem = db.Column(db.Integer, nullable=False, default=0)
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    tarefa = db.relationship("Tarefa", back_populates="checklist_itens")


class NivelTarefa(str, enum.Enum):
    """Nível hierárquico de uma pessoa na árvore de supervisão (2.13c, revisão jul/2026).

    Exclusivo de Tarefas — não é `Role.nivel` nem qualquer coisa do RBAC
    global. Determina duas coisas na validação de `TarefaSupervisao`:

    1. **Se a aresta exige mesma área.** Só quando o subordinado é
       `FUNCIONARIO` — Supervisor→Gerente e Gerente→Sócio não exigem área
       igual, porque Gerência supervisiona várias áreas ao mesmo tempo.
    2. **A ordem exigida na aresta.** O nível do supervisor precisa ser
       estritamente maior que o do subordinado — sem isso um Gerente poderia
       "reportar" a um Funcionário.

    `SOCIO` nunca é subordinado de ninguém nesta árvore: a visibilidade de
    Sócio vem de um bypass em `TarefaService.pode_ver_tarefas_pessoais`, não
    de posição na árvore — não existem "vários chefes de Sócio" para
    representar, e isso evita forçar uma aresta artificial.

    Ausência de registro em `TarefaNivel` = `FUNCIONARIO` (padrão).
    """

    FUNCIONARIO = "FUNCIONARIO"
    SUPERVISOR  = "SUPERVISOR"
    GERENTE     = "GERENTE"
    SOCIO       = "SOCIO"


# Ordem hierárquica — não é o valor do enum (que é só a label). Usado para
# validar que uma aresta sempre sobe de nível.
ORDEM_NIVEL_TAREFA = {
    NivelTarefa.FUNCIONARIO: 0,
    NivelTarefa.SUPERVISOR: 1,
    NivelTarefa.GERENTE: 2,
    NivelTarefa.SOCIO: 3,
}


class TarefaNivel(db.Model):
    """Nível hierárquico de um funcionário na árvore de Tarefas (2.13c).

    Ausência de linha = `NivelTarefa.FUNCIONARIO` (o padrão, ver `NivelTarefa`).
    Só é preciso gravar aqui quem está **acima** da base.
    """

    __tablename__ = "sistur_tarefa_nivel"

    id = db.Column(db.Integer, primary_key=True)
    funcionario_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    nivel = db.Column(db.Enum(NivelTarefa, native_enum=False), nullable=False)
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    funcionario = db.relationship("Funcionario", foreign_keys=[funcionario_id], lazy="select")


class TarefaSupervisao(db.Model):
    """Árvore de supervisão pessoa-a-pessoa, exclusiva do módulo Tarefas (2.13c).

    Governa **só** a visibilidade de tarefas pessoais (2.13b) — não é RBAC, não
    toca `Role`/`RolePermission`, e não substitui o escopo por equipe do
    2.10a (tarefas de equipe continuam regidas por `EquipeMembro`).

    Cada funcionário tem no máximo um supervisor direto aqui (`funcionario_id`
    é único). A aresta exige `nivel(supervisor) > nivel(funcionario)`, e
    **mesma área só quando o subordinado é `FUNCIONARIO`** — validado no
    service (`TarefaService.definir_supervisor`), não por constraint, pois
    exige ler os dois `Funcionario` (+ nível) e andar pela árvore para checar
    ciclo. Isso isola a árvore por área na base (Funcionário↔Supervisor) sem
    impedir Gerência de abranger várias áreas.
    """

    __tablename__ = "sistur_tarefa_supervisao"

    id = db.Column(db.Integer, primary_key=True)
    funcionario_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    supervisor_id = db.Column(
        db.Integer,
        db.ForeignKey("sistur_funcionarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    criado_em = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    funcionario = db.relationship("Funcionario", foreign_keys=[funcionario_id], lazy="select")
    supervisor = db.relationship("Funcionario", foreign_keys=[supervisor_id], lazy="select")
