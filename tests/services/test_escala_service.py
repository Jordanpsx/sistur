# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes para EscalaService.

Cobre: registrar (upsert, tipo + labels), remover, funcionarios_de_folga,
calendario_mes, resumo_mes, registrar_lote, gerar_a_partir_do_padrao.
"""

from __future__ import annotations

from datetime import date, time

import pytest

from app.core.models import AuditLog, AuditAction
from app.extensions import db as _db
from app.models.escala import EscalaEntrada
from app.models.funcionario import Funcionario
from app.services.escala_service import EscalaService

_DATA = date(2026, 6, 15)


def _func(nome: str = "Colaborador", cpf: str = "52998224725") -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, ativo=True)
    _db.session.add(f)
    _db.session.flush()
    return f


def _func_com_jornada(
    nome: str = "CLT",
    cpf: str = "52998224725",
    horario=time(8, 0),
    dias_ativos=("segunda", "terca", "quarta", "quinta", "sexta"),
) -> Funcionario:
    """Cria um CLT com jornada semanal nos dias indicados (resto folga)."""
    todos = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")
    jornada = {
        dia: {"ativo": dia in dias_ativos, "minutos": 480 if dia in dias_ativos else 0, "almoco": 60}
        for dia in todos
    }
    f = Funcionario(nome=nome, cpf=cpf, ativo=True, tipo_contrato="CLT",
                    jornada_semanal=jornada, horario_entrada_padrao=horario)
    _db.session.add(f)
    _db.session.flush()
    return f


# ---------------------------------------------------------------------------
# registrar — upsert
# ---------------------------------------------------------------------------

class TestRegistrar:

    def test_cria_nova_entrada(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "NORMAL", ["MANHA"], ator_id=None)
            assert e.id is not None
            assert e.tipo == "NORMAL"
            assert e.labels == ["MANHA"]
            assert e.data == _DATA

    def test_audit_create(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "FOLGA", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=e.id, module="escala"
            ).one()
            assert log.new_state["tipo"] == "FOLGA"

    def test_atualiza_existente(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "NORMAL", ["MANHA"], ator_id=None)
            e2 = EscalaService.registrar(f.id, _DATA, "NORMAL", ["TARDE"], ator_id=None)
            assert e2.labels == ["TARDE"]
            assert _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=_DATA
            ).count() == 1

    def test_audit_update_na_atualizacao(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "NORMAL", ["MANHA"], ator_id=None)
            EscalaService.registrar(f.id, _DATA, "FOLGA", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=e.id, module="escala"
            ).one()
            assert log.previous_state["tipo"] == "NORMAL"
            assert log.new_state["tipo"] == "FOLGA"

    def test_tipo_invalido_levanta(self, app, db):
        with app.app_context():
            f = _func()
            with pytest.raises(ValueError, match="inválido"):
                EscalaService.registrar(f.id, _DATA, "INVALIDO", ator_id=None)

    def test_label_invalido_levanta(self, app, db):
        with app.app_context():
            f = _func()
            with pytest.raises(ValueError, match="inválido"):
                EscalaService.registrar(f.id, _DATA, "NORMAL", ["XPTO"], ator_id=None)

    def test_folga_ignora_labels(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "FOLGA", ["MANHA", "TARDE"], ator_id=None)
            assert e.labels == []

    def test_multilabel_dois_turnos(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "NORMAL", ["MANHA", "TARDE"], ator_id=None)
            assert e.labels == ["MANHA", "TARDE"]

    def test_funcionario_nao_encontrado_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                EscalaService.registrar(99999, _DATA, "NORMAL", ator_id=None)

    def test_normaliza_para_maiusculo(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "normal", ["manha"], ator_id=None)
            assert e.tipo == "NORMAL"
            assert e.labels == ["MANHA"]


# ---------------------------------------------------------------------------
# remover
# ---------------------------------------------------------------------------

class TestRemover:

    def test_remove_entrada(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "NORMAL", ator_id=None)
            EscalaService.remover(f.id, _DATA, ator_id=None)
            assert _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=_DATA
            ).first() is None

    def test_audit_delete(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "NORMAL", ["TARDE"], ator_id=None)
            eid = e.id
            EscalaService.remover(f.id, _DATA, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.delete, entity_id=eid, module="escala"
            ).one()
            assert log.previous_state["tipo"] == "NORMAL"

    def test_nao_encontrada_levanta(self, app, db):
        with app.app_context():
            f = _func()
            with pytest.raises(ValueError, match="não encontrada"):
                EscalaService.remover(f.id, _DATA, ator_id=None)


# ---------------------------------------------------------------------------
# funcionarios_de_folga (2.4)
# ---------------------------------------------------------------------------

class TestFuncionariosDeFolga:

    def test_retorna_ids_com_folga(self, app, db):
        with app.app_context():
            f1 = _func("F1", "52998224725")
            f2 = _func("F2", "61098798085")
            f1_id, f2_id = f1.id, f2.id
            EscalaService.registrar(f1_id, _DATA, "FOLGA", ator_id=None)
            EscalaService.registrar(f2_id, _DATA, "NORMAL", ator_id=None)
            ids = EscalaService.funcionarios_de_folga(_DATA)
        assert f1_id in ids
        assert f2_id not in ids

    def test_data_sem_folgas_retorna_vazio(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "NORMAL", ["TARDE"], ator_id=None)
            ids = EscalaService.funcionarios_de_folga(_DATA)
        assert ids == []

    def test_data_sem_nenhum_registro(self, app, db):
        with app.app_context():
            ids = EscalaService.funcionarios_de_folga(_DATA)
        assert ids == []

    def test_varios_em_folga_mesma_data(self, app, db):
        with app.app_context():
            f1 = _func("F1", "52998224725")
            f2 = _func("F2", "61098798085")
            f3 = _func("F3", "34578814722")
            EscalaService.registrar(f1.id, _DATA, "FOLGA", ator_id=None)
            EscalaService.registrar(f2.id, _DATA, "FOLGA", ator_id=None)
            EscalaService.registrar(f3.id, _DATA, "NORMAL", ["NOITE"], ator_id=None)
            ids = EscalaService.funcionarios_de_folga(_DATA)
            f1_id, f2_id, f3_id = f1.id, f2.id, f3.id
        assert f1_id in ids
        assert f2_id in ids
        assert f3_id not in ids


# ---------------------------------------------------------------------------
# calendario_mes
# ---------------------------------------------------------------------------

class TestCalendarioMes:

    def test_retorna_estrutura_basica(self, app, db):
        with app.app_context():
            _func()
            cal = EscalaService.calendario_mes(2026, 6)
            assert cal["dias_no_mes"] == 30
            assert len(cal["fins_semana"]) > 0
            assert isinstance(cal["linhas"], list)
            assert isinstance(cal["totais"], dict)
            assert isinstance(cal["totais_labels"], dict)

    def test_linha_tem_todos_os_dias(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "NORMAL", ator_id=None)
            cal = EscalaService.calendario_mes(2026, 6)
            linha = next(l for l in cal["linhas"] if l["funcionario"].id == f.id)
        assert len(linha["dias"]) == 30
        assert linha["dias"][1] is not None
        assert linha["dias"][2] is None

    def test_totais_contados_corretamente(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "NORMAL", ["MANHA"], ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 2), "FOLGA", ator_id=None)
            cal = EscalaService.calendario_mes(2026, 6)
        assert cal["totais"]["NORMAL"] == 1
        assert cal["totais"]["FOLGA"] == 1
        assert cal["totais_labels"]["MANHA"] == 1


# ---------------------------------------------------------------------------
# registrar_lote
# ---------------------------------------------------------------------------

class TestRegistrarLote:

    def test_cria_multiplas_entradas(self, app, db):
        with app.app_context():
            f1 = _func("F1", "52998224725")
            f2 = _func("F2", "61098798085")
            datas = [date(2026, 6, 1), date(2026, 6, 2)]
            count = EscalaService.registrar_lote([f1.id, f2.id], datas, "NORMAL", ["TARDE"], ator_id=None)
        assert count == 4  # 2 funcs × 2 datas

    def test_upsert_no_lote(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "NORMAL", ["MANHA"], ator_id=None)
            EscalaService.registrar_lote([f.id], [date(2026, 6, 1)], "FOLGA", ator_id=None)
            e = _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=date(2026, 6, 1)
            ).one()
        assert e.tipo == "FOLGA"


# ---------------------------------------------------------------------------
# resumo_mes
# ---------------------------------------------------------------------------

class TestResumoMes:

    def test_conta_por_tipo(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "NORMAL", ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 2), "NORMAL", ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 3), "FOLGA", ator_id=None)
            res = EscalaService.resumo_mes(f.id, 2026, 6)
        assert res["NORMAL"] == 2
        assert res["FOLGA"] == 1


# ---------------------------------------------------------------------------
# gerar_a_partir_do_padrao
# ---------------------------------------------------------------------------

class TestGerarDoPadrao:

    def test_gera_normal_nos_dias_uteis_e_folga_no_fim_de_semana(self, app, db):
        with app.app_context():
            f = _func_com_jornada(horario=time(8, 0))
            res = EscalaService.gerar_a_partir_do_padrao(2026, 6, ator_id=None)
            assert res["total_funcionarios"] == 1
            assert res["criados"] == 30
            entradas = {
                e.data.day: e
                for e in _db.session.query(EscalaEntrada).filter_by(funcionario_id=f.id)
            }
            for dia, e in entradas.items():
                weekday = date(2026, 6, dia).weekday()
                if weekday < 5:
                    assert e.tipo == "NORMAL"
                    assert e.labels == ["MANHA"]  # horário 8h → MANHA
                else:
                    assert e.tipo == "FOLGA"
                    assert e.labels == []

    def test_label_derivado_do_horario(self, app, db):
        with app.app_context():
            f_tarde = _func_com_jornada("Tarde", "61098798085", horario=time(13, 0))
            f_noite = _func_com_jornada("Noite", "34578814722", horario=time(19, 0))
            f_sem = _func_com_jornada("SemH", "47403284680", horario=None)
            EscalaService.gerar_a_partir_do_padrao(2026, 6, ator_id=None)
            # 2026-06-01 é segunda-feira (dia útil)
            e_tarde = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f_tarde.id, data=date(2026, 6, 1)).one()
            e_noite = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f_noite.id, data=date(2026, 6, 1)).one()
            e_sem = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f_sem.id, data=date(2026, 6, 1)).one()
        assert e_tarde.labels == ["TARDE"]
        assert e_noite.labels == ["NOITE"]
        assert e_sem.labels == []  # sem horário → sem rótulo

    def test_nao_sobrescreve_por_padrao(self, app, db):
        with app.app_context():
            f = _func_com_jornada()
            # 2026-06-01 (segunda, dia útil) marcado manualmente como FOLGA
            EscalaService.registrar(f.id, date(2026, 6, 1), "FOLGA", ator_id=None)
            res = EscalaService.gerar_a_partir_do_padrao(2026, 6, ator_id=None)
            e = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f.id, data=date(2026, 6, 1)).one()
        assert e.tipo == "FOLGA"        # mantido
        assert res["pulados"] >= 1

    def test_sobrescrever_substitui(self, app, db):
        with app.app_context():
            f = _func_com_jornada()
            EscalaService.registrar(f.id, date(2026, 6, 1), "FOLGA", ator_id=None)
            res = EscalaService.gerar_a_partir_do_padrao(2026, 6, sobrescrever=True, ator_id=None)
            e = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f.id, data=date(2026, 6, 1)).one()
        assert e.tipo == "NORMAL"       # substituído pelo padrão (dia útil)
        assert res["atualizados"] >= 1

    def test_sem_jornada_entra_em_sem_padrao(self, app, db):
        with app.app_context():
            f = Funcionario(nome="Sem Jornada", cpf="52998224725", ativo=True, tipo_contrato="CLT")
            _db.session.add(f)
            _db.session.flush()
            res = EscalaService.gerar_a_partir_do_padrao(2026, 6, ator_id=None)
            ids_sem = [x.id for x in res["sem_padrao"]]
            assert f.id in ids_sem
            assert res["criados"] == 0

    def test_diarista_nao_e_escalado(self, app, db):
        with app.app_context():
            f = Funcionario(nome="Diarista", cpf="52998224725", ativo=True, tipo_contrato="DIARISTA")
            _db.session.add(f)
            _db.session.flush()
            res = EscalaService.gerar_a_partir_do_padrao(2026, 6, ator_id=None)
            n = _db.session.query(EscalaEntrada).filter_by(funcionario_id=f.id).count()
        assert n == 0
        assert res["total_funcionarios"] == 0
