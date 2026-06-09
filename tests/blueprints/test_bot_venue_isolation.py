# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes HTTP e administrativos do Bot Intelligence por local."""

from __future__ import annotations

import json

import pytest

from app.models.bot_intelligence import BotIntelligence
from app.models.funcionario import Funcionario
from app.models.reservas import ReservaSource
from app.models.role import Role
from app.services.bot_venue_config_service import BotVenueConfigService


VALID_KEY = "test-bot-key-venue-isolation"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict[str, str]:
    return {"X-Bot-Api-Key": VALID_KEY}


def _seed_sources(db):
    cachoeira = ReservaSource(
        name="Cachoeira",
        display_name="Cachoeira do Girassol",
        inbox_id=2,
        is_active=True,
    )
    vinhedo = ReservaSource(
        name="Vinhedo",
        display_name="Vinhedo Girassol",
        inbox_id=3,
        is_active=True,
    )
    db.session.add_all([cachoeira, vinhedo])
    db.session.flush()
    db.session.add_all([
        BotIntelligence(source_id=cachoeira.id, category="geral"),
        BotIntelligence(source_id=vinhedo.id, category="geral"),
    ])
    db.session.commit()
    return cachoeira, vinhedo


def _login_admin(client, db):
    role = Role(nome="super_admin", is_super_admin=True, ativo=True)
    db.session.add(role)
    db.session.flush()
    funcionario = Funcionario(
        nome="Admin",
        cpf="52998224725",
        ativo=True,
        role_id=role.id,
    )
    db.session.add(funcionario)
    db.session.commit()
    with client.session_transaction() as session:
        session["funcionario_id"] = funcionario.id


def test_agent_routing_retorna_configuracao_do_local(client, db):
    cachoeira, vinhedo = _seed_sources(db)
    BotVenueConfigService.atualizar(
        cachoeira.id,
        agent_routing_json=json.dumps([{"tipo": "reservas"}]),
    )
    BotVenueConfigService.atualizar(
        vinhedo.id,
        agent_routing_json=json.dumps([{"tipo": "eventos"}]),
    )

    response_cachoeira = client.get(
        "/api/v1/bot/agent-routing?inbox_id=2",
        headers=_headers(),
    )
    response_vinhedo = client.get(
        "/api/v1/bot/agent-routing?inbox_id=3",
        headers=_headers(),
    )

    assert response_cachoeira.get_json()["data"] == [{"tipo": "reservas"}]
    assert response_vinhedo.get_json()["data"] == [{"tipo": "eventos"}]


def test_status_do_bot_e_independente_por_local(client, db):
    cachoeira, vinhedo = _seed_sources(db)
    BotVenueConfigService.atualizar(cachoeira.id, is_active=True)
    BotVenueConfigService.atualizar(vinhedo.id, is_active=False)

    response_cachoeira = client.get(
        "/api/v1/bot/status?inbox_id=2",
        headers=_headers(),
    )
    response_vinhedo = client.get(
        "/api/v1/bot/status?inbox_id=3",
        headers=_headers(),
    )

    assert response_cachoeira.get_json()["bot_ativo"] is True
    assert response_vinhedo.get_json()["bot_ativo"] is False


def test_painel_exibe_abas_e_filtra_categorias(client, db):
    cachoeira, vinhedo = _seed_sources(db)
    db.session.add(
        BotIntelligence(source_id=cachoeira.id, category="churrasqueira")
    )
    db.session.commit()
    _login_admin(client, db)

    response = client.get(
        f"/admin/configuracoes/bot?source_id={vinhedo.id}"
    )

    assert response.status_code == 200
    assert b"Cachoeira do Girassol" in response.data
    assert b"Vinhedo Girassol" in response.data
    assert b"card-geral" in response.data
    assert b"card-churrasqueira" not in response.data


def test_formulario_global_salva_apenas_local_selecionado(client, db):
    cachoeira, vinhedo = _seed_sources(db)
    _login_admin(client, db)

    response = client.post(
        "/admin/configuracoes/bot/global-rules/salvar",
        data={
            "source_id": str(vinhedo.id),
            "section_title[]": ["Identidade"],
            "section_text[]": ["Regra exclusiva do Vinhedo."],
        },
    )

    assert response.status_code == 302
    assert f"source_id={vinhedo.id}" in response.location
    vinhedo_config = BotVenueConfigService.obter_ou_criar(vinhedo.id)
    cachoeira_config = BotVenueConfigService.obter_ou_criar(cachoeira.id)
    assert "Regra exclusiva do Vinhedo" in vinhedo_config.global_rules_json
    assert not cachoeira_config.global_rules_json


def test_criacao_de_categoria_fica_no_local_selecionado(client, db):
    cachoeira, vinhedo = _seed_sources(db)
    _login_admin(client, db)

    response = client.post(
        "/admin/configuracoes/bot/criar",
        data={"source_id": str(vinhedo.id), "category": "eventos"},
    )

    assert response.status_code == 302
    assert db.session.query(BotIntelligence).filter_by(
        source_id=vinhedo.id,
        category="eventos",
    ).count() == 1
    assert db.session.query(BotIntelligence).filter_by(
        source_id=cachoeira.id,
        category="eventos",
    ).count() == 0
