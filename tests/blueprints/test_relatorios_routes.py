# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração das rotas de Relatórios (2.6, Caminho A e B).

Cobre: gate de sessão/permissão, preview HTML, PDF (content-type + audit
log de export), o guard de escopo por equipe (view_all vs. membro) e a
análise por IA opcional (?ia=1) — kill switch e happy path mockado.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from app.core.models import AuditAction, AuditLog
from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role, RolePermission
from app.services.configuracao_service import ConfiguracaoService
from app.services.organizacao_service import OrganizacaoService


def _cpf_unico(seed: int) -> str:
    return str(10000000000 + seed)[:11]


def _com_permissao(acoes=("view", "imprimir"), view_all=False, seed=1) -> Funcionario:
    role = Role(nome=f"op_relatorios_{seed}", descricao="Relatórios", is_super_admin=False, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    for acao in acoes:
        _db.session.add(RolePermission(role_id=role.id, modulo="relatorios", acao=acao))
    if view_all:
        _db.session.add(RolePermission(role_id=role.id, modulo="relatorios", acao="view_all"))
    f = Funcionario(nome="Operador", cpf=_cpf_unico(seed), ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


def _login(client, funcionario_id: int) -> None:
    with client.session_transaction() as sess:
        sess["funcionario_id"] = funcionario_id


class TestAcesso:

    def test_sem_sessao_redireciona(self, app, db, client):
        resp = client.get("/rh/relatorios/")
        assert resp.status_code == 302

    def test_sem_permissao_403(self, app, db, client):
        with app.app_context():
            _db.session.add(Role(nome="root", descricao="x", is_super_admin=True, ativo=True))
            f = Funcionario(nome="Sem Permissao", cpf=_cpf_unico(2), ativo=True)
            _db.session.add(f)
            _db.session.commit()
            fid = f.id
        _login(client, fid)
        resp = client.get("/rh/relatorios/")
        assert resp.status_code == 403

    def test_central_200_com_permissao(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=3).id
        _login(client, fid)
        resp = client.get("/rh/relatorios/")
        assert resp.status_code == 200


class TestPreview:

    def test_tipo_invalido_400(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=4).id
        _login(client, fid)
        resp = client.get("/rh/relatorios/preview?tipo=inexistente")
        assert resp.status_code == 400

    def test_funcionarios_ativos_preview_200(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=5).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=funcionarios_ativos&data={date.today().isoformat()}")
        assert resp.status_code == 200

    def test_equipe_sem_equipe_id_redireciona_com_flash(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=6).id
        _login(client, fid)
        resp = client.get("/rh/relatorios/preview?tipo=equipe")
        assert resp.status_code == 302


class TestPdfEExport:

    def test_pdf_gera_application_pdf_e_audit_log(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=7).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/pdf?tipo=funcionarios_ativos&data={date.today().isoformat()}")
        assert resp.status_code == 200
        assert resp.content_type == "application/pdf"
        with app.app_context():
            count = _db.session.query(AuditLog).filter_by(
                action=AuditAction.export, module="relatorios",
            ).count()
            assert count == 1

    def test_pdf_sem_permissao_imprimir_403(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(acoes=("view",), seed=8).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/pdf?tipo=funcionarios_ativos&data={date.today().isoformat()}")
        assert resp.status_code == 403


class TestEscopoEquipe:

    def test_nao_membro_sem_view_all_recebe_404(self, app, db, client):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe Isolada", ator_id=None)
            eq_id = eq.id
            fid = _com_permissao(seed=9).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=equipe&equipe_id={eq_id}")
        assert resp.status_code == 404

    def test_membro_da_equipe_acessa(self, app, db, client):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe Acessivel", ator_id=None)
            f = _com_permissao(seed=10)
            OrganizacaoService.adicionar_membro(eq.id, f.id, ator_id=None)
            eq_id = eq.id
            fid = f.id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=equipe&equipe_id={eq_id}")
        assert resp.status_code == 200

    def test_view_all_acessa_qualquer_equipe(self, app, db, client):
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Equipe Qualquer", ator_id=None)
            eq_id = eq.id
            fid = _com_permissao(view_all=True, seed=11).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=equipe&equipe_id={eq_id}")
        assert resp.status_code == 200


class TestAnaliseIA:

    def test_sem_ia_flag_nao_chama_llm(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=12).id
        _login(client, fid)
        with patch("app.blueprints.relatorios.routes.RelatorioIAService.gerar_analise") as mock_gerar:
            resp = client.get(f"/rh/relatorios/preview?tipo=funcionarios_ativos&data={date.today().isoformat()}")
        assert resp.status_code == 200
        mock_gerar.assert_not_called()

    def test_ia_flag_com_kill_switch_desligado_relatorio_segue_200(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=13).id
        _login(client, fid)
        with patch.object(ConfiguracaoService, "get", return_value=False):
            resp = client.get(f"/rh/relatorios/preview?tipo=funcionarios_ativos&ia=1&data={date.today().isoformat()}")
        assert resp.status_code == 200
        assert "kill switch" in resp.get_data(as_text=True)

    def test_ia_flag_happy_path_inclui_analise_no_html(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=14).id
        _login(client, fid)
        with patch(
            "app.blueprints.relatorios.routes.RelatorioIAService.gerar_analise",
            return_value="Texto de análise gerado pela IA.",
        ):
            resp = client.get(f"/rh/relatorios/preview?tipo=funcionarios_ativos&ia=1&data={date.today().isoformat()}")
        assert resp.status_code == 200
        assert "Texto de análise gerado pela IA." in resp.get_data(as_text=True)

    def test_pdf_com_ia_registra_flag_no_audit_log(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=15).id
        _login(client, fid)
        with patch(
            "app.blueprints.relatorios.routes.RelatorioIAService.gerar_analise",
            return_value="Análise ok.",
        ):
            resp = client.get(f"/rh/relatorios/pdf?tipo=funcionarios_ativos&ia=1&data={date.today().isoformat()}")
        assert resp.status_code == 200
        with app.app_context():
            log = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.export, module="relatorios")
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert log.new_state["com_analise_ia"] is True


# ---------------------------------------------------------------------------
# 2.13d — Histórico por colaborador
# ---------------------------------------------------------------------------

class TestRelatorioColaborador:

    def _area(self, nome="Cozinha", slug="cozinha-relcol"):
        from app.core.models import Area
        a = Area(name=nome, slug=slug)
        _db.session.add(a)
        _db.session.flush()
        return a

    def test_sem_funcionario_id_redireciona(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=30).id
        _login(client, fid)
        resp = client.get("/rh/relatorios/preview?tipo=colaborador")
        assert resp.status_code == 302

    def test_proprio_historico_200(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=31).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={fid}")
        assert resp.status_code == 200

    def test_fora_do_escopo_404(self, app, db, client):
        """Sem view_all, sem mesma área, sem estar no meu subgrupo → 404."""
        with app.app_context():
            outro = Funcionario(nome="De Outra Area", cpf=_cpf_unico(32), ativo=True)
            _db.session.add(outro)
            _db.session.commit()
            outro_id = outro.id
            fid = _com_permissao(seed=33).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={outro_id}")
        assert resp.status_code == 404

    def test_mesma_area_entra_no_escopo(self, app, db, client):
        with app.app_context():
            area = self._area()
            ator = _com_permissao(seed=34)
            ator.area_id = area.id
            colega = Funcionario(nome="Colega", cpf=_cpf_unico(35), ativo=True, area_id=area.id)
            _db.session.add(colega)
            _db.session.commit()
            fid, colega_id = ator.id, colega.id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={colega_id}")
        assert resp.status_code == 200

    def test_view_all_alcanca_qualquer_um(self, app, db, client):
        with app.app_context():
            outro = Funcionario(nome="Qualquer", cpf=_cpf_unico(36), ativo=True)
            _db.session.add(outro)
            _db.session.commit()
            outro_id = outro.id
            fid = _com_permissao(view_all=True, seed=37).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={outro_id}")
        assert resp.status_code == 200

    def test_subordinado_de_outra_area_entra_pelo_subgrupo(self, app, db, client):
        """Gerente cross-área alcança quem está no subgrupo, mesmo em outra área."""
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            a1 = self._area("Cozinha", "cozinha-sub")
            a2 = self._area("Recepção", "recepcao-sub")
            gerente = _com_permissao(seed=38)
            gerente.area_id = a1.id
            sub = Funcionario(nome="Sub Recepção", cpf=_cpf_unico(39), ativo=True, area_id=a2.id)
            _db.session.add(sub)
            _db.session.commit()
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            TarefaService.definir_nivel(sub.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(sub.id, gerente.id, ator_id=None)
            fid, sub_id = gerente.id, sub.id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={sub_id}")
        assert resp.status_code == 200

    def test_aviso_de_omissao_aparece_quando_nao_pode_ver_pessoais(self, app, db, client):
        """Alcança pela área, mas não está acima na árvore → sem pessoais, COM aviso."""
        from app.services.tarefa_service import TarefaService
        with app.app_context():
            area = self._area("Cozinha", "cozinha-omissao")
            ator = _com_permissao(seed=40)
            ator.area_id = area.id
            colega = Funcionario(nome="Colega", cpf=_cpf_unico(41), ativo=True, area_id=area.id)
            _db.session.add(colega)
            _db.session.commit()
            TarefaService.criar("Segredo do colega", pessoal=True, ator_id=colega.id)
            fid, colega_id = ator.id, colega.id
        _login(client, fid)
        corpo = client.get(
            f"/rh/relatorios/preview?tipo=colaborador&funcionario_id={colega_id}"
        ).get_data(as_text=True)

        assert "Tarefas pessoais não incluídas" in corpo
        assert "Segredo do colega" not in corpo

    def test_pdf_gera_application_pdf(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=42).id
        _login(client, fid)
        resp = client.get(f"/rh/relatorios/pdf?tipo=colaborador&funcionario_id={fid}")
        assert resp.status_code == 200
        assert resp.content_type == "application/pdf"

    def test_seletor_lista_o_novo_tipo(self, app, db, client):
        with app.app_context():
            fid = _com_permissao(seed=43).id
        _login(client, fid)
        corpo = client.get("/rh/relatorios/").get_data(as_text=True)
        assert "Histórico por Colaborador" in corpo
        assert 'name="funcionario_id"' in corpo
