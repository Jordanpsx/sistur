# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Service para persistir estado estruturado das conversas do bot."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from app.extensions import db
from app.models.bot_conversation_state import BotConversationState


class BotConversationStateService:
    """Operações de upsert e consulta do estado de conversa."""

    _STRING_FIELDS = {
        "contact_id",
        "customer_name",
        "current_intent",
        "current_step",
    }
    _JSON_FIELDS = {"draft_json", "last_quote_json", "metadata_json"}
    _BOOL_FIELDS = {"awaiting_confirmation", "awaiting_payment_method", "handoff_required"}
    _INT_FIELDS = {"inbox_id", "last_reservation_id"}
    _DRAFT_ALLOWED_FIELDS = {
        "source_name",
        "category_name",
        "customer_name",
        "customer_document",
        "customer_phone",
        "check_in_date",
        "check_out_date",
        "items",
        "notes",
    }
    _QUOTE_REQUIRED_FIELDS = {"source_name", "category_name", "check_in_date", "items"}
    _CREATE_REQUIRED_FIELDS = {"source_name", "category_name", "customer_name", "check_in_date", "items"}

    @staticmethod
    def _normalize_provider(value: Any) -> str:
        provider = str(value or "chatwoot").strip().lower()
        if not provider:
            provider = "chatwoot"
        if len(provider) > 50:
            raise ValueError("provider deve ter no máximo 50 caracteres.")
        return provider

    @staticmethod
    def _normalize_digits(value: Any, field_name: str, max_length: int = 30) -> str | None:
        if value in (None, ""):
            return None
        digits = re.sub(r"\D+", "", str(value))
        if not digits:
            return None
        if len(digits) > max_length:
            raise ValueError(f"{field_name} deve ter no máximo {max_length} dígitos.")
        return digits

    @staticmethod
    def _coerce_int(value: Any, field_name: str) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} deve ser inteiro.") from exc

    @staticmethod
    def _coerce_bool(value: Any, field_name: str) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes", "sim", "s"}:
                return True
            if normalized in {"false", "0", "no", "nao", "não", "n"}:
                return False
        if isinstance(value, int) and value in {0, 1}:
            return bool(value)
        raise ValueError(f"{field_name} deve ser booleano.")

    @staticmethod
    def _coerce_json(value: Any, field_name: str) -> str | None:
        if value in (None, ""):
            return None
        if not isinstance(value, (dict, list)):
            raise ValueError(f"{field_name} deve ser objeto ou lista JSON.")
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _decode_json(value: str | None) -> Any:
        if not value:
            return None
        try:
            return json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return None

    @classmethod
    def _normalize_draft(cls, draft: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        unknown = set(draft) - cls._DRAFT_ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"Campos de draft não suportados: {', '.join(sorted(unknown))}.")

        for field in ("source_name", "category_name", "customer_name", "notes"):
            if field in draft:
                value = draft[field]
                normalized[field] = None if value in (None, "") else str(value).strip()

        if "customer_phone" in draft:
            normalized["customer_phone"] = cls._normalize_digits(draft["customer_phone"], "customer_phone")
        if "customer_document" in draft:
            normalized["customer_document"] = cls._normalize_digits(
                draft["customer_document"],
                "customer_document",
            )

        for field in ("check_in_date", "check_out_date"):
            if field in draft:
                value = draft[field]
                if value in (None, ""):
                    normalized[field] = None
                    continue
                text = str(value).strip()
                try:
                    datetime.strptime(text, "%Y-%m-%d")
                except ValueError as exc:
                    raise ValueError(f"{field} deve usar o formato YYYY-MM-DD.") from exc
                normalized[field] = text

        if "items" in draft:
            items = draft["items"]
            if items in (None, ""):
                normalized["items"] = []
            elif not isinstance(items, list):
                raise ValueError("items deve ser uma lista.")
            else:
                normalized_items: list[dict[str, Any]] = []
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        raise ValueError(f"items[{idx}] deve ser um objeto.")
                    if item.get("item_id") in (None, ""):
                        raise ValueError(f"items[{idx}].item_id é obrigatório.")
                    item_id = cls._coerce_int(item.get("item_id"), f"items[{idx}].item_id")
                    quantity = cls._coerce_int(item.get("quantity", 1), f"items[{idx}].quantity") or 1
                    if quantity < 1:
                        raise ValueError(f"items[{idx}].quantity deve ser >= 1.")
                    normalized_item = {"item_id": item_id, "quantity": quantity}
                    if item.get("resource_id") not in (None, ""):
                        normalized_item["resource_id"] = cls._coerce_int(
                            item.get("resource_id"),
                            f"items[{idx}].resource_id",
                        )
                    normalized_items.append(normalized_item)
                normalized["items"] = normalized_items

        return {k: v for k, v in normalized.items() if v is not None}

    @classmethod
    def summarize_draft(cls, state: BotConversationState) -> dict[str, Any]:
        draft = cls._decode_json(state.draft_json) or {}
        if not isinstance(draft, dict):
            draft = {}

        effective = dict(draft)
        effective.setdefault("customer_name", state.customer_name)
        effective.setdefault("customer_phone", state.customer_phone)
        effective.setdefault("customer_document", state.customer_document)

        missing_for_quote = [
            field for field in sorted(cls._QUOTE_REQUIRED_FIELDS)
            if not effective.get(field)
        ]
        missing_for_create = [
            field for field in sorted(cls._CREATE_REQUIRED_FIELDS)
            if not effective.get(field)
        ]
        if not effective.get("items"):
            missing_for_quote = sorted(set(missing_for_quote + ["items"]))
            missing_for_create = sorted(set(missing_for_create + ["items"]))

        return {
            "draft": draft,
            "effective_draft": effective,
            "missing_for_quote": missing_for_quote,
            "missing_for_create": missing_for_create,
            "ready_to_quote": not missing_for_quote,
            "ready_to_create": not missing_for_create,
        }

    @classmethod
    def get_effective_draft_for_action(
        cls,
        conversation_id: str,
        provider: str = "chatwoot",
        *,
        action: str,
    ) -> tuple[BotConversationState, dict[str, Any]]:
        state = cls.get_state(conversation_id, provider)
        if state is None:
            raise ValueError("Estado da conversa não encontrado.")

        summary = cls.summarize_draft(state)
        missing_key = "missing_for_quote" if action == "quote" else "missing_for_create"
        missing = summary[missing_key]
        if missing:
            raise ValueError("Rascunho incompleto. Campos faltantes: " + ", ".join(missing) + ".")

        effective = summary["effective_draft"]
        return state, {
            "source_name": effective.get("source_name"),
            "category_name": effective.get("category_name"),
            "customer_name": effective.get("customer_name"),
            "customer_document": effective.get("customer_document"),
            "customer_phone": effective.get("customer_phone"),
            "check_in_date": effective.get("check_in_date"),
            "check_out_date": effective.get("check_out_date"),
            "items": effective.get("items"),
        }

    @classmethod
    def store_quote(cls, state: BotConversationState, quote: dict[str, Any]) -> BotConversationState:
        state.last_quote_json = json.dumps(quote, ensure_ascii=False, sort_keys=True)
        state.awaiting_confirmation = True
        state.awaiting_payment_method = False
        state.current_intent = "reservation"
        state.current_step = "quoted_waiting_confirmation"
        db.session.commit()
        return state

    @classmethod
    def store_reservation_created(
        cls,
        state: BotConversationState,
        reservation: dict[str, Any],
    ) -> BotConversationState:
        state.last_reservation_id = cls._coerce_int(reservation.get("id"), "reservation.id")
        state.awaiting_confirmation = False
        state.awaiting_payment_method = True
        state.current_intent = "reservation"
        state.current_step = "reservation_created"
        db.session.commit()
        return state

    @classmethod
    def upsert_state(cls, payload: dict[str, Any]) -> BotConversationState:
        conversation_id = str(payload.get("conversation_id") or "").strip()
        if not conversation_id:
            raise ValueError("conversation_id é obrigatório.")
        if len(conversation_id) > 100:
            raise ValueError("conversation_id deve ter no máximo 100 caracteres.")

        provider = cls._normalize_provider(payload.get("provider"))
        state = (
            db.session.query(BotConversationState)
            .filter_by(provider=provider, conversation_id=conversation_id)
            .one_or_none()
        )
        if state is None:
            state = BotConversationState(provider=provider, conversation_id=conversation_id)
            db.session.add(state)

        for field in cls._STRING_FIELDS:
            if field in payload:
                value = payload[field]
                setattr(state, field, None if value in (None, "") else str(value).strip())

        if "customer_phone" in payload:
            state.customer_phone = cls._normalize_digits(payload["customer_phone"], "customer_phone")
        if "customer_document" in payload:
            state.customer_document = cls._normalize_digits(payload["customer_document"], "customer_document")

        for field in cls._INT_FIELDS:
            if field in payload:
                setattr(state, field, cls._coerce_int(payload[field], field))

        for field in cls._BOOL_FIELDS:
            if field in payload:
                setattr(state, field, cls._coerce_bool(payload[field], field))

        for field in cls._JSON_FIELDS:
            if field in payload:
                setattr(state, field, cls._coerce_json(payload[field], field))

        db.session.commit()
        return state

    @classmethod
    def get_state(cls, conversation_id: str, provider: str = "chatwoot") -> BotConversationState | None:
        conversation_id = str(conversation_id or "").strip()
        if not conversation_id:
            raise ValueError("conversation_id é obrigatório.")
        return (
            db.session.query(BotConversationState)
            .filter_by(provider=cls._normalize_provider(provider), conversation_id=conversation_id)
            .one_or_none()
        )

    @classmethod
    def upsert_draft(cls, payload: dict[str, Any]) -> BotConversationState:
        conversation_id = str(payload.get("conversation_id") or "").strip()
        if not conversation_id:
            raise ValueError("conversation_id é obrigatório.")

        provider = cls._normalize_provider(payload.get("provider"))
        draft_patch = payload.get("draft_patch", payload.get("draft_json", {}))
        if not isinstance(draft_patch, dict):
            raise ValueError("draft_patch deve ser um objeto JSON.")

        state = cls.get_state(conversation_id, provider)
        if state is None:
            state = BotConversationState(provider=provider, conversation_id=conversation_id)
            db.session.add(state)

        current_draft = cls._decode_json(state.draft_json) or {}
        if not isinstance(current_draft, dict):
            current_draft = {}

        normalized_patch = cls._normalize_draft(draft_patch)
        replace = cls._coerce_bool(payload.get("replace", False), "replace")
        next_draft = normalized_patch if replace else {**current_draft, **normalized_patch}

        state.draft_json = json.dumps(next_draft, ensure_ascii=False, sort_keys=True)
        state.current_intent = "reservation"
        state.current_step = str(payload.get("current_step") or "draft_updated").strip()

        if next_draft.get("customer_name"):
            state.customer_name = next_draft["customer_name"]
        if next_draft.get("customer_phone"):
            state.customer_phone = next_draft["customer_phone"]
        if next_draft.get("customer_document"):
            state.customer_document = next_draft["customer_document"]

        db.session.commit()
        return state

    @classmethod
    def clear_draft(cls, conversation_id: str, provider: str = "chatwoot") -> BotConversationState:
        state = cls.get_state(conversation_id, provider)
        if state is None:
            raise ValueError("Estado da conversa não encontrado.")
        state.draft_json = None
        state.last_quote_json = None
        state.awaiting_confirmation = False
        state.awaiting_payment_method = False
        state.current_step = "draft_cleared"
        db.session.commit()
        return state

    @classmethod
    def serialize(cls, state: BotConversationState) -> dict[str, Any]:
        def iso(dt: datetime | None) -> str | None:
            return dt.isoformat() if dt else None

        return {
            "id": state.id,
            "provider": state.provider,
            "conversation_id": state.conversation_id,
            "inbox_id": state.inbox_id,
            "contact_id": state.contact_id,
            "customer_phone": state.customer_phone,
            "customer_name": state.customer_name,
            "customer_document": state.customer_document,
            "current_intent": state.current_intent,
            "current_step": state.current_step,
            "draft_json": cls._decode_json(state.draft_json),
            "last_quote_json": cls._decode_json(state.last_quote_json),
            "metadata_json": cls._decode_json(state.metadata_json),
            "last_reservation_id": state.last_reservation_id,
            "awaiting_confirmation": state.awaiting_confirmation,
            "awaiting_payment_method": state.awaiting_payment_method,
            "handoff_required": state.handoff_required,
            "created_at": iso(state.created_at),
            "updated_at": iso(state.updated_at),
        }

    @classmethod
    def serialize_with_draft_summary(cls, state: BotConversationState) -> dict[str, Any]:
        data = cls.serialize(state)
        data["draft_summary"] = cls.summarize_draft(state)
        return data
