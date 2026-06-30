# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes de cobertura para OrganizacaoService.

Cobre Funcao (criar, atualizar, desativar, listar) e Equipe (idem) e
EquipeMembro (adicionar, remover, atualizar função).
Fixtures: `app` + `db` via conftest.py (SQLite in-memory, esquema recriado por teste).
"""

from __future__ import annotations

import pytest

from app.core.models import AuditLog, AuditAction
from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.organizacao import Equipe, EquipeMembro, Funcao
from app.services.organizacao_service import OrganizacaoService


def _func(nome: str = "Colaborador", cpf: str = "52998224725") -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, ativo=True)
    _db.session.add(f)
    _db.session.flush()
    return f


# ---------------------------------------------------------------------------
# Funcao — CRUD
# ---------------------------------------------------------------------------

class TestCriarFuncao:

    def test_happy_path(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Recepção", ator_id=None)
            assert f.id is not None
            assert f.nome == "Recepção"
            assert f.is_active is True

    def test_audit_log_criado(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Bar", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=f.id, module="funcoes"
            ).one()
            assert log.new_state["nome"] == "Bar"

    def test_nome_vazio_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                OrganizacaoService.criar_funcao("", ator_id=None)

    def test_nome_duplicado_na_area_levanta(self, app, db):
        with app.app_context():
            OrganizacaoService.criar_funcao("Limpeza", area_id=None, ator_id=None)
            with pytest.raises(ValueError, match="Limpeza"):
                OrganizacaoService.criar_funcao("Limpeza", area_id=None, ator_id=None)

    def test_mesmo_nome_areas_distintas_ok(self, app, db):
        with app.app_context():
            f1 = OrganizacaoService.criar_funcao("Garçom", area_id=None, ator_id=None)
            f2 = OrganizacaoService.criar_funcao("Garçom", area_id=1, ator_id=None)
            assert f1.id != f2.id


class TestAtualizarFuncao:

    def test_altera_nome(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Cozinha", ator_id=None)
            f = OrganizacaoService.atualizar_funcao(f.id, "Cozinheiro", ator_id=None)
            assert f.nome == "Cozinheiro"

    def test_audit_update_criado(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Ante", ator_id=None)
            OrganizacaoService.atualizar_funcao(f.id, "Depois", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=f.id, module="funcoes"
            ).one()
            assert log.previous_state["nome"] == "Ante"
            assert log.new_state["nome"] == "Depois"

    def test_nao_encontrada_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                OrganizacaoService.atualizar_funcao(99999, "X", ator_id=None)


class TestDesativarFuncao:

    def test_desativa(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Guarda", ator_id=None)
            f = OrganizacaoService.desativar_funcao(f.id, ator_id=None)
            assert f.is_active is False

    def test_audit_criado(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Vigia", ator_id=None)
            OrganizacaoService.desativar_funcao(f.id, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=f.id, module="funcoes"
            ).one()
            assert log.new_state["is_active"] is False

    def test_ja_inativa_levanta(self, app, db):
        with app.app_context():
            f = OrganizacaoService.criar_funcao("Segurança", ator_id=None)
            OrganizacaoService.desativar_funcao(f.id, ator_id=None)
            with pytest.raises(ValueError, match="já está inativa"):
                OrganizacaoService.desativar_funcao(f.id, ator_id=None)

    def test_nao_encontrada_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                OrganizacaoService.desativar_funcao(99999, ator_id=None)


class TestListarFuncoes:

    def test_retorna_apenas_ativas_por_padrao(self, app, db):
        with app.app_context():
            a = OrganizacaoService.criar_funcao("Ativa", ator_id=None)
            i = OrganizacaoService.criar_funcao("Inativa", ator_id=None)
            a_id, i_id = a.id, i.id
            OrganizacaoService.desativar_funcao(i_id, ator_id=None)
            ids = [f.id for f in OrganizacaoService.listar_funcoes()]
        assert a_id in ids
        assert i_id not in ids

    def test_retorna_todas_quando_apenas_ativas_false(self, app, db):
        with app.app_context():
            a = OrganizacaoService.criar_funcao("F1", ator_id=None)
            i = OrganizacaoService.criar_funcao("F2", ator_id=None)
            OrganizacaoService.desativar_funcao(i.id, ator_id=None)
            resultado = OrganizacaoService.listar_funcoes(apenas_ativas=False)
        ids = [f.id for f in resultado]
        assert a.id in ids and i.id in ids

    def test_ordenado_por_nome(self, app, db):
        with app.app_context():
            OrganizacaoService.criar_funcao("Zelador", ator_id=None)
            OrganizacaoService.criar_funcao("Atendente", ator_id=None)
            resultado = OrganizacaoService.listar_funcoes()
        nomes = [f.nome for f in resultado]
        assert nomes == sorted(nomes)


# ---------------------------------------------------------------------------
# Equipe — CRUD
# ---------------------------------------------------------------------------

class TestCriarEquipe:

    def test_happy_path(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Manhã", ator_id=None)
            assert e.id is not None
            assert e.is_active is True

    def test_audit_log_criado(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Tarde", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=e.id, module="equipes"
            ).one()
            assert log.new_state["nome"] == "Tarde"

    def test_nome_vazio_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                OrganizacaoService.criar_equipe("", ator_id=None)

    def test_nome_duplicado_levanta(self, app, db):
        with app.app_context():
            OrganizacaoService.criar_equipe("Noturno", ator_id=None)
            with pytest.raises(ValueError, match="Noturno"):
                OrganizacaoService.criar_equipe("Noturno", ator_id=None)


class TestDesativarEquipe:

    def test_desativa(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Alpha", ator_id=None)
            e = OrganizacaoService.desativar_equipe(e.id, ator_id=None)
            assert e.is_active is False

    def test_ja_inativa_levanta(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Beta", ator_id=None)
            OrganizacaoService.desativar_equipe(e.id, ator_id=None)
            with pytest.raises(ValueError, match="já está inativa"):
                OrganizacaoService.desativar_equipe(e.id, ator_id=None)

    def test_nao_encontrada_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                OrganizacaoService.desativar_equipe(99999, ator_id=None)


# ---------------------------------------------------------------------------
# EquipeMembro — adicionar, remover, atualizar função
# ---------------------------------------------------------------------------

class TestAdicionarMembro:

    def test_happy_path(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Turno A", ator_id=None)
            f = _func()
            m = OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)
            assert m.id is not None
            assert m.equipe_id == e.id
            assert m.funcionario_id == f.id
            assert m.funcao_id is None

    def test_com_funcao(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Turno B", ator_id=None)
            fn = OrganizacaoService.criar_funcao("Caixa", ator_id=None)
            f = _func()
            m = OrganizacaoService.adicionar_membro(e.id, f.id, funcao_id=fn.id, ator_id=None)
            assert m.funcao_id == fn.id

    def test_audit_log_criado(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Turno C", ator_id=None)
            f = _func()
            m = OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=m.id, module="equipe_membros"
            ).one()
            assert log.new_state["equipe_id"] == e.id

    def test_duplicado_levanta(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Turno D", ator_id=None)
            f = _func()
            OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)
            with pytest.raises(ValueError, match="já é membro"):
                OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)

    def test_equipe_nao_encontrada_levanta(self, app, db):
        with app.app_context():
            f = _func()
            with pytest.raises(ValueError, match="não encontrada"):
                OrganizacaoService.adicionar_membro(99999, f.id, ator_id=None)


class TestRemoverMembro:

    def test_remove(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Remove", ator_id=None)
            f = _func()
            OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)
            OrganizacaoService.remover_membro(e.id, f.id, ator_id=None)
            assert _db.session.query(EquipeMembro).filter_by(
                equipe_id=e.id, funcionario_id=f.id
            ).first() is None

    def test_audit_delete_criado(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Remove Audit", ator_id=None)
            f = _func()
            m = OrganizacaoService.adicionar_membro(e.id, f.id, ator_id=None)
            mid = m.id
            OrganizacaoService.remover_membro(e.id, f.id, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.delete, entity_id=mid, module="equipe_membros"
            ).one()
            assert log.previous_state["equipe_id"] == e.id

    def test_nao_membro_levanta(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Sem membro", ator_id=None)
            f = _func()
            with pytest.raises(ValueError, match="não é membro"):
                OrganizacaoService.remover_membro(e.id, f.id, ator_id=None)


class TestAtualizarFuncaoMembro:

    def test_troca_funcao(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Troca", ator_id=None)
            fn1 = OrganizacaoService.criar_funcao("F1", ator_id=None)
            fn2 = OrganizacaoService.criar_funcao("F2", ator_id=None)
            f = _func()
            OrganizacaoService.adicionar_membro(e.id, f.id, funcao_id=fn1.id, ator_id=None)
            m = OrganizacaoService.atualizar_funcao_membro(e.id, f.id, fn2.id, ator_id=None)
            assert m.funcao_id == fn2.id

    def test_remove_funcao_com_none(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Sem Func", ator_id=None)
            fn = OrganizacaoService.criar_funcao("Aux", ator_id=None)
            f = _func()
            OrganizacaoService.adicionar_membro(e.id, f.id, funcao_id=fn.id, ator_id=None)
            m = OrganizacaoService.atualizar_funcao_membro(e.id, f.id, None, ator_id=None)
            assert m.funcao_id is None

    def test_audit_update_criado(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Audit Func", ator_id=None)
            fn1 = OrganizacaoService.criar_funcao("A", ator_id=None)
            fn2 = OrganizacaoService.criar_funcao("B", ator_id=None)
            f = _func()
            m = OrganizacaoService.adicionar_membro(e.id, f.id, funcao_id=fn1.id, ator_id=None)
            OrganizacaoService.atualizar_funcao_membro(e.id, f.id, fn2.id, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=m.id, module="equipe_membros"
            ).one()
            assert log.previous_state["funcao_id"] == fn1.id
            assert log.new_state["funcao_id"] == fn2.id

    def test_nao_membro_levanta(self, app, db):
        with app.app_context():
            e = OrganizacaoService.criar_equipe("Nop", ator_id=None)
            f = _func()
            with pytest.raises(ValueError, match="não é membro"):
                OrganizacaoService.atualizar_funcao_membro(e.id, f.id, None, ator_id=None)
