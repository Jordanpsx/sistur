# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Service para persistir estado estruturado das conversas do bot."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func

from app.core.audit import AuditService
from app.core.dados_sensiveis import mascarar_estado
from app.extensions import db
from app.models.bot_conversation_state import BotConversationState
from app.models.reservas import Reserva, ReservaCategory, ReservaItem, ReservaSource, ReservaStatus


class BotConversationStateService:
    """Operações de upsert e consulta do estado de conversa."""

    _AUDIT_MODULE = "bot_conversation_states"

    _CHILD_EXEMPT_MAX_AGE = 5
    _CHILD_HALF_MAX_AGE = 12
    _SENIOR_HALF_MIN_AGE = 60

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
        "booking_name",
        "booking_name_confirmed",
        "reservation_name",
        "customer_name",
        "customer_name_source",
        "customer_name_confirmed",
        "customer_document",
        "customer_phone",
        "check_in_date",
        "check_out_date",
        "people_count",
        "entry_counts",
        "entry_age_details",
        "entry_counts_confirmed",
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
    _CREATE_REQUIRED_FIELDS = {"source_name", "category_name", "booking_name", "check_in_date", "items"}
    # Campos que não afetam preço: atualizar esses campos após cotar não invalida a cotação existente.
    _QUOTE_PRESERVING_FIELDS = {
        "booking_name",
        "booking_name_confirmed",
        "reservation_name",
        "customer_name",
        "customer_name_source",
        "customer_name_confirmed",
        "customer_document",
        "customer_phone",
        "notes",
    }
    _CUSTOMER_NAME_BLOCKED_TERMS = {
        "adm",
        "admin",
        "atendimento",
        "bot",
        "cachoeira",
        "cliente",
        "contato",
        "empresa",
        "familia",
        "família",
        "girassol",
        "grupo",
        "loja",
        "pousada",
        "restaurante",
        "suporte",
        "vendas",
    }

    @staticmethod
    def _utcnow() -> datetime:
        """Retorna o horário atual em UTC para cálculos de idade."""
        return datetime.now(timezone.utc)

    @classmethod
    def _state_snapshot(cls, state: BotConversationState) -> dict[str, Any]:
        """Monta snapshot serializável do estado para auditoria.

        Diferente de ``serialize``, que alimenta a API do bot e precisa do
        documento íntegro para criar reserva, aqui o documento sai mascarado:
        a trilha só precisa registrar que ele mudou.
        """
        return mascarar_estado(cls.serialize(state)) or {}

    @staticmethod
    def _coerce_datetime_utc(value: datetime | None) -> datetime | None:
        """Normaliza datetimes do banco para UTC quando vierem sem timezone."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @classmethod
    def _age_hours(cls, value: datetime | None) -> float | None:
        """Calcula idade aproximada em horas a partir de um timestamp."""
        normalized = cls._coerce_datetime_utc(value)
        if normalized is None:
            return None
        delta = cls._utcnow() - normalized
        return max(0.0, round(delta.total_seconds() / 3600, 1))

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
    def _normalize_name_token(value: str) -> str:
        text = value.strip().lower()
        replacements = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")
        return text.translate(replacements)

    @classmethod
    def _looks_like_full_person_name(cls, value: Any) -> bool:
        text = str(value or "").strip()
        if not text or any(char.isdigit() for char in text):
            return False
        if re.search(r"[^A-Za-zÀ-ÖØ-öø-ÿ' -]", text):
            return False

        parts = [part for part in re.split(r"\s+", text) if part]
        if len(parts) < 2:
            return False
        if any(len(part.strip("' -")) < 2 for part in parts):
            return False

        tokens = {cls._normalize_name_token(part.strip("' -")) for part in parts}
        if tokens & cls._CUSTOMER_NAME_BLOCKED_TERMS:
            return False
        return True

    @classmethod
    def _customer_name_missing_fields(cls, draft: dict[str, Any]) -> list[str]:
        name = draft.get("customer_name")
        if not name:
            return []
        if not cls._looks_like_full_person_name(name):
            return ["customer_full_name"]

        source = str(draft.get("customer_name_source") or "").strip().lower()
        if source == "whatsapp_nickname" and draft.get("customer_name_confirmed") is not True:
            return ["customer_name_confirmation"]
        return []

    @classmethod
    def _booking_name_missing_fields(cls, draft: dict[str, Any]) -> list[str]:
        name = draft.get("booking_name")
        if not name:
            return []
        if not cls._looks_like_full_person_name(name):
            return ["booking_full_name"]
        if draft.get("booking_name_confirmed") is not True:
            return ["booking_name_confirmation"]
        return []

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
    def _entry_kind_for_age(cls, age: int) -> str:
        if age >= cls._SENIOR_HALF_MIN_AGE:
            return "half"
        if age <= cls._CHILD_EXEMPT_MAX_AGE:
            return "exempt"
        if age <= cls._CHILD_HALF_MAX_AGE:
            return "half"
        return "full"

    @classmethod
    def _entry_counts_from_ages(cls, ages: list[int]) -> dict[str, int]:
        counts = {"full": 0, "half": 0, "exempt": 0}
        for age in ages:
            counts[cls._entry_kind_for_age(age)] += 1
        return {k: v for k, v in counts.items() if v > 0}

    @staticmethod
    def _sum_entry_counts(counts: dict[str, int]) -> int:
        return sum(int(v or 0) for v in counts.values())

    @classmethod
    def _normalize_entry_age_details(cls, value: Any) -> dict[str, list[int]]:
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise ValueError("entry_age_details deve ser um objeto JSON.")

        aliases = {
            "half": "half",
            "half_count": "half",
            "meia": "half",
            "meias": "half",
            "meia_entrada": "half",
            "meia-entrada": "half",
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
        details: dict[str, list[int]] = {"half": [], "exempt": []}
        for raw_key, raw_value in value.items():
            key = aliases.get(str(raw_key).strip().lower())
            if key is None:
                raise ValueError(f"entry_age_details.{raw_key} não é suportado.")
            ages = cls._normalize_age_list(raw_value, f"entry_age_details.{raw_key}")
            details[key].extend(ages)
        return {k: v for k, v in details.items() if v}

    @classmethod
    def _entry_age_details_from_known_ages(cls, draft: dict[str, Any]) -> dict[str, list[int]]:
        inferred: dict[str, list[int]] = {"half": [], "exempt": []}
        people_count = int(draft.get("people_count") or 0)
        guest_ages = draft.get("guest_ages") or []
        children_ages = draft.get("children_ages") or []

        ages_to_classify: list[int] = []
        if guest_ages and (not people_count or len(guest_ages) == people_count):
            ages_to_classify = guest_ages
        elif children_ages:
            ages_to_classify = children_ages

        for age in ages_to_classify:
            kind = cls._entry_kind_for_age(age)
            if kind in inferred:
                inferred[kind].append(age)
        return {k: v for k, v in inferred.items() if v}

    @classmethod
    def _effective_entry_age_details(cls, draft: dict[str, Any]) -> dict[str, list[int]]:
        explicit = draft.get("entry_age_details") or {}
        inferred = cls._entry_age_details_from_known_ages(draft)
        details: dict[str, list[int]] = {}
        for kind in ("half", "exempt"):
            if explicit.get(kind):
                details[kind] = list(explicit[kind])
            elif inferred.get(kind):
                details[kind] = list(inferred[kind])
        return details

    @classmethod
    def _entry_age_details_invalid(cls, counts: dict[str, int], details: dict[str, list[int]]) -> bool:
        for kind in ("half", "exempt"):
            if len(details.get(kind, [])) > int(counts.get(kind, 0) or 0):
                return True
            if any(cls._entry_kind_for_age(age) != kind for age in details.get(kind, [])):
                return True
        return False

    @classmethod
    def _entry_confirmation_summary(cls, draft: dict[str, Any]) -> dict[str, Any]:
        counts = cls._effective_entry_counts(draft)
        details = cls._effective_entry_age_details(draft)
        return {
            "full_count": int(counts.get("full", 0) or 0),
            "half_count": int(counts.get("half", 0) or 0),
            "half_ages": details.get("half", []),
            "exempt_count": int(counts.get("exempt", 0) or 0),
            "exempt_ages": details.get("exempt", []),
            "confirmed": draft.get("entry_counts_confirmed") is True,
            "confirmation_text": cls._entry_confirmation_text(counts, details),
        }

    @staticmethod
    def _entry_confirmation_text(counts: dict[str, int], details: dict[str, list[int]]) -> str:
        full_count = int(counts.get("full", 0) or 0)
        half_count = int(counts.get("half", 0) or 0)
        exempt_count = int(counts.get("exempt", 0) or 0)
        half_ages = details.get("half", [])
        exempt_ages = details.get("exempt", [])

        lines = [
            "Confirmando as entradas, são:",
            "",
            f"{full_count}x inteiras",
            "",
            f"{half_count}x meia-entrada",
        ]
        lines.extend(f"- {age} anos" for age in half_ages)
        lines.extend(["", f"{exempt_count}x isentos"])
        lines.extend(f"- {age} anos" for age in exempt_ages)
        lines.extend(["", "Está correto?"])
        return "\n".join(lines)

    @staticmethod
    def _entry_confirmation_signature(draft: dict[str, Any]) -> tuple[Any, ...]:
        return (
            draft.get("people_count"),
            draft.get("entry_counts"),
            draft.get("entry_age_details"),
            draft.get("children_count"),
            draft.get("children_ages"),
            draft.get("guest_ages"),
            draft.get("senior_count"),
        )

    @staticmethod
    def _customer_name_confirmation_signature(draft: dict[str, Any]) -> tuple[Any, ...]:
        return (
            draft.get("customer_name"),
            draft.get("customer_name_source"),
        )

    @staticmethod
    def _booking_name_confirmation_signature(draft: dict[str, Any]) -> tuple[Any, ...]:
        return (draft.get("booking_name"),)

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
    def _price_affecting_fields_changed(cls, old_draft: dict, new_draft: dict) -> bool:
        """Retorna True se algum campo que afeta o preço mudou entre dois rascunhos.

        Campos em _QUOTE_PRESERVING_FIELDS (ex: booking_name, customer_phone) são ignorados
        porque não impactam o valor calculado — atualizar esses campos não deve invalidar
        uma cotação já gerada.
        """
        price_fields = cls._DRAFT_ALLOWED_FIELDS - cls._QUOTE_PRESERVING_FIELDS
        return any(old_draft.get(f) != new_draft.get(f) for f in price_fields)

    @classmethod
    def _normalize_draft(cls, draft: dict[str, Any]) -> dict[str, Any]:
        normalized: dict[str, Any] = {}
        unknown = set(draft) - cls._DRAFT_ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"Campos de draft não suportados: {', '.join(sorted(unknown))}.")

        if "reservation_name" in draft and "booking_name" not in draft:
            draft = {**draft, "booking_name": draft["reservation_name"]}

        for field in ("source_name", "category_name", "booking_name", "customer_name", "notes"):
            if field in draft:
                value = draft[field]
                normalized[field] = None if value in (None, "") else str(value).strip()
        if "booking_name_confirmed" in draft:
            normalized["booking_name_confirmed"] = cls._coerce_bool(
                draft["booking_name_confirmed"],
                "booking_name_confirmed",
            )
        if "customer_name_source" in draft:
            value = draft["customer_name_source"]
            normalized["customer_name_source"] = None if value in (None, "") else str(value).strip().lower()
        if "customer_name_confirmed" in draft:
            normalized["customer_name_confirmed"] = cls._coerce_bool(
                draft["customer_name_confirmed"],
                "customer_name_confirmed",
            )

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
            normalized["entry_counts_source"] = "explicit"
        if "entry_age_details" in draft:
            normalized["entry_age_details"] = cls._normalize_entry_age_details(draft["entry_age_details"])
        if "entry_counts_confirmed" in draft:
            normalized["entry_counts_confirmed"] = cls._coerce_bool(
                draft["entry_counts_confirmed"],
                "entry_counts_confirmed",
            )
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
            normalized["entry_counts_source"] = "explicit"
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
                func.lower(ReservaSource.name) == source_name.lower(),
                ReservaSource.deleted_at.is_(None),
                func.lower(ReservaCategory.name) == category_name.lower(),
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
        source = str(draft.get("entry_counts_source") or "").strip().lower()
        fixed_counts = bool(counts and source in {"explicit", "policy"})
        people_count = int(draft.get("people_count") or 0)
        guest_ages = draft.get("guest_ages") or []
        children_ages = draft.get("children_ages") or []

        if guest_ages and people_count and len(guest_ages) == people_count and not fixed_counts:
            return cls._entry_counts_from_ages(guest_ages)

        if not counts and people_count:
            counts["full"] = people_count

        if children_ages and not fixed_counts:
            child_counts = cls._entry_counts_from_ages(children_ages)
            child_total = cls._sum_entry_counts(child_counts)
            counts["full"] = max(0, counts.get("full", 0) - child_total)
            for kind, quantity in child_counts.items():
                counts[kind] = counts.get(kind, 0) + quantity

        senior_count = int(draft.get("senior_count") or 0)
        if senior_count and not fixed_counts:
            counts["half"] = counts.get("half", 0) + senior_count
            counts["full"] = max(0, counts.get("full", 0) - senior_count)

        if guest_ages and not fixed_counts and not (people_count and len(guest_ages) == people_count):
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
        entry_counts_source = draft.get("entry_counts_source")
        if entry_counts_source != "explicit" and {"children_ages", "guest_ages", "senior_count"} & set(draft):
            entry_counts_source = "policy"
        elif not entry_counts_source and draft.get("people_count"):
            entry_counts_source = "people_count"
        return {
            **draft,
            "people_count": draft.get("people_count") or total_people,
            "entry_counts": counts,
            "entry_counts_source": entry_counts_source,
            "items": entry_items + next_items,
        }

    @classmethod
    def _entry_policy_missing_fields(cls, draft: dict[str, Any]) -> list[str]:
        missing: list[str] = []
        counts = cls._effective_entry_counts(draft)
        details = cls._effective_entry_age_details(draft)
        full_count = counts.get("full", 0)
        half_count = counts.get("half", 0)
        exempt_count = counts.get("exempt", 0)
        children_count = int(draft.get("children_count") or 0)
        children_ages = draft.get("children_ages") or []
        people_count = int(draft.get("people_count") or 0)

        if full_count > 1 and "children_checked" not in draft:
            missing.append("children_check")
        if draft.get("children_checked") is True and children_count > 0 and len(children_ages) < children_count:
            missing.append("children_ages")
        if half_count > 0 and len(details.get("half", [])) < half_count:
            missing.append("entry_half_ages")
        if exempt_count > 0 and len(details.get("exempt", [])) < exempt_count:
            missing.append("entry_exempt_ages")
        if cls._entry_age_details_invalid(counts, details):
            missing.append("entry_age_details_invalid")
        # Guardam de segurança verificadas antes do mismatch para ter prioridade
        # de bloqueio: são erros mais específicos e acionáveis que o genérico mismatch.
        #
        # Guarda 1: rascunho com APENAS isentos confirmados é inválido.
        # Se full==0 e half==0 e exempt>0, o bot esqueceu de incluir as entradas pagas.
        _entry_guard_fired = False
        if (
            draft.get("entry_counts_confirmed") is True
            and full_count == 0
            and half_count == 0
            and exempt_count > 0
        ):
            missing.append("only_exempt_entries")
            _entry_guard_fired = True
        # Guarda 2: meia-entradas sem nenhuma inteira — requer escalada humana.
        # Nenhum grupo legítimo tem apenas meia-entrada; o bot deve perguntar e,
        # se o cliente confirmar, escalar para atendimento humano.
        elif (
            draft.get("entry_counts_confirmed") is True
            and full_count == 0
            and half_count > 0
        ):
            missing.append("only_half_entries")
            _entry_guard_fired = True
        # entry_counts_mismatch é consequência das guardam acima; só dispara de forma
        # independente quando nenhuma guarda específica já identificou o problema.
        if not _entry_guard_fired and people_count and cls._sum_entry_counts(counts) != people_count:
            missing.append("entry_counts_mismatch")
        if counts and not missing and draft.get("entry_counts_confirmed") is not True:
            missing.append("entry_counts_confirmation")
        return missing

    @classmethod
    def _entry_policy(cls) -> dict[str, int]:
        return {
            "child_exempt_max_age": cls._CHILD_EXEMPT_MAX_AGE,
            "child_half_max_age": cls._CHILD_HALF_MAX_AGE,
            "senior_half_min_age": cls._SENIOR_HALF_MIN_AGE,
        }

    @classmethod
    def _field_prompt(cls, field: str) -> dict[str, str]:
        prompts = {
            "category_name": {
                "blocking_reason": "reservation_category_missing",
                "next_question": "Pergunte se a reserva é para Day Use ou Camping.",
            },
            "check_in_date": {
                "blocking_reason": "check_in_date_missing",
                "next_question": "Pergunte a data de entrada da reserva.",
            },
            "check_out_date": {
                "blocking_reason": "check_out_date_missing_for_camping",
                "next_question": "Como é Camping, pergunte a data de saída/check-out.",
            },
            "items": {
                "blocking_reason": "reservation_items_missing",
                "next_question": "Pergunte quais entradas ou itens adicionais o cliente deseja reservar.",
            },
            "source_name": {
                "blocking_reason": "source_missing",
                "next_question": "Identifique internamente o local pelo inbox do Chatwoot antes de continuar.",
            },
            "customer_name": {
                "blocking_reason": "customer_name_missing",
                "next_question": "Pergunte o nome do cliente para concluir a reserva.",
            },
            "booking_name": {
                "blocking_reason": "booking_name_missing",
                "next_question": "Poderia me fornecer o nome completo de quem será o responsável pela reserva?",
            },
            "booking_full_name": {
                "blocking_reason": "booking_full_name_required",
                "next_question": "Peça o nome completo do responsável pela reserva, com nome e sobrenome.",
            },
            "booking_name_confirmation": {
                "blocking_reason": "booking_name_confirmation_required",
                "next_question": "Confirme explicitamente o nome completo do responsável pela reserva antes de criar.",
            },
            "customer_full_name": {
                "blocking_reason": "customer_full_name_required",
                "next_question": "Peça o nome completo do cliente, com nome e sobrenome, antes de criar a reserva.",
            },
            "customer_name_confirmation": {
                "blocking_reason": "customer_name_confirmation_required",
                "next_question": "Confirme com o cliente se a reserva será feita no nome sugerido pelo WhatsApp ou no nome de outra pessoa.",
            },
            "children_check": {
                "blocking_reason": "children_check_required",
                "next_question": "Antes de cotar, pergunte se alguma das pessoas é criança.",
            },
            "children_ages": {
                "blocking_reason": "children_ages_required",
                "next_question": "Pergunte a idade de cada criança para aplicar inteira, meia-entrada ou isenção corretamente.",
            },
            "entry_counts_mismatch": {
                "blocking_reason": "entry_counts_mismatch",
                "next_question": "Confirme a quantidade total de pessoas e quantas são inteira, meia-entrada ou isentas.",
            },
            "entry_half_ages": {
                "blocking_reason": "entry_half_ages_required",
                "next_question": "Pergunte a idade de cada pessoa que será meia-entrada antes de cotar.",
            },
            "entry_exempt_ages": {
                "blocking_reason": "entry_exempt_ages_required",
                "next_question": "Pergunte a idade de cada pessoa isenta antes de cotar.",
            },
            "entry_age_details_invalid": {
                "blocking_reason": "entry_age_details_invalid",
                "next_question": "Explique que as idades informadas não batem com inteira, meia-entrada ou isento e peça a correção.",
            },
            "entry_counts_confirmation": {
                "blocking_reason": "entry_counts_confirmation_required",
                "next_question": "Mostre a confirmação das entradas com quantidades e idades de meia-entrada/isentos, e pergunte se está correto antes de cotar.",
            },
            "only_exempt_entries": {
                "blocking_reason": "only_exempt_entries",
                "next_question": "O rascunho contém apenas entradas isentas. Pergunte quantas entradas pagas (inteiras ou meia-entrada) devem ser adicionadas.",
            },
            "only_half_entries": {
                "blocking_reason": "only_half_entries",
                "next_question": "O rascunho contém apenas meia-entradas sem nenhuma entrada inteira. Pergunte ao cliente se deseja adicionar entradas inteiras. Se o cliente confirmar que o grupo é composto realmente só de meia-entradas e/ou isentos, use EscalarParaHumano imediatamente — essa distribuição exige validação humana.",
            },
        }
        return prompts.get(field, {
            "blocking_reason": f"{field}_missing",
            "next_question": f"Pergunte o campo faltante: {field}.",
        })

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
            replace_existing_entry_tickets=True,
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

        booking_name_missing = cls._booking_name_missing_fields(effective)
        if booking_name_missing:
            missing_for_create = sorted(set(missing_for_create + booking_name_missing))

        entry_missing = cls._entry_policy_missing_fields(effective)
        if entry_missing:
            missing_for_quote = sorted(set(missing_for_quote + entry_missing))
            missing_for_create = sorted(set(missing_for_create + entry_missing))

        next_missing_field = missing_for_quote[0] if missing_for_quote else (
            missing_for_create[0] if missing_for_create else None
        )
        prompt = cls._field_prompt(next_missing_field) if next_missing_field else {
            "blocking_reason": None,
            "next_question": None,
        }

        return {
            "draft": draft,
            "effective_draft": effective,
            "entry_counts": cls._effective_entry_counts(effective),
            "entry_confirmation": cls._entry_confirmation_summary(effective),
            "entry_policy": cls._entry_policy(),
            "missing_for_quote": missing_for_quote,
            "missing_for_create": missing_for_create,
            "ready_to_quote": not missing_for_quote,
            "ready_to_create": not missing_for_create,
            "blocking_reason": prompt["blocking_reason"],
            "next_question": prompt["next_question"],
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

        if state.completed_at:
            workflow_state = "completed"
            allowed_actions = []
            instruction = "Reserva concluída e paga. Não há mais ações pendentes nesta conversa."
        elif state.handoff_required:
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
            missing_fields = draft_summary["missing_for_create"]
            next_required_field = missing_fields[0] if missing_fields else None
            if missing_fields:
                workflow_state = "quoted_waiting_create_data"
                allowed_actions = ["ask_missing_field", "update_draft"]
                instruction = draft_summary["next_question"] or (
                    "Cotação já feita, mas ainda faltam dados obrigatórios para criar a reserva."
                )
            else:
                workflow_state = "quoted_waiting_confirmation"
                if cls.quote_awaits_new_message(state):
                    allowed_actions = ["ask_confirmation", "update_draft"]
                    instruction = (
                        "Cotação gerada nesta mensagem. Apresente o valor ao cliente e "
                        "aguarde a confirmação dele em uma NOVA mensagem antes de criar a reserva."
                    )
                else:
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
            instruction = draft_summary["next_question"] or "Rascunho parcial. Peça apenas o próximo campo faltante antes de cotar."
        else:
            workflow_state = "message_received"
            allowed_actions = ["answer", "update_draft", "search_reservations", "handoff"]
            missing_fields = draft_summary["missing_for_quote"]
            next_required_field = missing_fields[0] if missing_fields else None
            instruction = draft_summary["next_question"] or "Sem rascunho ativo. Responda normalmente ou inicie rascunho se houver intenção de reserva."

        return {
            "workflow_state": workflow_state,
            "allowed_actions": allowed_actions,
            "missing_fields": missing_fields,
            "next_required_field": next_required_field,
            "blocking_reason": draft_summary["blocking_reason"],
            "next_question": draft_summary["next_question"],
            "instruction": instruction,
        }

    @classmethod
    def list_drafts(
        cls,
        *,
        provider: str = "chatwoot",
        search: str | None = None,
        status: str | None = None,
        stale_hours: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Lista rascunhos de reservas do bot com filtros operacionais.

        Args:
            provider: Provedor externo da conversa.
            search: Texto para buscar por conversa, telefone, nome ou reserva.
            status: Filtro lógico calculado a partir do resumo do workflow.
            stale_hours: Idade mínima, em horas, para considerar rascunho antigo.
            limit: Quantidade máxima de registros retornados.

        Returns:
            Lista de dicionários serializados com resumo do rascunho.
        """
        provider = cls._normalize_provider(provider)
        try:
            limit = max(1, min(int(limit or 100), 500))
        except (TypeError, ValueError):
            limit = 100
        query = (
            db.session.query(BotConversationState)
            .filter(
                BotConversationState.provider == provider,
                BotConversationState.draft_json.isnot(None),
                BotConversationState.completed_at.is_(None),
            )
            .order_by(BotConversationState.updated_at.desc())
            .limit(limit)
        )
        rows = query.all()
        needle = str(search or "").strip().lower()
        normalized_status = str(status or "").strip().lower()
        try:
            min_age = int(stale_hours) if stale_hours not in (None, "") else None
        except (TypeError, ValueError):
            min_age = None

        result: list[dict[str, Any]] = []
        for state in rows:
            data = cls.serialize_with_draft_summary(state)
            workflow_state = data["workflow"]["workflow_state"]
            data["age_hours"] = cls._age_hours(state.updated_at)
            data["is_stale"] = bool(min_age is not None and (data["age_hours"] or 0) >= min_age)

            if needle:
                haystack = " ".join(
                    str(v or "").lower()
                    for v in (
                        state.conversation_id,
                        state.customer_phone,
                        state.customer_name,
                        state.contact_id,
                        state.last_reservation_id,
                    )
                )
                if needle not in haystack:
                    continue

            if normalized_status:
                if normalized_status == "stale":
                    if min_age is None:
                        data["is_stale"] = bool((data["age_hours"] or 0) >= 24)
                    if not data["is_stale"]:
                        continue
                elif normalized_status == "with_reservation":
                    if not state.last_reservation_id:
                        continue
                elif normalized_status == "payment_pending":
                    if not state.awaiting_payment_method:
                        continue
                elif normalized_status == "ready_to_quote":
                    if not data["draft_summary"]["ready_to_quote"]:
                        continue
                elif normalized_status == "ready_to_create":
                    if not data["draft_summary"]["ready_to_create"]:
                        continue
                elif workflow_state != normalized_status:
                    continue

            result.append(data)

        return result

    @classmethod
    def draft_stats(cls, drafts: list[dict[str, Any]]) -> dict[str, int]:
        """Calcula contadores rápidos para o painel de rascunhos."""
        return {
            "total": len(drafts),
            "ready_to_quote": sum(1 for d in drafts if d["draft_summary"]["ready_to_quote"]),
            "ready_to_create": sum(1 for d in drafts if d["draft_summary"]["ready_to_create"]),
            "with_reservation": sum(1 for d in drafts if d.get("last_reservation_id")),
            "payment_pending": sum(1 for d in drafts if d.get("awaiting_payment_method")),
            "stale": sum(1 for d in drafts if d.get("is_stale")),
        }

    @classmethod
    def clear_draft_admin(
        cls,
        conversation_id: str,
        provider: str = "chatwoot",
        *,
        ator_id: int | None = None,
        reason: str = "admin_clear",
    ) -> BotConversationState:
        """Limpa um rascunho pelo painel administrativo e registra auditoria.

        Args:
            conversation_id: ID da conversa externa.
            provider: Provedor da conversa.
            ator_id: ID do operador responsável pela ação.
            reason: Motivo operacional da limpeza.

        Returns:
            Estado atualizado da conversa.

        Raises:
            ValueError: Se o estado não existir.
        """
        state = cls.get_state(conversation_id, provider)
        if state is None:
            raise ValueError("Estado da conversa não encontrado.")

        previous = cls._state_snapshot(state)
        state.draft_json = None
        state.last_quote_json = None
        state.awaiting_confirmation = False
        state.awaiting_payment_method = False
        state.current_step = "draft_cleared"
        metadata = cls._decode_json(state.metadata_json) or {}
        if not isinstance(metadata, dict):
            metadata = {}
        metadata["draft_clear_reason"] = reason
        metadata["draft_cleared_at"] = cls._utcnow().isoformat()
        state.metadata_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        db.session.flush()

        AuditService.log_update(
            cls._AUDIT_MODULE,
            entity_id=state.id,
            previous_state=previous,
            new_state=cls._state_snapshot(state),
            actor_id=ator_id,
        )
        db.session.commit()
        return state

    @classmethod
    def marcar_concluido(
        cls,
        reserva_id: int,
        reason: str = "payment_confirmed",
    ) -> bool:
        """Marca o rascunho de uma conversa como concluído após pagamento confirmado.

        Preserva draft_json e last_quote_json integralmente para histórico.
        O bot deixa de enxergar o rascunho como ativo: summarize_workflow_state
        retorna workflow_state='completed' e allowed_actions=[].

        Quando o operador edita a reserva original do bot, o sistema cria uma
        nova versão (ARCHIVED_VERSION na v1, nova versão com novo ID). O campo
        last_reservation_id continua apontando para a v1. Para cobrir esse caso,
        o método busca por versões irmãs via group_id como fallback.

        Args:
            reserva_id: ID da Reserva paga ou de qualquer versão do mesmo grupo.
            reason: Motivo da conclusão. Default 'payment_confirmed'.

        Returns:
            True se o estado foi marcado como concluído, False se não encontrado
            ou já estava concluído.
        """
        state = (
            db.session.query(BotConversationState)
            .filter(BotConversationState.last_reservation_id == reserva_id)
            .first()
        )

        # Fallback: last_reservation_id pode apontar para uma versão anterior
        # (ARCHIVED_VERSION) da mesma reserva. Busca via group_id cobre esse caso.
        if state is None:
            reserva = db.session.get(Reserva, reserva_id)
            if reserva is not None and reserva.group_id:
                sibling_ids = [
                    row[0]
                    for row in db.session.query(Reserva.id).filter(
                        Reserva.group_id == reserva.group_id
                    )
                ]
                state = (
                    db.session.query(BotConversationState)
                    .filter(BotConversationState.last_reservation_id.in_(sibling_ids))
                    .first()
                )

        if state is None or state.completed_at is not None:
            return False

        previous = cls._state_snapshot(state)
        state.completed_at = cls._utcnow()
        state.completion_reason = reason
        state.awaiting_payment_method = False
        state.current_step = "completed"
        # Atualiza o ponteiro para a versão que disparou o pagamento
        if state.last_reservation_id != reserva_id:
            state.last_reservation_id = reserva_id
        db.session.flush()
        AuditService.log_update(
            cls._AUDIT_MODULE,
            entity_id=state.id,
            previous_state=previous,
            new_state=cls._state_snapshot(state),
            actor_id=None,
        )
        db.session.commit()
        return True

    @classmethod
    def cleanup_stale_drafts(
        cls,
        *,
        ttl_hours: int = 24,
        reservation_ttl_hours: int = 48,
        keep_payment_pending: bool = True,
        dry_run: bool = True,
        ator_id: int | None = None,
        provider: str = "chatwoot",
    ) -> dict[str, Any]:
        """Seleciona ou limpa rascunhos antigos conforme política de retenção.

        Args:
            ttl_hours: Idade mínima para rascunhos sem reserva vinculada.
            reservation_ttl_hours: Idade mínima para rascunhos com reserva criada.
            keep_payment_pending: Mantém rascunhos aguardando forma de pagamento.
            dry_run: Quando True, apenas simula a limpeza.
            ator_id: ID do operador ou None para rotina automática.
            provider: Provedor da conversa.

        Returns:
            Relatório com total elegível e conversas afetadas.
        """
        ttl_hours = max(1, int(ttl_hours or 24))
        reservation_ttl_hours = max(1, int(reservation_ttl_hours or 48))
        provider = cls._normalize_provider(provider)
        now = cls._utcnow()

        states = (
            db.session.query(BotConversationState)
            .filter(
                BotConversationState.provider == provider,
                BotConversationState.draft_json.isnot(None),
            )
            .order_by(BotConversationState.updated_at.asc())
            .all()
        )
        eligible: list[BotConversationState] = []
        for state in states:
            if keep_payment_pending and state.awaiting_payment_method:
                continue
            updated = cls._coerce_datetime_utc(state.updated_at)
            if updated is None:
                continue
            threshold_hours = reservation_ttl_hours if state.last_reservation_id else ttl_hours
            if updated <= now - timedelta(hours=threshold_hours):
                eligible.append(state)

        conversations = [s.conversation_id for s in eligible]
        if dry_run:
            return {
                "dry_run": True,
                "total": len(eligible),
                "conversation_ids": conversations,
            }

        cleaned: list[str] = []
        for state in eligible:
            cls.clear_draft_admin(
                state.conversation_id,
                state.provider,
                ator_id=ator_id,
                reason="auto_cleanup",
            )
            cleaned.append(state.conversation_id)

        return {
            "dry_run": False,
            "total": len(cleaned),
            "conversation_ids": cleaned,
        }

    @classmethod
    def verify_pending_payments(
        cls,
        *,
        provider: str = "chatwoot",
        min_age_hours: int | None = None,
    ) -> dict[str, Any]:
        """Verifica estados aguardando pagamento e marca os já pagos como concluídos.

        Reutilizado pelo botão administrativo e pelo scheduler. Quando
        ``min_age_hours`` é informado, limita a rotina a estados pendentes cujo
        ``updated_at`` é mais antigo que o limite, evitando reconsultas agressivas.
        """
        from app.models.reservas import ReservaStatus
        from app.services.payment_service import MercadoPagoService

        provider = cls._normalize_provider(provider)
        status_nao_pago = {
            ReservaStatus.PENDING.value,
            ReservaStatus.CANCELED.value,
            ReservaStatus.ARCHIVED_VERSION.value,
            ReservaStatus.PARTIALLY_PAID.value,
        }

        def status_value(status: Any) -> str:
            return getattr(status, "value", str(status))

        def status_indica_pago(status: Any) -> bool:
            return status_value(status) not in status_nao_pago

        def latest_reserva_no_grupo(reserva: Reserva) -> Reserva:
            if not reserva.group_id:
                return reserva
            latest = (
                db.session.query(Reserva)
                .filter(Reserva.group_id == reserva.group_id)
                .order_by(Reserva.version.desc())
                .first()
            )
            return latest or reserva

        def payment_ids_no_grupo(reserva: Reserva) -> list[str]:
            if not reserva.group_id:
                return [reserva.payment_id] if reserva.payment_id else []
            rows = (
                db.session.query(Reserva.payment_id)
                .filter(
                    Reserva.group_id == reserva.group_id,
                    Reserva.payment_id.isnot(None),
                )
                .distinct()
                .all()
            )
            return [r[0] for r in rows]

        query = db.session.query(BotConversationState).filter(
            BotConversationState.provider == provider,
            BotConversationState.awaiting_payment_method.is_(True),
            BotConversationState.completed_at.is_(None),
            BotConversationState.last_reservation_id.isnot(None),
        )
        if min_age_hours is not None:
            min_age_hours = max(0, int(min_age_hours or 0))
            threshold = cls._utcnow() - timedelta(hours=min_age_hours)
            query = query.filter(BotConversationState.updated_at <= threshold)

        verificadas = 0
        concluidas = 0
        erros = 0
        detalhes: list[dict[str, Any]] = []

        for estado in query.all():
            reserva_id = estado.last_reservation_id
            try:
                reserva = db.session.get(Reserva, reserva_id)
                if reserva is None:
                    erros += 1
                    detalhes.append({
                        "conversation_id": estado.conversation_id,
                        "reserva_id": reserva_id,
                        "erro": "Reserva não encontrada no banco.",
                    })
                    continue

                verificadas += 1
                latest = latest_reserva_no_grupo(reserva)
                payment_ids = payment_ids_no_grupo(reserva)
                customer_name = latest.customer_name or reserva.customer_name

                if status_indica_pago(latest.status):
                    marcou = cls.marcar_concluido(latest.id)
                    if not marcou:
                        db.session.refresh(estado)
                        marcou = estado.completed_at is not None
                    if marcou:
                        concluidas += 1
                    detalhes.append({
                        "conversation_id": estado.conversation_id,
                        "reserva_id": reserva_id,
                        "latest_reserva_id": latest.id,
                        "customer_name": customer_name,
                        "status": status_value(latest.status),
                        "concluido": marcou,
                        "fonte": "banco",
                    })

                elif payment_ids:
                    status_anterior = status_value(latest.status)
                    for payment_id in payment_ids:
                        try:
                            MercadoPagoService.processar_webhook({
                                "type": "payment",
                                "data": {"id": payment_id},
                            })
                        except Exception:
                            pass
                    db.session.refresh(latest)
                    db.session.refresh(estado)
                    foi_concluido = estado.completed_at is not None
                    if foi_concluido:
                        concluidas += 1
                    detalhes.append({
                        "conversation_id": estado.conversation_id,
                        "reserva_id": reserva_id,
                        "latest_reserva_id": latest.id,
                        "customer_name": customer_name,
                        "status_anterior": status_anterior,
                        "status_novo": status_value(latest.status),
                        "concluido": foi_concluido,
                        "fonte": "mercadopago",
                    })

                else:
                    detalhes.append({
                        "conversation_id": estado.conversation_id,
                        "reserva_id": reserva_id,
                        "latest_reserva_id": latest.id,
                        "customer_name": customer_name,
                        "status": status_value(latest.status),
                        "concluido": False,
                        "fonte": "sem_payment_id",
                    })

            except Exception as exc:
                erros += 1
                detalhes.append({
                    "conversation_id": estado.conversation_id,
                    "reserva_id": reserva_id,
                    "erro": str(exc),
                })

        return {
            "verificadas": verificadas,
            "concluidas": concluidas,
            "erros": erros,
            "detalhes": detalhes,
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
        action_customer_name = (
            effective.get("customer_name") if action == "quote" else effective.get("booking_name")
        )
        return state, {
            "source_name": effective.get("source_name"),
            "category_name": effective.get("category_name"),
            "booking_name": effective.get("booking_name"),
            "customer_name": action_customer_name,
            "customer_document": effective.get("customer_document"),
            "customer_phone": effective.get("customer_phone"),
            "people_count": effective.get("people_count"),
            "check_in_date": effective.get("check_in_date"),
            "check_out_date": effective.get("check_out_date"),
            "items": effective.get("items"),
        }

    @classmethod
    def store_quote(cls, state: BotConversationState, quote: dict[str, Any]) -> BotConversationState:
        """Persiste a cotação e marca o turno (message_id) em que ela foi gerada.

        O marcador ``_turn_message_id`` permite rejeitar a criação de reserva no
        mesmo turno da cotação: confirmação explícita exige uma nova mensagem do
        cliente depois que a cotação foi apresentada.
        """
        metadata = cls._decode_json(state.metadata_json)
        turn_marker = metadata.get("message_id") if isinstance(metadata, dict) else None

        # Re-cotação idêntica preserva o marcador original: se o conteúdo não
        # mudou, o cliente já viu essa cotação em turno anterior e a confirmação
        # atual continua válida.
        previous = cls._decode_json(state.last_quote_json)
        if isinstance(previous, dict) and "_turn_message_id" in previous:
            previous_content = {k: v for k, v in previous.items() if k != "_turn_message_id"}
            if previous_content == quote:
                turn_marker = previous["_turn_message_id"]

        if turn_marker is not None:
            quote = {**quote, "_turn_message_id": turn_marker}
        state.last_quote_json = json.dumps(quote, ensure_ascii=False, sort_keys=True)
        state.awaiting_confirmation = True
        state.awaiting_payment_method = False
        state.current_intent = "reservation"
        state.current_step = "quoted_waiting_confirmation"
        db.session.commit()
        return state

    @classmethod
    def quote_awaits_new_message(cls, state: BotConversationState) -> bool:
        """Indica se a cotação foi gerada no turno da mensagem atual.

        Compara o ``_turn_message_id`` gravado na cotação com o ``message_id``
        do ``metadata_json`` (atualizado a cada mensagem recebida). Quando ambos
        existem e coincidem, o cliente ainda não viu a cotação — a criação de
        reserva deve aguardar uma nova mensagem de confirmação.
        """
        quote = cls._decode_json(state.last_quote_json)
        if not isinstance(quote, dict):
            return False
        quote_marker = quote.get("_turn_message_id")
        if quote_marker is None:
            return False
        metadata = cls._decode_json(state.metadata_json)
        current_marker = metadata.get("message_id") if isinstance(metadata, dict) else None
        if current_marker is None:
            return False
        return str(quote_marker) == str(current_marker)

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
        state.current_step = "waiting_payment_method"
        db.session.commit()
        return state

    @staticmethod
    def _apply_state_invariants(state: BotConversationState) -> None:
        """Normaliza combinações de flags sem sentido antes de persistir."""
        if not state.last_reservation_id:
            state.awaiting_payment_method = False
        else:
            state.awaiting_confirmation = False

    @staticmethod
    def _has_active_workflow_marker(state: BotConversationState) -> bool:
        return bool(
            state.completed_at
            or state.handoff_required
            or state.last_reservation_id
            or state.awaiting_confirmation
            or state.awaiting_payment_method
            or state.draft_json
            or state.last_quote_json
        )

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

        for field in cls._STRING_FIELDS - {"current_step"}:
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

        cls._apply_state_invariants(state)

        if "current_step" in payload:
            value = payload["current_step"]
            next_step = None if value in (None, "") else str(value).strip()
            if not (
                next_step == "message_received"
                and state.current_step
                and cls._has_active_workflow_marker(state)
            ):
                state.current_step = next_step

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
                {
                    "people_count",
                    "entry_counts",
                    "full_count",
                    "half_count",
                    "exempt_count",
                    "children_ages",
                    "senior_count",
                    "guest_ages",
                }
                & set(draft_patch)
            ),
        )
        if (
            current_draft.get("entry_counts_confirmed") is True
            and "entry_counts_confirmed" not in draft_patch
            and cls._entry_confirmation_signature(current_draft) != cls._entry_confirmation_signature(next_draft)
        ):
            next_draft.pop("entry_counts_confirmed", None)
        if (
            current_draft.get("customer_name_confirmed") is True
            and "customer_name_confirmed" not in draft_patch
            and cls._customer_name_confirmation_signature(current_draft)
            != cls._customer_name_confirmation_signature(next_draft)
        ):
            next_draft.pop("customer_name_confirmed", None)
        if (
            current_draft.get("booking_name_confirmed") is True
            and "booking_name_confirmed" not in draft_patch
            and cls._booking_name_confirmation_signature(current_draft)
            != cls._booking_name_confirmation_signature(next_draft)
        ):
            next_draft.pop("booking_name_confirmed", None)

        if next_draft != current_draft and (state.last_reservation_id or state.awaiting_payment_method):
            force_after_reservation = cls._coerce_bool(
                payload.get("force_after_reservation", False),
                "force_after_reservation",
            )
            if not force_after_reservation:
                raise ValueError(
                    "Rascunho bloqueado: a conversa já possui reserva criada. "
                    "Não altere o rascunho; siga para pagamento ou encaminhe para atendimento humano."
                )

        if next_draft != current_draft:
            if cls._price_affecting_fields_changed(current_draft, next_draft):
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
    def detach_reservation(cls, reserva_ids: list[int], *, ator_id: int | None = None) -> int:
        """Desvincula estados de conversa de reservas removidas (soft-delete).

        Chamado automaticamente ao deletar uma reserva para garantir que o bot
        não fique bloqueado ao tentar criar um novo rascunho na mesma conversa.
        Limpa last_reservation_id e awaiting_payment_method; reseta current_step
        para 'message_received' caso esteja em draft_cleared ou waiting_payment_method.

        Args:
            reserva_ids: IDs de todas as versões da reserva deletada.
            ator_id: ID do usuário que disparou a ação (para auditoria).

        Returns:
            Número de estados desvinculados.
        """
        if not reserva_ids:
            return 0

        states = (
            db.session.query(BotConversationState)
            .filter(BotConversationState.last_reservation_id.in_(reserva_ids))
            .all()
        )

        count = 0
        for state in states:
            previous = {
                "last_reservation_id": state.last_reservation_id,
                "awaiting_payment_method": state.awaiting_payment_method,
                "current_step": state.current_step,
            }
            state.last_reservation_id = None
            state.awaiting_payment_method = False
            if state.current_step in ("draft_cleared", "waiting_payment_method"):
                state.current_step = "message_received"
            AuditService.log_update(
                "bot_conversation_states",
                entity_id=state.id,
                previous_state=previous,
                new_state={
                    "last_reservation_id": None,
                    "awaiting_payment_method": False,
                    "current_step": state.current_step,
                },
                actor_id=ator_id,
            )
            count += 1

        return count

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
            "completed_at": iso(state.completed_at),
            "completion_reason": state.completion_reason,
            "created_at": iso(state.created_at),
            "updated_at": iso(state.updated_at),
        }

    @classmethod
    def serialize_with_draft_summary(cls, state: BotConversationState) -> dict[str, Any]:
        data = cls.serialize(state)
        data["draft_summary"] = cls.summarize_draft(state)
        data["workflow"] = cls.summarize_workflow_state(state)
        return data
