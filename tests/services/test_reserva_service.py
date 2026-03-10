# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes para o ReservaService.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.models.reservas import Reserva, ReservaItem, ReservaStatus, ReservaSource, ReservaCategory, ReservaResource
from app.services.reserva_service import ReservaService
from app.core.audit import AuditLog

@pytest.fixture
def reserva_item(db):
    """Cria um ReservaItem fixo para os testes."""
    source = ReservaSource(name="Cachoeira")
    cat = ReservaCategory(name="Day Use", source=source)
    resource = ReservaResource(name="Acesso", stock_quantity=1, source=source)
    
    item = ReservaItem(
        name="Chalé 1", 
        billing_type="PER_DAY", 
        price=150.00,
        requires_deposit=False,
        category=cat,
        resource=resource
    )
    db.session.add(cat)
    db.session.add(resource)
    db.session.add(item)
    db.session.commit()
    return item

def test_criar_reserva_sucesso(db, reserva_item):
    """Testa a criação de uma reserva básica."""
    payload = [{
        "item_id": reserva_item.id,
        "quantity": 1,
        "price_override": "150.00"
    }]
    
    check_in = date.today()
    check_out = check_in + timedelta(days=1)
    
    reserva = ReservaService.criar(
        source_name="Cachoeira",
        category_name="Day Use",
        customer_name="João Silva",
        customer_document="12345678901",
        origin="WEB",
        check_in_date=check_in,
        check_out_date=check_out,
        items_payload=payload,
        metadata_info={"pet_name": "Rex"}
    )
    
    # 1. Assert DB Creation
    assert reserva.id is not None
    assert reserva.customer_name == "João Silva"
    assert reserva.metadata_info == {"pet_name": "Rex"}
    
    # 2. Assert Audit Log (Rule #6)
    logs = db.session.query(AuditLog).filter_by(action="create", module="reservas", entity_id=reserva.id).count()
    assert logs == 1

def test_criar_reserva_sem_item_falha(db):
    """Testa falha se nenhum item for passado."""
    check_in = date.today()
    with pytest.raises(ValueError, match="A reserva deve conter ao menos um item."):
        ReservaService.criar(
            source_name="Cachoeira",
            category_name="Day Use",
            customer_name="João Silva",
            customer_document="12345678901",
            origin="WEB",
            check_in_date=check_in,
            check_out_date=None,
            items_payload=[],
        )

def test_detalhe_sucesso(db, reserva_item):
    """Testa buscar o detalhe de uma reserva."""
    payload = [{
        "item_id": reserva_item.id,
        "quantity": 1,
        "price_override": "150.00"
    }]
    
    check_in = date.today()
    check_out = check_in + timedelta(days=1)
    reserva = ReservaService.criar(
        source_name="Cachoeira",
        category_name="Day Use",
        customer_name="João Silva",
        customer_document="12345678901",
        origin="WEB",
        check_in_date=check_in,
        check_out_date=check_out,
        items_payload=payload,
    )
    
    result = ReservaService.detalhe(reserva.id)
    assert result.id == reserva.id
    assert result.customer_name == "João Silva"

def test_detalhe_nao_encontrado(db):
    """Testa buscar uma reserva inexistente."""
    with pytest.raises(ValueError, match="Reserva não encontrada."):
        ReservaService.detalhe(9999)


def test_catalogo_inclui_internal_slug(db):
    """Verifica que catalogo() retorna internal_slug no JSON de itens, incluindo None para itens sem slug."""
    from app.models.reservas import BillingType

    source = ReservaSource(name="CatalogoTeste", is_active=True)
    db.session.add(source)
    db.session.flush()

    cat = ReservaCategory(source_id=source.id, name="Cat")
    db.session.add(cat)
    db.session.flush()

    item_com_slug = ReservaItem(
        category_id=cat.id,
        name="Inteira",
        price=100.0,
        billing_type=BillingType.FIXED,
        internal_slug="dayuse_inteira",
    )
    item_sem_slug = ReservaItem(
        category_id=cat.id,
        name="Meia",
        price=50.0,
        billing_type=BillingType.FIXED,
        internal_slug=None,
    )
    db.session.add_all([item_com_slug, item_sem_slug])
    db.session.commit()

    resultado = ReservaService.catalogo(source_id=source.id)

    assert len(resultado) == 1
    items_out = resultado[0]["categories"][0]["items"]
    slugs = {i["name"]: i["internal_slug"] for i in items_out}

    assert slugs["Inteira"] == "dayuse_inteira"
    assert slugs["Meia"] is None
    # price deve ser float, nunca Decimal
    for item_out in items_out:
        assert isinstance(item_out["price"], float)
