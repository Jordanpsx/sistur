# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Service para persistir estado estruturado das conversas do bot."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from app.extensions import db
from app.models.bot_conversation_state import BotConversationState
from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource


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
        "people_count",
        "entry_counts",
        "full_count",
        "half_count",
        "exempt_count",
        "children_checked",
        "children_count",
        "children_ages",
        "senior_count",
        "guest_ages",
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

    @classmethod
    def _coerce_non_negative_int(cls, value: Any, field_name: str) -> int | None:
        number = cls._coerce_int(value, field_name)
        if number is not None and number < 0:
            raise ValueError(f"{field_name} deve ser >= 0.")
        return number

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

    @staticmethod
    def _category_slug(value: Any) -> str:
        text = str(value or "").strip().lower()
        return re.sub(r"[^a-z0-9]+", "", text)

    @classmethod
    def _is_day_use_draft(cls, draft: dict[str, Any]) -> bool:
        slug = cls._category_slug(draft.get("category_name"))
        return slug in {"dayuse", "dayuso"} or "dayuse" in slug

    @classmethod
    def _requires_checkout(cls, draft: dict[str, Any]) -> bool:
        return "camping" in cls._category_slug(draft.get("category_name"))

    @classmethod
    def _normalize_age_list(cls, value: Any, field_name: str) -> list[int]:
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise ValueError(f"{field_name} deve ser uma lista.")
        ages: list[int] = []
        for idx, raw in enumerate(value):
            age = cls._coerce_non_negative_int(raw, f"{field_name}[{idx}]")
            if age is None:
                continue
            if age > 130:
                raise ValueError(f"{field_name}[{idx}] deve ser uma idade plausível.")
            ages.append(age)
        return ages

    @classmethod
    def _normalize_entry_counts(cls, value: Any) -> dict[str, int]:
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise ValueError("entry_counts deve ser um objeto JSON.")

        aliases = {
            "full": "full",
            "full_count": "full",
            "inteira": "full",
            "inteiras": "full",
            "adult": "full",
            "adults": "full",
            "adulto": "full",
            "adultos": "full",
            "half": "half",
            "half_count": "half",
            "meia": "half",
            "meias": "half",
            "meia_entrada": "half",
            "senior": "half",
            "seniors": "half",
            "idoso": "half",
            "idosos": "half",
            "exempt": "exempt",
            "exempt_count": "exempt",
            "isento": "exempt",
            "isentos": "exempt",
            "isenta": "exempt",
            "isentas": "exempt",
        }
        counts = {"full": 0, "half": 0, "exempt": 0}
        for raw_key, raw_value in value.items():
            key = aliases.get(str(raw_key).strip().lower())
            if key is None:
                raise ValueError(f"entry_counts.{raw_key} não é suportado.")
            number = cls._coerce_non_negative_int(raw_value, f"entry_counts.{raw_key}") or 0
            counts[key] += number
        return {k: v for k, v in counts.items() if v > 0}
    @classmethod
    def _source_name_for_inbox(cls, inbox_id: int | None) -> str | None:
        if not inbox_id:
            return None
        source = (
            db.session.query(ReservaSource)
            .filter(
                ReservaSource.inbox_id == inbox_id,
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .first()
        )
        return source.name if source else None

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
        if "people_count" in draft:
            people_count = cls._coerce_int(draft["people_count"], "people_count")
            if people_count is not None and people_count < 1:
                raise ValueError("people_count deve ser >= 1.")
            normalized["people_count"] = people_count
        if "entry_counts" in draft:
            normalized["entry_counts"] = cls._normalize_entry_counts(draft["entry_counts"])
        flat_entry_counts: dict[str, int] = {}
        for field, key in (
            ("full_count", "full"),
            ("half_count", "half"),
            ("exempt_count", "exempt"),
        ):
            if field in draft:
                value = cls._coerce_non_negative_int(draft[field], field) or 0
                if value > 0:
                    flat_entry_counts[key] = value
        if flat_entry_counts:
            current_counts = normalized.get("entry_counts", {})
            normalized["entry_counts"] = {**current_counts, **flat_entry_counts}
        for field in ("children_count", "senior_count"):
            if field in draft:
                value = cls._coerce_non_negative_int(draft[field], field)
                if value is not None:
                    normalized[field] = value
        if "children_checked" in draft:
            normalized["children_checked"] = cls._coerce_bool(draft["children_checked"], "children_checked")
        if "children_ages" in draft:
            normalized["children_ages"] = cls._normalize_age_list(draft["children_ages"], "children_ages")
        if "guest_ages" in draft:
            normalized["guest_ages"] = cls._normalize_age_list(draft["guest_ages"], "guest_ages")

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
    def _apply_category_date_policy(cls, draft: dict[str, Any]) -> dict[str, Any]:
        if cls._is_day_use_draft(draft) and draft.get("check_out_date"):
            return {k: v for k, v in draft.items() if k != "check_out_date"}
        return draft

    @classmethod
    def _category_for_draft(cls, draft: dict[str, Any]) -> ReservaCategory | None:
        source_name = draft.get("source_name")
        category_name = draft.get("category_name")
        if not source_name or not category_name:
            return None
        return (
            db.session.query(ReservaCategory)
            .join(ReservaSource, ReservaCategory.source_id == ReservaSource.id)
            .filter(
                ReservaSource.name == source_name,
                ReservaSource.deleted_at.is_(None),
                ReservaCategory.name == category_name,
                ReservaCategory.deleted_at.is_(None),
            )
            .first()
        )

    @classmethod
    def _entry_tickets_for_draft(cls, draft: dict[str, Any]) -> list[ReservaItem]:
        category = cls._category_for_draft(draft)
        if category is None:
            return []
        return (
            db.session.query(ReservaItem)
            .filter(
                ReservaItem.category_id == category.id,
                ReservaItem.is_entry_ticket.is_(True),
                ReservaItem.deleted_at.is_(None),
            )
            .order_by(ReservaItem.name.asc())
            .all()
        )

    @classmethod
    def _entry_ticket_for_kind(cls, draft: dict[str, Any], kind: str) -> ReservaItem | None:
        tickets = cls._entry_tickets_for_draft(draft)
        if not tickets:
            return None
        matchers = {
            "full": lambda name: "inteira" in name and "meia" not in name,
            "half": lambda name: "meia" in name,
            "exempt": lambda name: "isento" in name or "isenta" in name,
        }
        matcher = matchers.get(kind)
        if matcher:
            found = next((item for item in tickets if matcher(item.name.lower())), None)
            if found:
                return found
        return tickets[0] if kind == "full" else None

    @classmethod
    def _effective_entry_counts(cls, draft: dict[str, Any]) -> dict[str, int]:
        counts = dict(draft.get("entry_counts") or {})
        if not counts and draft.get("people_count"):
            counts["full"] = int(draft["people_count"])
        senior_count = int(draft.get("senior_count") or 0)
        if senior_count and not draft.get("entry_counts"):
            counts["half"] = counts.get("half", 0) + senior_count
            counts["full"] = max(0, counts.get("full", 0) - senior_count)
        guest_ages = draft.get("guest_ages") or []
        if guest_ages and not draft.get("entry_counts"):
            senior_from_ages = sum(1 for age in guest_ages if age >= 60)
            if senior_from_ages:
                counts["half"] = counts.get("half", 0) + senior_from_ages
                counts["full"] = max(0, counts.get("full", 0) - senior_from_ages)
        return {k: int(v) for k, v in counts.items() if int(v or 0) > 0}

    @classmethod
    def _merge_entry_counts_as_tickets(
        cls,
        draft: dict[str, Any],
        *,
        replace_existing_entry_tickets: bool,
    ) -> dict[str, Any]:
        counts = cls._effective_entry_counts(draft)
        if not counts:
            return draft

        next_items: list[dict[str, Any]] = []
        for item in draft.get("items") or []:
            item_id = item.get("item_id")
            item_obj = None
            if item_id:
                item_obj = (
                    db.session.query(ReservaItem)
                    .filter(ReservaItem.id == item_id, ReservaItem.deleted_at.is_(None))
                    .first()
                )
            if item_obj and item_obj.is_entry_ticket:
                if not replace_existing_entry_tickets:
                    next_items.append(item)
                continue
            next_items.append(item)

        entry_items: list[dict[str, int]] = []
        for kind in ("full", "half", "exempt"):
            quantity = counts.get(kind, 0)
            if quantity <= 0:
                continue
            ticket = cls._entry_ticket_for_kind(draft, kind)
            if ticket is not None:
                entry_items.append({"item_id": ticket.id, "quantity": quantity})

        if not entry_items:
            return draft
        total_people = sum(item["quantity"] for item in entry_items)
        return {
            **draft,
            "people_count": draft.get("people_count") or total_people,
            "entry_counts": counts,
            "items": entry_items + next_items,
        }

    @classmethod
    def _entry_policy_missing_fields(cls, draft: dict[str, Any]) -> list[str]:
        missing: list[str] = []
        counts = cls._effective_entry_counts(draft)
        full_count = counts.get("full", 0)
        children_count = int(draft.get("children_count") or 0)
        children_ages = draft.get("children_ages") or []

        if full_count > 1 and "children_checked" not in draft:
            missing.append("children_check")
        if draft.get("children_checked") is True and children_count > 0 and not children_ages:
            missing.append("children_ages")
        return missing

    @classmethod
    def summarize_draft(cls, state: BotConversationState) -> dict[str, Any]:
        draft = cls._decode_json(state.draft_json) or {}
        if not isinstance(draft, dict):
            draft = {}

        effective = dict(draft)
        effective.setdefault("source_name", cls._source_name_for_inbox(state.inbox_id))
        effective.setdefault("customer_name", state.customer_name)
        effective.setdefault("customer_phone", state.customer_phone)
        effective.setdefault("customer_document", state.customer_document)
        effective = cls._apply_category_date_policy(effective)
        effective = cls._merge_entry_counts_as_tickets(
            effective,
            replace_existing_entry_tickets=False,
        )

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
        if cls._requires_checkout(effective) and not effective.get("check_out_date"):
            missing_for_quote = sorted(set(missing_for_quote + ["check_out_date"]))
            missing_for_create = sorted(set(missing_for_create + ["check_out_date"]))

        entry_missing = cls._entry_policy_missing_fields(effective)
        if entry_missing:
            missing_for_quote = sorted(set(missing_for_quote + entry_missing))
            missing_for_create = sorted(set(missing_for_create + entry_missing))

        return {
            "draft": draft,
            "effective_draft": effective,
            "entry_counts": cls._effective_entry_counts(effective),
            "missing_for_quote": missing_for_quote,
            "missing_for_create": missing_for_create,
            "ready_to_quote": not missing_for_quote,
            "ready_to_create": not missing_for_create,
        }

    @classmethod
    def summarize_workflow_state(cls, state: BotConversationState) -> dict[str, Any]:
        draft_summary = cls.summarize_draft(state)
        has_draft = bool(draft_summary["draft"])
        has_quote = bool(cls._decode_json(state.last_quote_json))
        has_reservation = bool(state.last_reservation_id)

        allowed_actions: list[str]
        missing_fields: list[str] = []
        next_required_field: str | None = None

        if state.handoff_required:
            workflow_state = "handoff_required"
            allowed_actions = ["handoff"]
            instruction = "Conversa marcada para atendimento humano. Não prossiga com reserva automática."
        elif has_reservation and state.awaiting_payment_method:
            workflow_state = "waiting_payment_method"
            allowed_actions = ["ask_payment_method", "generate_pix", "generate_card_link"]
            instruction = "Reserva já criada. Pergunte ou use o método de pagamento escolhido pelo cliente."
        elif has_reservation:
            workflow_state = "reservation_created"
            allowed_actions = ["ask_payment_method"]
            instruction = "Reserva criada. O próximo passo é definir forma de pagamento."
        elif state.awaiting_confirmation and has_quote:
            workflow_state = "quoted_waiting_confirmation"
            allowed_actions = ["ask_confirmation", "create_reservation_from_draft", "update_draft"]
            instruction = "Cotação já feita. Aguarde confirmação explícita antes de criar a reserva."
        elif draft_summary["ready_to_quote"]:
            workflow_state = "ready_to_quote"
            allowed_actions = ["quote_draft", "update_draft"]
            instruction = "Rascunho completo para cotação. Cote antes de informar preço ou criar reserva."
        elif has_draft:
            workflow_state = "collecting_reservation_data"
            allowed_actions = ["update_draft", "ask_missing_field"]
            missing_fields = draft_summary["missing_for_quote"]
            next_required_field = missing_fields[0] if missing_fields else None
            instruction = "Rascunho parcial. Peça apenas o próximo campo faltante antes de cotar."
        else:
            workflow_state = "message_received"
            allowed_actions = ["answer", "update_draft", "search_reservations", "handoff"]
            missing_fields = draft_summary["missing_for_quote"]
            next_required_field = missing_fields[0] if missing_fields else None
            instruction = "Sem rascunho ativo. Responda normalmente ou inicie rascunho se houver intenção de reserva."

        return {
            "workflow_state": workflow_state,
            "allowed_actions": allowed_actions,
            "missing_fields": missing_fields,
            "next_required_field": next_required_field,
            "instruction": instruction,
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
            "people_count": effective.get("people_count"),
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
        next_draft.setdefault("source_name", cls._source_name_for_inbox(state.inbox_id))
        next_draft = cls._apply_category_date_policy(next_draft)
        next_draft = cls._merge_entry_counts_as_tickets(
            next_draft,
            replace_existing_entry_tickets=bool(
                {"people_count", "entry_counts", "full_count", "half_count", "exempt_count", "senior_count", "guest_ages"}
                & set(draft_patch)
            ),
        )

        if next_draft != current_draft:
            state.last_quote_json = None
            state.awaiting_confirmation = False
            state.awaiting_payment_method = False
            state.last_reservation_id = None

        state.draft_json = json.dumps(next_draft, ensure_ascii=False, sort_keys=True)
        state.current_intent = "reservation"

        if next_draft.get("customer_name"):
            state.customer_name = next_draft["customer_name"]
        if next_draft.get("customer_phone"):
            state.customer_phone = next_draft["customer_phone"]
        if next_draft.get("customer_document"):
            state.customer_document = next_draft["customer_document"]

        draft_summary = cls.summarize_draft(state)
        if payload.get("current_step"):
            state.current_step = str(payload["current_step"]).strip()
        elif draft_summary["ready_to_quote"]:
            state.current_step = "ready_to_quote"
        else:
            state.current_step = "collecting_reservation_data"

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
        data["workflow"] = cls.summarize_workflow_state(state)
        return data
