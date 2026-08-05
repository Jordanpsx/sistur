# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes de integração — kill switch e modelo da IA em /admin/configuracoes/."""

from __future__ import annotations

import pytest

from app.extensions import db as _db
from app.models.funcionario import Funcionario
from app.models.role import Role
from app.services.configuracao_service import (
    CHAVE_IA_HABILITADO,
    CHAVE_IA_MODELO,
    ConfiguracaoService,
)


def _criar_funcionario(role: Role, cpf: str) -> Funcionario:
    f = Funcionario(nome="Operador Config", cpf=cpf, ativo=True, role_id=role.id)
    _db.session.add(f)
    _db.session.commit()
    return f


@pytest.fixture
def client_super(app, client, db):
    with app.app_context():
        role = Role(nome="super_admin", descricao="Total", is_super_admin=True, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        fid = _criar_funcionario(role, "52998224725").id
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid
    return client


@pytest.fixture
def client_comum(app, client, db):
    with app.app_context():
        role = Role(nome="funcionario", descricao="Básico", is_super_admin=False, ativo=True)
        _db.session.add(role)
        _db.session.flush()
        fid = _criar_funcionario(role, "07699220030").id
    with client.session_transaction() as sess:
        sess["funcionario_id"] = fid
    return client


# ---------------------------------------------------------------------------
# Painel exibe a aba IA
# ---------------------------------------------------------------------------

def test_index_exibe_tab_ia_com_estado_padrao_ligado(client_super):
    resp = client_super.get("/admin/configuracoes/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Assistente IA" in html
    assert 'id="switch-ia"' in html


# ---------------------------------------------------------------------------
# Toggle do kill switch
# ---------------------------------------------------------------------------

def test_toggle_ia_sem_super_admin_403(client_comum):
    assert client_comum.post("/admin/configuracoes/ia/toggle").status_code == 403


def test_toggle_ia_inverte_estado(client_super):
    with client_super.application.app_context():
        assert ConfiguracaoService.get(CHAVE_IA_HABILITADO, True) is True

    resp = client_super.post("/admin/configuracoes/ia/toggle")
    assert resp.status_code == 200
    assert resp.get_json() == {"habilitado": False}

    with client_super.application.app_context():
        assert ConfiguracaoService.get(CHAVE_IA_HABILITADO, True) is False

    # Segunda chamada liga de novo (idempotente na direção oposta)
    resp2 = client_super.post("/admin/configuracoes/ia/toggle")
    assert resp2.get_json() == {"habilitado": True}


# ---------------------------------------------------------------------------
# Salvar modelo
# ---------------------------------------------------------------------------

def test_salvar_ia_modelo_sem_super_admin_403(client_comum):
    resp = client_comum.post("/admin/configuracoes/ia/modelo", data={"ia_modelo": "gpt-4o"})
    assert resp.status_code == 403


def test_salvar_ia_modelo_grava_valor(client_super):
    resp = client_super.post(
        "/admin/configuracoes/ia/modelo", data={"ia_modelo": "gpt-4o"}, follow_redirects=True
    )
    assert resp.status_code == 200
    with client_super.application.app_context():
        assert ConfiguracaoService.get(CHAVE_IA_MODELO) == "gpt-4o"

    html = resp.get_data(as_text=True)
    assert "Modelo da IA atualizado para gpt-4o" in html


def test_salvar_ia_modelo_vazio_restaura_padrao(client_super):
    with client_super.application.app_context():
        ConfiguracaoService.set(CHAVE_IA_MODELO, "gpt-4o", ator_id=None)

    resp = client_super.post(
        "/admin/configuracoes/ia/modelo", data={"ia_modelo": ""}, follow_redirects=True
    )
    assert resp.status_code == 200
    with client_super.application.app_context():
        assert ConfiguracaoService.get(CHAVE_IA_MODELO) is None

    html = resp.get_data(as_text=True)
    assert "restaurado para o padrão" in html
