# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração das rotas de Tarefas (2.10 + isolamento 2.10a).

Cobre: acesso (sessão/permissão), escopo do quadro por equipe do usuário,
guard de IDOR nas mutações e visão completa via tarefas.view_all.
"""

from __future__ import annotations

from datetime import date

from app.core.models import Area
from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role, RolePermission
from app.models.tarefa import NivelTarefa, StatusTarefa, Tarefa, TarefaComentario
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


class TestSeletorProeminenteDeEquipe:
    """2.10e — seletor de quadro por equipe, promovido do <select> discreto para
    abas roláveis persistidas na URL via `equipe_id`."""

    def test_mostra_so_as_proprias_equipes_para_usuario_escopado(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert "Equipe A" in corpo
        assert "Equipe B" not in corpo

    def test_todas_as_equipes_e_a_aba_ativa_por_padrao(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert 'kb-equipes-nav__item is-active' in corpo
        assert "Todas as equipes" in corpo

    def test_selecionar_equipe_marca_aba_ativa_e_filtra(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, t_b_id = _cenario_duas_equipes()
            eq_a_id = _db.session.get(Tarefa, t_a_id).equipe_id
        _login(client, membro_a_id)
        resp = client.get(f"/tarefas/?equipe_id={eq_a_id}")
        corpo = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert f"equipe_id={eq_a_id}" in corpo
        assert 'kb-equipes-nav__item is-active' in corpo
        assert "Tarefa Alfa" in corpo

    def test_troca_de_equipe_preserva_o_periodo_na_url(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
            eq_a_id = _db.session.get(Tarefa, t_a_id).equipe_id
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/?periodo=SEMANA").get_data(as_text=True)
        assert f"equipe_id={eq_a_id}" in corpo
        assert "periodo=SEMANA" in corpo

    def test_minhas_tarefas_nao_exibe_o_seletor_de_equipe(self, app, db, client):
        """A classe CSS fica no <style> global; o que importa é o elemento <nav> não renderizar."""
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert '<nav class="kb-equipes-nav"' not in corpo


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


# ---------------------------------------------------------------------------
# 2.13b — tarefas pessoais nas rotas: separação de superfícies + guards
# ---------------------------------------------------------------------------

def _com_permissoes_completas(cpf="52998224725"):
    _db.session.add(Role(nome="root_2_13b", descricao="x", is_super_admin=True, ativo=True))
    role = _role("op_2_13b", ("view", "create", "edit", "atribuir", "concluir", "delete"))
    f = Funcionario(nome="Operador", cpf=cpf, ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


class TestSuperficiesSeparadas:

    def test_pessoal_nao_aparece_no_quadro(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Minha lista pessoal", pessoal=True, ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert "Minha lista pessoal" not in corpo

    def test_pessoal_aparece_em_minhas_tarefas(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Minha lista pessoal", pessoal=True, ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "Minha lista pessoal" in corpo

    def test_tarefa_de_equipe_nao_entra_no_kanban_pessoal(self, app, db, client):
        """A tarefa de equipe não pode virar card do kanban pessoal.

        Checa no service (fonte da verdade das colunas) em vez de no HTML —
        o nome ainda pode aparecer legitimamente na faixa "Atribuídas a mim"
        ou no picker de menções, então procurar a string no corpo daria um
        falso negativo.
        """
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
            pessoais = TarefaService.listar(visor_id=membro_a_id, pessoal=True)
            assert t_a_id not in [t.id for t in pessoais]
        _login(client, membro_a_id)
        assert client.get("/tarefas/minhas").status_code == 200

    def test_atribuida_a_mim_aparece_em_minhas_tarefas(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Tarefa de equipe", pessoal=False, ator_id=f.id)
            TarefaService.atribuir_responsavel(t.id, f.id, ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "Tarefa de equipe" in corpo

    def test_criar_pessoal_redireciona_para_minhas(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            fid = f.id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={"titulo": "Nova pessoal", "pessoal": "1"})
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/tarefas/minhas")

    def test_criar_de_equipe_redireciona_para_quadro(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            fid = f.id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={"titulo": "Nova de equipe"})
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/tarefas/")


class TestAfordanciasDeUI:
    """Guards das affordances visuais do quadro/modal (2.10e + refino de UX).

    São asserts de UI, mas cada um protege uma regra de negócio que ficaria
    invisível se o markup regredisse.
    """

    def test_coluna_vazia_mostra_estado_vazio_em_vez_de_caixa_muda(self, app, db, client):
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        # "Concluída" está vazia no cenário — texto informa, não manda arrastar
        assert "Nada concluído ainda" in corpo

    def test_tarefa_pessoal_exibe_selo_de_privacidade(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Meu plano", pessoal=True, ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "kb-privado" in corpo
        assert "árvore de supervisão" in corpo

    def test_atribuidas_a_mim_mostram_status_no_quadro_da_equipe(self, app, db, client):
        with app.app_context():
            membro_a_id, t_a_id, _ = _cenario_duas_equipes()
            TarefaService.atribuir_responsavel(t_a_id, membro_a_id, ator_id=None)
            TarefaService.mudar_status(t_a_id, "EM_ANDAMENTO", ator_id=None)
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "kb-status-badge--EM_ANDAMENTO" in corpo

    def test_modal_oferece_editar_para_o_dono_da_pessoal(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Minha pessoal", pessoal=True, ator_id=f.id)
            fid, t_id = f.id, t.id
        _login(client, fid)
        corpo = client.get(f"/tarefas/{t_id}/detalhe").get_data(as_text=True)
        assert "Editar tarefa completa" in corpo

    def test_modal_esconde_editar_do_supervisor_na_pessoal_do_subordinado(self, app, db, client):
        """D25: quem está acima na árvore vê e comenta, mas não gerencia.

        `tarefas.edit` sozinho deixaria o lápis aparecer e a rota de edição
        recusaria logo depois — o botão precisa refletir o guard real.
        """
        with app.app_context():
            from app.core.models import Area
            area = Area(name="Cozinha", slug="cozinha-ui-d25")
            _db.session.add(area)
            _db.session.flush()
            role = _role("op_ui_d25", ("view", "edit"))
            chefe = Funcionario(nome="Chefe", cpf="52998224725", ativo=True,
                                role_id=role.id, area_id=area.id)
            base = Funcionario(nome="Base", cpf="11144477735", ativo=True,
                               role_id=role.id, area_id=area.id)
            _db.session.add_all([chefe, base])
            _db.session.flush()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(base.id, chefe.id, ator_id=None)
            t = TarefaService.criar("Assunto sensível", pessoal=True, ator_id=base.id)
            _db.session.commit()
            chefe_id, t_id = chefe.id, t.id

        _login(client, chefe_id)
        resp = client.get(f"/tarefas/{t_id}/detalhe")
        assert resp.status_code == 200, "o supervisor continua podendo VER a tarefa"
        assert "Editar tarefa completa" not in resp.get_data(as_text=True)


class TestGuardsDeGerenciarPessoal:

    def _dono_e_estranho_na_mesma_area(self):
        from app.core.models import Area
        area = Area(name="Cozinha", slug="cozinha-2-13b")
        _db.session.add(area)
        _db.session.flush()
        role = _role("op_pess", ("view", "create", "edit", "concluir", "delete"))
        dono = Funcionario(nome="Dono", cpf="52998224725", ativo=True, role_id=role.id, area_id=area.id)
        estranho = Funcionario(nome="Estranho", cpf="11144477735", ativo=True, role_id=role.id, area_id=area.id)
        _db.session.add_all([dono, estranho])
        _db.session.commit()
        return dono, estranho

    def test_estranho_nao_ve_tarefa_pessoal_de_outro(self, app, db, client):
        with app.app_context():
            dono, estranho = self._dono_e_estranho_na_mesma_area()
            t = TarefaService.criar("Segredo", pessoal=True, ator_id=dono.id)
            t_id, estranho_id = t.id, estranho.id
        _login(client, estranho_id)
        assert client.get(f"/tarefas/{t_id}/detalhe").status_code == 404

    def test_estranho_nao_edita_tarefa_pessoal_de_outro_mesmo_com_rbac_edit(self, app, db, client):
        with app.app_context():
            dono, estranho = self._dono_e_estranho_na_mesma_area()
            t = TarefaService.criar("Segredo", pessoal=True, ator_id=dono.id)
            t_id, estranho_id = t.id, estranho.id
        _login(client, estranho_id)
        # tarefas.edit não é suficiente — 2.13b bloqueia por ownership
        resp = client.post(f"/tarefas/{t_id}/editar", data={"titulo": "Hackeado"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).titulo == "Segredo"

    def test_estranho_nao_muda_status_de_pessoal_alheia(self, app, db, client):
        with app.app_context():
            dono, estranho = self._dono_e_estranho_na_mesma_area()
            t = TarefaService.criar("Segredo", pessoal=True, ator_id=dono.id)
            t_id, estranho_id = t.id, estranho.id
        _login(client, estranho_id)
        client.post(f"/tarefas/{t_id}/status", data={"status": "CONCLUIDA"})
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.ABERTA

    def test_estranho_nao_deleta_pessoal_alheia(self, app, db, client):
        with app.app_context():
            dono, estranho = self._dono_e_estranho_na_mesma_area()
            t = TarefaService.criar("Segredo", pessoal=True, ator_id=dono.id)
            t_id, estranho_id = t.id, estranho.id
        _login(client, estranho_id)
        client.post(f"/tarefas/{t_id}/deletar")
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).deleted_at is None

    def test_dono_edita_a_propria_pessoal_normalmente(self, app, db, client):
        with app.app_context():
            dono, _ = self._dono_e_estranho_na_mesma_area()
            t = TarefaService.criar("Original", pessoal=True, ator_id=dono.id)
            t_id, dono_id = t.id, dono.id
        _login(client, dono_id)
        resp = client.post(f"/tarefas/{t_id}/editar", data={"titulo": "Editado"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).titulo == "Editado"

    def test_supervisor_ve_mas_nao_edita_pessoal_do_subordinado(self, app, db, client):
        with app.app_context():
            dono, supervisor = self._dono_e_estranho_na_mesma_area()
            TarefaService.definir_nivel(supervisor.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(dono.id, supervisor.id, ator_id=None)
            t = TarefaService.criar("Do subordinado", pessoal=True, ator_id=dono.id)
            t_id, supervisor_id = t.id, supervisor.id
        _login(client, supervisor_id)

        assert client.get(f"/tarefas/{t_id}/detalhe").status_code == 200

        resp = client.get(f"/tarefas/{t_id}/editar")
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).titulo == "Do subordinado"

    def test_view_all_nao_bypassa_pessoal_alheia(self, app, db, client):
        with app.app_context():
            _db.session.add(Role(nome="root_va", descricao="x", is_super_admin=True, ativo=True))
            dono = Funcionario(nome="Dono", cpf="52998224725", ativo=True)
            role_all = _role("gestor_va", ("view", "view_all"))
            gestor = Funcionario(nome="Gestor", cpf="11144477735", ativo=True, role_id=role_all.id)
            _db.session.add_all([dono, gestor])
            _db.session.commit()
            t = TarefaService.criar("Privadíssima", pessoal=True, ator_id=dono.id)
            t_id, gestor_id = t.id, gestor.id
        _login(client, gestor_id)
        assert client.get(f"/tarefas/{t_id}/detalhe").status_code == 404


class TestMinhasTarefasParidade:
    """2.13b: Minhas Tarefas reusa o quadro — kanban + período, não lista."""

    def test_tem_kanban_e_colunas(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Pessoal aberta", pessoal=True, ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "kb-grid" in corpo
        assert "Não iniciada" in corpo
        assert "Em andamento" in corpo
        assert "Pessoal aberta" in corpo

    def test_tarefa_cai_na_coluna_do_status(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Em progresso", pessoal=True, ator_id=f.id)
            TarefaService.mudar_status(t.id, "EM_ANDAMENTO", ator_id=f.id)
            fid, t_id = f.id, t.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert f'data-tarefa-id="{t_id}" data-status="EM_ANDAMENTO"' in corpo

    def test_navegador_de_periodo_aponta_para_minhas(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        assert "Semana de 27/07 a 02/08" in corpo
        # as setas navegam dentro de /tarefas/minhas, não do quadro de equipe
        assert "/tarefas/minhas?ref=2026-07-22" in corpo   # anterior
        assert "/tarefas/minhas?ref=2026-08-05" in corpo   # seguinte

    def test_filtro_de_periodo_recorta_as_pessoais(self, app, db, client):
        """O recorte de período (2.13a) tira o card do kanban — mas o acerto de
        contas (2.14f) não usa esse filtro: uma tarefa vencida continua vencida
        não importa qual semana o navegador de período está mostrando."""
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Fora da janela", pessoal=True, ator_id=f.id,
                                prazo=date(2026, 1, 15))
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        assert '<p class="kb-titulo">Fora da janela</p>' not in corpo
        assert "Fora da janela" in corpo, "some do kanban, mas deve seguir no acerto de contas"

    def test_nao_mostra_filtros_de_equipe(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert 'name="equipe_id"' not in corpo
        assert 'name="responsavel_id"' not in corpo
        assert 'name="periodo"' in corpo          # período continua valendo

    def test_quadro_de_equipe_mantem_os_filtros(self, app, db, client):
        """O filtro por equipe virou o seletor proeminente de abas (2.10e) —
        não é mais um <select>, mas os links continuam levando `equipe_id` na URL."""
        with app.app_context():
            membro_a_id, _, _ = _cenario_duas_equipes()
        _login(client, membro_a_id)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert 'kb-equipes-nav' in corpo
        assert 'equipe_id=' in corpo
        assert 'name="responsavel_id"' in corpo

    def test_botao_nova_aponta_para_pessoal(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/minhas").get_data(as_text=True)
        assert "/tarefas/nova?pessoal=1" in corpo


class TestEdicaoComPropagacaoParaMolde:
    """D32 — os dois caminhos do diálogo de edição, no endpoint."""

    def _rotina_com_ocorrencia(self):
        from datetime import date as _date
        from app.services.tarefa_molde_service import TarefaMoldeService
        f = _com_permissoes_completas()
        m = TarefaMoldeService.criar(
            "Título do molde", "SEMANA", data_inicio=_date(2026, 8, 3), ator_id=f.id
        )
        t = TarefaMoldeService.gerar_ocorrencia(m.id, referencia=_date(2026, 8, 5))
        _db.session.commit()
        return f.id, m.id, t.id

    def test_sem_flag_altera_so_a_ocorrencia(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid, m_id, t_id = self._rotina_com_ocorrencia()
        _login(client, fid)
        resp = client.post(f"/tarefas/{t_id}/editar", data={"titulo": "Só esta semana"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).titulo == "Só esta semana"
            assert _db.session.get(TarefaMolde, m_id).titulo == "Título do molde"

    def test_com_flag_propaga_para_o_molde(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid, m_id, t_id = self._rotina_com_ocorrencia()
        _login(client, fid)
        resp = client.post(
            f"/tarefas/{t_id}/editar",
            data={"titulo": "Vale para as próximas", "update_molde": "1"},
        )
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(TarefaMolde, m_id).titulo == "Vale para as próximas"

    def test_flag_em_tarefa_avulsa_e_ignorada_sem_erro(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Avulsa", ator_id=f.id)
            fid, t_id = f.id, t.id
        _login(client, fid)
        resp = client.post(
            f"/tarefas/{t_id}/editar", data={"titulo": "Editada", "update_molde": "1"}
        )
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).titulo == "Editada"


class TestUIRotinas:
    """UI de rotina recorrente (2.14b): escopo, permissão e os dois níveis de acesso."""

    def _ator(self, acoes=("view", "create", "edit")):
        _db.session.add(Role(nome="root_rot", descricao="x", is_super_admin=True, ativo=True))
        role = _role("op_rot", acoes)
        f = Funcionario(nome="Operador", cpf="52998224725", ativo=True, role_id=role.id)
        _db.session.add(f)
        _db.session.commit()
        return f

    def test_lista_exige_sessao(self, app, db, client):
        assert client.get("/tarefas/rotinas").status_code == 302

    def test_lista_abre_vazia(self, app, db, client):
        with app.app_context():
            fid = self._ator().id
        _login(client, fid)
        resp = client.get("/tarefas/rotinas")
        assert resp.status_code == 200
        assert "Nenhuma rotina ainda" in resp.get_data(as_text=True)

    def test_cria_rotina_pessoal_sem_gerenciar_rotinas(self, app, db, client):
        """D35 + 2.13b: autogerenciamento não pode depender de permissão de coordenação."""
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid = self._ator(("view", "create", "edit")).id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={
            "titulo": "Revisar meu plano", "repetir": "1",
            "repetir_periodo": "SEMANA", "pessoal": "1",
        })
        assert resp.status_code == 302
        with app.app_context():
            m = _db.session.query(TarefaMolde).filter_by(titulo="Revisar meu plano").one()
            assert m.pessoal is True
            assert m.equipe_id is None

    def test_rotina_de_equipe_bloqueada_sem_permissao(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Cozinha", ator_id=None)
            fid, eq_id = self._ator(("view", "create", "edit")).id, eq.id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={
            "titulo": "Limpeza semanal", "repetir": "1",
            "repetir_periodo": "SEMANA", "equipe_id": str(eq_id),
        })
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.query(TarefaMolde).count() == 0

    def test_rotina_de_equipe_permitida_com_gerenciar_rotinas(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Cozinha", ator_id=None)
            fid = self._ator(("view", "create", "edit", "gerenciar_rotinas")).id
            eq_id = eq.id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={
            "titulo": "Limpeza semanal", "repetir": "1",
            "repetir_periodo": "SEMANA", "equipe_id": str(eq_id),
        })
        assert resp.status_code == 302
        with app.app_context():
            m = _db.session.query(TarefaMolde).one()
            assert m.equipe_id == eq_id
            assert m.pessoal is False

    def test_rotina_pessoal_de_outro_nao_aparece_nem_abre(self, app, db, client):
        """A receita herda a privacidade da ocorrência: se a tarefa é privada, o molde também."""
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            _db.session.add(Role(nome="root_rot2", descricao="x", is_super_admin=True, ativo=True))
            role = _role("op_rot2", ("view", "create", "edit", "view_all"))
            dono = Funcionario(nome="Dono", cpf="52998224725", ativo=True, role_id=role.id)
            bisbilhoteiro = Funcionario(nome="Outro", cpf="11144477735", ativo=True, role_id=role.id)
            _db.session.add_all([dono, bisbilhoteiro])
            _db.session.commit()
            m = TarefaMoldeService.criar("Assunto meu", "SEMANA", pessoal=True, ator_id=dono.id)
            outro_id, m_id = bisbilhoteiro.id, m.id

        _login(client, outro_id)
        corpo = client.get("/tarefas/rotinas").get_data(as_text=True)
        assert "Assunto meu" not in corpo, "view_all não pode furar a privacidade da receita"
        assert client.get(f"/tarefas/rotinas/{m_id}/editar").status_code == 302

    def test_gerar_agora_cria_ocorrencia_e_e_idempotente(self, app, db, client):
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            fid = self._ator().id
            m = TarefaMoldeService.criar("Minha rotina", "SEMANA", pessoal=True, ator_id=fid)
            m_id = m.id
        _login(client, fid)
        client.post(f"/tarefas/rotinas/{m_id}/gerar")
        client.post(f"/tarefas/rotinas/{m_id}/gerar")
        with app.app_context():
            assert _db.session.query(Tarefa).filter_by(molde_id=m_id).count() == 1

    def test_encerrar_e_retomar_recorrencia(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            fid = self._ator().id
            m_id = TarefaMoldeService.criar("Minha rotina", "SEMANA", pessoal=True, ator_id=fid).id
        _login(client, fid)
        client.post(f"/tarefas/rotinas/{m_id}/alternar")
        with app.app_context():
            assert _db.session.get(TarefaMolde, m_id).ativo is False
        client.post(f"/tarefas/rotinas/{m_id}/alternar")
        with app.app_context():
            assert _db.session.get(TarefaMolde, m_id).ativo is True

    def test_form_de_tarefa_de_rotina_oferece_os_dois_alcances(self, app, db, client):
        """D32 na tela: sem a escolha, toda correção vaza (ou nunca vaza)."""
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            fid = self._ator().id
            m = TarefaMoldeService.criar("Minha rotina", "SEMANA", pessoal=True, ator_id=fid)
            t = TarefaMoldeService.gerar_ocorrencia(m.id)
            t_id = t.id
        _login(client, fid)
        corpo = client.get(f"/tarefas/{t_id}/editar").get_data(as_text=True)
        assert 'name="update_molde"' in corpo
        assert "Só esta ocorrência" in corpo
        assert "Esta e as próximas" in corpo

    def test_form_de_tarefa_avulsa_nao_mostra_o_dialogo(self, app, db, client):
        with app.app_context():
            fid = self._ator().id
            t_id = TarefaService.criar("Avulsa", ator_id=fid).id
        _login(client, fid)
        corpo = client.get(f"/tarefas/{t_id}/editar").get_data(as_text=True)
        assert 'name="update_molde"' not in corpo

    def test_checklist_modelo_faz_round_trip_pela_tela(self, app, db, client):
        """O textarea junta os itens com quebra de linha real, não '\\n' literal.

        Se o Jinja emitisse a barra-n literal, reabrir e salvar a rotina
        colapsaria o checklist inteiro num item só — falha silenciosa que só
        apareceria na segunda edição.
        """
        import re as _re
        from app.models.tarefa import TarefaMolde
        from app.services.tarefa_molde_service import TarefaMoldeService
        with app.app_context():
            fid = self._ator().id
            m_id = TarefaMoldeService.criar(
                "R", "SEMANA", pessoal=True,
                checklist=["Item A", "Item B", "Item C"], ator_id=fid,
            ).id
        _login(client, fid)

        corpo = client.get(f"/tarefas/rotinas/{m_id}/editar").get_data(as_text=True)
        textarea = _re.search(
            r'<textarea[^>]*name="checklist"[^>]*>(.*?)</textarea>', corpo, _re.S
        ).group(1)
        assert "\\n" not in textarea

        client.post(f"/tarefas/rotinas/{m_id}/editar",
                    data={"titulo": "R", "pessoal": "1", "checklist": textarea})
        with app.app_context():
            itens = [i.descricao for i in _db.session.get(TarefaMolde, m_id).checklist_modelo]
            assert itens == ["Item A", "Item B", "Item C"]

    def test_criacao_unificada_gera_molde_e_primeira_ocorrencia(self, app, db, client):
        """2.14d: para o usuário é "criar uma tarefa"; o molde é implementação."""
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid = self._ator().id
        _login(client, fid)
        client.post("/tarefas/nova", data={
            "titulo": "Conferir estoque", "repetir": "1",
            "repetir_periodo": "SEMANA", "pessoal": "1",
        })
        with app.app_context():
            m = _db.session.query(TarefaMolde).one()
            ocorrencias = _db.session.query(Tarefa).filter_by(molde_id=m.id).all()
            assert len(ocorrencias) == 1, "a primeira ocorrência nasce junto com a rotina"
            assert ocorrencias[0].titulo == "Conferir estoque"
            assert ocorrencias[0].periodo_tipo.value == "SEMANA"

    def test_sem_repetir_cria_tarefa_avulsa_sem_molde(self, app, db, client):
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid = self._ator().id
        _login(client, fid)
        client.post("/tarefas/nova", data={"titulo": "Só uma vez", "pessoal": "1"})
        with app.app_context():
            assert _db.session.query(TarefaMolde).count() == 0
            t = _db.session.query(Tarefa).filter_by(titulo="Só uma vez").one()
            assert t.molde_id is None

    def test_responsaveis_vao_para_a_primeira_ocorrencia(self, app, db, client):
        """D34 — o molde não congela pessoas, mas o que foi digitado não se perde."""
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            eq = OrganizacaoService.criar_equipe("Cozinha", ator_id=None)
            ator = self._ator(("view", "create", "edit", "atribuir", "gerenciar_rotinas"))
            colega = Funcionario(nome="Colega", cpf="11144477735", ativo=True)
            _db.session.add(colega)
            _db.session.commit()
            fid, eq_id, colega_id = ator.id, eq.id, colega.id
        _login(client, fid)
        client.post("/tarefas/nova", data={
            "titulo": "Limpeza", "repetir": "1", "repetir_periodo": "SEMANA",
            "equipe_id": str(eq_id), "responsaveis": [str(colega_id)],
        })
        with app.app_context():
            m = _db.session.query(TarefaMolde).one()
            t = _db.session.query(Tarefa).filter_by(molde_id=m.id).one()
            assert [r.funcionario_id for r in t.responsaveis] == [colega_id]
            # a receita continua sem pessoa: a próxima semana nasce para a equipe
            assert not hasattr(m, "responsaveis") or m.equipe_id == eq_id

    def test_data_inicio_futura_cria_rotina_sem_tarefa_e_avisa(self, app, db, client):
        """Dizer "tarefa criada" seria mentira — ela não está em quadro nenhum."""
        from datetime import timedelta as _td
        from app.models.tarefa import TarefaMolde
        with app.app_context():
            fid = self._ator().id
        _login(client, fid)
        futuro = (date.today() + _td(days=60)).isoformat()
        resp = client.post("/tarefas/nova", data={
            "titulo": "Rotina futura", "repetir": "1", "repetir_periodo": "SEMANA",
            "pessoal": "1", "repetir_inicio": futuro,
        }, follow_redirects=True)
        assert resp.status_code == 200
        with app.app_context():
            m = _db.session.query(TarefaMolde).one()
            assert _db.session.query(Tarefa).filter_by(molde_id=m.id).count() == 0
        assert "A primeira tarefa nasce quando o período" in resp.get_data(as_text=True)

    def test_toggle_repetir_escondido_sem_permissao_de_equipe(self, app, db, client):
        with app.app_context():
            fid = self._ator(("view", "create", "edit")).id
        _login(client, fid)
        corpo = client.get("/tarefas/nova").get_data(as_text=True)
        assert 'id="bloco-repetir-wrap"' in corpo
        assert "TF_PODE_ROTINA_EQUIPE = false" in corpo

    def test_toggle_repetir_liberado_com_gerenciar_rotinas(self, app, db, client):
        with app.app_context():
            fid = self._ator(("view", "create", "edit", "gerenciar_rotinas")).id
        _login(client, fid)
        corpo = client.get("/tarefas/nova").get_data(as_text=True)
        assert "TF_PODE_ROTINA_EQUIPE = true" in corpo
        assert "Repetir esta tarefa" in corpo

    def test_avisa_quando_a_primeira_ocorrencia_ja_vence(self, app, db, client):
        """Rotina diária criada hoje vence hoje — o usuário precisa saber, sem ser bloqueado."""
        with app.app_context():
            fid = self._ator().id
        _login(client, fid)
        resp = client.post("/tarefas/nova", data={
            "titulo": "Abertura", "repetir": "1",
            "repetir_periodo": "DIA", "pessoal": "1",
        }, follow_redirects=True)
        corpo = resp.get_data(as_text=True)
        assert "criada e configurada para repetir" in corpo
        assert "o período atual já está terminando" in corpo


class TestAcertoDeContas:
    """2.14f — faixa não-bloqueante, e as rotas de estender/descartar."""

    def test_faixa_aparece_no_quadro_com_avulsa_vencida(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Venceu ontem", ator_id=f.id, prazo=date(2020, 1, 1))
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert "ac-faixa" in corpo
        assert "Acerto de contas" in corpo
        assert "Venceu ontem" in corpo
        assert 'name="novo_prazo"' in corpo
        assert 'name="motivo"' in corpo

    def test_sem_pendencia_nao_mostra_faixa(self, app, db, client):
        with app.app_context():
            fid = _com_permissoes_completas().id
        _login(client, fid)
        corpo = client.get("/tarefas/").get_data(as_text=True)
        assert '<details class="ac-faixa">' not in corpo

    def test_estender_atualiza_prazo(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Venceu", ator_id=f.id, prazo=date(2020, 1, 1))
            fid, t_id = f.id, t.id
        _login(client, fid)
        resp = client.post(f"/tarefas/{t_id}/estender", data={"novo_prazo": "2027-06-01"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).prazo == date(2027, 6, 1)

    def test_estender_data_invalida_nao_quebra(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Venceu", ator_id=f.id, prazo=date(2020, 1, 1))
            fid, t_id = f.id, t.id
        _login(client, fid)
        resp = client.post(f"/tarefas/{t_id}/estender", data={"novo_prazo": "lixo"})
        assert resp.status_code == 302
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).prazo == date(2020, 1, 1)

    def test_descartar_cancela_e_grava_motivo(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Venceu", ator_id=f.id, prazo=date(2020, 1, 1))
            fid, t_id = f.id, t.id
        _login(client, fid)
        resp = client.post(f"/tarefas/{t_id}/descartar", data={"motivo": "Não é mais necessária"})
        assert resp.status_code == 302
        with app.app_context():
            tarefa = _db.session.get(Tarefa, t_id)
            assert tarefa.status == StatusTarefa.CANCELADA
            comentarios = _db.session.query(TarefaComentario).filter_by(tarefa_id=t_id).all()
            assert any("Não é mais necessária" in c.texto for c in comentarios)

    def test_descartar_sem_motivo_nao_altera_status(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            t = TarefaService.criar("Venceu", ator_id=f.id, prazo=date(2020, 1, 1))
            fid, t_id = f.id, t.id
        _login(client, fid)
        client.post(f"/tarefas/{t_id}/descartar", data={"motivo": ""})
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).status == StatusTarefa.ABERTA

    def test_estender_fora_do_escopo_nao_altera(self, app, db, client):
        with app.app_context():
            membro_a_id, _, t_b_id = _cenario_duas_equipes()
        _login(client, membro_a_id)
        client.post(f"/tarefas/{t_b_id}/estender", data={"novo_prazo": "2027-06-01"})
        with app.app_context():
            assert _db.session.get(Tarefa, t_b_id).prazo is None

    def test_estender_tarefa_pessoal_alheia_e_negado(self, app, db, client):
        """D25: quem está acima na árvore vê e comenta a pessoal, mas não gerencia."""
        with app.app_context():
            area = Area(name="Cozinha", slug="cozinha-ac-2-14f")
            _db.session.add(area)
            _db.session.flush()
            role = _role("op_ac_d25", ("view", "edit"))
            chefe = Funcionario(nome="Chefe", cpf="52998224725", ativo=True,
                                role_id=role.id, area_id=area.id)
            base = Funcionario(nome="Base", cpf="11144477735", ativo=True,
                               role_id=role.id, area_id=area.id)
            _db.session.add_all([chefe, base])
            _db.session.flush()
            TarefaService.definir_nivel(chefe.id, "SUPERVISOR", ator_id=None)
            TarefaService.definir_supervisor(base.id, chefe.id, ator_id=None)
            t = TarefaService.criar("Pessoal vencida", pessoal=True, ator_id=base.id,
                                    prazo=date(2020, 1, 1))
            chefe_id, t_id = chefe.id, t.id

        _login(client, chefe_id)
        client.post(f"/tarefas/{t_id}/estender", data={"novo_prazo": "2027-06-01"})
        with app.app_context():
            assert _db.session.get(Tarefa, t_id).prazo == date(2020, 1, 1)


class TestTerceiroRamoDoFiltroDePeriodo:
    """2.14g — tarefa sem periodo_referencia e sem prazo não pode sumir do
    quadro só porque alguém navegou por uma semana. Guard no nível de rota,
    complementar ao de service em test_tarefa_service.py."""

    def test_tarefa_sem_data_continua_no_kanban_com_periodo_ativo(self, app, db, client):
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Solta, sem data", ator_id=f.id)
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        assert '<p class="kb-titulo">Solta, sem data</p>' in corpo

    def test_tarefa_de_outra_semana_com_data_continua_fora(self, app, db, client):
        """O terceiro ramo não vira 'mostra tudo' — só protege quem não tem data."""
        with app.app_context():
            f = _com_permissoes_completas()
            TarefaService.criar("Semana passada", ator_id=f.id, prazo=date(2026, 1, 1))
            fid = f.id
        _login(client, fid)
        corpo = client.get("/tarefas/?periodo=SEMANA&ref=2026-07-29").get_data(as_text=True)
        assert '<p class="kb-titulo">Semana passada</p>' not in corpo
