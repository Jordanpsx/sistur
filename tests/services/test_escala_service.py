# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes para EscalaService.

Cobre: registrar (upsert), remover, funcionarios_de_folga,
calendario_mes, resumo_turno_mes, registrar_lote.
"""

from __future__ import annotations

from datetime import date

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


# ---------------------------------------------------------------------------
# registrar — upsert
# ---------------------------------------------------------------------------

class TestRegistrar:

    def test_cria_nova_entrada(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "MANHA", ator_id=None)
            assert e.id is not None
            assert e.turno == "MANHA"
            assert e.data == _DATA

    def test_audit_create(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "FOLGA", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=e.id, module="escala"
            ).one()
            assert log.new_state["turno"] == "FOLGA"

    def test_atualiza_existente(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "MANHA", ator_id=None)
            e2 = EscalaService.registrar(f.id, _DATA, "TARDE", ator_id=None)
            assert e2.turno == "TARDE"
            # deve haver apenas 1 linha no banco
            assert _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=_DATA
            ).count() == 1

    def test_audit_update_na_atualizacao(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "MANHA", ator_id=None)
            EscalaService.registrar(f.id, _DATA, "NOITE", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=e.id, module="escala"
            ).one()
            assert log.previous_state["turno"] == "MANHA"
            assert log.new_state["turno"] == "NOITE"

    def test_turno_invalido_levanta(self, app, db):
        with app.app_context():
            f = _func()
            with pytest.raises(ValueError, match="inválido"):
                EscalaService.registrar(f.id, _DATA, "INVALIDO", ator_id=None)

    def test_funcionario_nao_encontrado_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                EscalaService.registrar(99999, _DATA, "MANHA", ator_id=None)

    def test_normaliza_turno_para_maiusculo(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "manha", ator_id=None)
            assert e.turno == "MANHA"


# ---------------------------------------------------------------------------
# remover
# ---------------------------------------------------------------------------

class TestRemover:

    def test_remove_entrada(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "MANHA", ator_id=None)
            EscalaService.remover(f.id, _DATA, ator_id=None)
            assert _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=_DATA
            ).first() is None

    def test_audit_delete(self, app, db):
        with app.app_context():
            f = _func()
            e = EscalaService.registrar(f.id, _DATA, "TARDE", ator_id=None)
            eid = e.id
            EscalaService.remover(f.id, _DATA, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.delete, entity_id=eid, module="escala"
            ).one()
            assert log.previous_state["turno"] == "TARDE"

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
            EscalaService.registrar(f2_id, _DATA, "MANHA", ator_id=None)
            ids = EscalaService.funcionarios_de_folga(_DATA)
        assert f1_id in ids
        assert f2_id not in ids

    def test_data_sem_folgas_retorna_vazio(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, _DATA, "TARDE", ator_id=None)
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
            EscalaService.registrar(f3.id, _DATA, "NOITE", ator_id=None)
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

    def test_linha_tem_todos_os_dias(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "MANHA", ator_id=None)
            cal = EscalaService.calendario_mes(2026, 6)
            linha = next(l for l in cal["linhas"] if l["funcionario"].id == f.id)
        assert len(linha["dias"]) == 30
        assert linha["dias"][1] is not None
        assert linha["dias"][2] is None

    def test_totais_contados_corretamente(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "MANHA", ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 2), "FOLGA", ator_id=None)
            cal = EscalaService.calendario_mes(2026, 6)
        assert cal["totais"]["MANHA"] == 1
        assert cal["totais"]["FOLGA"] == 1


# ---------------------------------------------------------------------------
# registrar_lote
# ---------------------------------------------------------------------------

class TestRegistrarLote:

    def test_cria_multiplas_entradas(self, app, db):
        with app.app_context():
            f1 = _func("F1", "52998224725")
            f2 = _func("F2", "61098798085")
            datas = [date(2026, 6, 1), date(2026, 6, 2)]
            count = EscalaService.registrar_lote([f1.id, f2.id], datas, "TARDE", ator_id=None)
        assert count == 4  # 2 funcs × 2 datas

    def test_upsert_no_lote(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "MANHA", ator_id=None)
            EscalaService.registrar_lote([f.id], [date(2026, 6, 1)], "FOLGA", ator_id=None)
            e = _db.session.query(EscalaEntrada).filter_by(
                funcionario_id=f.id, data=date(2026, 6, 1)
            ).one()
        assert e.turno == "FOLGA"


# ---------------------------------------------------------------------------
# resumo_turno_mes
# ---------------------------------------------------------------------------

class TestResumoTurnoMes:

    def test_conta_por_turno(self, app, db):
        with app.app_context():
            f = _func()
            EscalaService.registrar(f.id, date(2026, 6, 1), "MANHA", ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 2), "MANHA", ator_id=None)
            EscalaService.registrar(f.id, date(2026, 6, 3), "FOLGA", ator_id=None)
            res = EscalaService.resumo_turno_mes(f.id, 2026, 6)
        assert res["MANHA"] == 2
        assert res["FOLGA"] == 1
        assert res.get("TARDE", 0) == 0
