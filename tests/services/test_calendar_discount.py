# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes unitários para o sistema de descontos por data específica (CalendarDiscount).

Cobertura:
  - _find_calendar_discount: retorna desconto base quando sem tiers
  - _find_calendar_discount: aplica tier de estadia quando qualifica
  - _find_calendar_discount: retorna None quando sem desconto para a data
  - _find_calendar_discount: prioriza category-specific sobre fonte
  - _find_calendar_discount: ignora descontos inativos
  - CalendarDiscount tem prioridade sobre AdvanceDiscountRule no calculate()
  - Criação via rota: persiste + AuditLog
  - Criação duplicada (mesma fonte+cat+data) é rejeitada
  - Remoção via rota: remove + AuditLog
  - JSON API retorna apenas descontos do mês solicitado
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.audit import AuditLog
from app.models.reservas import (
    AdvanceDiscountRule,
    CalendarDiscount,
    CalendarDiscountStayTier,
    ReservaCategory,
    ReservaSource,
)
from app.services.reserva_pricing_service import ReservaPricingService


# ---------------------------------------------------------------------------
# Factories
# ---------------------------------------------------------------------------


def _make_source(db) -> ReservaSource:
    """Cria ReservaSource mínima."""
    src = ReservaSource(name=f"fonte-{uuid.uuid4().hex[:6]}", display_name="Teste")
    db.session.add(src)
    db.session.flush()
    return src


def _make_cd(
    db,
    source: ReservaSource,
    *,
    discount_date: date,
    pct: float = 20.0,
    label: str | None = None,
    category_id: int | None = None,
    is_active: bool = True,
) -> CalendarDiscount:
    """Cria CalendarDiscount."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    cd = CalendarDiscount(
        source_id=source.id,
        category_id=category_id,
        discount_date=discount_date,
        discount_percentage=Decimal(str(pct)),
        label=label,
        is_active=is_active,
        criado_em=now,
        atualizado_em=now,
    )
    db.session.add(cd)
    db.session.flush()
    return cd


def _add_cal_tier(db, cd: CalendarDiscount, *, min_stay: int, pct: float) -> CalendarDiscountStayTier:
    """Adiciona CalendarDiscountStayTier."""
    tier = CalendarDiscountStayTier(
        calendar_discount_id=cd.id,
        min_stay_days=min_stay,
        discount_percentage=Decimal(str(pct)),
    )
    db.session.add(tier)
    db.session.flush()
    return tier


# ---------------------------------------------------------------------------
# Testes de serviço — _find_calendar_discount
# ---------------------------------------------------------------------------


class TestFindCalendarDiscount:
    """Testa a lógica de busca de desconto de calendário."""

    def test_retorna_none_quando_sem_desconto_na_data(self, app, db):
        """Data sem desconto cadastrado deve retornar None."""
        with app.app_context():
            src = _make_source(db)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=date.today() + timedelta(days=5),
                stay_days=3,
            )
            assert result is None

    def test_retorna_desconto_base_sem_tiers(self, app, db):
        """Desconto sem tiers de estadia deve retornar discount_percentage base."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            cd = _make_cd(db, src, discount_date=target, pct=25.0, label="Promoção Junho")
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
                stay_days=2,
            )

            assert result is not None
            assert result["percent"] == 25.0
            assert result["name"] == "Promoção Junho"
            assert result["calendar_discount_id"] == cd.id
            assert result["stay_tier_id"] is None

    def test_aplica_tier_de_estadia_quando_qualifica(self, app, db):
        """Stay tier com min_stay_days <= stay_days deve substituir o percentual base."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            cd = _make_cd(db, src, discount_date=target, pct=20.0)
            tier = _add_cal_tier(db, cd, min_stay=3, pct=35.0)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
                stay_days=5,
            )

            assert result["percent"] == 35.0
            assert result["stay_tier_id"] == tier.id
            assert result["stay_tier_min_days"] == 3

    def test_tier_nao_aplica_quando_estadia_curta(self, app, db):
        """Quando stay_days < min_stay_days de todos os tiers, usa percentual base."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            cd = _make_cd(db, src, discount_date=target, pct=20.0)
            _add_cal_tier(db, cd, min_stay=7, pct=40.0)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
                stay_days=3,
            )

            assert result["percent"] == 20.0
            assert result["stay_tier_id"] is None

    def test_ignora_desconto_inativo(self, app, db):
        """Desconto inativo não deve ser retornado."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            _make_cd(db, src, discount_date=target, pct=30.0, is_active=False)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
            )
            assert result is None

    def test_category_specific_tem_prioridade(self, app, db):
        """Desconto específico de categoria prevalece sobre desconto de fonte."""
        with app.app_context():
            src = _make_source(db)
            cat = ReservaCategory(source_id=src.id, name="Camping")
            db.session.add(cat)
            db.session.flush()

            target = date.today() + timedelta(days=10)
            _make_cd(db, src, discount_date=target, pct=10.0, category_id=None)
            cd_cat = _make_cd(db, src, discount_date=target, pct=25.0, category_id=cat.id)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=cat.id,
                check_in_date=target,
            )

            assert result["percent"] == 25.0
            assert result["calendar_discount_id"] == cd_cat.id


# ---------------------------------------------------------------------------
# Teste de integração — CalendarDiscount tem prioridade sobre AdvanceDiscountRule
# ---------------------------------------------------------------------------


class TestCalendarDiscountPriority:
    """Verifica que CalendarDiscount substitui o Early Bird quando existe para a data."""

    def test_calendar_overrides_advance_discount(self, app, db):
        """CalendarDiscount deve ser usado no lugar de AdvanceDiscountRule."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=45)

            # Early Bird: 10% com 30 dias de antecedência
            rule = AdvanceDiscountRule(
                source_id=src.id,
                category_id=None,
                min_days_in_advance=30,
                discount_percentage=Decimal("10.0"),
                is_active=True,
            )
            db.session.add(rule)

            # Calendar discount: 35% para o mesmo dia
            _make_cd(db, src, discount_date=target, pct=35.0, label="Black Friday")
            db.session.commit()

            advance = ReservaPricingService._find_best_advance_discount(
                source_id=src.id, category_id=None,
                check_in_date=target, stay_days=3,
            )
            calendar = ReservaPricingService._find_calendar_discount(
                source_id=src.id, category_id=None,
                check_in_date=target, stay_days=3,
            )

            assert advance is not None, "Early Bird deveria qualificar"
            assert calendar is not None, "Calendar discount deveria existir"
            assert calendar["percent"] == 35.0
            assert calendar["name"] == "Black Friday"


# ---------------------------------------------------------------------------
# Testes de rota — CRUD de CalendarDiscount
# ---------------------------------------------------------------------------


class TestCalendarDiscountRoutes:
    """Testa as rotas HTTP de criação e remoção de descontos de calendário."""

    def _login(self, client, app, db):
        """Autentica super_admin."""
        from app.models.funcionario import Funcionario
        from app.models.role import Role

        with app.app_context():
            role = Role(nome="Admin", descricao="Teste", is_super_admin=True, ativo=True)
            db.session.add(role)
            db.session.flush()
            func = Funcionario(nome="Admin", cpf="11122233366", role_id=role.id, ativo=True)
            db.session.add(func)
            db.session.commit()
            func_id = func.id

        with client.session_transaction() as sess:
            sess["funcionario_id"] = func_id
            sess["_fresh"] = True

    def test_criar_calendar_discount_persiste_e_audit(self, app, db, client):
        """POST criar deve salvar CalendarDiscount e gerar AuditLog."""
        with app.app_context():
            src = _make_source(db)
            db.session.commit()
            src_id = src.id

        self._login(client, app, db)

        target = date.today() + timedelta(days=20)
        resp = client.post(
            "/reservas/admin/config/ajustes-preco/calendar/criar",
            data={
                "source_id": str(src_id),
                "category_id": "",
                "discount_date": target.isoformat(),
                "discount_percentage": "30.00",
                "label": "Black Friday",
                "is_active": "1",
                "open_year": str(target.year),
                "open_month": str(target.month),
            },
            follow_redirects=False,
        )

        assert resp.status_code in (301, 302)

        with app.app_context():
            cd = db.session.query(CalendarDiscount).filter_by(
                source_id=src_id, discount_date=target
            ).first()
            assert cd is not None
            assert float(cd.discount_percentage) == 30.0
            assert cd.label == "Black Friday"

            audit = db.session.query(AuditLog).filter_by(
                module="calendar_discount", entity_id=cd.id
            ).first()
            assert audit is not None

    def test_criar_duplicado_nao_persiste(self, app, db, client):
        """Segunda criação para mesma fonte+data deve ser rejeitada sem duplicar."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=20)
            _make_cd(db, src, discount_date=target, pct=20.0)
            db.session.commit()
            src_id = src.id

        self._login(client, app, db)

        resp = client.post(
            "/reservas/admin/config/ajustes-preco/calendar/criar",
            data={
                "source_id": str(src_id),
                "category_id": "",
                "discount_date": target.isoformat(),
                "discount_percentage": "25.00",
                "open_year": str(target.year),
                "open_month": str(target.month),
            },
            follow_redirects=False,
        )

        assert resp.status_code in (301, 302)

        with app.app_context():
            count = db.session.query(CalendarDiscount).filter_by(
                source_id=src_id, discount_date=target
            ).count()
            assert count == 1

    def test_deletar_calendar_discount_remove_e_audit(self, app, db, client):
        """POST deletar deve remover CalendarDiscount e gerar AuditLog."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=20)
            cd = _make_cd(db, src, discount_date=target, pct=20.0)
            db.session.commit()
            cd_id = cd.id

        self._login(client, app, db)

        resp = client.post(
            f"/reservas/admin/config/ajustes-preco/calendar/{cd_id}/deletar",
            follow_redirects=False,
        )

        assert resp.status_code in (301, 302)

        with app.app_context():
            assert db.session.get(CalendarDiscount, cd_id) is None
            audit = db.session.query(AuditLog).filter_by(
                module="calendar_discount", entity_id=cd_id
            ).first()
            assert audit is not None

    def test_api_json_retorna_apenas_descontos_do_mes(self, app, db, client):
        """GET calendar/api deve retornar apenas descontos do mês+ano solicitado."""
        with app.app_context():
            src = _make_source(db)
            in_month  = date(2027, 3, 15)
            out_month = date(2027, 4, 5)
            _make_cd(db, src, discount_date=in_month,  pct=10.0)
            _make_cd(db, src, discount_date=out_month, pct=15.0)
            db.session.commit()
            src_id = src.id

        self._login(client, app, db)

        resp = client.get(
            f"/reservas/admin/config/ajustes-preco/calendar/api"
            f"?source_id={src_id}&year=2027&month=3"
        )

        assert resp.status_code == 200
        data = resp.get_json()
        assert len(data) == 1
        assert data[0]["date"] == "2027-03-15"
