# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes dos endpoints de seleção e consulta de contextos ativos por conversa."""

from __future__ import annotations

import json

import pytest

from app.models.bot_context_topic import BotContextTopic
from app.models.bot_conversation_context import BotConversationContext
from app.models.bot_conversation_state import BotConversationState
from app.models.reservas import ReservaSource
from app.services.bot_conversation_context_service import BotConversationContextService

SELECT_ENDPOINT = "/api/v1/bot/contexts/select"
LIST_ENDPOINT = "/api/v1/bot/contexts"
EXPIRE_ENDPOINT = "/api/v1/bot/contexts/expire"
VALID_KEY = "test-bot-key-12345"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict[str, str]:
    return {"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"}


@pytest.fixture
def source(db):
    src = ReservaSource(name="Teste", display_name="Teste", is_active=True)
    db.session.add(src)
    db.session.flush()
    return src


@pytest.fixture
def topic(db, source):
    t = BotContextTopic(
        source_id=source.id,
        slug="comida",
        title="Alimentos",
        selector_summary="Regras de comida",
        content="Permitido levar alimentos.",
        topics_json=json.dumps(["comida"]),
        priority="operational",
        version=1,
        is_active=True,
    )
    db.session.add(t)
    db.session.flush()
    return t


@pytest.fixture
def topic2(db, source):
    t = BotContextTopic(
        source_id=source.id,
        slug="churrasqueira",
        title="Churrasqueiras",
        selector_summary="Regras de churrasqueira",
        content="Somente camping.",
        topics_json=json.dumps(["churrasqueira"]),
        priority="critical",
        version=1,
        is_active=True,
    )
    db.session.add(t)
    db.session.flush()
    return t


@pytest.fixture
def conv(db):
    state = BotConversationState(
        provider="chatwoot",
        conversation_id="conv-42",
    )
    db.session.add(state)
    db.session.commit()
    return state


# ---------------------------------------------------------------------------
# POST /api/v1/bot/contexts/select
# ---------------------------------------------------------------------------

class TestSelecionarContextos:
    def test_cria_contextos_ativos(self, client, db, topic, conv):
        resp = client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        assert resp.status_code == 201
        data = resp.get_json()
        assert data["status"] == "success"
        assert len(data["data"]) == 1
        assert data["data"][0]["state"] == "active"
        assert data["data"][0]["topic_slug"] == "comida"

    def test_invalida_ativos_anteriores(self, client, db, topic, topic2, conv):
        # Primeira seleção
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        # Segunda seleção — deve arquivar a anterior
        resp = client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic2.id]},
            headers=_headers(),
        )
        assert resp.status_code == 201

        with client.application.app_context():
            ativos = BotConversationContextService.ativos(conversation_state_id=conv.id)
            assert len(ativos) == 1
            assert ativos[0].topic_id == topic2.id

            historico = BotConversationContextService.historico(conversation_state_id=conv.id)
            estados = {c.topic_id: c.state for c in historico}
            assert estados[topic.id] == "historical"
            assert estados[topic2.id] == "active"

    def test_nao_invalida_quando_flag_false(self, client, db, topic, topic2, conv):
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        resp = client.post(
            SELECT_ENDPOINT,
            json={
                "conversation_id": "conv-42",
                "topic_ids": [topic2.id],
                "invalidar_anteriores": False,
            },
            headers=_headers(),
        )
        assert resp.status_code == 201
        with client.application.app_context():
            ativos = BotConversationContextService.ativos(conversation_state_id=conv.id)
            assert len(ativos) == 2

    def test_persiste_confidence(self, client, db, topic, conv):
        resp = client.post(
            SELECT_ENDPOINT,
            json={
                "conversation_id": "conv-42",
                "topic_ids": [topic.id],
                "confidences": {str(topic.id): 0.92},
                "origin": "selector",
            },
            headers=_headers(),
        )
        assert resp.status_code == 201
        assert resp.get_json()["data"][0]["confidence"] == pytest.approx(0.92)

    def test_conversa_inexistente_retorna_400(self, client, db, topic):
        resp = client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "nao-existe", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        assert resp.status_code == 400

    def test_topic_ids_vazio_retorna_400(self, client, db, conv):
        resp = client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": []},
            headers=_headers(),
        )
        assert resp.status_code == 400

    def test_sem_api_key_retorna_401(self, client, db, topic, conv):
        resp = client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
        )
        assert resp.status_code == 401

    def test_origin_invalido_retorna_400(self, client, db, topic, conv):
        resp = client.post(
            SELECT_ENDPOINT,
            json={
                "conversation_id": "conv-42",
                "topic_ids": [topic.id],
                "origin": "inventado",
            },
            headers=_headers(),
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# GET /api/v1/bot/contexts
# ---------------------------------------------------------------------------

class TestListarContextos:
    def test_retorna_ativos(self, client, db, topic, conv):
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        resp = client.get(
            f"{LIST_ENDPOINT}?conversation_id=conv-42",
            headers=_headers(),
        )
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert len(data) == 1
        assert data[0]["state"] == "active"

    def test_include_history(self, client, db, topic, topic2, conv):
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic2.id]},
            headers=_headers(),
        )
        resp = client.get(
            f"{LIST_ENDPOINT}?conversation_id=conv-42&include_history=true",
            headers=_headers(),
        )
        assert resp.status_code == 200
        assert len(resp.get_json()["data"]) == 2

    def test_conversa_inexistente_retorna_404(self, client, db):
        resp = client.get(
            f"{LIST_ENDPOINT}?conversation_id=nao-existe",
            headers=_headers(),
        )
        assert resp.status_code == 404

    def test_sem_conversation_id_retorna_400(self, client, db):
        resp = client.get(LIST_ENDPOINT, headers=_headers())
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# POST /api/v1/bot/contexts/expire
# ---------------------------------------------------------------------------

class TestExpirarContextos:
    def test_expira_ativos(self, client, db, topic, conv):
        client.post(
            SELECT_ENDPOINT,
            json={"conversation_id": "conv-42", "topic_ids": [topic.id]},
            headers=_headers(),
        )
        resp = client.post(
            EXPIRE_ENDPOINT,
            json={"conversation_id": "conv-42", "reason": "modality_changed"},
            headers=_headers(),
        )
        assert resp.status_code == 200
        assert resp.get_json()["expired_count"] == 1

        with client.application.app_context():
            ativos = BotConversationContextService.ativos(conversation_state_id=conv.id)
            assert ativos == []

    def test_reason_invalido_retorna_400(self, client, db, conv):
        resp = client.post(
            EXPIRE_ENDPOINT,
            json={"conversation_id": "conv-42", "reason": "inventado"},
            headers=_headers(),
        )
        assert resp.status_code == 400

    def test_conversa_inexistente_retorna_400(self, client, db):
        resp = client.post(
            EXPIRE_ENDPOINT,
            json={"conversation_id": "nao-existe", "reason": "manual"},
            headers=_headers(),
        )
        assert resp.status_code == 400
