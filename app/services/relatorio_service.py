# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
RelatorioService — Central de Relatórios do RH (2.6, Caminho A).

Monta o contexto de cada relatório reaproveitando os services existentes
(RHService, EscalaService, OrganizacaoService, CustoOperacionalService) — sem
recalcular regra de negócio, sem migration. Somente leitura: nenhum método
muta dados. Cada builder devolve um dict pronto para o template de PDF/preview.

Arquitetura em camadas: sem imports do Flask — puro Python, compatível com Cython.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.extensions import db
from app.models.funcionario import Funcionario
from app.services.base import BaseService

# Teto de dias por consulta de período — mesmo limite do 2.1b, evita relatório
# gigante travando WeasyPrint ou virando exportação disfarçada.
_MAX_DIAS_PERIODO = 62


def _validar_periodo(data_inicio: date, data_fim: date) -> None:
    if data_inicio is None or data_fim is None:
        raise ValueError("Informe data de início e fim do relatório.")
    if data_fim < data_inicio:
        raise ValueError("A data final deve ser igual ou posterior à inicial.")
    if (data_fim - data_inicio).days + 1 > _MAX_DIAS_PERIODO:
        raise ValueError(f"Período máximo por relatório: {_MAX_DIAS_PERIODO} dias.")


class RelatorioService(BaseService):
    """Monta os dados dos relatórios estruturados de RH (somente leitura)."""

    @staticmethod
    def funcionarios_ativos_dia(data: date, area_id: int | None = None) -> dict:
        """Roster do dia: quem está ativo, de folga ou escalado, com status.

        Cruza `RHService.funcionarios_de_folga` (quem não trabalha) com
        `EscalaService.presenca_dia` (quem está escalado e seu status de
        ponto) sobre a base de ativos — o retrato completo do dia.

        Args:
            data: Data do relatório.
            area_id: Filtra por área. None = todas.

        Returns:
            Dict com `data`, `area_id`, `total_ativos` e `linhas` — uma por
            funcionário ativo, com `situacao` ("Folga"/"Escalado"/"Sem
            escala"), `motivo`/`status` conforme a fonte, e `labels`.
        """
        from app.services.escala_service import EscalaService
        from app.services.rh_service import RHService

        query = db.session.query(Funcionario).filter(Funcionario.ativo == True)  # noqa: E712
        if area_id:
            query = query.filter(Funcionario.area_id == area_id)
        ativos = query.order_by(Funcionario.nome).all()

        folgas_por_fid = {
            item["funcionario"].id: item["motivo"]
            for item in RHService.funcionarios_de_folga(data)
        }
        escala_por_fid = {
            item["funcionario"].id: item
            for item in EscalaService.presenca_dia(data, area_id=area_id)
        }

        linhas = []
        for f in ativos:
            if f.id in folgas_por_fid:
                linhas.append({
                    "funcionario": f,
                    "situacao": "Folga",
                    "detalhe": folgas_por_fid[f.id],
                })
            elif f.id in escala_por_fid:
                item = escala_por_fid[f.id]
                linhas.append({
                    "funcionario": f,
                    "situacao": "Escalado",
                    "detalhe": item["status"],
                    "labels": item["labels"],
                })
            else:
                linhas.append({"funcionario": f, "situacao": "Sem escala", "detalhe": None})

        return {
            "data": data,
            "area_id": area_id,
            "total_ativos": len(ativos),
            "linhas": linhas,
        }

    @staticmethod
    def folgas_periodo(data_inicio: date, data_fim: date, area_id: int | None = None) -> dict:
        """Folgas dia a dia num período (agregação de `funcionarios_de_folga`).

        Args:
            data_inicio: Primeiro dia do período.
            data_fim: Último dia (inclusive). Máximo de 62 dias.
            area_id: Filtra por área. None = todas.

        Returns:
            Dict com `data_inicio`, `data_fim`, `area_id` e `dias` — lista
            ordenada por data, cada uma com `data` e `folgas` (mesmo formato
            de `RHService.funcionarios_de_folga`).

        Raises:
            ValueError: Se período inválido ou acima do limite de dias.
        """
        from app.services.rh_service import RHService

        _validar_periodo(data_inicio, data_fim)

        # Lote: 3 queries para todo o período, em vez de 3 por dia.
        por_dia = RHService.folgas_no_periodo(data_inicio, data_fim)

        total_dias = (data_fim - data_inicio).days + 1
        dias = []
        for i in range(total_dias):
            dia = data_inicio + timedelta(days=i)
            itens = por_dia.get(dia, [])
            if area_id:
                itens = [it for it in itens if it["funcionario"].area_id == area_id]
            dias.append({"data": dia, "folgas": itens})

        return {
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "area_id": area_id,
            "dias": dias,
            "total_folgas": sum(len(d["folgas"]) for d in dias),
        }

    @staticmethod
    def escala_periodo(
        data_inicio: date,
        data_fim: date,
        area_id: int | None = None,
        equipe_id: int | None = None,
    ) -> dict:
        """Escala publicada num período, agrupada por dia.

        Args:
            data_inicio: Primeiro dia do período.
            data_fim: Último dia (inclusive). Máximo de 62 dias.
            area_id: Filtra por área. None = todas.
            equipe_id: Filtra por membros de uma equipe. None = todas.

        Returns:
            Dict com `data_inicio`, `data_fim`, `dias` — lista ordenada por
            data, cada uma com `data` e `entradas` (funcionario, tipo, labels).

        Raises:
            ValueError: Se período inválido, acima do limite de dias, ou
                equipe não encontrada.
        """
        from app.models.escala import EscalaEntrada
        from app.models.organizacao import Equipe, EquipeMembro

        _validar_periodo(data_inicio, data_fim)

        if equipe_id is not None and db.session.get(Equipe, equipe_id) is None:
            raise ValueError("Equipe não encontrada.")

        query = (
            db.session.query(EscalaEntrada, Funcionario)
            .join(Funcionario, EscalaEntrada.funcionario_id == Funcionario.id)
            .filter(
                EscalaEntrada.data >= data_inicio,
                EscalaEntrada.data <= data_fim,
                Funcionario.ativo == True,  # noqa: E712
            )
        )
        if area_id:
            query = query.filter(Funcionario.area_id == area_id)
        if equipe_id:
            membro_ids = (
                db.session.query(EquipeMembro.funcionario_id)
                .filter_by(equipe_id=equipe_id)
                .subquery()
            )
            query = query.filter(Funcionario.id.in_(membro_ids))

        por_dia: dict[date, list[dict]] = {}
        for entrada, funcionario in query.order_by(EscalaEntrada.data, Funcionario.nome).all():
            por_dia.setdefault(entrada.data, []).append({
                "funcionario": funcionario,
                "tipo": entrada.tipo,
                "labels": entrada.labels or [],
            })

        total_dias = (data_fim - data_inicio).days + 1
        dias = [
            {"data": data_inicio + timedelta(days=i), "entradas": por_dia.get(data_inicio + timedelta(days=i), [])}
            for i in range(total_dias)
        ]

        return {
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "area_id": area_id,
            "equipe_id": equipe_id,
            "dias": dias,
        }

    @staticmethod
    def relatorio_equipe(equipe_id: int, data_inicio: date, data_fim: date) -> dict:
        """Relatório de equipe: agenda, composição, custo, tarefas e observações.

        O relatório "flagship" do 2.6 — compila num único documento tudo que
        um coordenador precisa prestar contas do período: quando a equipe
        operou (2.1b), quem participou e quem esteve indisponível, quanto
        custaram os diaristas do time, quais tarefas foram concluídas e as
        observações que o coordenador registrou ao longo do período (2.10).

        Args:
            equipe_id: PK da equipe.
            data_inicio: Primeiro dia do período.
            data_fim: Último dia (inclusive). Máximo de 62 dias.

        Returns:
            Dict com `equipe`, `data_inicio`, `data_fim`, `agendamentos`
            (períodos ativos no intervalo), `composicao` (membros ×
            disponibilidade, de `OrganizacaoService.composicao_no_periodo`),
            `custo_diaristas` (dict funcionario→subtotal + total_geral),
            `tarefas_concluidas` (list[Tarefa]) e `observacoes` (list de
            {tarefa, texto} — o texto bruto acumulado de cada tarefa).

        Raises:
            ValueError: Se equipe não encontrada ou período inválido.
        """
        from app.models.escala import EscalaEntrada
        from app.models.tarefa import StatusTarefa
        from app.services.organizacao_service import OrganizacaoService
        from app.services.tarefa_service import TarefaService

        _validar_periodo(data_inicio, data_fim)

        composicao = OrganizacaoService.composicao_no_periodo(equipe_id, data_inicio, data_fim)
        equipe = composicao["equipe"]

        agendamentos = OrganizacaoService.listar_agendamentos(
            data_inicio, data_fim, equipe_id=equipe_id
        )

        # Custo de diaristas: dias trabalhados (escala NORMAL) no período × valor_diaria,
        # restrito aos membros atuais da equipe (não ao filtro de área do 2.5).
        diaristas = [
            m["funcionario"] for m in composicao["membros"]
            if m["funcionario"].tipo_contrato == "DIARISTA"
        ]
        # Uma agregação para todos os diaristas, em vez de um COUNT por membro.
        dias_por_funcionario: dict[int, int] = {}
        if diaristas:
            dias_por_funcionario = dict(
                db.session.query(
                    EscalaEntrada.funcionario_id,
                    db.func.count(EscalaEntrada.id),
                )
                .filter(
                    EscalaEntrada.funcionario_id.in_([f.id for f in diaristas]),
                    EscalaEntrada.data >= data_inicio,
                    EscalaEntrada.data <= data_fim,
                    EscalaEntrada.tipo == "NORMAL",
                )
                .group_by(EscalaEntrada.funcionario_id)
                .all()
            )

        custo_linhas = []
        custo_total = Decimal("0")
        custo_sem_valor = []
        for f in diaristas:
            dias_trabalhados = dias_por_funcionario.get(f.id, 0)
            if dias_trabalhados == 0:
                continue
            if not f.valor_diaria:
                custo_sem_valor.append({"funcionario": f, "dias_trabalhados": dias_trabalhados})
                continue
            subtotal = f.valor_diaria * dias_trabalhados
            custo_linhas.append({
                "funcionario": f,
                "dias_trabalhados": dias_trabalhados,
                "valor_diaria": f.valor_diaria,
                "subtotal": subtotal,
            })
            custo_total += subtotal

        tarefas_periodo = [
            t for t in TarefaService.listar(
                equipe_id=equipe_id, status=StatusTarefa.CONCLUIDA, incluir_encerradas=True,
            )
            if data_inicio <= t.atualizado_em.date() <= data_fim
        ]

        observacoes = [
            {"tarefa": t, "texto": t.observacoes_coordenacao}
            for t in TarefaService.listar(
                equipe_id=equipe_id, incluir_encerradas=True,
            )
            if t.observacoes_coordenacao
        ]

        return {
            "equipe": equipe,
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "agendamentos": agendamentos,
            "composicao": composicao,
            "custo_diaristas": {
                "linhas": custo_linhas,
                "sem_valor": custo_sem_valor,
                "total_geral": custo_total,
            },
            "tarefas_concluidas": tarefas_periodo,
            "observacoes": observacoes,
        }

    @staticmethod
    def historico_colaborador(
        funcionario_id: int,
        data_inicio: date,
        data_fim: date,
        observador_id: int,
    ) -> dict:
        """Histórico de tarefas de um colaborador no período (2.13d).

        Fecha a metade que faltava do D23: o supervisor já **via** as tarefas
        pessoais do subordinado (2.13c), mas não tinha onde ver *o que ele
        fez*. Entra o colaborador + período, sai o consolidado.

        **Duas camadas de visibilidade, de propósito:**

        1. *Tarefas de equipe* entram sempre — são operacionais e já visíveis
           no quadro para quem tem acesso ao relatório.
        2. *Tarefas pessoais* só entram se `observador_id` puder vê-las pela
           árvore de supervisão (`TarefaService.pode_ver_tarefas_pessoais`,
           2.13c). Quando não pode, o relatório sai **sem** elas e diz isso
           via `pode_ver_pessoais=False` — omitir em silêncio faria o leitor
           concluir que a pessoa não tem tarefas pessoais.

        Args:
            funcionario_id: Colaborador analisado.
            data_inicio: Primeiro dia do período.
            data_fim: Último dia (inclusive). Máximo de 62 dias.
            observador_id: Quem está gerando o relatório — define se as
                tarefas pessoais entram.

        Returns:
            Dict com `funcionario`, `data_inicio`, `data_fim`,
            `pode_ver_pessoais` (bool), `concluidas` e `em_aberto` (cada uma
            list[Tarefa], já filtradas pela visibilidade acima),
            `comentarios` (list[TarefaComentario] escritos no período) e
            `totais` (dict com as contagens).

        Raises:
            ValueError: Funcionário não encontrado ou período inválido.
        """
        from app.models.tarefa import StatusTarefa, TarefaComentario
        from app.services.tarefa_service import TarefaService

        _validar_periodo(data_inicio, data_fim)

        funcionario = db.session.get(Funcionario, funcionario_id)
        if not funcionario:
            raise ValueError("Funcionário não encontrado.")

        pode_ver_pessoais = TarefaService.pode_ver_tarefas_pessoais(
            observador_id, funcionario_id
        )

        def _do_periodo(tarefas):
            """Concluídas dentro da janela — `atualizado_em` é quando mudou de status."""
            return [
                t for t in tarefas
                if t.atualizado_em and data_inicio <= t.atualizado_em.date() <= data_fim
            ]

        # Tarefas de equipe em que ele é responsável (sempre entram)
        concluidas = _do_periodo(TarefaService.listar(
            status=StatusTarefa.CONCLUIDA, responsavel_id=funcionario_id, pessoal=False,
        ))
        em_aberto = TarefaService.listar(responsavel_id=funcionario_id, pessoal=False)

        # Pessoais entram só se o observador puder vê-las (2.13c)
        if pode_ver_pessoais:
            concluidas += _do_periodo(TarefaService.listar(
                status=StatusTarefa.CONCLUIDA, visor_id=funcionario_id, pessoal=True,
            ))
            em_aberto += TarefaService.listar(visor_id=funcionario_id, pessoal=True)

        # Participação: comentários escritos por ele no período
        comentarios = (
            db.session.query(TarefaComentario)
            .filter(
                TarefaComentario.autor_id == funcionario_id,
                TarefaComentario.deleted_at.is_(None),
                TarefaComentario.criado_em >= datetime.combine(data_inicio, time.min),
                TarefaComentario.criado_em <= datetime.combine(data_fim, time.max),
            )
            .order_by(TarefaComentario.criado_em)
            .all()
        )

        return {
            "funcionario": funcionario,
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "pode_ver_pessoais": pode_ver_pessoais,
            "concluidas": concluidas,
            "em_aberto": em_aberto,
            "comentarios": comentarios,
            "totais": {
                "concluidas": len(concluidas),
                "em_aberto": len(em_aberto),
                "comentarios": len(comentarios),
                "pessoais_concluidas": len([t for t in concluidas if t.pessoal]),
            },
        }
