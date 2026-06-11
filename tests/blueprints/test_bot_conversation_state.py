# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes dos endpoints de estado estruturado da conversa do bot."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.models import AuditAction, AuditLog
from app.models.funcionario import Funcionario
from app.models.role import Role
from app.models.reservas import Reserva, ReservaCategory, ReservaItem, ReservaSource, ReservaStatus, ReservaStatusConfig
from app.models.bot_conversation_state import BotConversationState
from app.services.bot_conversation_state_service import BotConversationStateService


ENDPOINT = "/api/v1/bot/conversations/upsert-state"
GET_ENDPOINT = "/api/v1/bot/conversations/state"
DRAFT_ENDPOINT = "/api/v1/bot/conversations/draft"
DRAFT_UPSERT_ENDPOINT = "/api/v1/bot/conversations/draft/upsert"
DRAFT_QUOTE_ENDPOINT = "/api/v1/bot/conversations/draft/quote"
DRAFT_CREATE_ENDPOINT = "/api/v1/bot/conversations/draft/create-reservation"
VALID_KEY = "test-bot-key-12345"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers(key: str = VALID_KEY) -> dict[str, str]:
    return {"X-Bot-Api-Key": key, "Content-Type": "application/json"}


def _seed_status_config(db) -> None:
    existing = {
        r.internal_name
        for r in db.session.query(ReservaStatusConfig.internal_name).all()
    }
    for name, blocks in [("PAID", True), ("PENDING", True), ("PARTIALLY_PAID", True)]:
        if name not in existing:
            db.session.add(ReservaStatusConfig(
                internal_name=name,
                label=name.capitalize(),
                color_hex="#000000",
                blocks_resource=blocks,
            ))
    db.session.flush()


@pytest.fixture
def source_com_item(db):
    _seed_status_config(db)
    src = ReservaSource(name="Cachoeira", display_name="Cachoeira", is_active=True)
    db.session.add(src)
    db.session.flush()
    cat = ReservaCategory(source_id=src.id, name="Day Use")
    db.session.add(cat)
    db.session.flush()
    item = ReservaItem(
        category_id=cat.id,
        name="Inteira",
        price=Decimal("100.00"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=True,
    )
    db.session.add(item)
    db.session.commit()
    return {"source": src, "category": cat, "item": item}


@pytest.fixture
def source_camping_com_entrada(db):
    _seed_status_config(db)
    src = ReservaSource(name="Cachoeira", display_name="Cachoeira", is_active=True)
    db.session.add(src)
    db.session.flush()
    camping = ReservaCategory(source_id=src.id, name="Camping")
    day_use = ReservaCategory(source_id=src.id, name="Day use")
    db.session.add_all([camping, day_use])
    db.session.flush()
    day_use_entry = ReservaItem(
        category_id=day_use.id,
        name="Inteira",
        price=Decimal("30.00"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=True,
    )
    camping_entry = ReservaItem(
        category_id=camping.id,
        name="Inteira",
        price=Decimal("90.00"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=True,
    )
    camping_half = ReservaItem(
        category_id=camping.id,
        name="Meia-entrada",
        price=Decimal("45.00"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=True,
    )
    camping_exempt = ReservaItem(
        category_id=camping.id,
        name="Isento",
        price=Decimal("0.01"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=True,
    )
    barbecue = ReservaItem(
        category_id=camping.id,
        name="Churrasqueira Pequena (A)",
        price=Decimal("80.00"),
        billing_type="FIXED",
        requires_deposit=False,
        is_entry_ticket=False,
    )
    db.session.add_all([day_use_entry, camping_entry, camping_half, camping_exempt, barbecue])
    db.session.commit()
    return {
        "source": src,
        "camping": camping,
        "day_use_entry": day_use_entry,
        "camping_entry": camping_entry,
        "camping_half": camping_half,
        "camping_exempt": camping_exempt,
        "barbecue": barbecue,
    }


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


def test_upsert_state_normalizes_invalid_payment_without_reservation(client):
    response = client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "invalid-payment",
            "awaiting_payment_method": True,
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["last_reservation_id"] is None
    assert data["awaiting_payment_method"] is False
    assert data["workflow"]["workflow_state"] == "message_received"


def test_upsert_state_reservation_clears_awaiting_confirmation(client):
    response = client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "invalid-confirmation",
            "last_reservation_id": 321,
            "awaiting_confirmation": True,
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["last_reservation_id"] == 321
    assert data["awaiting_confirmation"] is False
    assert data["workflow"]["workflow_state"] == "reservation_created"


def test_upsert_state_message_received_does_not_overwrite_active_step(client, db):
    state = BotConversationState(
        provider="chatwoot",
        conversation_id="active-step",
        draft_json='{"source_name": "Cachoeira"}',
        current_step="collecting_reservation_data",
    )
    db.session.add(state)
    db.session.commit()

    response = client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "active-step",
            "current_step": "message_received",
            "customer_name": "Cliente",
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["current_step"] == "collecting_reservation_data"
    assert data["workflow"]["workflow_state"] == "collecting_reservation_data"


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
    assert summary["ready_to_create"] is False
    assert "booking_name" in summary["missing_for_create"]
    assert data["workflow"]["workflow_state"] == "ready_to_quote"
    assert "quote_draft" in data["workflow"]["allowed_actions"]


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
    assert response.get_json()["data"]["workflow"]["workflow_state"] == "collecting_reservation_data"
    assert response.get_json()["data"]["workflow"]["next_required_field"] == "category_name"


def test_upsert_draft_requires_booking_name_for_create(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    assert response.status_code == 200
    summary = response.get_json()["data"]["draft_summary"]
    assert summary["ready_to_quote"] is True
    assert summary["ready_to_create"] is False
    assert "booking_name" in summary["missing_for_create"]


def test_upsert_draft_requires_confirmation_for_whatsapp_nickname(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "customer_name_source": "whatsapp_nickname",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    assert response.status_code == 200
    summary = response.get_json()["data"]["draft_summary"]
    assert summary["ready_to_quote"] is True
    assert summary["ready_to_create"] is False
    assert "booking_name" in summary["missing_for_create"]


def test_upsert_draft_confirmed_booking_name_allows_create(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "customer_name_source": "whatsapp_nickname",
                "customer_name_confirmed": True,
                "booking_name": "Maria Souza",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    assert response.status_code == 200
    summary = response.get_json()["data"]["draft_summary"]
    assert summary["ready_to_create"] is True
    assert "booking_name" not in summary["missing_for_create"]
    assert "customer_name_confirmation" not in summary["missing_for_create"]


def test_upsert_draft_reservation_name_alias_sets_booking_name(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "blindada por Deus",
                "reservation_name": "Maria Souza",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    data = response.get_json()["data"]
    assert response.status_code == 200
    assert data["draft_json"]["booking_name"] == "Maria Souza"
    assert data["draft_json"]["customer_name"] == "blindada por Deus"
    assert data["draft_summary"]["ready_to_create"] is True


def test_upsert_draft_rejects_incomplete_booking_name_for_create(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "booking_name": "Maria",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    summary = response.get_json()["data"]["draft_summary"]
    assert response.status_code == 200
    assert summary["ready_to_quote"] is True
    assert summary["ready_to_create"] is False
    assert "booking_full_name" in summary["missing_for_create"]


def test_upsert_draft_rejects_non_person_whatsapp_nickname(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Loja Cachoeira",
                "customer_name_source": "whatsapp_nickname",
                "customer_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    assert response.status_code == 200
    summary = response.get_json()["data"]["draft_summary"]
    assert summary["ready_to_create"] is False
    assert "booking_name" in summary["missing_for_create"]


def test_upsert_draft_booking_name_change_clears_previous_confirmation(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Contato WhatsApp",
                "booking_name": "Jordan Machado",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["draft_summary"]["ready_to_create"] is True

    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {"booking_name": "Maria Souza"},
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert "booking_name_confirmed" not in data["draft_json"]
    assert data["draft_summary"]["ready_to_create"] is False
    assert "booking_name_confirmation" in data["draft_summary"]["missing_for_create"]


def test_upsert_draft_infers_source_name_from_inbox(client, db):
    src = ReservaSource(
        name="Cachoeira",
        display_name="Cachoeira do Girassol",
        is_active=True,
        inbox_id=2,
        inbox_name="Cachoeira_Girassol",
    )
    db.session.add(src)
    db.session.commit()

    client.post(
        ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "inbox_id": 2},
    )
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 2}],
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_json"]["source_name"] == "Cachoeira"
    assert data["draft_summary"]["effective_draft"]["source_name"] == "Cachoeira"
    assert "source_name" not in data["draft_summary"]["missing_for_quote"]
    assert data["workflow"]["workflow_state"] == "ready_to_quote"


def test_upsert_draft_people_count_uses_entry_ticket_from_current_category(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "people_count": 2,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_json"]["people_count"] == 2
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 2}
    ]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "children_check" in data["draft_summary"]["missing_for_quote"]


def test_upsert_draft_people_count_replaces_existing_entry_ticket_only(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "children_checked": True,
                "children_count": 0,
                "items": [
                    {"item_id": source_camping_com_entrada["day_use_entry"].id, "quantity": 2},
                    {"item_id": source_camping_com_entrada["barbecue"].id, "quantity": 1},
                ],
                "people_count": 3,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 3},
        {"item_id": source_camping_com_entrada["barbecue"].id, "quantity": 1},
    ]


def test_upsert_draft_entry_counts_resolve_full_half_and_exempt(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-11",
                "entry_counts": {"full": 2, "half": 1, "exempt": 1},
                "entry_age_details": {"half": [10], "exempt": [5]},
                "entry_counts_confirmed": True,
                "children_checked": True,
                "children_count": 1,
                "children_ages": [5],
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["entry_counts"] == {"full": 2, "half": 1, "exempt": 1}
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 2},
        {"item_id": source_camping_com_entrada["camping_half"].id, "quantity": 1},
        {"item_id": source_camping_com_entrada["camping_exempt"].id, "quantity": 1},
    ]
    assert data["draft_summary"]["ready_to_quote"] is True


def test_upsert_draft_children_ages_reclassify_people_count(client, source_camping_com_entrada):
    first = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-11",
                "people_count": 3,
            },
        },
    )
    second = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "children_checked": True,
                "children_count": 2,
                "children_ages": [5, 10],
                "entry_counts_confirmed": True,
            },
        },
    )

    assert first.status_code == 200
    assert second.status_code == 200
    data = second.get_json()["data"]
    assert data["draft_summary"]["entry_counts"] == {"full": 1, "half": 1, "exempt": 1}
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 1},
        {"item_id": source_camping_com_entrada["camping_half"].id, "quantity": 1},
        {"item_id": source_camping_com_entrada["camping_exempt"].id, "quantity": 1},
    ]
    assert data["draft_summary"]["ready_to_quote"] is True


def test_upsert_draft_children_count_requires_all_ages(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-11",
                "people_count": 3,
                "children_checked": True,
                "children_count": 2,
                "children_ages": [8],
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "children_ages" in data["draft_summary"]["missing_for_quote"]
    assert data["draft_summary"]["blocking_reason"] == "children_ages_required"
    assert "idade de cada criança" in data["workflow"]["next_question"]


def test_upsert_draft_guest_ages_classify_all_people(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-11",
                "people_count": 4,
                "guest_ages": [30, 61, 10, 4],
                "children_checked": True,
                "children_count": 2,
                "children_ages": [10, 4],
                "entry_counts_confirmed": True,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["entry_counts"] == {"full": 1, "half": 2, "exempt": 1}
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 1},
        {"item_id": source_camping_com_entrada["camping_half"].id, "quantity": 2},
        {"item_id": source_camping_com_entrada["camping_exempt"].id, "quantity": 1},
    ]
    assert data["draft_summary"]["entry_policy"] == {
        "child_exempt_max_age": 5,
        "child_half_max_age": 12,
        "senior_half_min_age": 60,
    }


def test_upsert_draft_entry_counts_require_exempt_ages(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "people_count": 5,
                "entry_counts": {"full": 2, "exempt": 3},
                "children_checked": True,
                "children_count": 2,
                "children_ages": [4, 5],
                "guest_ages": [14, 16],
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "entry_exempt_ages" in data["draft_summary"]["missing_for_quote"]
    assert data["draft_summary"]["blocking_reason"] == "entry_exempt_ages_required"
    assert data["draft_summary"]["entry_confirmation"]["exempt_ages"] == [4, 5]


def test_upsert_draft_entry_age_details_reject_invalid_exempt_age(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "people_count": 3,
                "entry_counts": {"full": 2, "exempt": 1},
                "entry_age_details": {"exempt": [14]},
                "entry_counts_confirmed": True,
                "children_checked": True,
                "children_count": 0,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "entry_age_details_invalid" in data["draft_summary"]["missing_for_quote"]
    assert data["draft_summary"]["blocking_reason"] == "entry_age_details_invalid"


def test_upsert_draft_entry_counts_require_confirmation_before_quote(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "people_count": 2,
                "entry_counts": {"full": 2},
                "children_checked": True,
                "children_count": 0,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "entry_counts_confirmation" in data["draft_summary"]["missing_for_quote"]
    assert data["draft_summary"]["blocking_reason"] == "entry_counts_confirmation_required"
    assert "2x inteiras" in data["draft_summary"]["entry_confirmation"]["confirmation_text"]


def test_upsert_draft_confirmed_full_entries_do_not_require_ages(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "people_count": 2,
                "entry_counts": {"full": 2},
                "entry_counts_confirmed": True,
                "children_checked": True,
                "children_count": 0,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is True
    assert data["draft_summary"]["entry_counts"] == {"full": 2}
    assert data["draft_summary"]["entry_confirmation"]["half_ages"] == []
    assert data["draft_summary"]["entry_confirmation"]["exempt_ages"] == []


def test_upsert_draft_entry_change_clears_previous_confirmation(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "people_count": 2,
                "entry_counts": {"full": 2},
                "entry_counts_confirmed": True,
                "children_checked": True,
                "children_count": 0,
            },
        },
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["draft_summary"]["ready_to_quote"] is True

    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "people_count": 3,
                "entry_counts": {"full": 3},
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert "entry_counts_confirmed" not in data["draft_json"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "entry_counts_confirmation" in data["draft_summary"]["missing_for_quote"]


def test_upsert_draft_senior_count_becomes_half_entry(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-11",
                "people_count": 3,
                "senior_count": 1,
                "children_checked": True,
                "children_count": 0,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["entry_counts"] == {"full": 2, "half": 1}
    assert data["draft_json"]["items"] == [
        {"item_id": source_camping_com_entrada["camping_entry"].id, "quantity": 2},
        {"item_id": source_camping_com_entrada["camping_half"].id, "quantity": 1},
    ]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "entry_half_ages" in data["draft_summary"]["missing_for_quote"]


def test_upsert_draft_day_use_discards_checkout(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": "Day use",
                "check_in_date": "2026-06-10",
                "check_out_date": "2026-06-12",
                "items": [{"item_id": source_camping_com_entrada["day_use_entry"].id, "quantity": 1}],
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert "check_out_date" not in data["draft_json"]
    assert "check_out_date" not in data["draft_summary"]["effective_draft"]
    assert data["draft_summary"]["ready_to_quote"] is True


def test_upsert_draft_camping_requires_checkout(client, source_camping_com_entrada):
    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_camping_com_entrada["source"].name,
                "category_name": source_camping_com_entrada["camping"].name,
                "check_in_date": "2026-06-10",
                "entry_counts": {"full": 1},
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["draft_summary"]["ready_to_quote"] is False
    assert "check_out_date" in data["draft_summary"]["missing_for_quote"]


def test_upsert_draft_change_invalidates_previous_quote(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})
    assert quote.status_code == 200

    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {"items": [{"item_id": source_com_item["item"].id, "quantity": 2}]},
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["last_quote_json"] is None
    assert data["awaiting_confirmation"] is False
    assert data["workflow"]["workflow_state"] == "ready_to_quote"


def test_upsert_draft_booking_name_after_quote_preserves_quote(client, source_com_item):
    """Salvar booking_name após cotar não deve invalidar a cotação (não afeta preço)."""
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "conv-preserve-quote",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "conv-preserve-quote"})
    assert quote.status_code == 200

    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "conv-preserve-quote",
            "draft_patch": {
                "booking_name": "Ana Paula Souza",
                "booking_name_confirmed": True,
            },
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["last_quote_json"] is not None, "A cotação não deve ser apagada ao salvar booking_name"
    assert data["awaiting_confirmation"] is True, "awaiting_confirmation não deve ser resetado"
    assert data["workflow"]["workflow_state"] == "quoted_waiting_confirmation"


def test_upsert_draft_blocks_change_after_reservation_created(client, db, source_com_item):
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "payment-locked",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "check_in_date": "2026-06-10",
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    state = BotConversationStateService.get_state("payment-locked")
    state.last_reservation_id = 2181
    state.awaiting_payment_method = True
    db.session.commit()

    response = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "payment-locked",
            "draft_patch": {"items": [{"item_id": source_com_item["item"].id, "quantity": 2}]},
        },
    )

    assert response.status_code == 400
    assert "Rascunho bloqueado" in response.get_json()["message"]
    db.session.refresh(state)
    assert state.last_reservation_id == 2181
    assert state.awaiting_payment_method is True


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
    assert data["workflow"]["workflow_state"] == "message_received"


def test_admin_clear_draft_preserva_reserva_e_registra_auditoria(client, db):
    """Limpeza administrativa deve remover rascunho sem apagar vínculo de reserva."""
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "admin-1",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )
    state = BotConversationStateService.get_state("admin-1")
    state.last_reservation_id = 2181
    db.session.commit()

    cleared = BotConversationStateService.clear_draft_admin("admin-1", ator_id=7)

    assert cleared.draft_json is None
    assert cleared.last_quote_json is None
    assert cleared.last_reservation_id == 2181
    assert cleared.current_step == "draft_cleared"
    audit = (
        db.session.query(AuditLog)
        .filter_by(action=AuditAction.update, module="bot_conversation_states", entity_id=cleared.id)
        .one()
    )
    assert audit.user_id == 7
    assert audit.previous_state["draft_json"] is not None
    assert audit.new_state["draft_json"] is None


def test_list_drafts_filtra_prontos_para_cotar(client):
    """Listagem administrativa deve expor resumo e filtros do rascunho."""
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "ready-1",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "partial-1", "draft_patch": {"source_name": "Cachoeira"}},
    )

    drafts = BotConversationStateService.list_drafts(status="ready_to_quote")

    assert [d["conversation_id"] for d in drafts] == ["ready-1"]
    assert drafts[0]["draft_summary"]["ready_to_quote"] is True
    assert drafts[0]["workflow"]["workflow_state"] == "ready_to_quote"


def test_cleanup_stale_drafts_dry_run_nao_muta(client, db):
    """Simulação de limpeza deve retornar elegíveis sem alterar o estado."""
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "old-1",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )
    state = BotConversationStateService.get_state("old-1")
    state.updated_at = datetime.now(timezone.utc) - timedelta(hours=30)
    db.session.commit()

    report = BotConversationStateService.cleanup_stale_drafts(ttl_hours=24, dry_run=True)
    state = BotConversationStateService.get_state("old-1")

    assert report["total"] == 1
    assert report["conversation_ids"] == ["old-1"]
    assert state.draft_json is not None


def test_cleanup_stale_drafts_preserva_pagamento_pendente(client, db):
    """Limpeza automática deve preservar rascunhos aguardando pagamento quando configurado."""
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "payment-1",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )
    state = BotConversationStateService.get_state("payment-1")
    state.awaiting_payment_method = True
    state.updated_at = datetime.now(timezone.utc) - timedelta(hours=72)
    db.session.commit()

    report = BotConversationStateService.cleanup_stale_drafts(
        ttl_hours=24,
        keep_payment_pending=True,
        dry_run=False,
        ator_id=7,
    )
    state = BotConversationStateService.get_state("payment-1")

    assert report["total"] == 0
    assert state.draft_json is not None
    assert db.session.query(AuditLog).filter_by(module="bot_conversation_states").count() == 0


def test_admin_bot_index_renderiza_rascunhos(client, db):
    """Painel Bot Intelligence deve renderizar a seção de rascunhos ativos."""
    role = Role(nome="super_admin", is_super_admin=True, ativo=True)
    db.session.add(role)
    db.session.flush()
    funcionario = Funcionario(nome="Admin", cpf="52998224725", ativo=True, role_id=role.id)
    db.session.add(funcionario)
    db.session.commit()
    with client.session_transaction() as sess:
        sess["funcionario_id"] = funcionario.id
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "route-1",
            "draft_patch": {
                "source_name": "Cachoeira",
                "category_name": "Day Use",
                "check_in_date": "2026-06-10",
                "items": [{"item_id": 10, "quantity": 1}],
            },
        },
    )

    response = client.get("/admin/configuracoes/bot")

    assert response.status_code == 200
    assert "Rascunhos de Reservas".encode() in response.data
    assert b"#route-1" in response.data


def test_quote_draft_uses_persisted_reservation_data(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "customer_phone": "61999990000",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 2}],
            },
        },
    )

    response = client.post(
        DRAFT_QUOTE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62"},
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["quote"]["total"] == pytest.approx(200.0)
    assert data["state"]["awaiting_confirmation"] is True
    assert data["state"]["current_step"] == "quoted_waiting_confirmation"
    assert data["state"]["last_quote_json"]["total"] == pytest.approx(200.0)
    assert data["state"]["workflow"]["workflow_state"] == "quoted_waiting_create_data"
    assert "ask_missing_field" in data["state"]["workflow"]["allowed_actions"]
    assert "create_reservation_from_draft" not in data["state"]["workflow"]["allowed_actions"]
    assert data["customer_summary"]["customer"]["name"] == "Jordan Machado"
    assert data["customer_summary"]["items"][0]["name"] == "Inteira"
    assert data["customer_summary"]["items"][0]["quantity"] == 2
    assert "Nome: Jordan Machado" in data["customer_message"]
    assert "Telefone: 61999990000" in data["customer_message"]
    assert "Itens de reserva:" in data["customer_message"]
    assert "- Inteira: 2x" in data["customer_message"]
    assert "Subtotal: R$ 200,00" in data["customer_message"]
    assert "Desconto: R$ 0,00" in data["customer_message"]
    assert "Valor total: R$ 200,00" in data["customer_message"]


def test_create_from_draft_requires_prior_quote_and_confirmation(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "booking_name": "Jordan Machado",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )

    no_confirm = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62"},
    )
    no_quote = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "confirmed": True},
    )

    assert no_confirm.status_code == 400
    assert no_quote.status_code == 409


def test_create_from_draft_blocks_missing_booking_name_after_quote(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})
    assert quote.status_code == 200

    response = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "confirmed": True},
    )

    assert response.status_code == 400
    assert "booking_name" in response.get_json()["message"]


def test_create_from_draft_after_quote(client, source_com_item):
    check_in = date.today() + timedelta(days=30)
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Fox prime segurança eletr",
                "booking_name": "Jordan Machado",
                "booking_name_confirmed": True,
                "customer_phone": "61999990000",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})
    assert quote.status_code == 200

    response = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "confirmed": True},
    )

    assert response.status_code == 201
    data = response.get_json()["data"]
    assert data["reservation"]["customer_name"] == "Jordan Machado"
    assert data["state"]["last_reservation_id"] == data["reservation"]["id"]
    assert data["state"]["awaiting_payment_method"] is True
    assert data["state"]["current_step"] == "waiting_payment_method"
    assert data["state"]["workflow"]["workflow_state"] == "waiting_payment_method"
    assert "generate_pix" in data["state"]["workflow"]["allowed_actions"]
    assert data["customer_summary"]["reservation_id"] == data["reservation"]["id"]
    assert data["customer_summary"]["items"][0]["name"] == "Inteira"
    assert "Reserva criada com sucesso" in data["customer_message"]
    assert f"Reserva: #{data['reservation']['id']}" in data["customer_message"]
    assert "Nome: Jordan Machado" in data["customer_message"]
    assert "Itens de reserva:" in data["customer_message"]
    assert "- Inteira: 1x" in data["customer_message"]
    assert "Valor total: R$ 100,00" in data["customer_message"]


def test_create_from_draft_blocks_same_turn_quote(client, source_com_item):
    """Cotação gerada no mesmo turno da mensagem atual não permite criar reserva.

    Simula o fluxo n8n: upsert-state registra o message_id do turno em
    metadata_json; a cotação grava esse marcador; a criação na mesma mensagem
    deve ser rejeitada com 409 até que uma nova mensagem chegue.
    """
    check_in = date.today() + timedelta(days=30)
    client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "metadata_json": {"message_id": 100, "source": "n8n_bot_harness"},
        },
    )
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "booking_name": "Jordan Machado",
                "booking_name_confirmed": True,
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})
    assert quote.status_code == 200
    workflow = quote.get_json()["data"]["state"]["workflow"]
    assert workflow["workflow_state"] == "quoted_waiting_confirmation"
    assert "create_reservation_from_draft" not in workflow["allowed_actions"]

    same_turn = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "confirmed": True},
    )
    assert same_turn.status_code == 409
    assert "nova mensagem" in same_turn.get_json()["message"]


def test_create_from_draft_allows_creation_on_next_message(client, source_com_item):
    """Após nova mensagem do cliente (novo message_id), a criação é liberada."""
    check_in = date.today() + timedelta(days=30)
    client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "metadata_json": {"message_id": 100, "source": "n8n_bot_harness"},
        },
    )
    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "draft_patch": {
                "source_name": source_com_item["source"].name,
                "category_name": source_com_item["category"].name,
                "customer_name": "Jordan Machado",
                "booking_name": "Jordan Machado",
                "booking_name_confirmed": True,
                "customer_phone": "61999990000",
                "check_in_date": check_in.isoformat(),
                "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
            },
        },
    )
    quote = client.post(DRAFT_QUOTE_ENDPOINT, headers=_headers(), json={"conversation_id": "62"})
    assert quote.status_code == 200

    # Nova mensagem do cliente chega: o upsert do turno seguinte troca o message_id.
    client.post(
        ENDPOINT,
        headers=_headers(),
        json={
            "conversation_id": "62",
            "metadata_json": {"message_id": 101, "source": "n8n_bot_harness"},
        },
    )
    response = client.post(
        DRAFT_CREATE_ENDPOINT,
        headers=_headers(),
        json={"conversation_id": "62", "confirmed": True},
    )
    assert response.status_code == 201
    workflow = response.get_json()["data"]["state"]["workflow"]
    assert workflow["workflow_state"] == "waiting_payment_method"


def test_generate_pix_blocks_reservation_from_other_conversation(client, db, source_com_item):
    reserva = Reserva(
        group_id="payment-mismatch-group",
        version=1,
        source_id=source_com_item["source"].id,
        category_id=source_com_item["category"].id,
        customer_name="Cliente Teste",
        origin="BOT",
        status=ReservaStatus.PENDING,
        check_in_date=datetime(2026, 6, 10, tzinfo=timezone.utc),
        total_amount=Decimal("100.00"),
    )
    db.session.add(reserva)
    state = BotConversationState(
        provider="chatwoot",
        conversation_id="conv-payment-mismatch",
        draft_json="{}",
        last_reservation_id=99999,
        awaiting_payment_method=True,
    )
    db.session.add(state)
    db.session.commit()

    response = client.post(
        "/api/v1/bot/payments/generate-pix",
        headers=_headers(),
        json={
            "conversation_id": "conv-payment-mismatch",
            "reserva_id": reserva.id,
        },
    )

    assert response.status_code == 409
    assert "não pertence" in response.get_json()["message"]


def test_verify_pending_payments_marks_paid_reservation_completed(app, db, source_com_item):
    reserva = Reserva(
        group_id="paid-bot-group",
        version=1,
        source_id=source_com_item["source"].id,
        category_id=source_com_item["category"].id,
        customer_name="Cliente Pago",
        origin="BOT",
        status=ReservaStatus.PAID,
        check_in_date=datetime(2026, 6, 10, tzinfo=timezone.utc),
        total_amount=Decimal("100.00"),
    )
    db.session.add(reserva)
    db.session.flush()
    state = BotConversationState(
        provider="chatwoot",
        conversation_id="paid-conv",
        draft_json="{}",
        last_reservation_id=reserva.id,
        awaiting_payment_method=True,
        updated_at=datetime.now(timezone.utc) - timedelta(hours=3),
    )
    db.session.add(state)
    db.session.commit()

    report = BotConversationStateService.verify_pending_payments(min_age_hours=2)

    db.session.refresh(state)
    assert report["verificadas"] == 1
    assert report["concluidas"] == 1
    assert state.completed_at is not None
    assert state.awaiting_payment_method is False


def test_verify_pending_payments_skips_recent_state(app, db, source_com_item):
    reserva = Reserva(
        group_id="recent-bot-group",
        version=1,
        source_id=source_com_item["source"].id,
        category_id=source_com_item["category"].id,
        customer_name="Cliente Recente",
        origin="BOT",
        status=ReservaStatus.PAID,
        check_in_date=datetime(2026, 6, 10, tzinfo=timezone.utc),
        total_amount=Decimal("100.00"),
    )
    db.session.add(reserva)
    db.session.flush()
    state = BotConversationState(
        provider="chatwoot",
        conversation_id="recent-conv",
        draft_json="{}",
        last_reservation_id=reserva.id,
        awaiting_payment_method=True,
        updated_at=datetime.now(timezone.utc),
    )
    db.session.add(state)
    db.session.commit()

    report = BotConversationStateService.verify_pending_payments(min_age_hours=2)

    db.session.refresh(state)
    assert report["verificadas"] == 0
    assert report["concluidas"] == 0
    assert state.completed_at is None
    assert state.awaiting_payment_method is True


def test_draft_only_exempt_entries_blocks_quote(client, source_camping_com_entrada):
    """Rascunho com apenas isentos confirmados deve bloquear cotação."""
    src = source_camping_com_entrada
    check_in = date.today() + timedelta(days=5)
    check_out = check_in + timedelta(days=1)

    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={
            "conversation_id": "771-test",
            "draft_patch": {
                "source_name": src["source"].name,
                "category_name": src["camping"].name,
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat(),
                "people_count": 4,
                "entry_counts": {"exempt": 2},
                "entry_age_details": {"exempt": [4, 2]},
                "entry_counts_confirmed": True,
                "items": [{"item_id": src["camping_exempt"].id, "quantity": 2}],
                "booking_name": "Lucas Haab Ribeiro",
                "booking_name_confirmed": True,
            },
        },
    )

    resp = client.post(
        DRAFT_QUOTE_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={"conversation_id": "771-test"},
    )

    assert resp.status_code == 400
    data = resp.get_json()
    assert data["blocking_reason"] == "only_exempt_entries"
    assert "only_exempt_entries" in data["missing_for_quote"]


def test_draft_exempt_plus_full_entries_allows_quote(client, source_camping_com_entrada):
    """Rascunho com isentos E inteiras confirmados não deve ser bloqueado."""
    src = source_camping_com_entrada
    check_in = date.today() + timedelta(days=5)
    check_out = check_in + timedelta(days=1)

    resp = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={
            "conversation_id": "771-test-ok",
            "draft_patch": {
                "source_name": src["source"].name,
                "category_name": src["camping"].name,
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat(),
                "people_count": 4,
                "entry_counts": {"full": 2, "exempt": 2},
                "entry_age_details": {"exempt": [4, 2]},
                "entry_counts_confirmed": True,
                "items": [
                    {"item_id": src["camping_exempt"].id, "quantity": 2},
                    {"item_id": src["camping_entry"].id, "quantity": 2},
                ],
                "booking_name": "Lucas Haab Ribeiro",
                "booking_name_confirmed": True,
            },
        },
    )

    data = resp.get_json()
    assert "only_exempt_entries" not in data.get("draft_summary", {}).get("missing_for_quote", [])


def test_draft_only_half_entries_blocks_quote(client, source_camping_com_entrada):
    """Rascunho com apenas meia-entradas confirmadas (sem inteiras) deve bloquear."""
    src = source_camping_com_entrada
    check_in = date.today() + timedelta(days=5)
    check_out = check_in + timedelta(days=1)

    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={
            "conversation_id": "half-only-test",
            "draft_patch": {
                "source_name": src["source"].name,
                "category_name": src["camping"].name,
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat(),
                "entry_counts": {"half": 2},
                "entry_age_details": {"half": [8, 10]},
                "entry_counts_confirmed": True,
                "items": [{"item_id": src["camping_half"].id, "quantity": 2}],
                "booking_name": "Teste Halfonly",
                "booking_name_confirmed": True,
            },
        },
    )

    resp = client.post(
        DRAFT_QUOTE_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={"conversation_id": "half-only-test"},
    )

    assert resp.status_code == 400
    data = resp.get_json()
    assert data["blocking_reason"] == "only_half_entries"
    assert "only_half_entries" in data["missing_for_quote"]
    assert "EscalarParaHumano" in data["next_question"]


def test_draft_half_and_exempt_no_full_blocks_quote(client, source_camping_com_entrada):
    """Rascunho com meia-entradas + isentos mas sem inteiras também deve bloquear."""
    src = source_camping_com_entrada
    check_in = date.today() + timedelta(days=5)
    check_out = check_in + timedelta(days=1)

    client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={
            "conversation_id": "half-exempt-test",
            "draft_patch": {
                "source_name": src["source"].name,
                "category_name": src["camping"].name,
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat(),
                "entry_counts": {"half": 1, "exempt": 1},
                "entry_age_details": {"half": [10], "exempt": [3]},
                "entry_counts_confirmed": True,
                "items": [
                    {"item_id": src["camping_half"].id, "quantity": 1},
                    {"item_id": src["camping_exempt"].id, "quantity": 1},
                ],
                "booking_name": "Teste HalfExempt",
                "booking_name_confirmed": True,
            },
        },
    )

    resp = client.post(
        DRAFT_QUOTE_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={"conversation_id": "half-exempt-test"},
    )

    assert resp.status_code == 400
    data = resp.get_json()
    assert data["blocking_reason"] == "only_half_entries"


def test_draft_full_plus_half_entries_allows_quote(client, source_camping_com_entrada):
    """Inteiras + meia-entradas não deve ser bloqueado pela guarda only_half_entries."""
    src = source_camping_com_entrada
    check_in = date.today() + timedelta(days=5)
    check_out = check_in + timedelta(days=1)

    resp = client.post(
        DRAFT_UPSERT_ENDPOINT,
        headers={"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"},
        json={
            "conversation_id": "full-half-ok",
            "draft_patch": {
                "source_name": src["source"].name,
                "category_name": src["camping"].name,
                "check_in_date": check_in.isoformat(),
                "check_out_date": check_out.isoformat(),
                "entry_counts": {"full": 2, "half": 1},
                "entry_age_details": {"half": [10]},
                "entry_counts_confirmed": True,
                "items": [
                    {"item_id": src["camping_entry"].id, "quantity": 2},
                    {"item_id": src["camping_half"].id, "quantity": 1},
                ],
                "booking_name": "Teste FullHalf",
                "booking_name_confirmed": True,
            },
        },
    )

    data = resp.get_json()
    assert "only_half_entries" not in data.get("draft_summary", {}).get("missing_for_quote", [])


def test_marcar_concluido_sets_completed_at(app, db):
    """marcar_concluido deve setar completed_at e current_step no state."""
    with app.app_context():
        state = BotConversationState(
            provider="chatwoot",
            conversation_id="conv-concluido-1",
            last_reservation_id=9001,
            awaiting_payment_method=True,
            current_step="waiting_payment_method",
        )
        db.session.add(state)
        db.session.commit()

        result = BotConversationStateService.marcar_concluido(9001)
        assert result is True
        db.session.refresh(state)
        assert state.completed_at is not None
        assert state.completion_reason == "payment_confirmed"
        assert state.current_step == "completed"
        assert state.awaiting_payment_method is False


def test_marcar_concluido_idempotente(app, db):
    """Chamar marcar_concluido duas vezes retorna False na segunda (já concluído)."""
    with app.app_context():
        state = BotConversationState(
            provider="chatwoot",
            conversation_id="conv-concluido-2",
            last_reservation_id=9002,
        )
        db.session.add(state)
        db.session.commit()

        assert BotConversationStateService.marcar_concluido(9002) is True
        assert BotConversationStateService.marcar_concluido(9002) is False


def test_marcar_concluido_workflow_state_completed(app, db):
    """Estado concluído deve retornar workflow_state='completed' e allowed_actions=[]."""
    with app.app_context():
        state = BotConversationState(
            provider="chatwoot",
            conversation_id="conv-concluido-3",
            last_reservation_id=9003,
        )
        db.session.add(state)
        db.session.commit()

        BotConversationStateService.marcar_concluido(9003)
        db.session.refresh(state)

        summary = BotConversationStateService.summarize_workflow_state(state)
        assert summary["workflow_state"] == "completed"
        assert summary["allowed_actions"] == []


def test_marcar_concluido_via_group_id_fallback(app, db):
    """marcar_concluido deve encontrar o state via group_id quando last_reservation_id
    aponta para a versão original (v1) e o pagamento foi confirmado em uma versão
    posterior (v2) — caso gerado quando o operador edita a reserva após o bot criar."""
    import uuid
    with app.app_context():
        _seed_status_config(db)
        group = str(uuid.uuid4())

        # v1: reserva original criada pelo bot (agora ARCHIVED_VERSION)
        rv1 = Reserva(
            group_id=group,
            version=1,
            customer_name="Cliente Teste",
            status=ReservaStatus.ARCHIVED_VERSION,
            origin="BOT",
            check_in_date=datetime(2026, 7, 1),
            check_out_date=datetime(2026, 7, 1),
        )
        db.session.add(rv1)
        db.session.flush()

        # State aponta para v1
        state = BotConversationState(
            provider="chatwoot",
            conversation_id="conv-group-fallback",
            last_reservation_id=rv1.id,
            awaiting_payment_method=True,
            current_step="waiting_payment_method",
        )
        db.session.add(state)

        # v2: versão editada pelo operador, marcada como PAID
        rv2 = Reserva(
            group_id=group,
            version=2,
            customer_name="Cliente Teste",
            status=ReservaStatus.PAID,
            origin="BOT",
            check_in_date=datetime(2026, 7, 1),
            check_out_date=datetime(2026, 7, 1),
        )
        db.session.add(rv2)
        db.session.commit()

        # Chama marcar_concluido com o ID da v2 — state aponta para v1
        result = BotConversationStateService.marcar_concluido(rv2.id)
        assert result is True

        db.session.refresh(state)
        assert state.completed_at is not None
        assert state.completion_reason == "payment_confirmed"
        assert state.awaiting_payment_method is False
        # Ponteiro atualizado para a versão paga
        assert state.last_reservation_id == rv2.id
