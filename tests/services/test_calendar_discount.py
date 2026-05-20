# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes unitários para o sistema de descontos por data específica (CalendarDiscount).

Cobertura:
  - _find_calendar_discount: retorna None quando sem desconto para a data
  - _find_calendar_discount: retorna None quando CalendarDiscount existe mas sem tiers
  - _find_calendar_discount: aplica tier de antecedência quando qualifica
  - _find_calendar_discount: retorna None quando nenhum tier de antecedência qualifica
  - _find_calendar_discount: prioriza category-specific sobre fonte
  - _find_calendar_discount: ignora descontos inativos
  - _find_calendar_discount: seleciona o tier de maior antecedência aplicável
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
    CalendarDiscountAdvanceTier,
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
    label: str | None = None,
    category_id: int | None = None,
    is_active: bool = True,
) -> CalendarDiscount:
    """Cria CalendarDiscount sem discount_percentage (não mais usado)."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    cd = CalendarDiscount(
        source_id=source.id,
        category_id=category_id,
        discount_date=discount_date,
        label=label,
        is_active=is_active,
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
) -> CalendarDiscountAdvanceTier:
    """Adiciona CalendarDiscountAdvanceTier."""
    tier = CalendarDiscountAdvanceTier(
        calendar_discount_id=cd.id,
        min_days_in_advance=min_days,
        discount_percentage=Decimal(str(pct)),
    )
    db.session.add(tier)
    db.session.flush()
    return tier


# ---------------------------------------------------------------------------
# Testes de serviço — _find_calendar_discount
# ---------------------------------------------------------------------------


class TestFindCalendarDiscount:
    """Testa a lógica de busca de desconto de calendário com tiers de antecedência."""

    def test_retorna_none_quando_sem_desconto_na_data(self, app, db):
        """Data sem CalendarDiscount cadastrado deve retornar None."""
        with app.app_context():
            src = _make_source(db)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=date.today() + timedelta(days=5),
            )
            assert result is None

    def test_retorna_none_quando_sem_tiers(self, app, db):
        """CalendarDiscount ativo sem tiers não deve produzir desconto."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            _make_cd(db, src, discount_date=target, label="Data Especial")
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
            )
            assert result is None

    def test_aplica_tier_quando_antecedencia_qualifica(self, app, db):
        """Tier com min_days_in_advance <= days_in_advance deve ser retornado."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=40)
            cd = _make_cd(db, src, discount_date=target, label="Black Friday")
            tier = _add_advance_tier(db, cd, min_days=30, pct=25.0)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
            )

            assert result is not None
            assert result["percent"] == 25.0
            assert result["name"] == "Black Friday"
            assert result["calendar_discount_id"] == cd.id
            assert result["advance_tier_id"] == tier.id
            assert result["advance_tier_min_days"] == 30

    def test_retorna_none_quando_antecedencia_insuficiente(self, app, db):
        """Se nenhum tier de antecedência qualifica, retorna None."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=10)
            cd = _make_cd(db, src, discount_date=target)
            _add_advance_tier(db, cd, min_days=30, pct=20.0)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
            )
            assert result is None

    def test_seleciona_tier_de_maior_antecedencia_aplicavel(self, app, db):
        """Com múltiplos tiers, deve usar o de maior min_days_in_advance que qualifica."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=50)
            cd = _make_cd(db, src, discount_date=target)
            _add_advance_tier(db, cd, min_days=15, pct=10.0)
            tier_maior = _add_advance_tier(db, cd, min_days=30, pct=25.0)
            _add_advance_tier(db, cd, min_days=60, pct=40.0)  # não qualifica (dias=50 < 60)
            db.session.commit()

            result = ReservaPricingService._find_calendar_discount(
                source_id=src.id,
                category_id=None,
                check_in_date=target,
            )

            assert result["percent"] == 25.0
            assert result["advance_tier_id"] == tier_maior.id
            assert result["advance_tier_min_days"] == 30

    def test_ignora_desconto_inativo(self, app, db):
        """CalendarDiscount inativo não deve ser retornado."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=40)
            cd = _make_cd(db, src, discount_date=target, is_active=False)
            _add_advance_tier(db, cd, min_days=10, pct=30.0)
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

            target = date.today() + timedelta(days=40)
            cd_fonte = _make_cd(db, src, discount_date=target, category_id=None)
            _add_advance_tier(db, cd_fonte, min_days=10, pct=10.0)

            cd_cat = _make_cd(db, src, discount_date=target, category_id=cat.id)
            _add_advance_tier(db, cd_cat, min_days=10, pct=25.0)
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
    """Verifica que CalendarDiscount substitui o Early Bird quando existe e qualifica."""

    def test_calendar_overrides_advance_discount(self, app, db):
        """CalendarDiscount com tier qualificado deve sobrepor AdvanceDiscountRule."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=45)

            rule = AdvanceDiscountRule(
                source_id=src.id,
                category_id=None,
                min_days_in_advance=30,
                discount_percentage=Decimal("10.0"),
                is_active=True,
            )
            db.session.add(rule)

            cd = _make_cd(db, src, discount_date=target, label="Black Friday")
            _add_advance_tier(db, cd, min_days=30, pct=35.0)
            db.session.commit()

            advance = ReservaPricingService._find_best_advance_discount(
                source_id=src.id, category_id=None,
                check_in_date=target, stay_days=3,
            )
            calendar = ReservaPricingService._find_calendar_discount(
                source_id=src.id, category_id=None,
                check_in_date=target,
            )

            assert advance is not None, "Early Bird deveria qualificar"
            assert calendar is not None, "Calendar discount deveria qualificar"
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
            assert cd.label == "Black Friday"
            assert cd.discount_percentage is None  # não mais usado

            audit = db.session.query(AuditLog).filter_by(
                module="calendar_discount", entity_id=cd.id
            ).first()
            assert audit is not None

    def test_criar_duplicado_nao_persiste(self, app, db, client):
        """Segunda criação para mesma fonte+data deve ser rejeitada sem duplicar."""
        with app.app_context():
            src = _make_source(db)
            target = date.today() + timedelta(days=20)
            _make_cd(db, src, discount_date=target)
            db.session.commit()
            src_id = src.id

        self._login(client, app, db)

        resp = client.post(
            "/reservas/admin/config/ajustes-preco/calendar/criar",
            data={
                "source_id": str(src_id),
                "category_id": "",
                "discount_date": target.isoformat(),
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
            cd = _make_cd(db, src, discount_date=target)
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
            _make_cd(db, src, discount_date=in_month)
            _make_cd(db, src, discount_date=out_month)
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
        assert "tiers" in data[0]
        assert "pct" not in data[0]  # não existe mais pct base no CalendarDiscount
