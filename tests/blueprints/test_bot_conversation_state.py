# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes dos endpoints de estado estruturado da conversa do bot."""

from __future__ import annotations

import pytest


ENDPOINT = "/api/v1/bot/conversations/upsert-state"
GET_ENDPOINT = "/api/v1/bot/conversations/state"
DRAFT_ENDPOINT = "/api/v1/bot/conversations/draft"
DRAFT_UPSERT_ENDPOINT = "/api/v1/bot/conversations/draft/upsert"
VALID_KEY = "test-bot-key-12345"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers(key: str = VALID_KEY) -> dict[str, str]:
    return {"X-Bot-Api-Key": key, "Content-Type": "application/json"}


def test_upsert_state_requires_auth(client):
    response = client.post(ENDPOINT, json={"conversation_id": "62"})
    assert response.status_code == 401


def test_upsert_state_creates_and_normalizes_payload(client):
    response = client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "provider": "Chatwoot",
            "conversation_id": "62",
            "inbox_id": "2",
            "contact_id": 4170,
            "customer_phone": "+55 (61) 93672-8855",
            "customer_name": "Cliente Teste",
            "customer_document": "123.456.789-09",
            "current_step": "message_received",
            "metadata_json": {"message_id": 15855, "source": "n8n"},
            "awaiting_confirmation": "sim",
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["provider"] == "chatwoot"
    assert data["conversation_id"] == "62"
    assert data["inbox_id"] == 2
    assert data["contact_id"] == "4170"
    assert data["customer_phone"] == "5561936728855"
    assert data["customer_document"] == "12345678909"
    assert data["metadata_json"] == {"message_id": 15855, "source": "n8n"}
    assert data["awaiting_confirmation"] is True


def test_upsert_state_updates_existing_conversation(client):
    first = client.post(
        ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "customer_name": "Nome Antigo"},
    )
    second = client.post(
        ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "customer_name": "Nome Novo", "current_intent": "reservation"},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.get_json()["data"]["id"] == second.get_json()["data"]["id"]
    assert second.get_json()["data"]["customer_name"] == "Nome Novo"
    assert second.get_json()["data"]["current_intent"] == "reservation"


def test_get_state_returns_existing_state(client):
    client.post(
        ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "abc-123", "customer_phone": "61999990000"},
    )

    response = client.get(f"{GET_ENDPOINT}?conversation_id=abc-123", headers=_headers())

    assert response.status_code == 200
    assert response.get_json()["data"]["customer_phone"] == "61999990000"


def test_get_state_returns_404_for_missing_state(client):
    response = client.get(f"{GET_ENDPOINT}?conversation_id=missing", headers=_headers())
    assert response.status_code == 404


def test_upsert_state_rejects_invalid_json_field(client):
    response = client.post(
        ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "draft_json": "not-json-object"},
    )

    assert response.status_code == 400
    assert "draft_json" in response.get_json()["message"]


def test_upsert_draft_merges_partial_reservation_data(client):
    first = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "customer_phone": "+55 (61) 93672-8855",
            },
        },
    )
    second = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "customer_name": "Jordan Machado",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": "10", "quantity": "2"}],
            },
        },
    )

    assert first.status_code == 200
    assert second.status_code == 200
    data = second.get_json()["data"]
    draft = data["draft_json"]
    summary = data["draft_summary"]
    assert draft["source_name"] == "Cachoeira"
    assert draft["category_name"] == "Day Use"
    assert draft["customer_phone"] == "5561936728855"
    assert draft["customer_name"] == "Jordan Machado"
    assert draft["items"] == [{"item_id": 10, "quantity": 2}]
    assert summary["ready_to_quote"] is True
    assert summary["ready_to_create"] is True


def test_upsert_draft_reports_missing_fields(client):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {"customer_name": "Jordan Machado"},
        },
    )

    assert response.status_code == 200
    summary = response.get_json()["data"]["draft_summary"]
    assert summary["ready_to_quote"] is False
    assert summary["ready_to_create"] is False
    assert set(summary["missing_for_quote"]) == {"category_name", "check_in_date", "items", "source_name"}


def test_upsert_draft_rejects_invalid_date(client):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {"check_in_date": "10/06/2026"},
        },
    )

    assert response.status_code == 400
    assert "check_in_date" in response.get_json()["message"]


def test_clear_draft(client):
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )

    response = client.delete(DRAFT_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_json"] is None
    assert data["draft_summary"]["ready_to_quote"] is False
    assert data["current_step"] == "draft_cleared"
