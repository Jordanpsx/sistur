# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes para ReservaPricingService — holiday pricing e tiered pricing.

Cobre:
- _load_holidays: filtro por afeta_precificacao, feriado recorrente, range single-day
- _price_for_day: prioridade feriado > fim de semana > dia útil, fallbacks para NULL
- calculate (integração): preço correto aplicado em reservas de feriado single-day
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.calendario import GlobalEvent, TipoEvento
from app.models.reservas import (
    BillingType,
    ReservaCategory,
    ReservaItem,
    ReservaResource,
    ReservaSource,
)
from app.services.reserva_pricing_service import ReservaPricingService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _criar_feriado(db, data: date, afeta_precificacao: bool = True,
                   recorrente: bool = False, tipo=TipoEvento.NATIONAL_HOLIDAY) -> GlobalEvent:
    """Cria e persiste um GlobalEvent de feriado."""
    ev = GlobalEvent(
        titulo="Feriado Teste",
        data_evento=data,
        tipo=tipo,
        afeta_precificacao=afeta_precificacao,
        afeta_folha=True,
        recorrente_anual=recorrente,
    )
    db.session.add(ev)
    db.session.commit()
    return ev


def _criar_item(db, price=100.0, price_weekday=None, price_weekend=None,
                price_holiday=None, billing_type=BillingType.FIXED) -> ReservaItem:
    """Cria um ReservaItem com tiered pricing configurável."""
    source = ReservaSource(name=f"Source-{id(price)}")
    cat = ReservaCategory(name="Cat", source=source)
    item = ReservaItem(
        name="Item Teste",
        billing_type=billing_type,
        price=price,
        price_weekday=price_weekday,
        price_weekend=price_weekend,
        price_holiday=price_holiday,
        requires_deposit=False,
        category=cat,
    )
    db.session.add(item)
    db.session.commit()
    return item


# ---------------------------------------------------------------------------
# _load_holidays
# ---------------------------------------------------------------------------

class TestLoadHolidays:

    def test_feriado_com_afeta_precificacao_true_incluido(self, app, db):
        """Feriado marcado afeta_precificacao=True deve entrar no holiday_set."""
        with app.app_context():
            target = date(2026, 4, 5)
            _criar_feriado(db, target, afeta_precificacao=True)

            result = ReservaPricingService._load_holidays(target, target + timedelta(days=1))

            assert target in result

    def test_feriado_com_afeta_precificacao_false_excluido(self, app, db):
        """Feriado com afeta_precificacao=False NÃO deve afetar precificação."""
        with app.app_context():
            target = date(2026, 4, 5)
            _criar_feriado(db, target, afeta_precificacao=False)

            result = ReservaPricingService._load_holidays(target, target + timedelta(days=1))

            assert target not in result

    def test_range_single_day_nao_retorna_vazio(self, app, db):
        """Quando check_in == check_out, o feriado deve ser detectado mesmo assim.

        Caso de regressão: antes do fix, a query usava data < check_out e
        o loop while current < co_date, ambos ignoravam o check_in day.
        """
        with app.app_context():
            target = date(2026, 4, 5)
            _criar_feriado(db, target, afeta_precificacao=True)

            # Simula o _holiday_end calculado em calculate() para single-day
            result = ReservaPricingService._load_holidays(target, target + timedelta(days=1))

            assert target in result, (
                "Feriado no dia de check_in deve ser detectado em reservas de dia único."
            )

    def test_feriado_recorrente_detectado_em_outro_ano(self, app, db):
        """Feriado recorrente cadastrado em 2025 deve casar com 2026 pelo mês+dia."""
        with app.app_context():
            # Cadastrado em 2025 mas recorrente_anual=True
            _criar_feriado(db, date(2025, 12, 25), afeta_precificacao=True, recorrente=True)

            # Consulta em 2026
            resultado = ReservaPricingService._load_holidays(
                date(2026, 12, 24), date(2026, 12, 27)
            )

            assert date(2026, 12, 25) in resultado

    def test_feriado_fora_do_range_nao_incluido(self, app, db):
        """Feriado exato fora do intervalo não deve aparecer no set."""
        with app.app_context():
            _criar_feriado(db, date(2026, 4, 10), afeta_precificacao=True)

            result = ReservaPricingService._load_holidays(
                date(2026, 4, 5), date(2026, 4, 8)
            )

            assert date(2026, 4, 10) not in result

    def test_feriado_tipo_local_incluido(self, app, db):
        """Feriado LOCAL com afeta_precificacao=True também deve ser incluído."""
        with app.app_context():
            target = date(2026, 6, 13)
            _criar_feriado(db, target, afeta_precificacao=True, tipo=TipoEvento.LOCAL_HOLIDAY)

            result = ReservaPricingService._load_holidays(target, target + timedelta(days=1))

            assert target in result

    def test_multiplos_feriados_no_range(self, app, db):
        """Todos os feriados com afeta_precificacao=True no range devem ser retornados."""
        with app.app_context():
            d1 = date(2026, 4, 5)
            d2 = date(2026, 4, 6)
            d3 = date(2026, 4, 8)  # fora do range abaixo
            _criar_feriado(db, d1, afeta_precificacao=True)
            _criar_feriado(db, d2, afeta_precificacao=True)
            _criar_feriado(db, d3, afeta_precificacao=True)

            result = ReservaPricingService._load_holidays(d1, date(2026, 4, 7))

            assert d1 in result
            assert d2 in result
            assert d3 not in result


# ---------------------------------------------------------------------------
# _price_for_day
# ---------------------------------------------------------------------------

class TestPriceForDay:

    def test_feriado_retorna_price_holiday(self, app, db):
        """Dia de feriado deve retornar price_holiday."""
        with app.app_context():
            item = _criar_item(db, price=100, price_holiday=200)
            holiday_set = {date(2026, 4, 5)}

            result = ReservaPricingService._price_for_day(date(2026, 4, 5), item, holiday_set)

            assert result == Decimal("200")

    def test_feriado_sem_price_holiday_usa_price_base(self, app, db):
        """Feriado sem price_holiday configurado deve fazer fallback para price base."""
        with app.app_context():
            item = _criar_item(db, price=100, price_holiday=None)
            holiday_set = {date(2026, 4, 5)}

            result = ReservaPricingService._price_for_day(date(2026, 4, 5), item, holiday_set)

            assert result == Decimal("100")

    def test_sabado_retorna_price_weekend(self, app, db):
        """Sábado deve retornar price_weekend."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekend=150)
            # 2026-04-04 é sábado
            sabado = date(2026, 4, 4)
            assert sabado.weekday() == 5, "Data deve ser sábado para este teste"

            result = ReservaPricingService._price_for_day(sabado, item, set())

            assert result == Decimal("150")

    def test_domingo_retorna_price_weekend(self, app, db):
        """Domingo deve retornar price_weekend."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekend=150)
            # 2026-04-05 é domingo
            domingo = date(2026, 4, 5)
            assert domingo.weekday() == 6, "Data deve ser domingo para este teste"

            result = ReservaPricingService._price_for_day(domingo, item, set())

            assert result == Decimal("150")

    def test_sexta_feira_e_dia_util(self, app, db):
        """Sexta-feira deve ser tratada como dia útil (weekday price), não fim de semana."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekday=80, price_weekend=150)
            # 2026-04-03 é sexta-feira
            sexta = date(2026, 4, 3)
            assert sexta.weekday() == 4, "Data deve ser sexta-feira para este teste"

            result = ReservaPricingService._price_for_day(sexta, item, set())

            assert result == Decimal("80")

    def test_dia_util_retorna_price_weekday(self, app, db):
        """Segunda a sexta deve retornar price_weekday."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekday=70)
            # 2026-04-07 é terça-feira
            terca = date(2026, 4, 7)
            assert terca.weekday() == 1

            result = ReservaPricingService._price_for_day(terca, item, set())

            assert result == Decimal("70")

    def test_fim_de_semana_sem_price_weekend_usa_base(self, app, db):
        """Fim de semana sem price_weekend configurado deve usar price base."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekend=None)
            sabado = date(2026, 4, 4)

            result = ReservaPricingService._price_for_day(sabado, item, set())

            assert result == Decimal("100")

    def test_prioridade_feriado_sobre_fim_de_semana(self, app, db):
        """Feriado em fim de semana deve usar price_holiday, não price_weekend."""
        with app.app_context():
            item = _criar_item(db, price=100, price_weekend=150, price_holiday=200)
            # domingo que também é feriado
            domingo_feriado = date(2026, 4, 5)
            assert domingo_feriado.weekday() == 6

            result = ReservaPricingService._price_for_day(domingo_feriado, item, {domingo_feriado})

            assert result == Decimal("200"), (
                "price_holiday deve ter prioridade máxima sobre price_weekend."
            )


# ---------------------------------------------------------------------------
# calculate — integração single-day com feriado
# ---------------------------------------------------------------------------

class TestCalculateFeriadoSingleDay:

    def test_reserva_single_day_feriado_usa_price_holiday(self, app, db):
        """Reserva de dia único em feriado deve usar price_holiday no calculate().

        Cobre o bug corrigido: check_in == check_out gerava holiday_set vazio,
        fazendo o sistema ignorar o price_holiday e usar price_weekend.
        """
        with app.app_context():
            feriado = date(2026, 4, 5)  # domingo (fim de semana E feriado)
            assert feriado.weekday() == 6

            _criar_feriado(db, feriado, afeta_precificacao=True)

            source = ReservaSource(name="Cachoeira Test")
            cat = ReservaCategory(name="Day Use", source=source)
            item = ReservaItem(
                name="Inteira",
                billing_type=BillingType.FIXED,
                price=30.00,
                price_weekday=30.13,
                price_weekend=35.13,
                price_holiday=45.13,
                requires_deposit=False,
                category=cat,
            )
            db.session.add(item)
            db.session.commit()

            resultado = ReservaPricingService.calculate(
                source_id=source.id,
                check_in_date=feriado,
                check_out_date=feriado,  # same day
                items=[{"item_id": item.id, "quantity": 1}],
            )

            assert resultado["subtotal"] == pytest.approx(45.13), (
                "Reserva de dia único em feriado deve usar price_holiday=45.13, "
                f"não price_weekend=35.13. Subtotal obtido: {resultado['subtotal']}"
            )

    def test_reserva_single_day_fim_de_semana_sem_feriado(self, app, db):
        """Fim de semana sem feriado cadastrado deve usar price_weekend."""
        with app.app_context():
            sabado = date(2026, 4, 4)
            assert sabado.weekday() == 5

            source = ReservaSource(name="Cachoeira Test FDS")
            cat = ReservaCategory(name="Day Use", source=source)
            item = ReservaItem(
                name="Inteira",
                billing_type=BillingType.FIXED,
                price=30.00,
                price_weekday=30.13,
                price_weekend=35.13,
                price_holiday=45.13,
                requires_deposit=False,
                category=cat,
            )
            db.session.add(item)
            db.session.commit()

            resultado = ReservaPricingService.calculate(
                source_id=source.id,
                check_in_date=sabado,
                check_out_date=sabado,
                items=[{"item_id": item.id, "quantity": 1}],
            )

            assert resultado["subtotal"] == pytest.approx(35.13)
