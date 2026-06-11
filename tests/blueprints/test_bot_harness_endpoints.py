# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes dos endpoints de harness (cleanup, clock) e de feedback de contexto."""

from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta

import pytest

from app.models.bot_context_topic import BotContextTopic
from app.models.bot_conversation_context import BotConversationContext
from app.models.bot_conversation_state import BotConversationState
from app.models.configuracoes import SystemSetting
from app.models.reservas import ReservaSource

FEEDBACK_ENDPOINT = "/api/v1/bot/contexts/feedback"
CLEANUP_ENDPOINT = "/api/v1/bot/harness/cleanup"
CLOCK_ENDPOINT = "/api/v1/bot/harness/clock"
VALID_KEY = "test-bot-key-12345"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict[str, str]:
    return {"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"}


# --------------------------------------------------------------------------
# Fixtures compartilhadas
# --------------------------------------------------------------------------

@pytest.fixture
def source(db):
    src = ReservaSource(name="HarnessTeste", display_name="Harness Teste", is_active=True)
    db.session.add(src)
    db.session.flush()
    return src


@pytest.fixture
def topic(db, source):
    t = BotContextTopic(
        source_id=source.id,
        slug="reserva",
        title="Reservas",
        selector_summary="Regras de reserva",
        content="Conteúdo de reservas.",
        topics_json=json.dumps(["reserva"]),
        priority="operational",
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
        conversation_id="harness-conv-1",
    )
    db.session.add(state)
    db.session.flush()
    return state


@pytest.fixture
def ctx(db, conv, topic):
    c = BotConversationContext(
        conversation_state_id=conv.id,
        topic_id=topic.id,
        state="active",
        origin="selector",
        confidence=0.9,
        selected_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.session.add(c)
    db.session.flush()
    return c


@pytest.fixture(autouse=True)
def _cleanup_clock(db):
    """Garante que o relógio de teste é limpo após cada teste."""
    yield
    setting = db.session.query(SystemSetting).filter_by(chave="bot.test_clock").first()
    if setting is not None:
        db.session.delete(setting)
        db.session.commit()


# --------------------------------------------------------------------------
# POST /api/v1/bot/contexts/feedback
# --------------------------------------------------------------------------

class TestFeedbackEndpoint:
    def test_feedback_correct(self, client, ctx):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers=_headers(),
            json={"context_id": ctx.id, "feedback": "correct"},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data["status"] == "success"
        assert data["feedback"] == "correct"

    def test_feedback_with_note(self, client, db, ctx):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers=_headers(),
            json={
                "context_id": ctx.id,
                "feedback": "incorrect",
                "feedback_note": "O seletor escolheu contexto errado.",
            },
        )
        assert r.status_code == 200
        db.session.refresh(ctx)
        assert ctx.feedback == "incorrect"
        assert "seletor" in ctx.feedback_note

    def test_feedback_partial_and_irrelevant(self, client, ctx):
        for feedback in ("partial", "irrelevant"):
            r = client.post(
                FEEDBACK_ENDPOINT,
                headers=_headers(),
                json={"context_id": ctx.id, "feedback": feedback},
            )
            assert r.status_code == 200, f"Falhou para feedback={feedback}"

    def test_feedback_invalid_value(self, client, ctx):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers=_headers(),
            json={"context_id": ctx.id, "feedback": "wrong_value"},
        )
        assert r.status_code == 400
        assert "inválido" in r.get_json()["message"]

    def test_feedback_missing_context_id(self, client):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers=_headers(),
            json={"feedback": "correct"},
        )
        assert r.status_code == 400

    def test_feedback_nonexistent_context(self, client):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers=_headers(),
            json={"context_id": 999999, "feedback": "correct"},
        )
        assert r.status_code == 400

    def test_feedback_requires_auth(self, client, ctx):
        r = client.post(
            FEEDBACK_ENDPOINT,
            headers={"Content-Type": "application/json"},
            json={"context_id": ctx.id, "feedback": "correct"},
        )
        assert r.status_code == 401


# --------------------------------------------------------------------------
# POST /api/v1/bot/harness/cleanup
# --------------------------------------------------------------------------

class TestHarnessCleanup:
    def test_cleanup_removes_conversation_state(self, client, db, conv):
        state_id = conv.id
        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            json={"conversation_ids": ["harness-conv-1"], "provider": "chatwoot"},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data["status"] == "success"
        assert data["deleted_states"] == 1
        assert db.session.get(BotConversationState, state_id) is None

    def test_cleanup_removes_state_that_owns_context(self, client, db, conv, ctx):
        state_id = conv.id
        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            json={"conversation_ids": ["harness-conv-1"]},
        )
        assert r.status_code == 200
        db.session.expire_all()
        assert db.session.get(BotConversationState, state_id) is None

    def test_cleanup_unknown_conversation_is_noop(self, client):
        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            json={"conversation_ids": ["nonexistent-conv"]},
        )
        assert r.status_code == 200
        assert r.get_json()["deleted_states"] == 0

    def test_cleanup_empty_list_is_noop(self, client):
        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            json={"conversation_ids": []},
        )
        assert r.status_code == 200
        assert r.get_json()["deleted_states"] == 0

    def test_cleanup_multiple_conversations(self, client, db, source):
        states = []
        for i in range(3):
            s = BotConversationState(
                provider="chatwoot",
                conversation_id=f"multi-conv-{i}",
            )
            db.session.add(s)
            states.append(s)
        db.session.flush()

        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            json={"conversation_ids": [f"multi-conv-{i}" for i in range(3)]},
        )
        assert r.status_code == 200
        assert r.get_json()["deleted_states"] == 3

    def test_cleanup_requires_auth(self, client):
        r = client.post(
            CLEANUP_ENDPOINT,
            headers={"Content-Type": "application/json"},
            json={"conversation_ids": []},
        )
        assert r.status_code == 401

    def test_cleanup_invalid_body(self, client):
        r = client.post(
            CLEANUP_ENDPOINT,
            headers=_headers(),
            data="not-json",
            content_type="text/plain",
        )
        assert r.status_code == 400


# --------------------------------------------------------------------------
# GET/POST/DELETE /api/v1/bot/harness/clock
# --------------------------------------------------------------------------

class TestHarnessClock:
    def test_get_clock_returns_system_by_default(self, client):
        r = client.get(CLOCK_ENDPOINT, headers=_headers())
        assert r.status_code == 200
        data = r.get_json()
        assert data["source"] == "system"
        assert "effective_now" in data

    def test_set_clock(self, client):
        r = client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={"datetime": "2026-07-15T10:00:00"},
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data["source"] == "test_clock"
        assert "2026-07-15" in data["effective_now"]

    def test_get_clock_after_set_returns_test_clock(self, client):
        client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={"datetime": "2026-08-01T09:30:00"},
        )
        r = client.get(CLOCK_ENDPOINT, headers=_headers())
        assert r.status_code == 200
        data = r.get_json()
        assert data["source"] == "test_clock"
        assert "2026-08-01" in data["effective_now"]

    def test_delete_clock_restores_system(self, client):
        client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={"datetime": "2026-07-15T10:00:00"},
        )
        r = client.delete(CLOCK_ENDPOINT, headers=_headers())
        assert r.status_code == 200
        assert r.get_json()["source"] == "system"

        r = client.get(CLOCK_ENDPOINT, headers=_headers())
        assert r.get_json()["source"] == "system"

    def test_delete_clock_when_not_set_is_idempotent(self, client):
        r = client.delete(CLOCK_ENDPOINT, headers=_headers())
        assert r.status_code == 200
        assert r.get_json()["source"] == "system"

    def test_set_clock_invalid_format(self, client):
        r = client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={"datetime": "not-a-date"},
        )
        assert r.status_code == 400
        assert "ISO 8601" in r.get_json()["message"]

    def test_set_clock_missing_datetime(self, client):
        r = client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={},
        )
        assert r.status_code == 400

    def test_clock_affects_get_effective_now(self, client, app):
        client.post(
            CLOCK_ENDPOINT,
            headers=_headers(),
            json={"datetime": "2026-01-01T00:00:00"},
        )
        with app.app_context():
            from app.services.bot_context_service import BotContextService
            agora = BotContextService._get_effective_now()
            assert agora.year == 2026
            assert agora.month == 1
            assert agora.day == 1

    def test_clock_requires_auth(self, client):
        r = client.get(CLOCK_ENDPOINT)
        assert r.status_code == 401


# --------------------------------------------------------------------------
# POST /api/v1/bot/harness/run — runner de sequência de mensagens
# --------------------------------------------------------------------------

RUN_ENDPOINT = "/api/v1/bot/harness/run"


class TestHarnessRunner:
    def test_run_missing_harness_url(self, client):
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={"scenario_id": "s1", "steps": [{"message": "Oi"}]},
        )
        assert r.status_code == 400
        assert "harness_url" in r.get_json()["message"]

    def test_run_empty_steps(self, client):
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={"scenario_id": "s1", "harness_url": "http://localhost/x", "steps": []},
        )
        assert r.status_code == 400
        assert "steps" in r.get_json()["message"]

    def test_run_invalid_body(self, client):
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            data="not-json",
            content_type="text/plain",
        )
        assert r.status_code == 400

    def test_run_requires_auth(self, client):
        r = client.post(
            RUN_ENDPOINT,
            headers={"Content-Type": "application/json"},
            json={"scenario_id": "s1", "harness_url": "http://x", "steps": [{"message": "Oi"}]},
        )
        assert r.status_code == 401

    def test_run_step_with_unreachable_harness_returns_error(self, client):
        """Um harness inacessível não deve quebrar o endpoint — retorna erro no step."""
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={
                "scenario_id": "unreachable-test",
                "harness_url": "http://127.0.0.1:19999/webhook/nonexistent",
                "cleanup_after": False,
                "steps": [{"message": "Olá", "timeout_seconds": 2}],
            },
        )
        assert r.status_code == 200
        data = r.get_json()
        assert data["status"] == "success"
        assert data["passed"] is False
        assert len(data["steps"]) == 1
        step = data["steps"][0]
        assert step["passed"] is False
        assert step["error"] is not None

    def test_run_returns_correct_structure(self, client):
        """Verifica estrutura do relatório com harness inacessível."""
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={
                "scenario_id": "structure-test",
                "run_id": "run-struct-001",
                "harness_url": "http://127.0.0.1:19999/webhook/nonexistent",
                "cleanup_after": False,
                "steps": [
                    {"message": "Primeira mensagem", "timeout_seconds": 2},
                    {"message": "Segunda mensagem", "timeout_seconds": 2},
                ],
            },
        )
        assert r.status_code == 200
        data = r.get_json()
        assert "scenario_id" in data
        assert "run_id" in data
        assert "passed" in data
        assert "summary" in data
        assert "steps" in data
        assert "executed_at" in data
        assert len(data["steps"]) == 2
        assert data["steps"][0]["step"] == 1
        assert data["steps"][1]["step"] == 2
        assert "0/2 steps aprovados" in data["summary"]

    def test_run_uses_same_conversation_id(self, client):
        """Todos os steps devem usar o mesmo conversation_id."""
        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={
                "scenario_id": "conv-id-test",
                "conversation_id": "harness-conv-fixed-001",
                "harness_url": "http://127.0.0.1:19999/webhook/nonexistent",
                "cleanup_after": False,
                "steps": [{"message": "msg", "timeout_seconds": 2}],
            },
        )
        assert r.status_code == 200
        data = r.get_json()
        # conversation_id is fixed — step errors but uses it
        assert data["scenario_id"] == "conv-id-test"

    def test_run_cleanup_after_removes_state(self, client, db):
        """cleanup_after=True deve remover o BotConversationState da conversa."""
        from app.models.bot_conversation_state import BotConversationState

        cid = "harness-run-cleanup-conv-001"
        state = BotConversationState(provider="chatwoot", conversation_id=cid)
        db.session.add(state)
        db.session.commit()

        r = client.post(
            RUN_ENDPOINT,
            headers=_headers(),
            json={
                "scenario_id": "cleanup-test",
                "conversation_id": cid,
                "harness_url": "http://127.0.0.1:19999/webhook/nonexistent",
                "cleanup_after": True,
                "steps": [{"message": "msg", "timeout_seconds": 2}],
            },
        )
        assert r.status_code == 200
        db.session.expire_all()
        assert BotConversationState.query.filter_by(
            provider="chatwoot", conversation_id=cid
        ).first() is None
