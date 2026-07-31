# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes de cobertura para TarefaService (planning 2.10).

Cobre: criar, atualizar, mudar_status, registrar_observacao,
atribuir/remover responsável, listar (filtros) e deletar (soft).
Fixtures: `app` + `db` via conftest.py (SQLite in-memory).
"""

from __future__ import annotations

from datetime import date

import pytest

from app.core.models import Area, AuditAction, AuditLog
from app.extensions import db as _db
from app.models.avisos import Aviso
from app.models.funcionario import Funcionario
from app.models.role import Role
from app.services.organizacao_service import OrganizacaoService
from app.models.tarefa import NivelTarefa, PeriodoTarefa, PrioridadeTarefa, StatusTarefa, Tarefa, TarefaComentario, TarefaSupervisao
from app.services.tarefa_service import TarefaService


def _func(nome: str = "Colaborador", cpf: str = "52998224725") -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, ativo=True)
    _db.session.add(f)
    _db.session.flush()
    return f


def _area(nome: str = "Cozinha") -> Area:
    slug = nome.lower().replace(" ", "-") + "-sup"
    area = Area(name=nome, slug=slug)
    _db.session.add(area)
    _db.session.flush()
    return area


def _func_com_area(nome: str, cpf: str, area: Area) -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, ativo=True, area_id=area.id)
    _db.session.add(f)
    _db.session.flush()
    return f


class TestCriarTarefa:

    def test_happy_path(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Limpar piscina", prioridade="ALTA", ator_id=None)
            assert t.id is not None
            assert t.status == StatusTarefa.ABERTA
            assert t.prioridade == PrioridadeTarefa.ALTA

    def test_audit_create(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Checar bar", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=t.id, module="tarefas"
            ).first()
            assert log is not None
            assert log.new_state["titulo"] == "Checar bar"

    def test_titulo_vazio_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                TarefaService.criar("", ator_id=None)

    def test_prioridade_invalida_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="prioridade"):
                TarefaService.criar("X", prioridade="MEGA", ator_id=None)

    def test_responsaveis_iniciais_notificados(self, app, db):
        with app.app_context():
            f = _func("Ana Silva")
            t = TarefaService.criar("Arrumar deck", responsaveis_ids=[f.id], ator_id=None)
            assert len(t.responsaveis) == 1
            avisos = _db.session.query(Aviso).filter_by(
                destinatario_id=f.id, referencia_tipo="tarefa", referencia_id=t.id
            ).all()
            assert len(avisos) == 1
            assert "Arrumar deck" in avisos[0].mensagem

    def test_periodo_checklist(self, app, db):
        with app.app_context():
            t = TarefaService.criar(
                "Checklist da semana", periodo_tipo="SEMANA",
                periodo_referencia=date(2026, 7, 6), ator_id=None,
            )
            assert t.periodo_tipo.value == "SEMANA"
            assert t.periodo_referencia == date(2026, 7, 6)


class TestMudarStatus:

    def test_transicao(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.mudar_status(t.id, "EM_ANDAMENTO", ator_id=None)
            assert _db.session.get(Tarefa, t.id).status == StatusTarefa.EM_ANDAMENTO

    def test_mesmo_status_levanta(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError, match="já está"):
                TarefaService.mudar_status(t.id, "ABERTA", ator_id=None)

    def test_status_invalido_levanta(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError, match="status"):
                TarefaService.mudar_status(t.id, "FEITA", ator_id=None)

    def test_concluir_notifica_criador(self, app, db):
        with app.app_context():
            criador = _func("Criador", "52998224725")
            outro = _func("Executor", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=criador.id)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=outro.id)
            avisos = _db.session.query(Aviso).filter_by(destinatario_id=criador.id).all()
            assert any("concluída" in a.mensagem for a in avisos)

    def test_concluir_pelo_proprio_criador_nao_notifica(self, app, db):
        with app.app_context():
            criador = _func("Criador")
            t = TarefaService.criar("Tarefa", ator_id=criador.id)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=criador.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=criador.id).count() == 0

    def test_audit_update(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=t.id, module="tarefas"
            ).first()
            assert log.previous_state["status"] != log.new_state["status"]


class TestObservacaoCoordenacao:

    def test_acumula_com_data(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.registrar_observacao(t.id, "Primeira nota", ator_id=None)
            TarefaService.registrar_observacao(t.id, "Segunda nota", ator_id=None)
            obs = _db.session.get(Tarefa, t.id).observacoes_coordenacao
            assert "Primeira nota" in obs
            assert "Segunda nota" in obs
            assert obs.count("[") == 2  # duas linhas com carimbo de data

    def test_vazia_levanta(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError):
                TarefaService.registrar_observacao(t.id, "  ", ator_id=None)


class TestResponsaveis:

    def test_atribuir_e_notificar(self, app, db):
        with app.app_context():
            f = _func("Bruno Costa")
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.atribuir_responsavel(t.id, f.id, ator_id=None)
            assert len(_db.session.get(Tarefa, t.id).responsaveis) == 1
            assert _db.session.query(Aviso).filter_by(destinatario_id=f.id).count() == 1

    def test_duplicado_levanta(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Tarefa", responsaveis_ids=[f.id], ator_id=None)
            with pytest.raises(ValueError, match="já é responsável"):
                TarefaService.atribuir_responsavel(t.id, f.id, ator_id=None)

    def test_inativo_levanta(self, app, db):
        with app.app_context():
            f = _func()
            f.ativo = False
            _db.session.flush()
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError, match="não encontrado ou inativo"):
                TarefaService.atribuir_responsavel(t.id, f.id, ator_id=None)

    def test_remover(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Tarefa", responsaveis_ids=[f.id], ator_id=None)
            TarefaService.remover_responsavel(t.id, f.id, ator_id=None)
            assert len(_db.session.get(Tarefa, t.id).responsaveis) == 0

    def test_remover_nao_vinculado_levanta(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError, match="não é responsável"):
                TarefaService.remover_responsavel(t.id, f.id, ator_id=None)


class TestListarDeletar:

    def test_listar_oculta_encerradas_por_padrao(self, app, db):
        with app.app_context():
            t1 = TarefaService.criar("Aberta", ator_id=None)
            t2 = TarefaService.criar("Feita", ator_id=None)
            TarefaService.mudar_status(t2.id, "CONCLUIDA", ator_id=None)
            ids = [t.id for t in TarefaService.listar()]
            assert t1.id in ids
            assert t2.id not in ids

    def test_listar_por_status_explicito(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Feita", ator_id=None)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=None)
            concluidas = TarefaService.listar(status="CONCLUIDA")
            assert [x.id for x in concluidas] == [t.id]

    def test_ordena_por_prioridade(self, app, db):
        with app.app_context():
            baixa = TarefaService.criar("Baixa", prioridade="BAIXA", ator_id=None)
            urgente = TarefaService.criar("Urgente", prioridade="URGENTE", ator_id=None)
            resultado = TarefaService.listar()
            assert resultado[0].id == urgente.id

    def test_filtro_responsavel(self, app, db):
        with app.app_context():
            f = _func()
            com = TarefaService.criar("Com resp", responsaveis_ids=[f.id], ator_id=None)
            TarefaService.criar("Sem resp", ator_id=None)
            resultado = TarefaService.listar(responsavel_id=f.id)
            assert [t.id for t in resultado] == [com.id]

    def test_deletar_soft(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.deletar(t.id, ator_id=None)
            assert _db.session.get(Tarefa, t.id).deleted_at is not None
            assert TarefaService.listar() == []

    def test_deletar_inexistente_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.deletar(99999, ator_id=None)

    def test_operar_em_deletada_levanta(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            TarefaService.deletar(t.id, ator_id=None)
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=None)


# ---------------------------------------------------------------------------
# 2.10a — Isolamento de visibilidade (escopo por visor)
# ---------------------------------------------------------------------------

class TestIsolamentoVisibilidade:

    def _cenario(self):
        """Duas equipes com um membro cada + tarefa em cada equipe."""
        from app.services.organizacao_service import OrganizacaoService
        membro_a = _func("Membro A", "52998224725")
        membro_b = _func("Membro B", "11144477735")
        eq_a = OrganizacaoService.criar_equipe("Equipe A", ator_id=None)
        eq_b = OrganizacaoService.criar_equipe("Equipe B", ator_id=None)
        OrganizacaoService.adicionar_membro(eq_a.id, membro_a.id, ator_id=None)
        OrganizacaoService.adicionar_membro(eq_b.id, membro_b.id, ator_id=None)
        t_a = TarefaService.criar("Tarefa da A", equipe_id=eq_a.id, ator_id=None)
        t_b = TarefaService.criar("Tarefa da B", equipe_id=eq_b.id, ator_id=None)
        return membro_a, membro_b, t_a, t_b

    def test_membro_ve_tarefa_da_propria_equipe(self, app, db):
        with app.app_context():
            membro_a, _, t_a, _ = self._cenario()
            ids = [t.id for t in TarefaService.listar(visor_id=membro_a.id)]
            assert t_a.id in ids

    def test_membro_nao_ve_tarefa_de_outra_equipe(self, app, db):
        with app.app_context():
            membro_a, _, _, t_b = self._cenario()
            ids = [t.id for t in TarefaService.listar(visor_id=membro_a.id)]
            assert t_b.id not in ids

    def test_responsavel_ve_mesmo_sem_ser_membro(self, app, db):
        with app.app_context():
            membro_a, _, _, t_b = self._cenario()
            TarefaService.atribuir_responsavel(t_b.id, membro_a.id, ator_id=None)
            ids = [t.id for t in TarefaService.listar(visor_id=membro_a.id)]
            assert t_b.id in ids

    def test_criador_ve_tarefa_solta(self, app, db):
        with app.app_context():
            membro_a, membro_b, _, _ = self._cenario()
            solta = TarefaService.criar("Solta minha", ator_id=membro_a.id)
            ids_a = [t.id for t in TarefaService.listar(visor_id=membro_a.id)]
            ids_b = [t.id for t in TarefaService.listar(visor_id=membro_b.id)]
            assert solta.id in ids_a
            assert solta.id not in ids_b

    def test_visor_none_ve_tudo(self, app, db):
        with app.app_context():
            _, _, t_a, t_b = self._cenario()
            ids = [t.id for t in TarefaService.listar(visor_id=None)]
            assert t_a.id in ids and t_b.id in ids

    def test_visivel_para_membro(self, app, db):
        with app.app_context():
            membro_a, membro_b, t_a, t_b = self._cenario()
            assert TarefaService.visivel_para(t_a.id, membro_a.id) is True
            assert TarefaService.visivel_para(t_b.id, membro_a.id) is False

    def test_visivel_para_criador_e_responsavel(self, app, db):
        with app.app_context():
            membro_a, membro_b, _, t_b = self._cenario()
            solta = TarefaService.criar("Solta", ator_id=membro_a.id)
            assert TarefaService.visivel_para(solta.id, membro_a.id) is True
            assert TarefaService.visivel_para(solta.id, membro_b.id) is False
            TarefaService.atribuir_responsavel(solta.id, membro_b.id, ator_id=None)
            assert TarefaService.visivel_para(solta.id, membro_b.id) is True

    def test_visivel_para_deletada_false(self, app, db):
        with app.app_context():
            membro_a, _, t_a, _ = self._cenario()
            TarefaService.deletar(t_a.id, ator_id=None)
            assert TarefaService.visivel_para(t_a.id, membro_a.id) is False


# ---------------------------------------------------------------------------
# 2.10b — Comentários + @menções
# ---------------------------------------------------------------------------

class TestComentarios:

    def test_comentar_happy_path(self, app, db):
        from app.models.tarefa import TarefaComentario
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "Primeiro comentário", autor_id=autor.id)
            assert c.id is not None
            assert _db.session.get(TarefaComentario, c.id).texto == "Primeiro comentário"

    def test_comentar_audita(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "Nota", autor_id=autor.id)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=t.id, module="tarefas"
            ).order_by(AuditLog.id.desc()).first()
            assert log.new_state["comentario_id"] == c.id

    def test_comentar_vazio_levanta(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            with pytest.raises(ValueError):
                TarefaService.comentar(t.id, "   ", autor_id=autor.id)

    def test_comentar_tarefa_inexistente_levanta(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.comentar(99999, "Oi", autor_id=autor.id)

    def test_mencao_notifica_mencionado(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            jose = _func("José Carlos", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "Confere isso @jose por favor", autor_id=autor.id)
            c = _db.session.query(TarefaComentario).order_by(
                TarefaComentario.id.desc()
            ).first()
            avisos = _db.session.query(Aviso).filter_by(
                destinatario_id=jose.id,
                referencia_tipo="tarefa_comentario",
                referencia_id=c.id,
            ).all()
            assert len(avisos) == 1
            assert "mencionou você" in avisos[0].mensagem

    def test_mencao_por_sobrenome_e_acento_insensivel(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            ana = _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "Falar com @goncalves hoje", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=ana.id).count() == 1

    def test_automencao_nao_notifica(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "Anotado por @autor mesmo", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=autor.id).count() == 0

    def test_mencao_inexistente_ignorada(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "Oi @ninguemconhecido", autor_id=autor.id)
            assert c.id is not None
            assert _db.session.query(Aviso).count() == 0

    def test_mencionado_inativo_nao_notifica(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            ex = _func("Pedro Silva", "11144477735")
            ex.ativo = False
            _db.session.flush()
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "cadê o @pedro?", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=ex.id).count() == 0

    def test_autor_deleta_proprio_comentario(self, app, db):
        from app.models.tarefa import TarefaComentario
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "vou apagar", autor_id=autor.id)
            TarefaService.deletar_comentario(c.id, ator_id=autor.id)
            assert _db.session.get(TarefaComentario, c.id).deleted_at is not None

    def test_terceiro_sem_moderacao_levanta(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            outro = _func("Outro Cara", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "meu comentário", autor_id=autor.id)
            with pytest.raises(ValueError, match="Sem permissão"):
                TarefaService.deletar_comentario(c.id, ator_id=outro.id)

    def test_terceiro_com_moderacao_deleta(self, app, db):
        from app.models.tarefa import TarefaComentario
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            mod = _func("Moderador", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "impróprio", autor_id=autor.id)
            TarefaService.deletar_comentario(c.id, ator_id=mod.id, pode_moderar=True)
            assert _db.session.get(TarefaComentario, c.id).deleted_at is not None

    def test_deletar_duas_vezes_levanta(self, app, db):
        with app.app_context():
            autor = _func("Autor Um")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "x", autor_id=autor.id)
            TarefaService.deletar_comentario(c.id, ator_id=autor.id)
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.deletar_comentario(c.id, ator_id=autor.id)


# ---------------------------------------------------------------------------
# Threads de comentários (estilo Reddit) + Checklist (2.10c)
# ---------------------------------------------------------------------------

class TestThreadsComentarios:

    def _base(self):
        autor = _func("Autor Um", "52998224725")
        outro = _func("Outro Autor", "11144477735")
        t = TarefaService.criar("Tarefa", ator_id=autor.id)
        return autor, outro, t

    def test_resposta_vinculada_ao_pai(self, app, db):
        with app.app_context():
            autor, outro, t = self._base()
            raiz = TarefaService.comentar(t.id, "comentário raiz", autor_id=autor.id)
            resp = TarefaService.comentar(t.id, "uma resposta", autor_id=outro.id, parent_id=raiz.id)
            assert resp.parent_id == raiz.id

    def test_resposta_notifica_autor_do_pai(self, app, db):
        with app.app_context():
            autor, outro, t = self._base()
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            TarefaService.comentar(t.id, "resposta", autor_id=outro.id, parent_id=raiz.id)
            avisos = _db.session.query(Aviso).filter_by(destinatario_id=autor.id).all()
            assert any("respondeu seu comentário" in a.mensagem for a in avisos)

    def test_responder_a_si_mesmo_nao_notifica(self, app, db):
        with app.app_context():
            autor, _, t = self._base()
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            TarefaService.comentar(t.id, "auto-resposta", autor_id=autor.id, parent_id=raiz.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=autor.id).count() == 0

    def test_mencao_ao_pai_nao_duplica_aviso(self, app, db):
        with app.app_context():
            autor, outro, t = self._base()
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            TarefaService.comentar(t.id, "respondendo @autor aqui", autor_id=outro.id, parent_id=raiz.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=autor.id).count() == 1

    def test_pai_de_outra_tarefa_levanta(self, app, db):
        with app.app_context():
            autor, _, t = self._base()
            t2 = TarefaService.criar("Outra tarefa", ator_id=autor.id)
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            with pytest.raises(ValueError, match="outra tarefa"):
                TarefaService.comentar(t2.id, "x", autor_id=autor.id, parent_id=raiz.id)

    def test_pai_deletado_levanta(self, app, db):
        with app.app_context():
            autor, _, t = self._base()
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            TarefaService.deletar_comentario(raiz.id, ator_id=autor.id)
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.comentar(t.id, "x", autor_id=autor.id, parent_id=raiz.id)

    def test_arvore_ramificada(self, app, db):
        with app.app_context():
            autor, outro, t = self._base()
            r1 = TarefaService.comentar(t.id, "raiz 1", autor_id=autor.id)
            TarefaService.comentar(t.id, "raiz 2", autor_id=autor.id)
            f1 = TarefaService.comentar(t.id, "filho de r1", autor_id=outro.id, parent_id=r1.id)
            TarefaService.comentar(t.id, "neto", autor_id=autor.id, parent_id=f1.id)
            arvore = TarefaService.arvore_comentarios(t.id)
            assert len(arvore) == 2
            assert len(arvore[0]["respostas"]) == 1
            assert len(arvore[0]["respostas"][0]["respostas"]) == 1

    def test_poda_pai_removido_com_filho_vira_placeholder(self, app, db):
        with app.app_context():
            autor, outro, t = self._base()
            raiz = TarefaService.comentar(t.id, "vou sumir", autor_id=autor.id)
            TarefaService.comentar(t.id, "filho vivo", autor_id=outro.id, parent_id=raiz.id)
            TarefaService.deletar_comentario(raiz.id, ator_id=autor.id)
            arvore = TarefaService.arvore_comentarios(t.id)
            assert len(arvore) == 1
            assert arvore[0]["removido"] is True
            assert len(arvore[0]["respostas"]) == 1

    def test_poda_folha_removida_some(self, app, db):
        with app.app_context():
            autor, _, t = self._base()
            raiz = TarefaService.comentar(t.id, "raiz", autor_id=autor.id)
            folha = TarefaService.comentar(t.id, "folha", autor_id=autor.id, parent_id=raiz.id)
            TarefaService.deletar_comentario(folha.id, ator_id=autor.id)
            arvore = TarefaService.arvore_comentarios(t.id)
            assert len(arvore) == 1
            assert arvore[0]["respostas"] == []


class TestChecklist:

    def test_adicionar_e_ordem(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            i1 = TarefaService.adicionar_item_checklist(t.id, "Primeiro", ator_id=None)
            i2 = TarefaService.adicionar_item_checklist(t.id, "Segundo", ator_id=None)
            assert i1.ordem < i2.ordem
            assert [i.descricao for i in _db.session.get(Tarefa, t.id).checklist_itens] == ["Primeiro", "Segundo"]

    def test_adicionar_audita(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            i = TarefaService.adicionar_item_checklist(t.id, "Item", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=t.id, module="tarefas"
            ).order_by(AuditLog.id.desc()).first()
            assert log.new_state["checklist_item_id"] == i.id

    def test_descricao_vazia_levanta(self, app, db):
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            with pytest.raises(ValueError):
                TarefaService.adicionar_item_checklist(t.id, "  ", ator_id=None)

    def test_tarefa_inexistente_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.adicionar_item_checklist(99999, "Item", ator_id=None)

    def test_alternar_marca_e_desmarca(self, app, db):
        from app.models.tarefa import TarefaChecklistItem
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            i = TarefaService.adicionar_item_checklist(t.id, "Item", ator_id=None)
            TarefaService.alternar_item_checklist(i.id, ator_id=None)
            assert _db.session.get(TarefaChecklistItem, i.id).concluido is True
            TarefaService.alternar_item_checklist(i.id, ator_id=None)
            assert _db.session.get(TarefaChecklistItem, i.id).concluido is False

    def test_alternar_inexistente_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.alternar_item_checklist(99999, ator_id=None)

    def test_remover_com_audit_do_conteudo(self, app, db):
        from app.models.tarefa import TarefaChecklistItem
        with app.app_context():
            t = TarefaService.criar("Tarefa", ator_id=None)
            i = TarefaService.adicionar_item_checklist(t.id, "Vai sumir", ator_id=None)
            iid = i.id
            TarefaService.remover_item_checklist(iid, ator_id=None)
            assert _db.session.get(TarefaChecklistItem, iid) is None
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, entity_id=t.id, module="tarefas"
            ).order_by(AuditLog.id.desc()).first()
            assert log.previous_state["descricao"] == "Vai sumir"


# ---------------------------------------------------------------------------
# 2.10f — BUG: marcar pessoas e tarefas nas threads
# ---------------------------------------------------------------------------

class TestMencoesNomeComposto:
    """Antes, `@([A-Za-zÀ-ÖØ-öø-ÿ]+)` casava só uma palavra: nome composto virava no-op."""

    def test_nome_composto_e_reconhecido(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            ana = _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "@Ana Gonçalves pode ver isso?", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=ana.id).count() == 1

    def test_segunda_palavra_nao_e_engolida_quando_nao_casa(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            ana = _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            # "@Ana falou" → casa só "Ana"; "falou" continua texto comum
            TarefaService.comentar(t.id, "@Ana falou que sim", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=ana.id).count() == 1

            segmentos = TarefaService.segmentos_mencoes("@Ana falou que sim")
            assert segmentos[0]["tipo"] == "funcionario"
            assert segmentos[0]["texto"] == "@Ana"
            assert segmentos[1]["texto"] == " falou que sim"

    def test_nome_com_hifen_e_reconhecido(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            jm = _func("Jean-Pierre Souza", "11144477735")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "obrigado @Jean-Pierre", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=jm.id).count() == 1


class TestReferenciaDeTarefa:

    def test_referencia_notifica_responsavel_da_tarefa_citada(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            dono = _func("Dono Da Outra", "11144477735")
            citada = TarefaService.criar("Trocar bomba", ator_id=dono.id,
                                         responsaveis_ids=[dono.id])
            atual = TarefaService.criar("Manutenção geral", ator_id=autor.id)

            TarefaService.comentar(atual.id, f"depende da #{citada.id}", autor_id=autor.id)

            avisos = _db.session.query(Aviso).filter_by(destinatario_id=dono.id).all()
            citacoes = [a for a in avisos if "citou a tarefa" in (a.mensagem or "")]
            assert len(citacoes) == 1
            # o aviso aponta para a tarefa CITADA — é o contexto dela que mudou
            assert citacoes[0].referencia_id == citada.id

    def test_autorreferencia_nao_notifica(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Tarefa", ator_id=autor.id, responsaveis_ids=[autor.id])
            TarefaService.comentar(t.id, f"isto aqui é a #{t.id}", autor_id=autor.id)
            citacoes = [
                a for a in _db.session.query(Aviso).all()
                if "citou a tarefa" in (a.mensagem or "")
            ]
            assert citacoes == []

    def test_referencia_inexistente_e_ignorada(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Tarefa", ator_id=autor.id)
            TarefaService.comentar(t.id, "veja a #99999", autor_id=autor.id)
            assert TarefaService.segmentos_mencoes("veja a #99999") == [
                {"tipo": "texto", "texto": "veja a #99999"}
            ]

    def test_tarefa_deletada_nao_vira_link(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            morta = TarefaService.criar("Some", ator_id=autor.id)
            TarefaService.deletar(morta.id, ator_id=autor.id)
            segmentos = TarefaService.segmentos_mencoes(f"olha a #{morta.id}")
            assert all(s["tipo"] == "texto" for s in segmentos)


class TestSegmentosMencoes:
    """Fatiamento usado pela renderização — o destaque tem de bater com o aviso."""

    def test_texto_sem_mencao_vira_um_segmento(self, app, db):
        with app.app_context():
            assert TarefaService.segmentos_mencoes("nada aqui") == [
                {"tipo": "texto", "texto": "nada aqui"}
            ]

    def test_texto_vazio_nao_gera_segmento(self, app, db):
        with app.app_context():
            assert TarefaService.segmentos_mencoes("") == []

    def test_reconstroi_o_texto_original(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            texto = f"@Ana Gonçalves veja a #{t.id} por favor"
            segmentos = TarefaService.segmentos_mencoes(texto)
            assert "".join(s["texto"] for s in segmentos) == texto

    def test_marcacao_html_no_texto_permanece_como_texto(self, app, db):
        # O service nunca devolve HTML — quem escapa é o Jinja, por segmento.
        with app.app_context():
            texto = "<script>alert(1)</script> e @ninguem"
            segmentos = TarefaService.segmentos_mencoes(texto)
            assert all(s["tipo"] == "texto" for s in segmentos)
            assert "".join(s["texto"] for s in segmentos) == texto

    def test_arvore_traz_segmentos(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            TarefaService.comentar(t.id, "oi @Ana", autor_id=autor.id)
            arvore = TarefaService.arvore_comentarios(t.id)
            tipos = [s["tipo"] for s in arvore[0]["segmentos"]]
            assert "funcionario" in tipos


class TestMencoesNaoFazemNMaisUm:
    """Guarda de regressão: o índice de nomes é montado UMA vez por thread."""

    def test_custo_em_queries_nao_cresce_com_o_numero_de_comentarios(self, app, db):
        from sqlalchemy import event

        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            for i in range(12):
                TarefaService.comentar(t.id, f"@Ana veja o item {i}", autor_id=autor.id)

            contador = []

            def before(conn, cursor, stmt, params, ctx, many):
                contador.append(1)

            event.listen(_db.engine, "before_cursor_execute", before)
            try:
                arvore = TarefaService.arvore_comentarios(t.id)
            finally:
                event.remove(_db.engine, "before_cursor_execute", before)

            assert len(arvore) == 12
            # 1 query de comentários + 1 do índice de nomes (+ folga p/ lazy loads)
            assert len(contador) <= 5, f"N+1 de volta: {len(contador)} queries"


class TestNomeLongoComParticulas:
    """Nome real brasileiro tem partículas — o picker insere o nome inteiro,
    então o render precisa destacar o nome inteiro (achado em staging)."""

    def test_nome_de_quatro_palavras_casa_inteiro(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            alice = _func("Alice Rodrigues de Araujo", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            texto = "@Alice Rodrigues de Araujo pode ver isso?"
            TarefaService.comentar(t.id, texto, autor_id=autor.id)

            assert _db.session.query(Aviso).filter_by(destinatario_id=alice.id).count() == 1
            segmentos = TarefaService.segmentos_mencoes(texto)
            assert segmentos[0]["texto"] == "@Alice Rodrigues de Araujo"
            assert segmentos[1]["texto"] == " pode ver isso?"

    def test_primeiro_nome_sozinho_nao_engole_a_frase(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            _func("Alice Rodrigues de Araujo", "11144477735")
            with app.app_context():
                pass
            segmentos = TarefaService.segmentos_mencoes("@Alice falou que sim")
            assert segmentos[0]["texto"] == "@Alice"
            assert segmentos[1]["texto"] == " falou que sim"

    def test_prefixo_parcial_do_nome_cai_para_primeiro_nome(self, app, db):
        # "@Alice Rodrigues" não é o nome completo; casa pelo primeiro nome.
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            alice = _func("Alice Rodrigues de Araujo", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            TarefaService.comentar(t.id, "@Alice Rodrigues confere", autor_id=autor.id)
            assert _db.session.query(Aviso).filter_by(destinatario_id=alice.id).count() == 1


class TestMencaoDeItemDeChecklist:
    """`#i<id>` aponta para um subitem específico, não só para a tarefa."""

    def test_item_vira_mencao_com_a_tarefa_dona(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Obra", ator_id=autor.id)
            item = TarefaService.adicionar_item_checklist(t.id, "Trocar o filtro", ator_id=autor.id)

            segmentos = TarefaService.segmentos_mencoes(f"falta o #i{item.id}")
            alvo = [s for s in segmentos if s["tipo"] == "item"]
            assert len(alvo) == 1
            assert alvo[0]["alvo_id"] == item.id
            assert alvo[0]["tarefa_id"] == t.id      # o link precisa da tarefa dona

    def test_item_inexistente_e_ignorado(self, app, db):
        with app.app_context():
            assert TarefaService.segmentos_mencoes("veja o #i99999") == [
                {"tipo": "texto", "texto": "veja o #i99999"}
            ]

    def test_nao_colide_com_mencao_de_tarefa(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Obra", ator_id=autor.id)
            item = TarefaService.adicionar_item_checklist(t.id, "Item", ator_id=autor.id)

            segmentos = TarefaService.segmentos_mencoes(f"#{t.id} e #i{item.id}")
            tipos = [s["tipo"] for s in segmentos if s["tipo"] != "texto"]
            assert tipos == ["tarefa", "item"]


class TestAvisoApontaParaOComentario:
    """O aviso precisa levar ao trecho da conversa, não só à tarefa."""

    def test_mencao_referencia_o_comentario(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            ana = _func("Ana Gonçalves", "11144477735")
            t = TarefaService.criar("T", ator_id=autor.id)
            c = TarefaService.comentar(t.id, "oi @Ana", autor_id=autor.id)

            aviso = _db.session.query(Aviso).filter_by(destinatario_id=ana.id).one()
            assert aviso.referencia_tipo == "tarefa_comentario"
            assert aviso.referencia_id == c.id

    def test_resposta_referencia_a_resposta(self, app, db):
        with app.app_context():
            a = _func("Autor Um", "52998224725")
            b = _func("Outro Dois", "11144477735")
            t = TarefaService.criar("T", ator_id=a.id)
            pai = TarefaService.comentar(t.id, "pergunta", autor_id=a.id)
            resp = TarefaService.comentar(t.id, "resposta", autor_id=b.id, parent_id=pai.id)

            aviso = _db.session.query(Aviso).filter_by(destinatario_id=a.id).one()
            assert aviso.referencia_tipo == "tarefa_comentario"
            assert aviso.referencia_id == resp.id     # a resposta, não o pai

    def test_citacao_de_tarefa_continua_referenciando_a_tarefa(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            dono = _func("Dono Da Outra", "11144477735")
            citada = TarefaService.criar("Outra", ator_id=dono.id, responsaveis_ids=[dono.id])
            atual = TarefaService.criar("Atual", ator_id=autor.id)
            TarefaService.comentar(atual.id, f"ver #{citada.id}", autor_id=autor.id)

            aviso = _db.session.query(Aviso).filter_by(destinatario_id=dono.id).one()
            assert aviso.referencia_tipo == "tarefa"
            assert aviso.referencia_id == citada.id


class TestNomeDoAlvoNaMencao:
    """`#12` não informa nada na conversa — o nome é que informa."""

    def test_tarefa_traz_o_titulo(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            citada = TarefaService.criar("Contagem de estoque", ator_id=autor.id)
            seg = [s for s in TarefaService.segmentos_mencoes(f"ver #{citada.id}")
                   if s["tipo"] == "tarefa"][0]
            assert seg["nome"] == "Contagem de estoque"
            assert seg["texto"] == f"#{citada.id}"   # token cru preservado

    def test_item_traz_a_descricao(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Obra", ator_id=autor.id)
            item = TarefaService.adicionar_item_checklist(t.id, "Trocar o filtro", ator_id=autor.id)
            seg = [s for s in TarefaService.segmentos_mencoes(f"ver #i{item.id}")
                   if s["tipo"] == "item"][0]
            assert seg["nome"] == "Trocar o filtro"

    def test_visor_sem_acesso_nao_recebe_o_titulo(self, app, db):
        # Escopo do 2.10a: citar tarefa de outra equipe não pode vazar o título.
        with app.app_context():
            from app.services.organizacao_service import OrganizacaoService

            autor = _func("Autor Um", "52998224725")
            forasteiro = _func("De Fora", "11144477735")
            eq = OrganizacaoService.criar_equipe("Equipe Fechada", ator_id=None)
            OrganizacaoService.adicionar_membro(eq.id, autor.id, ator_id=None)

            secreta = TarefaService.criar("Segredo da equipe", equipe_id=eq.id, ator_id=autor.id)
            publica = TarefaService.criar("Conversa", ator_id=autor.id)
            TarefaService.comentar(publica.id, f"ver #{secreta.id}", autor_id=autor.id)

            # quem enxerga tudo vê o título
            arvore = TarefaService.arvore_comentarios(publica.id, visor_id=None)
            seg = [s for s in arvore[0]["segmentos"] if s["tipo"] == "tarefa"][0]
            assert seg["nome"] == "Segredo da equipe"

            # o forasteiro recebe o token, sem o título
            arvore = TarefaService.arvore_comentarios(publica.id, visor_id=forasteiro.id)
            seg = [s for s in arvore[0]["segmentos"] if s["tipo"] == "tarefa"][0]
            assert seg["nome"] is None
            assert seg["texto"] == f"#{secreta.id}"


# ---------------------------------------------------------------------------
# 2.13a — eixo temporal (dia / semana / mês)
# ---------------------------------------------------------------------------

class TestJanelaPeriodo:

    def test_semana_vai_de_segunda_a_domingo(self, app, db):
        with app.app_context():
            # 2026-07-29 é uma quarta-feira
            ini, fim, rot = TarefaService.janela_periodo("SEMANA", date(2026, 7, 29))
            assert ini == date(2026, 7, 27)   # segunda
            assert fim == date(2026, 8, 2)    # domingo
            assert "27/07" in rot and "02/08" in rot

    def test_mes_cobre_o_mes_inteiro(self, app, db):
        with app.app_context():
            ini, fim, rot = TarefaService.janela_periodo("MES", date(2026, 2, 15))
            assert ini == date(2026, 2, 1)
            assert fim == date(2026, 2, 28)
            assert rot == "Fevereiro de 2026"

    def test_dia_e_janela_de_um_dia(self, app, db):
        with app.app_context():
            ini, fim, _ = TarefaService.janela_periodo("DIA", date(2026, 7, 29))
            assert ini == fim == date(2026, 7, 29)

    def test_tipo_desconhecido_cai_em_dia(self, app, db):
        with app.app_context():
            ini, fim, _ = TarefaService.janela_periodo("XPTO", date(2026, 7, 29))
            assert ini == fim == date(2026, 7, 29)


class TestPeriodoAdjacente:

    def test_navega_semanas(self, app, db):
        with app.app_context():
            assert TarefaService.periodo_adjacente("SEMANA", date(2026, 7, 29), -1) == date(2026, 7, 22)
            assert TarefaService.periodo_adjacente("SEMANA", date(2026, 7, 29), +1) == date(2026, 8, 5)

    def test_navega_meses_sem_estourar_em_dia_31(self, app, db):
        # 31/jan +1 não pode virar 31/fev
        with app.app_context():
            assert TarefaService.periodo_adjacente("MES", date(2026, 1, 31), +1) == date(2026, 2, 1)
            assert TarefaService.periodo_adjacente("MES", date(2026, 3, 31), -1) == date(2026, 2, 1)


class TestFiltroPorJanela:
    """A união periodo_referencia OU prazo é o ponto do 2.13a."""

    def test_pega_por_periodo_referencia(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Da semana", ator_id=autor.id,
                                    periodo_tipo="SEMANA",
                                    periodo_referencia=date(2026, 7, 27))
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert [x.id for x in achadas] == [t.id]

    def test_pega_por_prazo_mesmo_sem_periodicidade(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Vence na semana", ator_id=autor.id,
                                    prazo=date(2026, 7, 30))
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert [x.id for x in achadas] == [t.id]

    def test_ignora_o_que_esta_fora_da_janela_mas_tem_data(self, app, db):
        """Só quem TEM data e ela cai fora da janela é excluído — não quem não tem data nenhuma."""
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            TarefaService.criar("Semana passada", ator_id=autor.id,
                                periodo_tipo="SEMANA",
                                periodo_referencia=date(2026, 7, 20))
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert achadas == []

    def test_terceiro_ramo_tarefa_sem_periodo_e_sem_prazo_sempre_aparece(self, app, db):
        """2.14g: sem este ramo, a tarefa não cai em nenhuma janela e some do
        quadro ao aplicar qualquer recorte de período — sem ter pra onde ir."""
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Sem data nenhuma", ator_id=autor.id)
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert [x.id for x in achadas] == [t.id]

    def test_terceiro_ramo_aparece_em_qualquer_janela_navegada(self, app, db):
        """Sem data não pertence a UMA semana — aparece ao navegar por qualquer uma,
        até ser concluída/cancelada. É o comportamento decidido (não é bug novo)."""
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Sem data nenhuma", ator_id=autor.id)
            for ini, fim in [
                (date(2026, 7, 27), date(2026, 8, 2)),
                (date(2026, 8, 3), date(2026, 8, 9)),
                (date(2025, 1, 1), date(2025, 1, 31)),
            ]:
                achadas = TarefaService.listar(janela_inicio=ini, janela_fim=fim)
                assert [x.id for x in achadas] == [t.id]

    def test_terceiro_ramo_nao_reaparece_apos_concluida(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Sem data nenhuma", ator_id=autor.id)
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=autor.id)
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert achadas == [], "incluir_encerradas continua False por padrão — regra inalterada"

    def test_janela_mistura_os_tres_ramos(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            por_periodo = TarefaService.criar("Da semana", ator_id=autor.id,
                                              periodo_tipo="SEMANA",
                                              periodo_referencia=date(2026, 7, 27))
            por_prazo = TarefaService.criar("Vence na semana", ator_id=autor.id,
                                            prazo=date(2026, 7, 30))
            sem_data = TarefaService.criar("Solta", ator_id=autor.id)
            TarefaService.criar("Semana passada, fora", ator_id=autor.id,
                                periodo_tipo="SEMANA", periodo_referencia=date(2026, 7, 20))
            achadas = TarefaService.listar(
                janela_inicio=date(2026, 7, 27), janela_fim=date(2026, 8, 2))
            assert {x.id for x in achadas} == {por_periodo.id, por_prazo.id, sem_data.id}

    def test_sem_janela_traz_tudo(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            TarefaService.criar("Sem data", ator_id=autor.id)
            TarefaService.criar("Com prazo", ator_id=autor.id, prazo=date(2026, 1, 1))
            assert len(TarefaService.listar()) == 2

    def test_mes_aceito_como_periodicidade(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Do mês", ator_id=autor.id,
                                    periodo_tipo="MES",
                                    periodo_referencia=date(2026, 7, 1))
            assert t.periodo_tipo == PeriodoTarefa.MES


# ---------------------------------------------------------------------------
# 2.13c — árvore de supervisão pessoa-a-pessoa (exclusiva de Tarefas)
# ---------------------------------------------------------------------------

class TestDefinirSupervisor:

    def _promover(self, f, nivel):
        TarefaService.definir_nivel(f.id, nivel, ator_id=None)

    def test_happy_path(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            self._promover(chefe, "SUPERVISOR")
            sub = _func_com_area("Subordinado", "11144477735", area)
            reg = TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)
            assert reg.funcionario_id == sub.id
            assert reg.supervisor_id == chefe.id

    def test_audit_create(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            self._promover(chefe, "SUPERVISOR")
            sub = _func_com_area("Sub", "11144477735", area)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=chefe.id)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, module="tarefas_supervisao"
            ).first()
            assert log is not None
            assert log.new_state["funcionario_id"] == sub.id
            assert log.new_state["supervisor_id"] == chefe.id

    def test_reatribuir_audita_como_update(self, app, db):
        with app.app_context():
            area = _area()
            chefe1 = _func_com_area("Chefe1", "52998224725", area)
            chefe2 = _func_com_area("Chefe2", "11144477735", area)
            self._promover(chefe1, "SUPERVISOR")
            self._promover(chefe2, "SUPERVISOR")
            sub = _func_com_area("Sub", "07699220030", area)
            TarefaService.definir_supervisor(sub.id, chefe1.id, ator_id=None)
            TarefaService.definir_supervisor(sub.id, chefe2.id, ator_id=None)

            regs = _db.session.query(TarefaSupervisao).filter_by(funcionario_id=sub.id).all()
            assert len(regs) == 1                      # substitui, não duplica
            assert regs[0].supervisor_id == chefe2.id

            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, module="tarefas_supervisao"
            ).first()
            assert log.previous_state["supervisor_id"] == chefe1.id

    def test_auto_supervisao_levanta(self, app, db):
        with app.app_context():
            area = _area()
            f = _func_com_area("F", "52998224725", area)
            with pytest.raises(ValueError, match="próprio supervisor"):
                TarefaService.definir_supervisor(f.id, f.id, ator_id=None)

    def test_funcionario_inexistente_levanta(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            self._promover(chefe, "SUPERVISOR")
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.definir_supervisor(99999, chefe.id, ator_id=None)

    def test_supervisor_inexistente_levanta(self, app, db):
        with app.app_context():
            area = _area()
            sub = _func_com_area("Sub", "52998224725", area)
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.definir_supervisor(sub.id, 99999, ator_id=None)

    def test_mesmo_nivel_levanta(self, app, db):
        # Dois FUNCIONARIO (padrão, sem promoção) — nível não é maior, deve rejeitar.
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            sub = _func_com_area("Sub", "11144477735", area)
            with pytest.raises(ValueError, match="nível hierárquico maior"):
                TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)

    def test_sem_area_definida_levanta_para_funcionario_base(self, app, db):
        with app.app_context():
            chefe = _func("Chefe", "52998224725")   # sem area_id
            self._promover(chefe, "SUPERVISOR")
            sub = _func("Sub", "11144477735")
            with pytest.raises(ValueError, match="área"):
                TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)

    def test_areas_diferentes_levanta_para_funcionario_base(self, app, db):
        with app.app_context():
            cozinha = _area("Cozinha")
            recepcao = _area("Recepção")
            chefe = _func_com_area("Chefe", "52998224725", cozinha)
            self._promover(chefe, "SUPERVISOR")
            sub = _func_com_area("Sub", "11144477735", recepcao)
            with pytest.raises(ValueError, match="mesma área"):
                TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)

    def test_gerente_pode_supervisionar_supervisor_de_outra_area(self, app, db):
        # A regra de "mesma área" só vale na base (Funcionário↔Supervisor).
        with app.app_context():
            cozinha = _area("Cozinha")
            recepcao = _area("Recepção")
            gerente = _func_com_area("Gerente", "52998224725", cozinha)
            self._promover(gerente, "GERENTE")
            supervisor_recepcao = _func_com_area("Sup Recepção", "11144477735", recepcao)
            self._promover(supervisor_recepcao, "SUPERVISOR")

            reg = TarefaService.definir_supervisor(supervisor_recepcao.id, gerente.id, ator_id=None)
            assert reg.supervisor_id == gerente.id

    def test_gerente_sem_area_pode_supervisionar(self, app, db):
        # Gerência cross-área pode nem ter area_id — não é a base da hierarquia.
        with app.app_context():
            area = _area()
            gerente = _func("Gerente", "52998224725")  # sem area
            self._promover(gerente, "GERENTE")
            supervisor = _func_com_area("Sup", "11144477735", area)
            self._promover(supervisor, "SUPERVISOR")
            reg = TarefaService.definir_supervisor(supervisor.id, gerente.id, ator_id=None)
            assert reg.supervisor_id == gerente.id

    def test_socio_nao_pode_ser_subordinado(self, app, db):
        with app.app_context():
            area = _area()
            socio = _func_com_area("Socio", "52998224725", area)
            self._promover(socio, "SOCIO")
            gerente = _func_com_area("Gerente", "11144477735", area)
            self._promover(gerente, "GERENTE")
            with pytest.raises(ValueError, match="Sócio não reporta"):
                TarefaService.definir_supervisor(socio.id, gerente.id, ator_id=None)

    def test_promover_a_socio_remove_supervisor_existente(self, app, db):
        with app.app_context():
            area = _area()
            gerente = _func_com_area("Gerente", "52998224725", area)
            self._promover(gerente, "GERENTE")
            futuro_socio = _func_com_area("Futuro Socio", "11144477735", area)
            self._promover(futuro_socio, "SUPERVISOR")
            TarefaService.definir_supervisor(futuro_socio.id, gerente.id, ator_id=None)
            assert _db.session.query(TarefaSupervisao).filter_by(funcionario_id=futuro_socio.id).count() == 1

            TarefaService.definir_nivel(futuro_socio.id, "SOCIO", ator_id=None)
            assert _db.session.query(TarefaSupervisao).filter_by(funcionario_id=futuro_socio.id).count() == 0

    def test_ciclo_direto_levanta(self, app, db):
        # A supervisiona B; tentar fazer B supervisionar A fecharia um ciclo.
        with app.app_context():
            area = _area()
            a = _func_com_area("A", "52998224725", area)
            b = _func_com_area("B", "11144477735", area)
            self._promover(a, "GERENTE")
            self._promover(b, "SUPERVISOR")
            TarefaService.definir_supervisor(b.id, a.id, ator_id=None)
            with pytest.raises(ValueError, match="nível hierárquico maior"):
                TarefaService.definir_supervisor(a.id, b.id, ator_id=None)

    def test_ciclo_transitivo_levanta(self, app, db):
        # A -> B -> C; tentar fazer C supervisionar A fecharia o ciclo em 3 níveis.
        with app.app_context():
            area = _area()
            a = _func_com_area("A", "52998224725", area)
            b = _func_com_area("B", "11144477735", area)
            c = _func_com_area("C", "07699220030", area)
            self._promover(a, "SOCIO")
            self._promover(b, "GERENTE")
            self._promover(c, "SUPERVISOR")
            TarefaService.definir_supervisor(b.id, a.id, ator_id=None)
            TarefaService.definir_supervisor(c.id, b.id, ator_id=None)
            with pytest.raises(ValueError, match="Sócio não reporta"):
                TarefaService.definir_supervisor(a.id, c.id, ator_id=None)

    def test_inativo_levanta(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            self._promover(chefe, "SUPERVISOR")
            sub = _func_com_area("Sub", "11144477735", area)
            sub.ativo = False
            _db.session.flush()
            with pytest.raises(ValueError, match="não encontrado ou inativo"):
                TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)


class TestDefinirNivel:

    def test_happy_path_e_default(self, app, db):
        with app.app_context():
            f = _func("F", "52998224725")
            assert TarefaService.nivel_de(f.id) == NivelTarefa.FUNCIONARIO   # sem linha = padrão
            reg = TarefaService.definir_nivel(f.id, "GERENTE", ator_id=None)
            assert reg.nivel == NivelTarefa.GERENTE
            assert TarefaService.nivel_de(f.id) == NivelTarefa.GERENTE

    def test_audit_create(self, app, db):
        with app.app_context():
            f = _func("F", "52998224725")
            TarefaService.definir_nivel(f.id, "SUPERVISOR", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, module="tarefas_nivel"
            ).first()
            assert log.new_state["nivel"] == "SUPERVISOR"

    def test_reatribuir_audita_como_update(self, app, db):
        with app.app_context():
            f = _func("F", "52998224725")
            TarefaService.definir_nivel(f.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_nivel(f.id, "GERENTE", ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.update, module="tarefas_nivel"
            ).first()
            assert log.previous_state["nivel"] == "SUPERVISOR"
            assert log.new_state["nivel"] == "GERENTE"

    def test_nivel_invalido_levanta(self, app, db):
        with app.app_context():
            f = _func("F", "52998224725")
            with pytest.raises(ValueError, match="nivel"):
                TarefaService.definir_nivel(f.id, "REI", ator_id=None)

    def test_inexistente_levanta(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                TarefaService.definir_nivel(99999, "SUPERVISOR", ator_id=None)


class TestRemoverSupervisor:

    def test_happy_path(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            sub = _func_com_area("Sub", "11144477735", area)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)
            TarefaService.remover_supervisor(sub.id, ator_id=None)
            assert _db.session.query(TarefaSupervisao).filter_by(funcionario_id=sub.id).count() == 0

    def test_audit_delete(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            sub = _func_com_area("Sub", "11144477735", area)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)
            TarefaService.remover_supervisor(sub.id, ator_id=chefe.id)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.delete, module="tarefas_supervisao"
            ).first()
            assert log is not None

    def test_sem_supervisor_levanta(self, app, db):
        with app.app_context():
            area = _area()
            sub = _func_com_area("Sub", "52998224725", area)
            with pytest.raises(ValueError, match="não tem supervisor"):
                TarefaService.remover_supervisor(sub.id, ator_id=None)


class TestSupervisiona:
    """A regra do 2.13c: transitivo, mas não entre pares."""

    def _edge(self, sub, chefe, nivel_chefe="SUPERVISOR"):
        TarefaService.definir_nivel(chefe.id, nivel_chefe, ator_id=None)
        TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)

    def test_direto(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            sub = _func_com_area("Sub", "11144477735", area)
            self._edge(sub, chefe)
            assert TarefaService.supervisiona(chefe.id, sub.id) is True

    def test_transitivo_dois_niveis(self, app, db):
        with app.app_context():
            area = _area()
            gerente = _func_com_area("Gerente", "52998224725", area)
            chefe = _func_com_area("Chefe", "11144477735", area)
            sub = _func_com_area("Sub", "07699220030", area)
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            self._edge(chefe, gerente, nivel_chefe="GERENTE")
            self._edge(sub, chefe)
            assert TarefaService.supervisiona(gerente.id, sub.id) is True

    def test_pares_nao_se_supervisionam(self, app, db):
        # Dois supervisores da mesma área, sem relação entre si — nem um vê o outro.
        with app.app_context():
            area = _area()
            gerente = _func_com_area("Gerente", "52998224725", area)
            chefe_a = _func_com_area("ChefeA", "11144477735", area)
            chefe_b = _func_com_area("ChefeB", "07699220030", area)
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            TarefaService.definir_nivel(chefe_a.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_nivel(chefe_b.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(chefe_a.id, gerente.id, ator_id=None)
            TarefaService.definir_supervisor(chefe_b.id, gerente.id, ator_id=None)
            assert TarefaService.supervisiona(chefe_a.id, chefe_b.id) is False
            assert TarefaService.supervisiona(chefe_b.id, chefe_a.id) is False

    def test_direcao_inversa_e_falsa(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            sub = _func_com_area("Sub", "11144477735", area)
            self._edge(sub, chefe)
            assert TarefaService.supervisiona(sub.id, chefe.id) is False

    def test_sem_relacao_e_falso(self, app, db):
        with app.app_context():
            area = _area()
            a = _func_com_area("A", "52998224725", area)
            b = _func_com_area("B", "11144477735", area)
            assert TarefaService.supervisiona(a.id, b.id) is False

    def test_mapa_pre_carregado_e_aceito(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            sub = _func_com_area("Sub", "11144477735", area)
            self._edge(sub, chefe)
            mapa = TarefaService.mapa_supervisao()
            assert TarefaService.supervisiona(chefe.id, sub.id, mapa=mapa) is True


class TestPodeVerTarefasPessoais:
    """Fonte única de visibilidade de conteúdo pessoal (D28/D29) — o
    firewall ético: acesso de sistema (super_admin) NÃO substitui nível."""

    def test_a_propria_pessoa_sempre_ve_as_suas(self, app, db):
        with app.app_context():
            f = _func("F", "52998224725")
            assert TarefaService.pode_ver_tarefas_pessoais(f.id, f.id) is True

    def test_socio_ve_qualquer_um_sem_estar_na_arvore(self, app, db):
        # Sócio não precisa de aresta nenhuma — é bypass por nível.
        with app.app_context():
            socio = _func("Socio", "52998224725")
            qualquer = _func("Qualquer", "11144477735")
            TarefaService.definir_nivel(socio.id, "SOCIO", ator_id=None)
            assert TarefaService.pode_ver_tarefas_pessoais(socio.id, qualquer.id) is True

    def test_gerente_ve_subordinado_transitivo(self, app, db):
        with app.app_context():
            area = _area()
            gerente = _func_com_area("Gerente", "52998224725", area)
            supervisor = _func_com_area("Supervisor", "11144477735", area)
            colaborador = _func_com_area("Colaborador", "07699220030", area)
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(supervisor.id, gerente.id, ator_id=None)
            TarefaService.definir_supervisor(colaborador.id, supervisor.id, ator_id=None)
            assert TarefaService.pode_ver_tarefas_pessoais(gerente.id, colaborador.id) is True

    def test_colaborador_nao_ve_o_pessoal_do_proprio_supervisor(self, app, db):
        # Privacidade condicional: visível pra cima na cadeia, nunca pra baixo.
        with app.app_context():
            area = _area()
            supervisor = _func_com_area("Supervisor", "52998224725", area)
            colaborador = _func_com_area("Colaborador", "11144477735", area)
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(colaborador.id, supervisor.id, ator_id=None)
            assert TarefaService.pode_ver_tarefas_pessoais(colaborador.id, supervisor.id) is False

    def test_gerente_nao_ve_o_pessoal_do_socio(self, app, db):
        # Sócio nunca é subordinado de ninguém — não há como estar no subgrupo dele.
        with app.app_context():
            area = _area()
            socio = _func_com_area("Socio", "52998224725", area)
            gerente = _func_com_area("Gerente", "11144477735", area)
            TarefaService.definir_nivel(socio.id, "SOCIO", ator_id=None)
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            assert TarefaService.pode_ver_tarefas_pessoais(gerente.id, socio.id) is False

    def test_superadmin_sem_nivel_socio_nao_tem_bypass(self, app, db):
        """O teste do firewall ético: acesso de sistema não é acesso a conteúdo."""
        with app.app_context():
            role = Role(nome="root_pv", descricao="x", is_super_admin=True, ativo=True)
            _db.session.add(role)
            _db.session.flush()
            superadmin = Funcionario(nome="Dev", cpf="52998224725", ativo=True, role_id=role.id)
            _db.session.add(superadmin)
            _db.session.flush()

            socio = _func("Socio", "11144477735")
            TarefaService.definir_nivel(socio.id, "SOCIO", ator_id=None)

            # superadmin não está na árvore, nem tem nível SOCIO — bloqueado
            assert TarefaService.pode_ver_tarefas_pessoais(superadmin.id, socio.id) is False

    def test_mapas_pre_carregados_sao_aceitos(self, app, db):
        with app.app_context():
            area = _area()
            chefe = _func_com_area("Chefe", "52998224725", area)
            sub = _func_com_area("Sub", "11144477735", area)
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)

            mapa_sup = TarefaService.mapa_supervisao()
            mapa_niv = TarefaService.mapa_niveis()
            assert TarefaService.pode_ver_tarefas_pessoais(
                chefe.id, sub.id, mapa_supervisao=mapa_sup, mapa_niveis=mapa_niv
            ) is True


# ---------------------------------------------------------------------------
# 2.13b — tarefas pessoais (autogerenciamento, separadas do quadro de equipe)
# ---------------------------------------------------------------------------

class TestCriarPessoal:

    def test_happy_path(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Ler livro", pessoal=True, ator_id=autor.id)
            assert t.pessoal is True
            assert t.equipe_id is None

    def test_pessoal_com_equipe_levanta(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            eq = OrganizacaoService.criar_equipe("Equipe X", ator_id=None)
            with pytest.raises(ValueError, match="não pode ter equipe"):
                TarefaService.criar("X", pessoal=True, equipe_id=eq.id, ator_id=autor.id)

    def test_nao_pessoal_aceita_equipe_normalmente(self, app, db):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe X", ator_id=None)
            t = TarefaService.criar("X", pessoal=False, equipe_id=eq.id, ator_id=None)
            assert t.equipe_id == eq.id

    def test_audit_registra_pessoal(self, app, db):
        with app.app_context():
            t = TarefaService.criar("X", pessoal=True, ator_id=None)
            log = _db.session.query(AuditLog).filter_by(
                action=AuditAction.create, entity_id=t.id, module="tarefas"
            ).first()
            assert log.new_state["pessoal"] is True


class TestAtualizarPessoal:

    def test_nao_pode_reintroduzir_equipe(self, app, db):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe X", ator_id=None)
            t = TarefaService.criar("X", pessoal=True, ator_id=None)
            with pytest.raises(ValueError, match="não pode ter equipe"):
                TarefaService.atualizar(t.id, titulo="X", equipe_id=eq.id, ator_id=None)

    def test_demais_campos_editaveis_normalmente(self, app, db):
        with app.app_context():
            t = TarefaService.criar("X", pessoal=True, ator_id=None)
            TarefaService.atualizar(t.id, titulo="Y", ator_id=None)
            assert _db.session.get(Tarefa, t.id).titulo == "Y"
            assert _db.session.get(Tarefa, t.id).pessoal is True  # continua imutável


class TestListarPessoal:

    def test_filtro_pessoal_true(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            achadas = TarefaService.listar(visor_id=autor.id, pessoal=True)
            assert [t.titulo for t in achadas] == ["Pessoal"]

    def test_filtro_pessoal_false_exclui_pessoais(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            achadas = TarefaService.listar(visor_id=autor.id, pessoal=False)
            assert [t.titulo for t in achadas] == ["Time"]

    def test_sem_filtro_traz_os_dois(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            achadas = TarefaService.listar(visor_id=autor.id)
            assert len(achadas) == 2


class TestPodeVer:
    """Compõe escopo de equipe (2.10a) com o firewall pessoal (2.13c)."""

    def test_tarefa_de_equipe_segue_2_10a_normalmente(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            outro = _func("Outro", "11144477735")
            t = TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            assert TarefaService.pode_ver(t.id, autor.id, visor_id=autor.id) is True
            assert TarefaService.pode_ver(t.id, outro.id, visor_id=outro.id) is False

    def test_tarefa_de_equipe_com_view_all_bypassa(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            outro = _func("Outro", "11144477735")
            t = TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            assert TarefaService.pode_ver(t.id, outro.id, visor_id=None) is True

    def test_pessoal_dono_sempre_ve(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            assert TarefaService.pode_ver(t.id, autor.id, visor_id=autor.id) is True

    def test_pessoal_view_all_nao_bypassa(self, app, db):
        """O ponto central do 2.13b: view_all é bypass de equipe, não pessoal."""
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            estranho = _func("Estranho", "11144477735")
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            assert TarefaService.pode_ver(t.id, estranho.id, visor_id=None) is False

    def test_pessoal_supervisor_na_arvore_ve(self, app, db):
        with app.app_context():
            area = _area()
            supervisor = _func_com_area("Supervisor", "52998224725", area)
            colaborador = _func_com_area("Colaborador", "11144477735", area)
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(colaborador.id, supervisor.id, ator_id=None)
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=colaborador.id)
            assert TarefaService.pode_ver(t.id, supervisor.id, visor_id=supervisor.id) is True

    def test_pessoal_colega_nao_ve(self, app, db):
        with app.app_context():
            area = _area()
            f1 = _func_com_area("F1", "52998224725", area)
            f2 = _func_com_area("F2", "11144477735", area)
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=f1.id)
            assert TarefaService.pode_ver(t.id, f2.id, visor_id=f2.id) is False


class TestPodeGerenciar:
    """D25: só o dono gerencia a tarefa pessoal — mesmo quem vê não edita."""

    def test_dono_pode_gerenciar(self, app, db):
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=autor.id)
            assert TarefaService.pode_gerenciar(t.id, autor.id) is True

    def test_supervisor_ve_mas_nao_gerencia(self, app, db):
        with app.app_context():
            area = _area()
            supervisor = _func_com_area("Supervisor", "52998224725", area)
            colaborador = _func_com_area("Colaborador", "11144477735", area)
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(colaborador.id, supervisor.id, ator_id=None)
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=colaborador.id)

            assert TarefaService.pode_ver(t.id, supervisor.id, visor_id=supervisor.id) is True
            assert TarefaService.pode_gerenciar(t.id, supervisor.id) is False

    def test_socio_ve_mas_nao_gerencia(self, app, db):
        with app.app_context():
            socio = _func("Socio", "52998224725")
            outro = _func("Outro", "11144477735")
            TarefaService.definir_nivel(socio.id, "SOCIO", ator_id=None)
            t = TarefaService.criar("Pessoal", pessoal=True, ator_id=outro.id)

            assert TarefaService.pode_ver(t.id, socio.id, visor_id=socio.id) is True
            assert TarefaService.pode_gerenciar(t.id, socio.id) is False

    def test_tarefa_de_equipe_qualquer_um_pode_gerenciar(self, app, db):
        # Não é uma permissão real — só confirma que este método não
        # restringe tarefa de equipe; o RBAC de tarefas.* já cobre isso.
        with app.app_context():
            autor = _func("Autor Um", "52998224725")
            outro = _func("Outro", "11144477735")
            t = TarefaService.criar("Time", pessoal=False, ator_id=autor.id)
            assert TarefaService.pode_gerenciar(t.id, outro.id) is True


class TestPendenciasAcertoDeContas:
    """2.14f — triagem não-bloqueante: avulsa vencida exige decisão; ocorrência
    de rotina que falhou já foi resolvida pelo job (D30), aqui é só aviso."""

    def test_avulsa_vencida_entra_na_lista(self, app, db):
        with app.app_context():
            f = _func()
            TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 1, 1))
            assert len(p["avulsas_vencidas"]) == 1
            assert p["avulsas_vencidas"][0].titulo == "Vencida"
            assert p["total"] == 1

    def test_avulsa_com_prazo_futuro_nao_entra(self, app, db):
        with app.app_context():
            f = _func()
            TarefaService.criar("Ainda no prazo", ator_id=f.id, prazo=date(2026, 12, 31))
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 1, 1))
            assert p["avulsas_vencidas"] == []

    def test_avulsa_sem_prazo_nao_entra(self, app, db):
        """Sem prazo não há o que vencer — não é pendência, é tarefa solta (2.13a)."""
        with app.app_context():
            f = _func()
            TarefaService.criar("Solta", ator_id=f.id)
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 1, 1))
            assert p["avulsas_vencidas"] == []

    def test_avulsa_concluida_nao_entra(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Feita", ator_id=f.id, prazo=date(2020, 1, 1))
            TarefaService.mudar_status(t.id, "CONCLUIDA", ator_id=f.id)
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 1, 1))
            assert p["avulsas_vencidas"] == []

    def test_ocorrencia_de_rotina_vencida_nao_entra_em_avulsas(self, app, db):
        """D30: só tarefa SEM molde é triagem humana — a de rotina o job já resolve."""
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            f = _func()
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=f.id)
            TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 8, 20))
            assert p["avulsas_vencidas"] == []

    def test_rotina_expirada_recente_aparece_como_informativo(self, app, db):
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            f = _func()
            m = TarefaMoldeService.criar("Limpeza", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=f.id)
            TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 3))
            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 8, 12))

            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 8, 12))
            assert len(p["rotinas_falhas"]) == 1
            assert p["rotinas_falhas"][0]["molde_titulo"] == "Limpeza"
            assert p["total"] == 1

    def test_rotina_expirada_antiga_nao_aparece(self, app, db):
        """A janela de 'recente' evita que o painel vire um segundo histórico.

        `atualizado_em` é `datetime.now()` de verdade (não o `hoje` fictício de
        teste) — para simular uma expiração antiga é preciso voltar o relógio
        do registro manualmente, não só a data de referência do cálculo.
        """
        from datetime import datetime, timezone
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            f = _func()
            m = TarefaMoldeService.criar("Limpeza", "SEMANA",
                                         data_inicio=date(2026, 1, 5), ator_id=f.id)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 1, 5))
            TarefaMoldeService.expirar_vencidas(hoje=date(2026, 1, 13))

            expirada = _db.session.get(Tarefa, t.id)
            expirada.atualizado_em = datetime(2026, 1, 13, tzinfo=timezone.utc)
            _db.session.commit()

            p = TarefaService.pendencias_acerto_de_contas(
                f.id, dias_rotina=14, hoje=date(2026, 8, 1),
            )
            assert p["rotinas_falhas"] == []

    def test_respeita_escopo_de_equipe(self, app, db):
        with app.app_context():
            role = Role(nome="op_ac", descricao="x", is_super_admin=False, ativo=True)
            _db.session.add(role)
            _db.session.flush()
            from app.models.role import RolePermission
            _db.session.add(RolePermission(role_id=role.id, modulo="tarefas", acao="view"))
            estranho = Funcionario(nome="Estranho", cpf="11144477735", ativo=True, role_id=role.id)
            dono = _func("Dono")
            _db.session.add(estranho)
            _db.session.flush()
            TarefaService.criar("Vencida de outro", ator_id=dono.id, prazo=date(2020, 1, 1))

            p = TarefaService.pendencias_acerto_de_contas(
                estranho.id, hoje=date(2026, 1, 1),
            )
            assert p["avulsas_vencidas"] == [], "escopo do 2.10a: não é da equipe nem responsável"

    def test_total_zero_quando_nada_pendente(self, app, db):
        with app.app_context():
            f = _func()
            p = TarefaService.pendencias_acerto_de_contas(f.id, hoje=date(2026, 1, 1))
            assert p == {"avulsas_vencidas": [], "rotinas_falhas": [], "total": 0}


class TestEstenderPrazo:

    def test_happy_path(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            atualizada = TarefaService.estender_prazo(t.id, date(2027, 1, 1), ator_id=f.id)
            assert atualizada.prazo == date(2027, 1, 1)

    def test_dispara_audit_update(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            TarefaService.estender_prazo(t.id, date(2027, 1, 1), ator_id=f.id)
            count = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.update, module="tarefas", entity_id=t.id)
                .count()
            )
            assert count == 1

    def test_prazo_no_passado_levanta_valueerror(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            with pytest.raises(ValueError, match="não pode ser no passado"):
                TarefaService.estender_prazo(t.id, date(2020, 1, 2), ator_id=f.id)

    def test_ocorrencia_de_rotina_levanta_valueerror(self, app, db):
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            f = _func()
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=f.id)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            with pytest.raises(ValueError, match="pertence a uma rotina"):
                TarefaService.estender_prazo(t.id, date(2027, 1, 1), ator_id=f.id)

    def test_nao_encontrada(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.estender_prazo(99999, date(2027, 1, 1), ator_id=1)


class TestDescartar:

    def test_happy_path_vira_cancelada(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            resultado = TarefaService.descartar(t.id, "Não é mais relevante", ator_id=f.id)
            assert resultado.status == StatusTarefa.CANCELADA

    def test_grava_o_motivo_como_comentario(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            TarefaService.descartar(t.id, "Cliente cancelou o evento", ator_id=f.id)
            comentarios = (
                _db.session.query(TarefaComentario).filter_by(tarefa_id=t.id).all()
            )
            assert len(comentarios) == 1
            assert "Cliente cancelou o evento" in comentarios[0].texto

    def test_motivo_vazio_levanta_valueerror(self, app, db):
        with app.app_context():
            f = _func()
            t = TarefaService.criar("Vencida", ator_id=f.id, prazo=date(2020, 1, 1))
            with pytest.raises(ValueError):
                TarefaService.descartar(t.id, "   ", ator_id=f.id)
            # nada mudou — nem status nem comentário
            assert _db.session.get(Tarefa, t.id).status == StatusTarefa.ABERTA

    def test_ocorrencia_de_rotina_levanta_valueerror(self, app, db):
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            f = _func()
            m = TarefaMoldeService.criar("Rotina", "SEMANA",
                                         data_inicio=date(2026, 8, 3), ator_id=f.id)
            t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=date(2026, 8, 5))
            with pytest.raises(ValueError, match="pertence a uma rotina"):
                TarefaService.descartar(t.id, "motivo qualquer", ator_id=f.id)

    def test_nao_encontrada(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrada"):
                TarefaService.descartar(99999, "motivo", ator_id=1)
