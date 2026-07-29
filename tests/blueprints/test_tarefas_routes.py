# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração das rotas de Tarefas (2.10 + isolamento 2.10a).

Cobre: acesso (sessão/permissão), escopo do quadro por equipe do usuário,
guard de IDOR nas mutações e visão completa via tarefas.view_all.
"""

from __future__ import annotations

from datetime import date

from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role, RolePermission
from app.models.tarefa import NivelTarefa, StatusTarefa, Tarefa
from app.services.organizacao_service import OrganizacaoService
from app.services.tarefa_service import TarefaService


def _role(nome: str, acoes: tuple[str, ...]) -> Role:
    role = Role(nome=nome, descricao=nome, is_super_admin=False, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    for acao in acoes:
        _db.session.add(RolePermission(role_id=role.id, modulo="tarefas", acao=acao))
    return role


def _cenario_duas_equipes():
    """Membro A (equipe A) escopado + tarefa em cada equipe. Retorna ids."""
    # Super admin existente desliga o bootstrap mode de permissões
    _db.session.add(Role(nome="root", descricao="x", is_super_admin=True, ativo=True))
    role_scoped = _role("op_tarefas", ("view", "create", "edit", "atribuir", "concluir", "delete"))

    membro_a = Funcionario(nome="Membro A", cpf="52998224725", ativo=True, role_id=role_scoped.id)
    membro_b = Funcionario(nome="Membro B", cpf="11144477735", ativo=True)
    _db.session.add_all([membro_a, membro_b])
    _db.session.flush()

    eq_a = OrganizacaoService.criar_equipe("Equipe A", ator_id=None)
    eq_b = OrganizacaoService.criar_equipe("Equipe B", ator_id=None)
    OrganizacaoService.adicionar_membro(eq_a.id, membro_a.id, ator_id=None)
    OrganizacaoService.adicionar_membro(eq_b.id, membro_b.id, ator_id=None)

    t_a = TarefaService.criar("Tarefa Alfa", equipe_id=eq_a.id, ator_id=None)
    t_b = TarefaService.criar("Tarefa Beta", equipe_id=eq_b.id, ator_id=None)
    _db.session.commit()
    return membro_a.id, t_a.id, t_b.id


def _login(client, funcionario_id: int) -> None:
    with client.session_transaction() as sess:
        sess["funcionario_id"] = funcionario_id


class TestQuadroEscopado:

    def test_sem_sessao_redireciona(self, app, db, client):
        assert client.get("/tarefas/").status_code == 302

    def test_quadro_mostra_so_tarefas_do_escopo(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.get("/tarefas/")
        assert resp.status_code == 200
        assert "Tarefa Alfa".encode() in resp.data
        assert "Tarefa Beta".encode() not in resp.data

    def test_view_all_ve_tudo(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, t_b_id = _cenario_duas_equipes()
            role_all = _role("gestor_tarefas", ("view", "view_all"))
            gestor = Funcionario(nome="Gestor", cpf="98765432100", ativo=True, role_id=role_all.id)
            _db.session.add(gestor)
            _db.session.commit()
            gestor_id = gestor.id
        _login(client, gestor_id)
        resp = client.get("/tarefas/")
        assert resp.status_code == 200
        assert "Tarefa Alfa".encode() in resp.data
        assert "Tarefa Beta".encode() in resp.data


class TestGuardIDOR:

    def test_status_fora_do_escopo_nao_muda(self, app, db, client):
        with app.app_context():
            membro_a_id, _, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.post(f"/tarefas/{t_b_id}/status", data={"status": "CONCLUIDA"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_b_id).status == StatusTarefa.ABERTA

    def test_editar_fora_do_escopo_redireciona(self, app, db, client):
        with app.app_context():
            membro_a_id, _, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.get(f"/tarefas/{t_b_id}/editar", follow_redirects=False)
        assert resp.status_code == 302

    def test_deletar_fora_do_escopo_nao_deleta(self, app, db, client):
        with app.app_context():
            membro_a_id, _, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_b_id}/deletar")
        with app.app_context():
            assert _db.session.get(Tarefa, t_b_id).deleted_at is None

    def test_dentro_do_escopo_funciona(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.post(f"/tarefas/{t_a_id}/status", data={"status": "EM_ANDAMENTO"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_a_id).status == StatusTarefa.EM_ANDAMENTO


class TestDetalheModal:

    def test_detalhe_em_escopo_200_com_composer(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.get(f"/tarefas/{t_a_id}/detalhe")
        assert resp.status_code == 200
        assert b"Tarefa Alfa" in resp.data
        assert b'name="texto"' in resp.data  # composer de comentário presente

    def test_detalhe_fora_do_escopo_404(self, app, db, client):
        with app.app_context():
            membro_a_id, _, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        assert client.get(f"/tarefas/{t_b_id}/detalhe").status_code == 404

    def test_detalhe_inexistente_404(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        assert client.get("/tarefas/99999/detalhe").status_code == 404

    def test_comentar_e_ver_no_detalhe(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "primeiro!"})
        assert resp.status_code == 302
        detalhe = client.get(f"/tarefas/{t_a_id}/detalhe")
        assert b"primeiro!" in detalhe.data


# ---------------------------------------------------------------------------
# 2.10f — menções visíveis no HTML + @-picker disponível
# ---------------------------------------------------------------------------

class TestMencoesNaTela:

    def test_mencao_de_pessoa_sai_destacada_no_detalhe(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "confere @Membro A"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert 'mencao-pessoa' in corpo
        assert "@Membro A" in corpo

    def test_referencia_de_tarefa_vira_link_clicavel(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": f"igual à #{t_a_id}"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert 'mencao-tarefa' in corpo
        assert f'data-tarefa-id="{t_a_id}"' in corpo

    def test_texto_comum_nao_ganha_marcacao(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "sem mencao nenhuma"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "mencao-pessoa" not in corpo
        assert "sem mencao nenhuma" in corpo

    def test_html_no_comentario_e_escapado(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar",
                    data={"texto": "<script>alert(1)</script> @Membro A"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "<script>alert(1)</script>" not in corpo
        assert "&lt;script&gt;" in corpo
        # a menção ao lado do HTML continua funcionando
        assert 'mencao-pessoa' in corpo

    def test_quadro_carrega_o_picker_de_mencao(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert "mp-sugestoes" in corpo          # CSS do autocomplete
        assert "__mencaoPickerPronto" in corpo  # guarda de include duplicado


class TestDestaqueDeMencaoPropria:
    """Quem foi citado precisa achar o trecho de relance."""

    def test_mencao_a_mim_ganha_classe_propria(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "confere @Membro A"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "mencao-pessoa--eu" in corpo
        assert "comentario--me-citou" in corpo

    def test_mencao_a_outra_pessoa_nao_destaca_para_mim(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
            outro = Funcionario(nome="Zeca Terceiro", cpf="64792940557", ativo=True)
            _db.session.add(outro)
            _db.session.commit()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "avisa o @Zeca"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "mencao-pessoa" in corpo          # destacado como menção
        assert "mencao-pessoa--eu" not in corpo  # mas não como minha
        assert "comentario--me-citou" not in corpo

    def test_comentario_tem_ancora_para_o_link_do_aviso(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": "oi"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert 'id="comentario-' in corpo


class TestNomeDaCitacaoNaTela:

    def test_citacao_mostra_o_titulo_e_nao_o_token(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": f"ver #{t_a_id}"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "Tarefa Alfa" in corpo          # título da tarefa citada
        assert "mencao-tarefa" in corpo

    def test_citacao_de_outra_equipe_nao_vaza_o_titulo(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_a_id}/comentar", data={"texto": f"ver #{t_b_id}"})

        corpo = client.get(f"/tarefas/{t_a_id}/detalhe").get_data(as_text=True)
        assert "Tarefa Beta" not in corpo      # título da equipe B fica oculto
        assert f"#{t_b_id}" in corpo           # mas a referência aparece


class TestNavegadorDePeriodo:
    """2.13a — recorte temporal no quadro."""

    def test_sem_periodo_nao_mostra_navegador(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert 'aria-label="Navegação de período"' not in corpo

    def test_periodo_semana_mostra_rotulo_e_setas(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        assert "Semana de 27/07 a 02/08" in corpo
        assert "ref=2026-07-22" in corpo   # seta anterior
        assert "ref=2026-08-05" in corpo   # seta seguinte

    def test_periodo_mes_rotula_o_mes(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/?periodo=MES&ref=2026-02-15").get_data(as_text=True)
        assert "Fevereiro de 2026" in corpo

    def test_periodo_invalido_e_ignorado(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        resp = client.get("/tarefas/?periodo=XPTO")
        assert resp.status_code == 200
        assert 'aria-label="Navegação de período"' not in resp.get_data(as_text=True)

    def test_navegador_preserva_os_demais_filtros(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
            from app.core.models import Area
            area = Area(name="Cozinha", slug="cozinha-nav")
            _db.session.add(area)
            _db.session.commit()
            area_id = area.id
        _login(client, membro_a_id)
        corpo = client.get(
            f"/tarefas/?periodo=SEMANA&ref=2026-07-29&area_id={area_id}"
        ).get_data(as_text=True)
        assert f"area_id={area_id}" in corpo   # filtro sobrevive à navegação

    def test_tarefa_fora_da_janela_some_do_quadro(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
            from app.models.tarefa import Tarefa
            t = _db.session.get(Tarefa, t_a_id)
            t.prazo = date(2026, 1, 15)
            _db.session.commit()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        # o card some do quadro; o nome ainda aparece no picker de `#`,
        # que é deliberadamente independente do recorte temporal
        assert f'data-tarefa-id="{t_a_id}"' not in corpo


# ---------------------------------------------------------------------------
# 2.13c — tela de administração da árvore de supervisão (super_admin only)
# ---------------------------------------------------------------------------

def _area(nome="Cozinha"):
    from app.core.models import Area
    a = Area(name=nome, slug=nome.lower().replace(" ", "-") + "-svr")
    _db.session.add(a)
    _db.session.flush()
    return a


def _super_admin():
    role = Role(nome="root_sv", descricao="x", is_super_admin=True, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    f = Funcionario(nome="Root", cpf="52998224725", ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


def _sem_super_admin():
    role = Role(nome="comum_sv", descricao="x", is_super_admin=False, ativo=True)
    _db.session.add(role)
    _db.session.flush()
    f = Funcionario(nome="Comum", cpf="11144477735", ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


class TestTelaSupervisao:

    def test_sem_sessao_redireciona(self, app, db, client):
        resp = client.get("/tarefas/supervisao")
        assert resp.status_code == 302

    def test_sem_super_admin_403(self, app, db, client):
        with app.app_context():
            fid = _sem_super_admin().id
        _login(client, fid)
        resp = client.get("/tarefas/supervisao")
        assert resp.status_code == 403

    def test_super_admin_acessa(self, app, db, client):
        with app.app_context():
            fid = _super_admin().id
        _login(client, fid)
        resp = client.get("/tarefas/supervisao")
        assert resp.status_code == 200
        assert "Árvore de Supervisão" in resp.get_data(as_text=True)

    def test_definir_supervisor_e_mostra_na_arvore(self, app, db, client):
        with app.app_context():
            area = _area()
            chefe = Funcionario(nome="Chefe Um", cpf="07699220030", ativo=True, area_id=area.id)
            sub = Funcionario(nome="Sub Um", cpf="35272227853", ativo=True, area_id=area.id)
            _db.session.add_all([chefe, sub])
            _db.session.commit()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            chefe_id, sub_id = chefe.id, sub.id
            fid = _super_admin().id
        _login(client, fid)

        resp = client.post("/tarefas/supervisao/definir",
                           data={"funcionario_id": sub_id, "supervisor_id": chefe_id})
        assert resp.status_code == 302

        with app.app_context():
            from app.models.tarefa import TarefaSupervisao
            assert _db.session.query(TarefaSupervisao).filter_by(
                funcionario_id=sub_id, supervisor_id=chefe_id
            ).count() == 1

        corpo = client.get("/tarefas/supervisao").get_data(as_text=True)
        assert "Chefe Um" in corpo
        assert "Sub Um" in corpo

    def test_definir_com_areas_diferentes_flasheia_erro(self, app, db, client):
        with app.app_context():
            a1, a2 = _area("Cozinha"), _area("Recepção")
            chefe = Funcionario(nome="Chefe", cpf="07699220030", ativo=True, area_id=a1.id)
            sub = Funcionario(nome="Sub", cpf="35272227853", ativo=True, area_id=a2.id)
            _db.session.add_all([chefe, sub])
            _db.session.commit()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            chefe_id, sub_id = chefe.id, sub.id
            fid = _super_admin().id
        _login(client, fid)

        resp = client.post("/tarefas/supervisao/definir",
                           data={"funcionario_id": sub_id, "supervisor_id": chefe_id})
        assert resp.status_code == 302
        # nada foi criado
        with app.app_context():
            from app.models.tarefa import TarefaSupervisao
            assert _db.session.query(TarefaSupervisao).count() == 0

    def test_remover_supervisor(self, app, db, client):
        with app.app_context():
            area = _area()
            chefe = Funcionario(nome="Chefe", cpf="07699220030", ativo=True, area_id=area.id)
            sub = Funcionario(nome="Sub", cpf="35272227853", ativo=True, area_id=area.id)
            _db.session.add_all([chefe, sub])
            _db.session.commit()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(sub.id, chefe.id, ator_id=None)
            sub_id = sub.id
            fid = _super_admin().id
        _login(client, fid)

        resp = client.post(f"/tarefas/supervisao/{sub_id}/remover")
        assert resp.status_code == 302

        with app.app_context():
            from app.models.tarefa import TarefaSupervisao
            # Sub vira raiz da própria árvore — a aresta some.
            assert _db.session.query(TarefaSupervisao).filter_by(funcionario_id=sub_id).count() == 0

        resp2 = client.get("/tarefas/supervisao")
        assert resp2.status_code == 200

    def test_campos_ausentes_nao_quebra(self, app, db, client):
        with app.app_context():
            fid = _super_admin().id
        _login(client, fid)
        resp = client.post("/tarefas/supervisao/definir", data={})
        assert resp.status_code == 302


class TestTelaSupervisaoNivel:

    def test_atribuir_nivel_happy_path(self, app, db, client):
        with app.app_context():
            f = Funcionario(nome="Alvo", cpf="07699220030", ativo=True)
            _db.session.add(f)
            _db.session.commit()
            fid_alvo = f.id
            fid_admin = _super_admin().id
        _login(client, fid_admin)

        resp = client.post("/tarefas/supervisao/nivel",
                           data={"funcionario_id": fid_alvo, "nivel": "GERENTE"})
        assert resp.status_code == 302
        with app.app_context():
            assert TarefaService.nivel_de(fid_alvo) == NivelTarefa.GERENTE

    def test_atribuir_nivel_sem_super_admin_403(self, app, db, client):
        with app.app_context():
            f = Funcionario(nome="Alvo", cpf="07699220030", ativo=True)
            _db.session.add(f)
            _db.session.commit()
            fid_alvo = f.id
            fid = _sem_super_admin().id
        _login(client, fid)
        resp = client.post("/tarefas/supervisao/nivel",
                           data={"funcionario_id": fid_alvo, "nivel": "GERENTE"})
        assert resp.status_code == 403

    def test_gerente_pode_supervisionar_area_diferente_pela_tela(self, app, db, client):
        with app.app_context():
            cozinha, recepcao = _area("Cozinha"), _area("Recepção")
            gerente = Funcionario(nome="Gerente Geral", cpf="07699220030", ativo=True, area_id=cozinha.id)
            supervisor = Funcionario(nome="Sup Recepção", cpf="35272227853", ativo=True, area_id=recepcao.id)
            _db.session.add_all([gerente, supervisor])
            _db.session.commit()
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            gerente_id, supervisor_id = gerente.id, supervisor.id
            fid_admin = _super_admin().id
        _login(client, fid_admin)

        resp = client.post("/tarefas/supervisao/definir",
                           data={"funcionario_id": supervisor_id, "supervisor_id": gerente_id})
        assert resp.status_code == 302
        with app.app_context():
            from app.models.tarefa import TarefaSupervisao
            assert _db.session.query(TarefaSupervisao).filter_by(
                funcionario_id=supervisor_id, supervisor_id=gerente_id
            ).count() == 1

    def test_tela_mostra_badge_de_nivel(self, app, db, client):
        with app.app_context():
            area = _area()
            gerente = Funcionario(nome="Gerente Badge", cpf="07699220030", ativo=True, area_id=area.id)
            _db.session.add(gerente)
            _db.session.commit()
            TarefaService.definir_nivel(gerente.id, "GERENTE", ator_id=None)
            fid_admin = _super_admin().id
        _login(client, fid_admin)

        corpo = client.get("/tarefas/supervisao").get_data(as_text=True)
        assert "sv-nivel-GERENTE" in corpo
