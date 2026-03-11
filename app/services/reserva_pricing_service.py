# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Serviço de Precificação para Reservas — cálculos de carrinho sem persistência.

Responsabilidade única: calcular totais de reservas com base em:
  1. Base: preço × quantidade × dias (se aplicável)
  2. Descontos dinâmicos: early bird, promoções, etc. (via ReservaConfig)
  3. Taxas: taxa de serviço, taxa de processamento (via ReservaConfig)

Resultado: breakdown detalhado sem salvar nada no banco (read-only).
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.extensions import db
from app.models.reservas import ReservaItem, ReservaConfig, BillingType


class ReservaPricingService:
    """Serviço de precificação — cálculos de carrinho puro, sem side effects."""

    @staticmethod
    def calculate(
        source_id: int,
        check_in_date: date,
        check_out_date: date,
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Calcula total da reserva com descontos e taxas.

        Args:
            source_id: ID da ReservaSource (venue).
            check_in_date: Data de entrada.
            check_out_date: Data de saída.
            items: Lista de dicts com {'item_id': int, 'quantity': int}.

        Returns:
            Dict com:
                - items_breakdown: lista detalhada de items com preço calculado
                - subtotal: soma dos items
                - discount_amount: desconto aplicado (early bird, etc.)
                - discount_details: dict explicando descontos
                - service_fee: taxa de serviço calculada
                - total: subtotal - desconto + taxa

        Raises:
            ValueError: Se item_id não existir, datas inválidas, etc.
        """
        # Validação
        if not items:
            raise ValueError("Items list cannot be empty")

        if check_in_date > check_out_date:
            raise ValueError("check_in_date não pode ser posterior a check_out_date.")

        # Step 1: Calcular base (items × preço)
        items_breakdown = []
        subtotal = Decimal("0.00")

        for item_spec in items:
            item_id = item_spec.get("item_id")
            quantity = item_spec.get("quantity", 1)

            if not item_id:
                raise ValueError("Each item must have item_id")

            if quantity <= 0:
                raise ValueError(f"Quantity must be > 0 for item {item_id}")

            # Fetch item
            item = db.session.query(ReservaItem).filter_by(
                id=item_id, deleted_at=None
            ).first()

            if not item:
                raise ValueError(f"ReservaItem {item_id} not found or deleted")

            # Check source_id matches
            if item.category.source_id != source_id:
                raise ValueError(
                    f"Item {item_id} belongs to different source "
                    f"(expected {source_id}, got {item.category.source_id})"
                )

            # Calculate item total
            item_price = Decimal(str(item.price))
            num_days = max((check_out_date - check_in_date).days, 1)

            if item.billing_type == BillingType.FIXED:
                item_total = item_price * Decimal(quantity)
            elif item.billing_type == BillingType.PER_DAY:
                item_total = item_price * Decimal(quantity) * Decimal(num_days)
            elif item.billing_type == BillingType.PER_HOUR:
                # PER_HOUR: calculate hours between check_in and check_out
                num_hours = (check_out_date - check_in_date).total_seconds() / 3600
                item_total = item_price * Decimal(quantity) * Decimal(str(num_hours))
            else:
                raise ValueError(f"Unknown billing_type: {item.billing_type}")

            items_breakdown.append({
                "item_id": item_id,
                "item_name": item.name,
                "quantity": quantity,
                "unit_price": float(item_price),
                "billing_type": item.billing_type.value,
                "num_days": num_days if item.billing_type == BillingType.PER_DAY else None,
                "item_total": float(item_total),
            })

            subtotal += item_total

        # Step 2: Aplicar descontos dinâmicos
        discount_amount = Decimal("0.00")
        discount_details = {}

        # Buscar regras de precificação
        pricing_rules = ReservaPricingService._get_config_value(
            source_id, "pricing_rules", {}
        )

        # Early Bird Discount
        if pricing_rules.get("early_bird_enabled"):
            early_bird_discount = ReservaPricingService._calculate_early_bird(
                check_in_date, pricing_rules
            )
            if early_bird_discount:
                discount_amount += early_bird_discount["amount"]
                discount_details["early_bird"] = early_bird_discount

        # Flat promotional discount (if any)
        if pricing_rules.get("flat_discount_percent"):
            flat_discount = subtotal * Decimal(
                str(pricing_rules["flat_discount_percent"]) or "0"
            ) / Decimal("100")
            if flat_discount > 0:
                discount_amount += flat_discount
                discount_details["flat_discount"] = {
                    "percent": pricing_rules["flat_discount_percent"],
                    "amount": float(flat_discount),
                }

        # Cap discount at subtotal (cannot be negative)
        discount_amount = min(discount_amount, subtotal)

        # Step 3: Taxas
        subtotal_after_discount = subtotal - discount_amount
        service_fee = Decimal("0.00")
        service_fee_details = None

        service_fee_percent = ReservaPricingService._get_config_value(
            source_id, "service_fee_percent", 0
        )
        if service_fee_percent:
            service_fee = subtotal_after_discount * Decimal(
                str(service_fee_percent)
            ) / Decimal("100")
            service_fee_details = {
                "percent": service_fee_percent,
                "amount": float(service_fee),
            }

        # Step 4: Total final
        total = subtotal_after_discount + service_fee

        return {
            "items_breakdown": items_breakdown,
            "subtotal": float(subtotal),
            "discount_amount": float(discount_amount),
            "discount_details": discount_details,
            "service_fee": float(service_fee),
            "service_fee_details": service_fee_details,
            "total": float(total),
        }

    @staticmethod
    def _get_config_value(source_id: int, config_key: str, default: Any = None) -> Any:
        """Busca valor de config (com fallback para None/default)."""
        config = db.session.query(ReservaConfig).filter_by(
            source_id=source_id, config_key=config_key
        ).first()

        if config:
            return config.config_value

        # Try global config (source_id=NULL)
        global_config = db.session.query(ReservaConfig).filter_by(
            source_id=None, config_key=config_key
        ).first()

        if global_config:
            return global_config.config_value

        return default

    @staticmethod
    def _calculate_early_bird(check_in_date: date, pricing_rules: dict) -> dict | None:
        """Calcula desconto early bird se aplicável.

        Estrutura esperada em pricing_rules:
        {
            "early_bird_enabled": true,
            "early_bird_days": 30,
            "early_bird_discount_percent": 10
        }
        """
        if not pricing_rules.get("early_bird_enabled"):
            return None

        early_bird_days = pricing_rules.get("early_bird_days", 0)
        early_bird_discount_percent = pricing_rules.get("early_bird_discount_percent", 0)

        if early_bird_days <= 0 or early_bird_discount_percent <= 0:
            return None

        # Dias até check-in
        today = date.today()
        days_until_checkin = (check_in_date - today).days

        # Se booking é antecedência suficiente, aplica desconto
        if days_until_checkin >= early_bird_days:
            return {
                "name": "Early Bird",
                "percent": early_bird_discount_percent,
                "days_in_advance": days_until_checkin,
                "required_days": early_bird_days,
            }

        return None
