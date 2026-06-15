# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do fluxo de escalação para atendimento humano.

Cobre os três endpoints que o n8n chama durante a ferramenta EscalarParaHumano:
  1. GET  /api/v1/bot/agent-routing?inbox_id=X  — retorna team_id configurado
  2. POST /api/v1/bot/conversations/upsert-state — marca handoff_required=True
  3. POST /api/v1/bot/escalations/log           — registra a pergunta não respondida

Diagnóstico da falha original (conversa 829):
  O n8n chamava /agent-routing SEM passar inbox_id, causando 400 silenciado pelo
  try/catch → team_id permanecia null → bloco `if (team_id)` pulava a atribuição
  no Chatwoot → operador tinha que mover o chat manualmente.
"""

from __future__ import annotations

import json

import pytest

from app.models.bot_conversation_state import BotConversationState
from app.models.bot_escalation_log import BotEscalationLog
from app.models.bot_intelligence import BotIntelligence
from app.models.reservas import ReservaSource
from app.services.bot_venue_config_service import BotVenueConfigService


VALID_KEY = "test-bot-key-escalation"
CONV_ID = "chatwoot-conv-829"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict[str, str]:
    return {"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"}


def _seed_source(db, inbox_id: int = 2) -> ReservaSource:
    source = ReservaSource(
        name="Cachoeira",
        display_name="Cachoeira do Girassol",
        inbox_id=inbox_id,
        is_active=True,
    )
    db.session.add(source)
    db.session.flush()
    db.session.add(BotIntelligence(source_id=source.id, category="geral"))
    db.session.commit()
    return source


# ---------------------------------------------------------------------------
# 1. agent-routing — retorna team_id corretamente via inbox_id
# ---------------------------------------------------------------------------

def test_agent_routing_retorna_team_id_pelo_inbox(client, db):
    """Endpoint deve retornar a regra com team_id quando inbox_id é passado.

    Este é o teste central do bug: o n8n precisa passar inbox_id para obter
    o team_id e poder atribuir o time correto no Chatwoot.
    """
    source = _seed_source(db, inbox_id=2)
    BotVenueConfigService.atualizar(
        source.id,
        agent_routing_json=json.dumps([{
            "tipo": "geral",
            "label": "Atendimento humano",
            "agente_id": None,
            "agente_nome": "",
            "team_id": 1,
            "team_nome": "atendimento cachoeira",
            "keywords": ["geral"],
        }]),
    )

    resp = client.get("/api/v1/bot/agent-routing?inbox_id=2", headers=_headers())

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "success"
    assert len(data["data"]) == 1
    regra = data["data"][0]
    assert regra["team_id"] == 1
    assert regra["team_nome"] == "atendimento cachoeira"


def test_agent_routing_sem_inbox_id_retorna_400(client, db):
    """Chamada sem inbox_id nem source_id deve retornar 400.

    Documenta o comportamento que causava o bug: o n8n fazia essa chamada
    sem parâmetros e recebia 400, que era silenciado pelo try/catch.
    """
    _seed_source(db)

    resp = client.get("/api/v1/bot/agent-routing", headers=_headers())

    assert resp.status_code == 400
    assert "source_id" in resp.get_json()["message"] or "inbox_id" in resp.get_json()["message"]


def test_agent_routing_inbox_id_inexistente_retorna_400(client, db):
    """inbox_id que não existe em nenhum ReservaSource retorna 400."""
    _seed_source(db, inbox_id=2)

    resp = client.get("/api/v1/bot/agent-routing?inbox_id=99", headers=_headers())

    assert resp.status_code == 400
    assert "inbox_id" in resp.get_json()["message"]


def test_agent_routing_sem_regras_retorna_lista_vazia(client, db):
    """Venue ativo sem agent_routing_json configurado retorna lista vazia (não 404)."""
    _seed_source(db, inbox_id=2)

    resp = client.get("/api/v1/bot/agent-routing?inbox_id=2", headers=_headers())

    assert resp.status_code == 200
    assert resp.get_json()["data"] == []


# ---------------------------------------------------------------------------
# 2. escalations/log — registra a pergunta não respondida
# ---------------------------------------------------------------------------

def test_escalation_log_cria_registro(client, db):
    """POST /escalations/log deve criar um BotEscalationLog com status pending."""
    resp = client.post(
        "/api/v1/bot/escalations/log",
        headers=_headers(),
        json={
            "conversation_id": CONV_ID,
            "inbox_id": 2,
            "pergunta_cliente": "Quanto custa a entrada?",
            "descricao_bot": "Cliente perguntou sobre preço fora de temporada",
        },
    )

    assert resp.status_code == 201
    data = resp.get_json()
    assert data["status"] == "success"
    assert isinstance(data["id"], int)

    entry = BotEscalationLog.query.get(data["id"])
    assert entry is not None
    assert entry.conversation_id == CONV_ID
    assert entry.inbox_id == 2
    assert entry.pergunta_cliente == "Quanto custa a entrada?"
    assert entry.status == "pending"


def test_escalation_log_sem_conversation_id_retorna_400(client, db):
    """conversation_id é obrigatório."""
    resp = client.post(
        "/api/v1/bot/escalations/log",
        headers=_headers(),
        json={"pergunta_cliente": "Pergunta sem contexto"},
    )

    assert resp.status_code == 400
    assert BotEscalationLog.query.count() == 0


def test_escalation_log_status_pode_ser_atualizado(client, db):
    """Após resolução, operador pode marcar como resolved ou added_to_catalog."""
    resp_create = client.post(
        "/api/v1/bot/escalations/log",
        headers=_headers(),
        json={"conversation_id": CONV_ID, "inbox_id": 2},
    )
    esc_id = resp_create.get_json()["id"]

    resp_patch = client.patch(
        f"/api/v1/bot/escalations/{esc_id}/status",
        headers=_headers(),
        json={"status": "resolved"},
    )

    assert resp_patch.status_code == 200
    assert BotEscalationLog.query.get(esc_id).status == "resolved"


# ---------------------------------------------------------------------------
# 3. upsert-state com handoff_required — bot para de responder
# ---------------------------------------------------------------------------

def test_upsert_state_handoff_required_marca_conversa(client, db):
    """Após escalar, upsert-state com handoff_required=True deve ser persistido.

    O Filter do n8n verifica assignee_id no Chatwoot, mas o Sistur também
    controla o handoff via BotConversationState para bloquear respostas do bot.
    """
    resp = client.post(
        "/api/v1/bot/conversations/upsert-state",
        headers=_headers(),
        json={
            "provider": "chatwoot",
            "conversation_id": CONV_ID,
            "handoff_required": True,
            "current_step": "handoff_required",
            "metadata_json": {"handoff_reason": "cliente pediu humano"},
        },
    )

    assert resp.status_code in (200, 201)
    state = BotConversationState.query.filter_by(
        provider="chatwoot",
        conversation_id=CONV_ID,
    ).first()
    assert state is not None
    assert state.handoff_required is True
    assert state.current_step == "handoff_required"


def test_fluxo_completo_escalacao(client, db):
    """Simula os três passos que o n8n executa ao chamar EscalarParaHumano.

    1. GET agent-routing?inbox_id=2  → team_id presente
    2. POST upsert-state handoff_required=True
    3. POST escalations/log
    """
    source = _seed_source(db, inbox_id=2)
    BotVenueConfigService.atualizar(
        source.id,
        agent_routing_json=json.dumps([{
            "tipo": "geral",
            "label": "Atendimento",
            "team_id": 1,
            "team_nome": "atendimento cachoeira",
            "agente_id": None,
            "agente_nome": "",
            "keywords": ["geral"],
        }]),
    )

    # Passo 1 — busca team_id (correção do bug: inbox_id passado)
    resp_routing = client.get(
        "/api/v1/bot/agent-routing?inbox_id=2",
        headers=_headers(),
    )
    assert resp_routing.status_code == 200
    team_id = resp_routing.get_json()["data"][0]["team_id"]
    assert team_id == 1  # garante que team_id não é null

    # Passo 2 — marca handoff no Sistur
    resp_state = client.post(
        "/api/v1/bot/conversations/upsert-state",
        headers=_headers(),
        json={
            "provider": "chatwoot",
            "conversation_id": CONV_ID,
            "handoff_required": True,
            "current_step": "handoff_required",
            "metadata_json": {"handoff_reason": "teste", "handoff_source": "n8n_tool"},
        },
    )
    assert resp_state.status_code in (200, 201)

    # Passo 3 — loga a escalação
    resp_log = client.post(
        "/api/v1/bot/escalations/log",
        headers=_headers(),
        json={
            "conversation_id": CONV_ID,
            "inbox_id": 2,
            "pergunta_cliente": "quero falar com um humano",
            "descricao_bot": "cliente solicitou atendimento humano",
        },
    )
    assert resp_log.status_code == 201

    # Verificações finais
    state = BotConversationState.query.filter_by(conversation_id=CONV_ID).first()
    assert state.handoff_required is True

    log = BotEscalationLog.query.filter_by(conversation_id=CONV_ID).first()
    assert log is not None
    assert log.status == "pending"
    assert log.inbox_id == 2
