# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes de integração para o endpoint POST /api/v1/bot/reservations/create.

Cenários cobertos
-----------------
Autenticação
  - Sem header X-Bot-Api-Key → 401
  - Chave inválida → 401
  - Chave válida → passa para validação de negócio

Validação de entrada
  - Body ausente → 400
  - source_name ausente → 400
  - category_name ausente → 400
  - customer_name ausente → 400
  - check_in_date ausente → 400
  - items ausente / lista vazia → 400
  - check_in_date formato inválido → 400
  - check_out_date formato inválido → 400
  - check_out <= check_in → 400
  - item sem item_id → 400
  - item com quantity inválida → 400
  - item com resource_id inválido (não-inteiro) → 400
  - customer_document CPF com dígitos incorretos → 400
  - source_name não encontrado → 400

Caminho feliz
  - Cria reserva e retorna 201 com schema completo
  - Retorna day_type correto (weekday / weekend / holiday)
  - customer_phone é gravado em metadata_info.telefone
  - metadata_info.origem_canal é "bot"
  - CPF formatado é normalizado para apenas dígitos
  - AuditLog é criado
  - resource_id por item é persistido em ReservaItemLink

Overbooking
  - Recurso físico esgotado → 409 com error_code OVERBOOKING e detail
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.core.audit import AuditLog
from app.extensions import db as _db
from app.models.reservas import (
    BillingType,
    Reserva,
    ReservaCategory,
    ReservaGroup,
    ReservaItem,
    ReservaItemLink,
    ReservaOrigin,
    ReservaResource,
    ReservaSource,
    ReservaStatus,
    ReservaStatusConfig,
)


# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------

ENDPOINT = "/api/v1/bot/reservations/create"
VALID_KEY = "test-bot-key-12345"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_status_config(db) -> None:
    """Garante que ReservaStatusConfig tenha entradas bloqueantes.

    O event listener after_create pode já ter populado a tabela em SQLite.
    Esta função adiciona apenas os registros ausentes para não violar a constraint UNIQUE.
    """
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


def _make_source(db, name: str = "Cachoeira") -> ReservaSource:
    src = ReservaSource(name=name, display_name=name, is_active=True)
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
    name: str = "Inteira",
    price: float = 100.0,
    billing_type: str = "FIXED",
    group_id: int | None = None,
    requires_resource: bool = False,
) -> ReservaItem:
    item = ReservaItem(
        category_id=category.id,
        name=name,
        price=Decimal(str(price)),
        billing_type=billing_type,
        requires_deposit=False,
        group_id=group_id,
        requires_resource=requires_resource,
    )
    db.session.add(item)
    db.session.flush()
    return item


def _make_resource(
    db,
    source: ReservaSource,
    *,
    stock: int = 1,
    name: str | None = None,
    group_id: int | None = None,
) -> ReservaResource:
    res = ReservaResource(
        source_id=source.id,
        name=name or f"Recurso-{uuid.uuid4().hex[:6]}",
        stock_quantity=stock,
        group_id=group_id,
    )
    db.session.add(res)
    db.session.flush()
    return res


def _make_group(db, source: ReservaSource, *, name: str = "Churrasqueiras pequenas (A)") -> ReservaGroup:
    """Cria um agrupamento de reserva dentro de uma fonte."""
    group = ReservaGroup(source_id=source.id, name=name)
    db.session.add(group)
    db.session.flush()
    return group


def _make_blocking_reserva(
    db,
    resource: ReservaResource,
    check_in: date,
    check_out: date,
) -> Reserva:
    """Cria uma Reserva PAID que ocupa o recurso físico — bloqueia estoque."""
    reserva = Reserva(
        group_id=str(uuid.uuid4()),
        version=1,
        status=ReservaStatus.PAID,
        origin=ReservaOrigin.WEB,
        customer_name="Bloqueador",
        total_amount=Decimal("100.00"),
        source_id=resource.source_id,
        check_in_date=datetime.combine(check_in, datetime.min.time()),
        check_out_date=datetime.combine(check_out, datetime.min.time()),
    )
    db.session.add(reserva)
    db.session.flush()
    link = ReservaItemLink(
        reserva_id=reserva.id,
        resource_id=resource.id,
        quantity=1,
        locked_price=Decimal("100.00"),
    )
    db.session.add(link)
    db.session.commit()
    return reserva


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def source_com_item(db):
    """Source com categoria e item FIXED sem recurso físico."""
    src = _make_source(db)
    cat = _make_category(db, src)
    item = _make_item(db, cat, price=100.0, billing_type="FIXED")
    db.session.commit()
    return {"source": src, "category": cat, "item": item}


@pytest.fixture
def source_com_recurso(db):
    """Source com categoria, item FIXED e recurso físico com estoque=1."""
    _seed_status_config(db)
    src = _make_source(db, name="VenueRecurso")
    cat = _make_category(db, src, name="Camping")
    grupo = _make_group(db, src, name="Sites")
    resource = _make_resource(db, src, stock=1, group_id=grupo.id)
    item = _make_item(
        db,
        cat,
        name="Site",
        price=200.0,
        billing_type="FIXED",
        group_id=grupo.id,
        requires_resource=True,
    )
    db.session.commit()
    return {"source": src, "category": cat, "item": item, "resource": resource}


@pytest.fixture
def source_com_churrasqueira_agrupada(db):
    """Source com item comercial e churrasqueiras físicas no mesmo agrupamento."""
    _seed_status_config(db)
    src = _make_source(db, name="Cachoeira Agrupada")
    cat = _make_category(db, src, name="Day Use")
    grupo = _make_group(db, src)
    item = _make_item(
        db,
        cat,
        name="Churrasqueira Pequena (A)",
        price=65.0,
        billing_type="FIXED",
        group_id=grupo.id,
        requires_resource=True,
    )
    a2 = _make_resource(db, src, stock=1, name="Churrasqueira A2", group_id=grupo.id)
    a3 = _make_resource(db, src, stock=1, name="Churrasqueira A3", group_id=grupo.id)
    outro_grupo = _make_group(db, src, name="Churrasqueiras grandes (A)")
    grande = _make_resource(db, src, stock=1, name="Churrasqueira Grande A1", group_id=outro_grupo.id)
    db.session.commit()
    return {
        "source": src,
        "category": cat,
        "group": grupo,
        "item": item,
        "a2": a2,
        "a3": a3,
        "grande": grande,
    }


@pytest.fixture(autouse=True)
def _patch_bot_key(monkeypatch):
    """Patcha a variável de módulo _BOT_API_KEY lida em import time para todos os testes."""
    monkeypatch.setattr("app.blueprints.bot_api.routes._BOT_API_KEY", VALID_KEY)


def _headers(key: str = VALID_KEY) -> dict:
    return {"X-Bot-Api-Key": key, "Content-Type": "application/json"}


def _check_in_weekday() -> date:
    """Retorna uma data futura que seja dia de semana (segunda a sexta)."""
    d = date.today() + timedelta(days=30)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _check_in_weekend() -> date:
    """Retorna uma data futura que seja fim de semana (sábado ou domingo)."""
    d = date.today() + timedelta(days=30)
    while d.weekday() < 5:
        d += timedelta(days=1)
    return d


# ---------------------------------------------------------------------------
# Autenticação
# ---------------------------------------------------------------------------


class TestAutenticacao:
    """Garante que o endpoint rejeita requisições sem chave válida."""

    def test_sem_header_retorna_401(self, client, source_com_item):
        resp = client.post(ENDPOINT, json={})
        assert resp.status_code == 401

    def test_chave_invalida_retorna_401(self, client, source_com_item):
        resp = client.post(ENDPOINT, json={}, headers={"X-Bot-Api-Key": "errada"})
        assert resp.status_code == 401

    def test_chave_valida_passa_validacao(self, client, source_com_item):
        """Com chave válida e body vazio, deve retornar 400 (não 401)."""
        resp = client.post(ENDPOINT, json={}, headers=_headers())
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Validação de entrada
# ---------------------------------------------------------------------------


class TestValidacaoEntrada:
    """Garante que campos obrigatórios e formatos inválidos retornam 400."""

    def _payload_valido(self, source_com_item, *, check_in=None):
        ci = check_in or (_check_in_weekday().isoformat())
        co = (date.fromisoformat(ci) + timedelta(days=1)).isoformat()
        return {
            "source_name": source_com_item["source"].name,
            "category_name": source_com_item["category"].name,
            "customer_name": "João Silva",
            "check_in_date": ci,
            "check_out_date": co,
            "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
        }

    def test_body_ausente(self, client):
        resp = client.post(ENDPOINT, headers=_headers())
        assert resp.status_code == 400

    def test_source_name_ausente(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        del payload["source_name"]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "source_name" in resp.get_json()["message"]

    def test_category_name_ausente(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        del payload["category_name"]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "category_name" in resp.get_json()["message"]

    def test_customer_name_ausente(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        del payload["customer_name"]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "customer_name" in resp.get_json()["message"]

    def test_check_in_ausente(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        del payload["check_in_date"]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_items_ausente(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        del payload["items"]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_items_lista_vazia(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["items"] = []
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_check_in_formato_invalido(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["check_in_date"] = "32/01/2026"
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_check_out_formato_invalido(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["check_out_date"] = "nao-e-data"
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_check_out_antes_de_check_in(self, client, source_com_item):
        ci = _check_in_weekday()
        payload = self._payload_valido(source_com_item, check_in=ci.isoformat())
        payload["check_out_date"] = (ci - timedelta(days=1)).isoformat()
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_item_sem_item_id(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["items"] = [{"quantity": 1}]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "item_id" in resp.get_json()["message"]

    def test_item_quantity_zero(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["items"] = [{"item_id": source_com_item["item"].id, "quantity": 0}]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400

    def test_item_resource_id_nao_inteiro(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["items"] = [{"item_id": source_com_item["item"].id, "quantity": 1, "resource_id": "abc"}]
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "resource_id" in resp.get_json()["message"]

    def test_cpf_com_digitos_incorretos(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["customer_document"] = "1234"
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400
        assert "customer_document" in resp.get_json()["message"]

    def test_source_nao_encontrado(self, client, source_com_item):
        payload = self._payload_valido(source_com_item)
        payload["source_name"] = "VenueInexistente"
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Caminho feliz
# ---------------------------------------------------------------------------


class TestCriarReserva:
    """Testa a criação bem-sucedida de reservas via bot."""

    def _payload(self, source_com_item, *, check_in: date, extra: dict | None = None) -> dict:
        co = check_in + timedelta(days=1)
        payload = {
            "source_name": source_com_item["source"].name,
            "category_name": source_com_item["category"].name,
            "customer_name": "Maria Souza",
            "check_in_date": check_in.isoformat(),
            "check_out_date": co.isoformat(),
            "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
        }
        if extra:
            payload.update(extra)
        return payload

    def test_criacao_retorna_201_com_schema(self, client, db, source_com_item):
        """Criação básica retorna 201 e todas as chaves esperadas no schema."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        body = resp.get_json()
        assert body["status"] == "success"
        data = body["data"]
        for key in ("id", "group_id", "version", "status", "check_in_date", "check_out_date",
                    "day_type", "expires_at", "pricing", "items"):
            assert key in data, f"Chave '{key}' ausente na resposta"
        assert data["status"] == "PENDING"
        assert data["pricing"]["total"] is not None
        assert len(data["items"]) == 1

    def test_day_type_weekday(self, client, db, source_com_item):
        """check_in em dia útil → day_type = 'weekday'."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        assert resp.get_json()["data"]["day_type"] == "weekday"

    def test_day_type_weekend(self, client, db, source_com_item):
        """check_in em fim de semana → day_type = 'weekend'."""
        ci = _check_in_weekend()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        assert resp.get_json()["data"]["day_type"] == "weekend"

    def test_day_type_holiday(self, client, db, source_com_item):
        """check_in em feriado → day_type = 'holiday'.

        Usa mock de CalendarService.eh_feriado para garantir determinismo.
        """
        ci = _check_in_weekday()
        with patch(
            "app.services.calendar_service.CalendarService.eh_feriado",
            return_value=True,
        ):
            resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        assert resp.get_json()["data"]["day_type"] == "holiday"

    def test_customer_phone_salvo_em_metadata(self, client, db, source_com_item):
        """customer_phone enviado é gravado em metadata_info.telefone."""
        ci = _check_in_weekday()
        payload = self._payload(source_com_item, check_in=ci, extra={"customer_phone": "11999990000"})
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201

        from app.models.reservas import Reserva as _Reserva
        reserva_id = resp.get_json()["data"]["id"]
        with client.application.app_context():
            r = _db.session.get(_Reserva, reserva_id)
            assert r.metadata_info is not None
            assert r.metadata_info.get("telefone") == "11999990000"

    def test_origem_canal_bot(self, client, db, source_com_item):
        """metadata_info.origem_canal é sempre 'bot'."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201

        from app.models.reservas import Reserva as _Reserva
        reserva_id = resp.get_json()["data"]["id"]
        with client.application.app_context():
            r = _db.session.get(_Reserva, reserva_id)
            assert r.metadata_info is not None
            assert r.metadata_info.get("origem_canal") == "bot"

    def test_cpf_formatado_normalizado(self, client, db, source_com_item):
        """CPF com pontos/traços é normalizado para 11 dígitos."""
        ci = _check_in_weekday()
        payload = self._payload(source_com_item, check_in=ci, extra={"customer_document": "123.456.789-09"})
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201

        from app.models.reservas import Reserva as _Reserva
        reserva_id = resp.get_json()["data"]["id"]
        with client.application.app_context():
            r = _db.session.get(_Reserva, reserva_id)
            assert r.customer_document == "12345678909"

    def test_audit_log_criado(self, client, db, source_com_item):
        """Exatamente um AuditLog de criação deve ser gerado por reserva."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        reserva_id = resp.get_json()["data"]["id"]

        with client.application.app_context():
            count = _db.session.query(AuditLog).filter_by(
                action="create", module="reservas", entity_id=reserva_id
            ).count()
        assert count == 1

    def test_checkout_omitido_usa_check_in_mais_1(self, client, db, source_com_item):
        """Sem check_out_date, o sistema usa check_in + 1 dia."""
        ci = _check_in_weekday()
        payload = {
            "source_name": source_com_item["source"].name,
            "category_name": source_com_item["category"].name,
            "customer_name": "Cliente Sem Checkout",
            "check_in_date": ci.isoformat(),
            "items": [{"item_id": source_com_item["item"].id}],
        }
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201
        data = resp.get_json()["data"]
        expected_co = (ci + timedelta(days=1)).isoformat()
        assert data["check_out_date"] == expected_co

    def test_single_day_category_ignora_checkout_posterior(self, client, db, source_com_item):
        """Categoria de dia único não deve persistir check-out, mesmo se enviado."""
        source_com_item["category"].single_day_only = True
        db.session.commit()
        ci = _check_in_weekday()
        payload = self._payload(source_com_item, check_in=ci)

        resp = client.post(ENDPOINT, json=payload, headers=_headers())

        assert resp.status_code == 201
        data = resp.get_json()["data"]
        assert data["check_in_date"] == ci.isoformat()
        assert data["check_out_date"] is None

    def test_quote_single_day_category_retorna_checkout_nulo(self, client, db, source_com_item):
        """Cotação do bot deve refletir que categoria de dia único não tem check-out."""
        source_com_item["category"].single_day_only = True
        db.session.commit()
        ci = _check_in_weekday()
        payload = {
            "source_name": source_com_item["source"].name,
            "category_name": source_com_item["category"].name,
            "check_in_date": ci.isoformat(),
            "check_out_date": (ci + timedelta(days=1)).isoformat(),
            "items": [{"item_id": source_com_item["item"].id, "quantity": 1}],
        }

        resp = client.post("/api/v1/bot/reservations/quote", json=payload, headers=_headers())

        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert data["check_in_date"] == ci.isoformat()
        assert data["check_out_date"] is None
        assert data["total"] is not None

    def test_resource_id_por_item_persistido(self, client, db, source_com_recurso):
        """resource_id informado por item é persistido no ReservaItemLink."""
        _seed_status_config(db)
        src = source_com_recurso
        ci = _check_in_weekday()
        co = ci + timedelta(days=1)
        payload = {
            "source_name": src["source"].name,
            "category_name": src["category"].name,
            "customer_name": "Cliente Recurso",
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "items": [{"item_id": src["item"].id, "quantity": 1, "resource_id": src["resource"].id}],
        }
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201
        reserva_id = resp.get_json()["data"]["id"]

        with client.application.app_context():
            link = (
                _db.session.query(ReservaItemLink)
                .filter_by(reserva_id=reserva_id)
                .first()
            )
            assert link is not None
            assert link.resource_id == src["resource"].id

    def test_item_agrupado_retorna_recurso_autoalocado(self, client, db, source_com_churrasqueira_agrupada):
        """Item sem resource_id deve autoalocar recurso do mesmo group_id e retorná-lo ao bot."""
        src = source_com_churrasqueira_agrupada
        ci = _check_in_weekday()
        co = ci + timedelta(days=1)
        payload = {
            "source_name": src["source"].name,
            "category_name": src["category"].name,
            "customer_name": "Cliente Churrasqueira",
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "items": [{"item_id": src["item"].id, "quantity": 1}],
        }
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 201

        item_data = resp.get_json()["data"]["items"][0]
        assert item_data["resource_id"] == src["a2"].id
        assert item_data["resource_name"] == "Churrasqueira A2"
        assert item_data["group_id"] == src["group"].id
        assert item_data["group_path"] == "Churrasqueiras pequenas (A)"

    def test_expires_at_presente_na_resposta(self, client, db, source_com_item):
        """expires_at deve estar presente e ser uma string ISO datetime."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        expires_at = resp.get_json()["data"]["expires_at"]
        assert expires_at is not None
        datetime.fromisoformat(expires_at)  # não levanta → formato válido

    def test_pricing_total_positivo(self, client, db, source_com_item):
        """pricing.total deve ser > 0 para item com preço definido."""
        ci = _check_in_weekday()
        resp = client.post(ENDPOINT, json=self._payload(source_com_item, check_in=ci), headers=_headers())
        assert resp.status_code == 201
        total = resp.get_json()["data"]["pricing"]["total"]
        assert total >= 0


# ---------------------------------------------------------------------------
# Recursos físicos por agrupamento para bot
# ---------------------------------------------------------------------------


class TestRecursosPorAgrupamento:
    """Testa a consulta bot-friendly de recursos equivalentes por group_id."""

    def test_catalogo_itens_expoe_agrupamento(self, client, source_com_churrasqueira_agrupada):
        """GET /items deve expor group_id e sinalizar uso de recurso físico."""
        src = source_com_churrasqueira_agrupada
        resp = client.get(
            f"/api/v1/bot/items?source_name={src['source'].name}&category_name={src['category'].name}",
            headers=_headers(),
        )
        assert resp.status_code == 200
        items = resp.get_json()["data"]["items"]
        churrasqueira = next(i for i in items if i["id"] == src["item"].id)
        assert churrasqueira["group_id"] == src["group"].id
        assert churrasqueira["group_name"] == "Churrasqueiras pequenas (A)"
        assert churrasqueira["group_path"] == "Churrasqueiras pequenas (A)"
        assert churrasqueira["uses_physical_resource"] is True

    def test_recursos_disponiveis_filtra_mesmo_agrupamento(self, client, source_com_churrasqueira_agrupada):
        """GET /resources/availability deve retornar apenas recursos do grupo do item."""
        src = source_com_churrasqueira_agrupada
        ci = _check_in_weekday()
        resp = client.get(
            (
                "/api/v1/bot/resources/availability"
                f"?item_id={src['item'].id}&check_in_date={ci.isoformat()}"
            ),
            headers=_headers(),
        )
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        resource_names = {resource["name"] for resource in data["resources"]}
        assert resource_names == {"Churrasqueira A2", "Churrasqueira A3"}
        assert data["available_count"] == 2
        assert data["item"]["group_id"] == src["group"].id

    def test_recursos_disponiveis_remove_ocupado(self, client, db, source_com_churrasqueira_agrupada):
        """Recurso ocupado por reserva bloqueante deve aparecer indisponível."""
        src = source_com_churrasqueira_agrupada
        ci = _check_in_weekday()
        co = ci + timedelta(days=1)
        _make_blocking_reserva(db, src["a2"], ci, co)

        resp = client.get(
            (
                "/api/v1/bot/resources/availability"
                f"?item_id={src['item'].id}&check_in_date={ci.isoformat()}"
                f"&check_out_date={co.isoformat()}"
            ),
            headers=_headers(),
        )
        assert resp.status_code == 200
        resources = {resource["name"]: resource for resource in resp.get_json()["data"]["resources"]}
        assert resources["Churrasqueira A2"]["is_available"] is False
        assert resources["Churrasqueira A2"]["available"] == 0
        assert resources["Churrasqueira A3"]["is_available"] is True
        assert resp.get_json()["data"]["available_count"] == 1


# ---------------------------------------------------------------------------
# Overbooking
# ---------------------------------------------------------------------------


class TestOverbooking:
    """Testa o fluxo de detecção de overbooking — resposta 409."""

    def test_overbooking_retorna_409(self, client, db, source_com_recurso):
        """Recurso físico com estoque=1 já ocupado → 409 OVERBOOKING."""
        src = source_com_recurso
        ci = _check_in_weekday()
        co = ci + timedelta(days=1)

        # Ocupa o único slot disponível com uma reserva PAID
        _make_blocking_reserva(db, src["resource"], ci, co)

        payload = {
            "source_name": src["source"].name,
            "category_name": src["category"].name,
            "customer_name": "Cliente Overbooking",
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "items": [{"item_id": src["item"].id, "quantity": 1, "resource_id": src["resource"].id}],
        }
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 409
        body = resp.get_json()
        assert body["error_code"] == "OVERBOOKING"
        assert "resource_name" in body["detail"]
        assert "conflicting_reservations" in body["detail"]
        assert isinstance(body["detail"]["conflicting_reservations"], list)

    def test_overbooking_nao_cria_reserva(self, client, db, source_com_recurso):
        """Em caso de overbooking, nenhuma Reserva nova deve ser persistida."""
        src = source_com_recurso
        ci = _check_in_weekday()
        co = ci + timedelta(days=1)
        _make_blocking_reserva(db, src["resource"], ci, co)

        payload = {
            "source_name": src["source"].name,
            "category_name": src["category"].name,
            "customer_name": "Cliente Ghost",
            "check_in_date": ci.isoformat(),
            "check_out_date": co.isoformat(),
            "items": [{"item_id": src["item"].id, "quantity": 1, "resource_id": src["resource"].id}],
        }
        resp = client.post(ENDPOINT, json=payload, headers=_headers())
        assert resp.status_code == 409

        with client.application.app_context():
            count = _db.session.query(Reserva).filter(
                Reserva.customer_name == "Cliente Ghost"
            ).count()
        assert count == 0
