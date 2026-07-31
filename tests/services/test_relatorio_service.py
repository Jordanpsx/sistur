# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes de RelatorioService (2.6, Caminho A) — somente leitura."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.extensions import db as _db
from app.models.escala import EscalaEntrada
from app.models.funcionario import Funcionario
from app.models.organizacao import Equipe
from app.services.organizacao_service import OrganizacaoService
from app.services.relatorio_service import RelatorioService


def _cpf_unico(seed: int) -> str:
    base = str(10000000000 + seed)
    return base[:11]


class TestFuncionariosAtivosDia:

    def test_happy_path_classifica_escalado_e_sem_escala(self, app, db):
        with app.app_context():
            f1 = Funcionario(nome="Ana", cpf=_cpf_unico(1), ativo=True)
            f2 = Funcionario(nome="Bruno", cpf=_cpf_unico(2), ativo=True)
            _db.session.add_all([f1, f2])
            _db.session.flush()
            hoje = date(2026, 3, 10)
            _db.session.add(EscalaEntrada(funcionario_id=f1.id, data=hoje, tipo="NORMAL"))
            _db.session.commit()

            resultado = RelatorioService.funcionarios_ativos_dia(hoje)

            assert resultado["total_ativos"] == 2
            situacoes = {l["funcionario"].id: l["situacao"] for l in resultado["linhas"]}
            assert situacoes[f1.id] == "Escalado"
            assert situacoes[f2.id] == "Sem escala"

    def test_filtra_por_area(self, app, db):
        with app.app_context():
            from app.core.models import Area

            area = Area(name="Cozinha", slug="cozinha-rel")
            _db.session.add(area)
            _db.session.flush()
            f1 = Funcionario(nome="Ana", cpf=_cpf_unico(3), ativo=True, area_id=area.id)
            f2 = Funcionario(nome="Bruno", cpf=_cpf_unico(4), ativo=True)
            _db.session.add_all([f1, f2])
            _db.session.commit()

            resultado = RelatorioService.funcionarios_ativos_dia(date(2026, 3, 10), area_id=area.id)

            assert resultado["total_ativos"] == 1
            assert resultado["linhas"][0]["funcionario"].id == f1.id


class TestFolgasPeriodo:

    def test_periodo_invalido_levanta_erro(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                RelatorioService.folgas_periodo(date(2026, 3, 10), date(2026, 3, 5))

    def test_periodo_acima_do_limite_levanta_erro(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="Período máximo"):
                RelatorioService.folgas_periodo(date(2026, 1, 1), date(2026, 12, 31))

    def test_happy_path_agrega_por_dia(self, app, db):
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(5), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            dia = date(2026, 3, 10)
            _db.session.add(EscalaEntrada(funcionario_id=f.id, data=dia, tipo="FOLGA"))
            _db.session.commit()

            resultado = RelatorioService.folgas_periodo(dia, dia + timedelta(days=1))

            assert len(resultado["dias"]) == 2
            assert resultado["total_folgas"] == 1
            assert resultado["dias"][0]["folgas"][0]["funcionario"].id == f.id


class TestEscalaPeriodo:

    def test_equipe_nao_encontrada_levanta_erro(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrad"):
                RelatorioService.escala_periodo(date(2026, 3, 1), date(2026, 3, 2), equipe_id=99999)

    def test_happy_path_agrupa_entradas_por_dia(self, app, db):
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(6), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            dia = date(2026, 3, 10)
            _db.session.add(EscalaEntrada(funcionario_id=f.id, data=dia, tipo="NORMAL", labels=["MANHA"]))
            _db.session.commit()

            resultado = RelatorioService.escala_periodo(dia, dia)

            assert len(resultado["dias"]) == 1
            assert resultado["dias"][0]["entradas"][0]["funcionario"].id == f.id
            assert resultado["dias"][0]["entradas"][0]["labels"] == ["MANHA"]

    def test_filtra_por_equipe(self, app, db):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe Praia", ator_id=None)
            f_dentro = Funcionario(nome="Ana", cpf=_cpf_unico(7), ativo=True)
            f_fora = Funcionario(nome="Bruno", cpf=_cpf_unico(8), ativo=True)
            _db.session.add_all([f_dentro, f_fora])
            _db.session.flush()
            OrganizacaoService.adicionar_membro(eq.id, f_dentro.id, ator_id=None)
            dia = date(2026, 3, 10)
            _db.session.add(EscalaEntrada(funcionario_id=f_dentro.id, data=dia, tipo="NORMAL"))
            _db.session.add(EscalaEntrada(funcionario_id=f_fora.id, data=dia, tipo="NORMAL"))
            _db.session.commit()

            resultado = RelatorioService.escala_periodo(dia, dia, equipe_id=eq.id)

            ids = {e["funcionario"].id for e in resultado["dias"][0]["entradas"]}
            assert ids == {f_dentro.id}


class TestRelatorioEquipe:

    def test_equipe_nao_encontrada_levanta_erro(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrad"):
                RelatorioService.relatorio_equipe(99999, date(2026, 3, 1), date(2026, 3, 2))

    def test_periodo_invalido_levanta_erro(self, app, db):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe X", ator_id=None)
            with pytest.raises(ValueError):
                RelatorioService.relatorio_equipe(eq.id, date(2026, 3, 10), date(2026, 3, 5))

    def test_happy_path_composicao_custo_e_tarefas(self, app, db):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe Diaristas", ator_id=None)
            diarista = Funcionario(
                nome="Carlos", cpf=_cpf_unico(9), ativo=True,
                tipo_contrato="DIARISTA", valor_diaria=Decimal("150.00"),
            )
            sem_valor = Funcionario(
                nome="Duda", cpf=_cpf_unico(10), ativo=True,
                tipo_contrato="DIARISTA", valor_diaria=None,
            )
            _db.session.add_all([diarista, sem_valor])
            _db.session.flush()
            OrganizacaoService.adicionar_membro(eq.id, diarista.id, ator_id=None)
            OrganizacaoService.adicionar_membro(eq.id, sem_valor.id, ator_id=None)

            inicio = date(2026, 3, 1)
            fim = date(2026, 3, 3)
            _db.session.add(EscalaEntrada(funcionario_id=diarista.id, data=inicio, tipo="NORMAL"))
            _db.session.add(EscalaEntrada(funcionario_id=diarista.id, data=inicio + timedelta(days=1), tipo="NORMAL"))
            _db.session.add(EscalaEntrada(funcionario_id=sem_valor.id, data=inicio, tipo="NORMAL"))
            _db.session.commit()

            resultado = RelatorioService.relatorio_equipe(eq.id, inicio, fim)

            assert resultado["composicao"]["equipe"].id == eq.id
            assert len(resultado["composicao"]["membros"]) == 2

            custo = resultado["custo_diaristas"]
            assert len(custo["linhas"]) == 1
            assert custo["linhas"][0]["funcionario"].id == diarista.id
            assert custo["linhas"][0]["dias_trabalhados"] == 2
            assert custo["total_geral"] == Decimal("300.00")
            assert len(custo["sem_valor"]) == 1
            assert custo["sem_valor"][0]["funcionario"].id == sem_valor.id

            assert resultado["tarefas_concluidas"] == []
            assert resultado["observacoes"] == []


# ---------------------------------------------------------------------------
# 2.13d — Histórico por colaborador (fecha o D23: "e o que ele fez")
# ---------------------------------------------------------------------------

class TestHistoricoColaborador:

    def _area(self, nome="Cozinha"):
        from app.core.models import Area
        a = Area(name=nome, slug=nome.lower() + "-hist")
        _db.session.add(a)
        _db.session.flush()
        return a

    def test_funcionario_inexistente_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                RelatorioService.historico_colaborador(
                    99999, date(2026, 7, 1), date(2026, 7, 31), observador_id=1
                )

    def test_periodo_invalido_levanta(self, app, db):
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(70), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            with pytest.raises(ValueError):
                RelatorioService.historico_colaborador(
                    f.id, date(2026, 7, 31), date(2026, 7, 1), observador_id=f.id
                )

    def test_proprio_ve_as_proprias_pessoais(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(71), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            TarefaService.criar("Minha pessoal", pessoal=True, ator_id=f.id)

            dados = RelatorioService.historico_colaborador(
                f.id, date(2026, 1, 1), date(2026, 2, 28), observador_id=f.id
            )
            assert dados["pode_ver_pessoais"] is True
            assert "Minha pessoal" in [t.titulo for t in dados["em_aberto"]]

    def test_estranho_nao_ve_pessoais_mas_recebe_o_relatorio(self, app, db):
        """Omite as pessoais e SINALIZA — não finge que a pessoa não tem nenhuma."""
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            alvo = Funcionario(nome="Ana", cpf=_cpf_unico(72), ativo=True)
            estranho = Funcionario(nome="Zeca", cpf=_cpf_unico(73), ativo=True)
            _db.session.add_all([alvo, estranho])
            _db.session.flush()
            TarefaService.criar("Segredo dela", pessoal=True, ator_id=alvo.id)

            dados = RelatorioService.historico_colaborador(
                alvo.id, date(2026, 1, 1), date(2026, 2, 28), observador_id=estranho.id
            )
            assert dados["pode_ver_pessoais"] is False
            assert "Segredo dela" not in [t.titulo for t in dados["em_aberto"]]

    def test_supervisor_na_arvore_ve_as_pessoais(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            area = self._area()
            chefe = Funcionario(nome="Chefe", cpf=_cpf_unico(74), ativo=True, area_id=area.id)
            sub = Funcionario(nome="Sub", cpf=_cpf_unico(75), ativo=True, area_id=area.id)
            _db.session.add_all([chefe, sub])
            _db.session.commit()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)
            TarefaService.criar("Pessoal do sub", pessoal=True, ator_id=sub.id)

            dados = RelatorioService.historico_colaborador(
                sub.id, date(2026, 1, 1), date(2026, 2, 28), observador_id=chefe.id
            )
            assert dados["pode_ver_pessoais"] is True
            assert "Pessoal do sub" in [t.titulo for t in dados["em_aberto"]]

    def test_tarefas_de_equipe_entram_mesmo_sem_ver_pessoais(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            alvo = Funcionario(nome="Ana", cpf=_cpf_unico(76), ativo=True)
            estranho = Funcionario(nome="Zeca", cpf=_cpf_unico(77), ativo=True)
            _db.session.add_all([alvo, estranho])
            _db.session.flush()
            t = TarefaService.criar("Tarefa de equipe", pessoal=False, ator_id=alvo.id)
            TarefaService.atribuir_responsavel(t.id, alvo.id, ator_id=None)

            dados = RelatorioService.historico_colaborador(
                alvo.id, date(2026, 1, 1), date(2026, 2, 28), observador_id=estranho.id
            )
            assert dados["pode_ver_pessoais"] is False
            assert "Tarefa de equipe" in [x.titulo for x in dados["em_aberto"]]

    def test_conta_concluidas_no_periodo(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(78), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            t = TarefaService.criar("Feita", pessoal=True, ator_id=f.id)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=f.id)

            hoje = date.today()
            dados = RelatorioService.historico_colaborador(
                f.id, hoje - timedelta(days=1), hoje + timedelta(days=1), observador_id=f.id
            )
            assert dados["totais"]["concluidas"] == 1
            assert dados["totais"]["pessoais_concluidas"] == 1
            assert "Feita" not in [x.titulo for x in dados["em_aberto"]]

    def test_concluida_fora_do_periodo_nao_conta(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(79), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            t = TarefaService.criar("Feita", pessoal=True, ator_id=f.id)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=f.id)

            dados = RelatorioService.historico_colaborador(
                f.id, date(2020, 1, 1), date(2020, 2, 28), observador_id=f.id
            )
            assert dados["totais"]["concluidas"] == 0

    def test_conta_comentarios_do_periodo(self, app, db):
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            f = Funcionario(nome="Ana", cpf=_cpf_unico(80), ativo=True)
            _db.session.add(f)
            _db.session.flush()
            t = TarefaService.criar("Alguma", pessoal=True, ator_id=f.id)
            TarefaService.comentar(t.id, "andei nisso hoje", autor_id=f.id)

            hoje = date.today()
            dados = RelatorioService.historico_colaborador(
                f.id, hoje - timedelta(days=1), hoje + timedelta(days=1), observador_id=f.id
            )
            assert dados["totais"]["comentarios"] == 1
            assert dados["comentarios"][0].texto == "andei nisso hoje"
