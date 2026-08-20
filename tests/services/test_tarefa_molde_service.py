# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes do motor de recorrência de tarefas (2.14b).

Cobre as decisões D30–D35: expiração do período fechado, geração idempotente
pelo job noturno, fim/pausa da recorrência, atribuição por equipe e herança da
privacidade em rotina pessoal.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.core.audit import AuditAction
from app.core.models import Area, AuditLog
from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.tarefa import (
    NivelTarefa,
    PeriodoTarefa,
    PrioridadeTarefa,
    StatusTarefa,
    Tarefa,
    TarefaMolde,
)
from app.services.organizacao_service import OrganizacaoService
from app.services.tarefa_molde_service import TarefaMoldeService
from app.services.tarefa_service import TarefaService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _funcionario(nome="Operador", cpf="52998224725", area_id=None) -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, ativo=True, area_id=area_id)
    _db.session.add(f)
    _db.session.commit()
    return f


def _equipe(nome="Cozinha"):
    return OrganizacaoService.criar_equipe(nome, ator_id=None)


def _segunda(d: date) -> date:
    """Segunda-feira da semana de `d` — a `periodo_referencia` de uma rotina semanal."""
    return d - timedelta(days=d.weekday())


# ---------------------------------------------------------------------------
# Criação do molde
# ---------------------------------------------------------------------------

class TestCriarMolde:

    def test_happy_path(self, app, db):
        with app.app_context():
            eq = _equipe()
            m = TarefaMoldeService.criar(
                "Limpeza semanal", PeriodoTarefa.SEMANA,
                equipe_id=eq.id, checklist=["Churrasqueiras", "Banheiros"],
                ator_id=None,
            )
            assert m.id is not None
            assert m.ativo is True
            assert m.data_fim is None            # D33: infinita por padrão
            assert len(m.checklist_modelo) == 2

    def test_dispara_audit_create(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA", ator_id=None)
            count = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.create, module="tarefas_molde", entity_id=m.id)
                .count()
            )
            assert count == 1

    def test_titulo_vazio_levanta_valueerror(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                TarefaMoldeService.criar("", "SEMANA", ator_id=None)

    def test_periodicidade_invalida_levanta_valueerror(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="Periodicidade inválida"):
                TarefaMoldeService.criar("Rotina", "QUINZENAL", ator_id=None)

    def test_pessoal_com_equipe_levanta_valueerror(self, app, db):
        """D35 herda a invariante do 2.13b: pessoal ⇒ sem equipe."""
        with app.app_context():
            eq = _equipe()
            with pytest.raises(ValueError, match="não pode ter equipe"):
                TarefaMoldeService.criar(
                    "Rotina minha", "SEMANA", pessoal=True, equipe_id=eq.id, ator_id=None
                )

    def test_data_fim_antes_do_inicio_levanta_valueerror(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não pode ser anterior"):
                TarefaMoldeService.criar(
                    "Rotina", "SEMANA",
                    data_inicio=date(2026, 8, 10), data_fim=date(2026, 8, 1),
                    ator_id=None,
                )

    def test_molde_nao_encontrado(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaMoldeService.atualizar(99999, {"titulo": "x"}, ator_id=None)


# ---------------------------------------------------------------------------
# Geração de ocorrências
# ---------------------------------------------------------------------------

class TestGerarOcorrencia:

    def test_gera_com_periodo_prazo_e_checklist_desmarcado(self, app, db):
        with app.app_context():
            eq = _equipe()
            m = TarefaMoldeService.criar(
                "Limpeza", PeriodoTarefa.SEMANA, equipe_id=eq.id,
                checklist=["Churrasqueiras", "Banheiros"],
                data_inicio=date(2026, 8, 3), ator_id=None,
            )
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))

            assert t is not None
            assert t.molde_id == m.id
            assert t.status == StatusTarefa.ABERTA
            assert t.periodo_referencia == date(2026, 8, 3)   # segunda da semana
            assert t.prazo == date(2026, 8, 9)                # domingo — fecha o período
            assert len(t.checklist_itens) == 2
            assert all(i.concluido is False for i in t.checklist_itens)

    def test_idempotente_no_mesmo_periodo(self, app, db):
        """O job pode reexecutar (misfire, 2 workers) e não pode duplicar."""
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            primeira = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            segunda = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 6))

            assert primeira is not None
            assert segunda is None, "mesma semana não pode gerar segunda ocorrência"
            assert _db.session.query(Tarefa).filter_by(molde_id=m.id).count() == 1

    def test_semana_seguinte_gera_nova_ocorrencia(self, app, db):
        """O pedido original: 'surgisse uma nova task igual a cada semana'."""
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 12))

            refs = [
                t.periodo_referencia
                for t in _db.session.query(Tarefa).filter_by(molde_id=m.id)
                .order_by(Tarefa.periodo_referencia).all()
            ]
            assert refs == [date(2026, 8, 3), date(2026, 8, 10)]

    def test_ocorrencia_nasce_sem_responsaveis_com_equipe(self, app, db):
        """D34: papel de pessoa muda demais para ficar congelado na receita."""
        with app.app_context():
            eq = _equipe()
            inicio = date.today() - timedelta(days=7)
            m = TarefaMoldeService.criar(
                "Rotina", "SEMANA", equipe_id=eq.id, data_inicio=inicio, ator_id=None
            )
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=inicio)

            assert t.equipe_id == eq.id
            assert t.responsaveis == []

    def test_nao_gera_antes_da_data_inicio(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 9, 1), ator_id=None)
            assert TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5)) is None

    def test_nao_gera_depois_da_data_fim(self, app, db):
        """D33 — fim por data."""
        with app.app_context():
            m = TarefaMoldeService.criar(
                "Rotina", "SEMANA",
                data_inicio=date(2026, 8, 3), data_fim=date(2026, 8, 9), ator_id=None,
            )
            assert TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5)) is not None
            assert TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 20)) is None

    def test_molde_encerrado_nao_gera(self, app, db):
        """D33 — interruptor manual, independente da data."""
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.encerrar(m.id, ator_id=None)
            assert TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5)) is None

    def test_gerar_audita_como_recorrencia(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            log = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.create, module="tarefas", entity_id=t.id)
                .first()
            )
            assert log is not None
            assert log.new_state["origem"] == "recorrencia"
            assert log.new_state["molde_id"] == m.id

    def test_molde_inexistente_levanta_valueerror(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaMoldeService.gerar_ocorrencia(99999)


# ---------------------------------------------------------------------------
# D30 — expiração
# ---------------------------------------------------------------------------

class TestExpirarVencidas:

    def test_expira_ocorrencia_de_periodo_fechado(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            t_id = t.id

            n = TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))

            assert n == 1
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.EXPIRADA

    def test_nao_expira_periodo_ainda_aberto(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            t_id = t.id

            assert TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 6)) == 0
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.ABERTA

    def test_nao_expira_concluida(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=None)
            t_id = t.id

            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.CONCLUIDA

    def test_nao_expira_tarefa_avulsa_vencida(self, app, db):
        """Expirar tarefa sem molde faria trabalho sumir do quadro sem pedido."""
        with app.app_context():
            avulsa = TarefaService.criar(
                "Tarefa solta", periodo_tipo="SEMANA",
                periodo_referencia=date(2026, 8, 3), ator_id=None,
            )
            t_id = avulsa.id

            assert TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 20)) == 0
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.ABERTA

    def test_expirada_some_do_quadro_mas_continua_no_banco(self, app, db):
        """D30 na íntegra: sai da coluna ativa, permanece consultável."""
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            t_id = t.id
            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))

            ativas = TarefaService.listar()
            assert t_id not in [x.id for x in ativas]

            historico = TarefaMoldeService.historico(m.id)
            assert t_id in [x.id for x in historico]

    def test_expiracao_audita_com_motivo(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))

            log = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.update, module="tarefas", entity_id=t.id)
                .first()
            )
            assert log.new_state["motivo"] == "periodo_encerrado_sem_conclusao"


# ---------------------------------------------------------------------------
# Histórico — o "como foi feito naquela semana"
# ---------------------------------------------------------------------------

class TestHistorico:

    def test_ocorrencia_antiga_preserva_checklist_e_comentarios(self, app, db):
        with app.app_context():
            autor = _funcionario()
            m = TarefaMoldeService.criar(
                "Limpeza", "SEMANA", checklist=["A", "B"],
                data_inicio=date(2026, 8, 3), ator_id=None,
            )
            semana1 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            # a equipe marcou 1 de 2 e comentou
            semana1.checklist_itens[0].concluido = True
            _db.session.commit()
            TarefaService.comentar(semana1.id, "Faltou material", autor_id=autor.id)

            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))
            semana2 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 12))

            antiga = _db.session.get(Tarefa, semana1.id)
            assert [i.concluido for i in antiga.checklist_itens] == [True, False]
            assert len(antiga.comentarios) == 1
            # a nova nasce limpa — sem herdar marcação nem comentário
            assert all(i.concluido is False for i in semana2.checklist_itens)
            assert semana2.comentarios == []


# ---------------------------------------------------------------------------
# D32 — propagação para o molde
# ---------------------------------------------------------------------------

class TestSincronizarDoOcorrencia:

    def test_propaga_titulo_para_futuras_sem_tocar_no_passado(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Nome antigo", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            s1 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            s1_id = s1.id

            TarefaService.atualizar(s1.id, titulo="Nome novo", ator_id=None)
            TarefaMoldeService.sincronizar_do_ocorrencia(s1.id, ator_id=None)

            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))
            s2 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 12))

            assert _db.session.get(TarefaMolde, m.id).titulo == "Nome novo"
            assert s2.titulo == "Nome novo"
            assert _db.session.get(Tarefa, s1_id).titulo == "Nome novo"

    def test_editar_so_a_ocorrencia_nao_altera_o_molde(self, app, db):
        """Caminho 1 do D32: mudança fica só nesta semana."""
        with app.app_context():
            m = TarefaMoldeService.criar("Nome do molde", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            s1 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            TarefaService.atualizar(s1.id, titulo="Só desta semana", ator_id=None)

            assert _db.session.get(TarefaMolde, m.id).titulo == "Nome do molde"

    def test_tarefa_sem_molde_levanta_valueerror(self, app, db):
        with app.app_context():
            avulsa = TarefaService.criar("Avulsa", ator_id=None)
            with pytest.raises(ValueError, match="rotina recorrente"):
                TarefaMoldeService.sincronizar_do_ocorrencia(avulsa.id, ator_id=None)


# ---------------------------------------------------------------------------
# D35 — privacidade herdada
# ---------------------------------------------------------------------------

class TestRotinaPessoal:

    def test_ocorrencia_herda_pessoal_e_dono(self, app, db):
        with app.app_context():
            dono = _funcionario("Dono", "52998224725")
            m = TarefaMoldeService.criar(
                "Minha rotina", "SEMANA", pessoal=True,
                data_inicio=date(2026, 8, 3), ator_id=dono.id,
            )
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))

            assert t.pessoal is True
            assert t.criado_por_id == dono.id
            assert t.equipe_id is None

    def test_estranho_nao_ve_ocorrencia_de_rotina_pessoal(self, app, db):
        """A ocorrência gerada cai sob o firewall do 2.13c, não sob o escopo de equipe."""
        with app.app_context():
            area = Area(name="Cozinha", slug="cozinha-2-14b")
            _db.session.add(area)
            _db.session.flush()
            dono = _funcionario("Dono", "52998224725", area_id=area.id)
            estranho = _funcionario("Estranho", "11144477735", area_id=area.id)
            m = TarefaMoldeService.criar(
                "Minha rotina", "SEMANA", pessoal=True,
                data_inicio=date(2026, 8, 3), ator_id=dono.id,
            )
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))

            assert TarefaService.pode_ver(t.id, dono.id, dono.id) is True
            assert TarefaService.pode_ver(t.id, estranho.id, estranho.id) is False

    def test_supervisor_ve_ocorrencia_pessoal_do_subordinado(self, app, db):
        """A árvore do 2.13c continua valendo para tarefa gerada por rotina."""
        with app.app_context():
            area = Area(name="Cozinha", slug="cozinha-2-14b-sup")
            _db.session.add(area)
            _db.session.flush()
            chefe = _funcionario("Chefe", "52998224725", area_id=area.id)
            base = _funcionario("Base", "11144477735", area_id=area.id)
            TarefaService.definir_nivel(chefe.id, NivelTarefa.SUPERVISOR, ator_id=None)
            TarefaService.definir_supervisor(base.id, chefe.id, ator_id=None)

            m = TarefaMoldeService.criar(
                "Rotina do subordinado", "SEMANA", pessoal=True,
                data_inicio=date(2026, 8, 3), ator_id=base.id,
            )
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))

            assert TarefaService.pode_ver(t.id, chefe.id, chefe.id) is True
            # ...mas continua sem poder gerenciar (D25)
            assert TarefaService.pode_gerenciar(t.id, chefe.id) is False


# ---------------------------------------------------------------------------
# Job noturno
# ---------------------------------------------------------------------------

class TestProcessarRecorrencias:

    def test_ciclo_expira_e_gera(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            antiga = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            antiga_id = antiga.id

            report = TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 12))

            assert report["expiradas"] == 1
            assert report["geradas"] == 1
            assert report["erros"] == []
            assert _db.session.get(Tarefa, antiga_id).status == StatusTarefa.EXPIRADA
            assert _db.session.query(Tarefa).filter_by(molde_id=m.id).count() == 2

    def test_rodar_duas_vezes_nao_duplica(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 5))
            segundo = TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 5))

            assert segundo["geradas"] == 0
            assert _db.session.query(Tarefa).filter_by(molde_id=m.id).count() == 1

    def test_auto_curativo_apos_noite_perdida(self, app, db):
        """Se o job não rodar, a execução seguinte recoloca em dia sozinha."""
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            # ninguém rodou nada na semana de 03/08; job roda só na de 10/08
            report = TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 12))

            assert report["geradas"] == 1
            t = _db.session.query(Tarefa).filter_by(molde_id=m.id).one()
            assert t.periodo_referencia == date(2026, 8, 10)

    def test_ignora_molde_encerrado(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.encerrar(m.id, ator_id=None)
            report = TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 5))

            assert report["moldes"] == 0
            assert report["geradas"] == 0

    def test_periodicidade_diaria_gera_por_dia(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Abertura", "DIA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 5))
            TarefaMoldeService.processar_recorrencias(hoje=date(2026, 8, 6))

            refs = sorted(
                t.periodo_referencia
                for t in _db.session.query(Tarefa).filter_by(molde_id=m.id).all()
            )
            assert refs == [date(2026, 8, 5), date(2026, 8, 6)]


# ---------------------------------------------------------------------------
# 2.14e — Streak (histórico como sinal)
# ---------------------------------------------------------------------------

class TestDesempenho:

    def _rotina_com_historico(self):
        """3 semanas: concluída, expirada, e a corrente ainda aberta."""
        m = TarefaMoldeService.criar("Limpeza", "SEMANA", checklist=["A", "B"],
                                     data_inicio=date(2026, 8, 3), ator_id=None)
        s1 = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 3))
        TarefaService.mudar_status(s1.id, "CONCLUIDA", ator_id=None)
        TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 10))
        TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 17))
        TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 17))
        return m

    def test_ordena_da_mais_antiga_para_a_mais_recente(self, app, db):
        """Lê como linha do tempo: esquerda = passado, direita = agora."""
        with app.app_context():
            m = self._rotina_com_historico()
            d = TarefaMoldeService.desempenho([m.id])[m.id]
            assert [o["periodo_referencia"] for o in d["ocorrencias"]] == [
                date(2026, 8, 3), date(2026, 8, 10), date(2026, 8, 17),
            ]
            assert [o["status"] for o in d["ocorrencias"]] == [
                "CONCLUIDA", "EXPIRADA", "ABERTA",
            ]

    def test_taxa_ignora_ocorrencia_ainda_aberta(self, app, db):
        """Punir a rotina por ter uma semana em andamento seria contar erro cedo demais."""
        with app.app_context():
            m = self._rotina_com_historico()
            d = TarefaMoldeService.desempenho([m.id])[m.id]
            assert d["concluidas"] == 1
            assert d["falhas"] == 1
            assert d["abertas"] == 1
            assert d["taxa"] == 0.5, "1 de 2 decididas — a aberta não entra na conta"

    def test_taxa_none_quando_nada_foi_decidido(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Nova", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 3))
            d = TarefaMoldeService.desempenho([m.id])[m.id]
            assert d["taxa"] is None

    def test_traz_progresso_do_checklist_por_ocorrencia(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Limpeza", "SEMANA", checklist=["A", "B"],
                                         data_inicio=date(2026, 8, 3), ator_id=None)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 3))
            t.checklist_itens[0].concluido = True
            _db.session.commit()
            o = TarefaMoldeService.desempenho([m.id])[m.id]["ocorrencias"][0]
            assert (o["feitos"], o["total"]) == (1, 2)

    def test_respeita_o_limite(self, app, db):
        with app.app_context():
            m = TarefaMoldeService.criar("Diaria", "DIA",
                                         data_inicio=date(2026, 8, 1), ator_id=None)
            for dia in range(1, 11):
                TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, dia))
            d = TarefaMoldeService.desempenho([m.id], limite=4)[m.id]
            assert len(d["ocorrencias"]) == 4
            # mantém as MAIS RECENTES, em ordem crescente
            assert [o["periodo_referencia"] for o in d["ocorrencias"]] == [
                date(2026, 8, 7), date(2026, 8, 8), date(2026, 8, 9), date(2026, 8, 10),
            ]

    def test_molde_sem_ocorrencia_vem_vazio_nao_ausente(self, app, db):
        """O template faz `desempenho.get(m.id)` — faltar a chave apagaria o bloco."""
        with app.app_context():
            m = TarefaMoldeService.criar("Sem uso", "SEMANA", ator_id=None)
            d = TarefaMoldeService.desempenho([m.id])
            assert m.id in d
            assert d[m.id]["ocorrencias"] == []
            assert d[m.id]["taxa"] is None

    def test_lista_vazia_nao_consulta(self, app, db):
        with app.app_context():
            assert TarefaMoldeService.desempenho([]) == {}

    def test_sem_n_mais_1_com_varias_rotinas(self, app, db):
        """O painel lista N rotinas: uma query por rotina seria N+1 na tela mais visitada."""
        from sqlalchemy import event

        with app.app_context():
            ids = []
            for i in range(6):
                m = TarefaMoldeService.criar(f"R{i}", "SEMANA", checklist=["A", "B"],
                                             data_inicio=date(2026, 8, 3), ator_id=None)
                TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 3))
                TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 10))
                ids.append(m.id)

            contador = []

            def before(conn, cursor, stmt, params, ctx, many):
                contador.append(stmt)

            event.listen(_db.engine, "before_cursor_execute", before)
            try:
                TarefaMoldeService.desempenho(ids)
            finally:
                event.remove(_db.engine, "before_cursor_execute", before)

            # 1 para as tarefas + 1 do selectinload do checklist
            assert len(contador) <= 3, f"N+1 de volta: {len(contador)} queries para {len(ids)} rotinas"
