# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes HTTP do catálogo versionado de contextos do bot."""

from __future__ import annotations

import json

import pytest

from app.models.bot_context_topic import BotContextTopic
from app.models.reservas import ReservaSource


VALID_KEY = "test-bot-key-context-catalog"
CATALOG_ENDPOINT = "/api/v1/bot/context-catalog"
RESOLVE_ENDPOINT = "/api/v1/bot/contexts/resolve"


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict[str, str]:
    return {
        "X-Bot-Api-Key": VALID_KEY,
        "Content-Type": "application/json",
    }


def _seed_contexts(db) -> None:
    source = ReservaSource(
        name="Cachoeira",
        display_name="Cachoeira",
        inbox_id=2,
        is_active=True,
    )
    db.session.add(source)
    db.session.flush()
    db.session.add_all([
        BotContextTopic(
            source_id=source.id,
            slug="geral",
            title="Geral",
            selector_summary="Regras gerais.",
            content="Sempre responda em português.",
            topics_json=json.dumps(["atendimento"]),
            applies_to_json="[]",
            dependencies_json="[]",
            conflicts_json="[]",
            priority="operational",
            version=1,
            is_active=True,
        ),
        BotContextTopic(
            source_id=source.id,
            slug="churrasqueira",
            title="Churrasqueira",
            selector_summary="Uso e restrições de churrasqueiras.",
            content="Não é permitido levar churrasqueira portátil.",
            topics_json=json.dumps(["churrasqueira portátil", "carvão"]),
            applies_to_json=json.dumps(["day_use"]),
            dependencies_json="[]",
            conflicts_json="[]",
            priority="critical",
            version=3,
            is_active=True,
        ),
    ])
    db.session.commit()


def test_catalog_requires_auth(client):
    response = client.get(CATALOG_ENDPOINT)
    assert response.status_code == 401


def test_catalog_returns_compact_metadata(client, db):
    _seed_contexts(db)
    response = client.get(
        f"{CATALOG_ENDPOINT}?inbox_id=2&applies_to=day_use",
        headers=_headers(),
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["count"] == 2
    assert {context["slug"] for context in data["contexts"]} == {
        "geral",
        "churrasqueira",
    }
    assert all("content" not in context for context in data["contexts"])


def test_resolve_returns_full_multiple_contexts(client, db):
    _seed_contexts(db)
    response = client.post(
        RESOLVE_ENDPOINT,
        headers=_headers(),
        json={
            "inbox_id": 2,
            "context_slugs": ["churrasqueira"],
            "applies_to": "day_use",
            "include_base": True,
        },
    )

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert [context["slug"] for context in data["contexts"]] == [
        "geral",
        "churrasqueira",
    ]
    assert "Não é permitido levar churrasqueira portátil." in data["merged_content"]
    assert data["context_refs"][1]["version"] == 3


@pytest.mark.parametrize(
    "payload, message",
    [
        (None, "Corpo JSON"),
        ({"inbox_id": 2, "context_ids": "1"}, "context_ids"),
        ({"inbox_id": 2, "context_slugs": "geral"}, "context_slugs"),
        ({"inbox_id": 2, "context_slugs": ["geral"], "include_base": "sim"}, "include_base"),
        ({"inbox_id": 2, "context_slugs": ["geral"], "applies_to": 123}, "applies_to"),
        ({"inbox_id": 2, "context_slugs": []}, "ao menos"),
        ({"inbox_id": 2, "context_slugs": ["desconhecido"]}, "desconhecidos"),
    ],
)
def test_resolve_validates_payload(client, db, payload, message):
    _seed_contexts(db)
    response = client.post(
        RESOLVE_ENDPOINT,
        headers=_headers(),
        json=payload,
    )

    assert response.status_code == 400
    assert message in response.get_json()["message"]
