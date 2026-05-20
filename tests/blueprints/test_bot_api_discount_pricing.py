# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração para descontos nas APIs externas do bot.

Verifica que os dois mecanismos de desconto — Early Bird (AdvanceDiscountRule)
e datas especiais (CalendarDiscount + tiers de antecedência) — são corretamente
propagados nos endpoints externos usados pelo bot de WhatsApp.

Endpoints cobertos:
  POST /api/v1/bot/reservations/quote  — cotação sem criação
  POST /api/v1/bot/reservations/create — criação completa com desconto persistido

Cobertura:
  quote — sem regras ativas: discount_amount = 0
  quote — Early Bird qualifica: discount_amount e discount_details corretos
  quote — CalendarDiscount qualifica: sobrepoẽ Early Bird
  quote — CalendarDiscount sem tier qualificado: fallback para Early Bird
  create — sem desconto: pricing.discount = 0 / total = subtotal
  create — Early Bird qualifica: pricing.discount > 0, total correto
  create — CalendarDiscount qualifica: pricing.discount > 0, total correto
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.reservas import (
    AdvanceDiscountRule,
    BillingType,
    CalendarDiscount,
    CalendarDiscountAdvanceTier,
    ReservaCategory,
    ReservaItem,
    ReservaSource,
    ReservaStatusConfig,
)

QUOTE_ENDPOINT = "/api/v1/bot/reservations/quote"
CREATE_ENDPOINT = "/api/v1/bot/reservations/create"
VALID_KEY = "test-bot-key-12345"


# ---------------------------------------------------------------------------
# Fixtures globais
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    """Patcha _BOT_API_KEY para todos os testes deste módulo."""
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers() -> dict:
    return {"X-Bot-Api-Key": VALID_KEY, "Content-Type": "application/json"}


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------


def _make_source(db, name: str | None = None) -> ReservaSource:
    src = ReservaSource(
        name=name or f"src-{uuid.uuid4().hex[:6]}",
        display_name="Teste",
        is_active=True,
    )
    db.session.add(src)
    db.session.flush()
    return src


def _make_category(db, source: ReservaSource, name: str = "Day Use") -> ReservaCategory:
    cat = ReservaCategory(source_id=source.id, name=name)
    db.session.add(cat)
    db.session.flush()
    return cat


def _make_item(
    db,
    category: ReservaCategory,
    *,
    price: float = 200.0,
    name: str = "Inteira",
) -> ReservaItem:
    item = ReservaItem(
        category_id=category.id,
        name=name,
        billing_type=BillingType.FIXED,
        price=Decimal(str(price)),
        requires_deposit=False,
    )
    db.session.add(item)
    db.session.flush()
    return item


def _make_advance_rule(
    db,
    source: ReservaSource,
    *,
    min_days: int,
    pct: float,
) -> AdvanceDiscountRule:
    rule = AdvanceDiscountRule(
        source_id=source.id,
        category_id=None,
        min_days_in_advance=min_days,
        discount_percentage=Decimal(str(pct)),
        is_active=True,
    )
    db.session.add(rule)
    db.session.flush()
    return rule


def _make_calendar_discount(
    db,
    source: ReservaSource,
    *,
    target: date,
    label: str | None = None,
) -> CalendarDiscount:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    cd = CalendarDiscount(
        source_id=source.id,
        category_id=None,
        discount_date=target,
        label=label,
        is_active=True,
        criado_em=now,
        atualizado_em=now,
    )
    db.session.add(cd)
    db.session.flush()
    return cd


def _add_advance_tier(
    db,
    cd: CalendarDiscount,
    *,
    min_days: int,
    pct: float,
    min_stay: int | None = None,
) -> CalendarDiscountAdvanceTier:
    tier = CalendarDiscountAdvanceTier(
        calendar_discount_id=cd.id,
        min_days_in_advance=min_days,
        min_stay_days=min_stay,
        discount_percentage=Decimal(str(pct)),
    )
    db.session.add(tier)
    db.session.flush()
    return tier


def _seed_status_config(db) -> None:
    """Garante entradas mínimas em ReservaStatusConfig para o /create funcionar."""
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


# ---------------------------------------------------------------------------
# Testes de cotação (quote) — Early Bird
# ---------------------------------------------------------------------------


class TestQuoteEarlyBird:
    """Verifica que o endpoint /quote retorna valores corretos para Early Bird."""

    def _payload(self, source_name: str, category_name: str, item_id: int, check_in: date) -> dict:
        return {
            "source_name": source_name,
            "category_name": category_name,
            "check_in_date": check_in.isoformat(),
            "check_out_date": (check_in + timedelta(days=1)).isoformat(),
            "items": [{"item_id": item_id, "quantity": 1}],
        }

    def test_sem_regras_discount_zero(self, app, db, client):
        """Sem AdvanceDiscountRule, discount_amount deve ser 0."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            db.session.commit()

            check_in = date.today() + timedelta(days=45)
            payload = self._payload(src.name, cat.name, item.id, check_in)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert data["discount_amount"] == pytest.approx(0.0)
        assert data["total"] == pytest.approx(data["subtotal"])

    def test_early_bird_qualifica_discount_correto(self, app, db, client):
        """Early Bird 10% com 45 dias de antecedência: discount_amount = R$20 sobre R$200."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            _make_advance_rule(db, src, min_days=30, pct=10.0)
            db.session.commit()

            check_in = date.today() + timedelta(days=45)
            payload = self._payload(src.name, cat.name, item.id, check_in)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        assert data["discount_amount"] == pytest.approx(20.0)
        assert "advance_booking" in data["discount_details"]
        assert data["discount_details"]["advance_booking"]["percent"] == pytest.approx(10.0)

    def test_early_bird_insuficiente_sem_desconto(self, app, db, client):
        """Reserva com antecedência menor que o mínimo: desconto não é aplicado."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            _make_advance_rule(db, src, min_days=30, pct=15.0)
            db.session.commit()

            check_in = date.today() + timedelta(days=10)
            payload = self._payload(src.name, cat.name, item.id, check_in)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert data["discount_amount"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Testes de cotação (quote) — CalendarDiscount
# ---------------------------------------------------------------------------


class TestQuoteCalendarDiscount:
    """Verifica que o endpoint /quote propaga CalendarDiscount corretamente."""

    def _payload(self, source_name: str, category_name: str, item_id: int, check_in: date) -> dict:
        return {
            "source_name": source_name,
            "category_name": category_name,
            "check_in_date": check_in.isoformat(),
            "check_out_date": (check_in + timedelta(days=1)).isoformat(),
            "items": [{"item_id": item_id, "quantity": 1}],
        }

    def test_calendar_discount_tier_qualifica(self, app, db, client):
        """CalendarDiscount 30% com tier de 20+ dias, reserva 40 dias antes: discount = R$60."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            target = date.today() + timedelta(days=40)
            cd = _make_calendar_discount(db, src, target=target, label="Black Friday")
            _add_advance_tier(db, cd, min_days=20, pct=30.0)
            db.session.commit()

            payload = self._payload(src.name, cat.name, item.id, target)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        assert data["discount_amount"] == pytest.approx(60.0)
        assert data["total"] == pytest.approx(140.0)
        details = data["discount_details"]["advance_booking"]
        assert details["percent"] == pytest.approx(30.0)
        assert details["name"] == "Black Friday"

    def test_calendar_sobrepoe_early_bird(self, app, db, client):
        """CalendarDiscount 35% deve sobrepor Early Bird 10% quando ambos qualificam."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            _make_advance_rule(db, src, min_days=30, pct=10.0)

            target = date.today() + timedelta(days=45)
            cd = _make_calendar_discount(db, src, target=target, label="Carnaval")
            _add_advance_tier(db, cd, min_days=15, pct=35.0)
            db.session.commit()

            payload = self._payload(src.name, cat.name, item.id, target)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        # CalendarDiscount vence: 35% de R$200 = R$70
        assert data["discount_amount"] == pytest.approx(70.0)
        details = data["discount_details"]["advance_booking"]
        assert details["percent"] == pytest.approx(35.0)
        assert details["name"] == "Carnaval"

    def test_calendar_stay_tier_aplica_percentual_correto(self, app, db, client):
        """Stay tier 3+ noites → 30%, base → 10%; check_out 5 dias depois deve usar 30%."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            target = date.today() + timedelta(days=40)
            cd = _make_calendar_discount(db, src, target=target, label="Stay Deal")
            _add_advance_tier(db, cd, min_days=20, pct=10.0, min_stay=None)   # base
            _add_advance_tier(db, cd, min_days=20, pct=30.0, min_stay=3)      # stay tier
            db.session.commit()

            payload = {
                "source_name": src.name,
                "category_name": cat.name,
                "check_in_date": target.isoformat(),
                "check_out_date": (target + timedelta(days=5)).isoformat(),  # 5 noites ≥ 3
                "items": [{"item_id": item.id, "quantity": 1}],
            }

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        # Stay tier 30% deve vencer o base 10%
        assert data["discount_amount"] == pytest.approx(60.0)
        details = data["discount_details"]["advance_booking"]
        assert details["percent"] == pytest.approx(30.0)
        assert details["name"] == "Stay Deal"

    def test_calendar_sem_tier_qualificado_fallback_early_bird(self, app, db, client):
        """CalendarDiscount exige 60 dias, reserva feita com 30: fallback para Early Bird 10%."""
        with app.app_context():
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            _make_advance_rule(db, src, min_days=20, pct=10.0)

            target = date.today() + timedelta(days=30)
            cd = _make_calendar_discount(db, src, target=target)
            _add_advance_tier(db, cd, min_days=60, pct=40.0)  # não qualifica (30 < 60)
            db.session.commit()

            payload = self._payload(src.name, cat.name, item.id, target)

        resp = client.post(QUOTE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 200
        data = resp.get_json()["data"]

        # Early Bird assume: 10% de R$200 = R$20
        assert data["discount_amount"] == pytest.approx(20.0)
        details = data["discount_details"]["advance_booking"]
        assert details["percent"] == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# Testes de criação (create) — desconto persistido em pricing
# ---------------------------------------------------------------------------


class TestCreateComDesconto:
    """Verifica que o desconto é corretamente persistido ao criar reserva via bot."""

    def _payload(
        self,
        source_name: str,
        category_name: str,
        item_id: int,
        check_in: date,
        customer_name: str = "Cliente Teste",
    ) -> dict:
        return {
            "source_name": source_name,
            "category_name": category_name,
            "customer_name": customer_name,
            "check_in_date": check_in.isoformat(),
            "check_out_date": (check_in + timedelta(days=1)).isoformat(),
            "items": [{"item_id": item_id, "quantity": 1}],
        }

    def test_sem_desconto_pricing_discount_zero(self, app, db, client):
        """Reserva sem regras ativas: pricing.discount = 0 e total = subtotal."""
        with app.app_context():
            _seed_status_config(db)
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            db.session.commit()

            check_in = date.today() + timedelta(days=45)
            payload = self._payload(src.name, cat.name, item.id, check_in)

        resp = client.post(CREATE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201
        pricing = resp.get_json()["data"]["pricing"]

        assert pricing["discount"] == pytest.approx(0.0)
        assert pricing["subtotal"] == pytest.approx(pricing["total"])

    def test_early_bird_desconto_persistido(self, app, db, client):
        """Early Bird 10% deve ser persistido em pricing.discount ao criar reserva."""
        with app.app_context():
            _seed_status_config(db)
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)
            _make_advance_rule(db, src, min_days=30, pct=10.0)
            db.session.commit()

            check_in = date.today() + timedelta(days=45)
            payload = self._payload(src.name, cat.name, item.id, check_in)

        resp = client.post(CREATE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201
        pricing = resp.get_json()["data"]["pricing"]

        # Desconto de 10% sobre R$200 = R$20; total = R$180 (sem taxa de serviço no setup)
        assert pricing["discount"] == pytest.approx(20.0)
        assert pricing["subtotal"] == pytest.approx(200.0)
        assert pricing["total"] == pytest.approx(pricing["subtotal"] - pricing["discount"])

    def test_calendar_discount_persistido(self, app, db, client):
        """CalendarDiscount 30% deve ser persistido em pricing.discount ao criar reserva."""
        with app.app_context():
            _seed_status_config(db)
            src = _make_source(db)
            cat = _make_category(db, src)
            item = _make_item(db, cat, price=200.0)

            target = date.today() + timedelta(days=40)
            cd = _make_calendar_discount(db, src, target=target, label="Natal")
            _add_advance_tier(db, cd, min_days=20, pct=30.0)
            db.session.commit()

            payload = self._payload(src.name, cat.name, item.id, target)

        resp = client.post(CREATE_ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201
        pricing = resp.get_json()["data"]["pricing"]

        # 30% de R$200 = R$60 de desconto
        assert pricing["discount"] == pytest.approx(60.0)
        assert pricing["subtotal"] == pytest.approx(200.0)
        assert pricing["total"] == pytest.approx(140.0)
