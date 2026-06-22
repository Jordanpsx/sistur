# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes das tools internas de IA."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.core.access_policy import ActorContext
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.reservas import (
    BillingType,
    Reserva,
    ReservaCategory,
    ReservaItem,
    ReservaOrigin,
    ReservaSource,
    ReservaStatus,
)
from app.models.role import Role, RolePermission
from app.services.ai_tools_service import AIToolsService


def _role(nome: str, perms: list[tuple[str, str]] | None = None) -> Role:
    role = Role(nome=nome, ativo=True)
    db.session.add(role)
    db.session.flush()
    for modulo, acao in perms or []:
        db.session.add(RolePermission(role_id=role.id, modulo=modulo, acao=acao))
    db.session.flush()
    return role


def _scoped(role: Role, acao: str, source_id: int) -> None:
    db.session.add(
        RolePermission(
            role_id=role.id,
            modulo="reservas",
            acao=acao,
            source_id=source_id,
        )
    )
    db.session.flush()


def _funcionario(role: Role, cpf: str = "52998224725") -> Funcionario:
    funcionario = Funcionario(nome="Operador IA", cpf=cpf, role_id=role.id, ativo=True)
    db.session.add(funcionario)
    db.session.flush()
    return funcionario


def _source(nome: str) -> ReservaSource:
    source = ReservaSource(name=nome, display_name=nome, is_active=True)
    db.session.add(source)
    db.session.flush()
    return source


def _category(source: ReservaSource, nome: str = "Day Use") -> ReservaCategory:
    category = ReservaCategory(source_id=source.id, name=nome)
    db.session.add(category)
    db.session.flush()
    return category


def _item(category: ReservaCategory, nome: str = "Inteira") -> ReservaItem:
    item = ReservaItem(
        category_id=category.id,
        name=nome,
        price=Decimal("120.00"),
        price_weekday=Decimal("100.00"),
        price_weekend=Decimal("140.00"),
        billing_type=BillingType.FIXED,
        requires_deposit=False,
        is_entry_ticket=True,
        visible_to_bot=True,
        bot_description="Ingresso adulto",
    )
    db.session.add(item)
    db.session.flush()
    return item


def _reserva(source: ReservaSource, nome: str) -> Reserva:
    reserva = Reserva(
        group_id=f"grupo-{source.id}-{nome}",
        version=1,
        source_id=source.id,
        customer_name=nome,
        customer_document="12345678901",
        origin=ReservaOrigin.BALCAO,
        status=ReservaStatus.PENDING,
        check_in_date=datetime(2026, 7, 1, tzinfo=timezone.utc),
        metadata_info={"telefone": "11999999999", "email": "cliente@example.com"},
        subtotal_amount=Decimal("120.00"),
        total_amount=Decimal("120.00"),
        payment_data={"method": "pix"},
    )
    db.session.add(reserva)
    db.session.flush()
    return reserva


def _actor(funcionario: Funcionario) -> ActorContext:
    db.session.commit()
    return ActorContext.from_funcionario_id(funcionario.id)


def test_reservas_tool_schemas_e_dispatch(db):
    role = _role("reservas_view", [("reservas", "view")])
    funcionario = _funcionario(role)
    actor = _actor(funcionario)

    schemas = AIToolsService.reservas_tool_schemas()
    dispatch = AIToolsService.reservas_dispatch(actor)

    assert {s["function"]["name"] for s in schemas} == {
        "buscar_reservas",
        "detalhar_reserva",
        "listar_itens_reserva",
    }
    assert set(dispatch) == {
        "buscar_reservas",
        "detalhar_reserva",
        "listar_itens_reserva",
    }


def test_buscar_reservas_filtra_por_venue_e_redige_campos(db):
    cachoeira = _source("Cachoeira")
    vinhedo = _source("Vinhedo")
    _reserva(cachoeira, "Cliente Cachoeira")
    _reserva(vinhedo, "Cliente Vinhedo")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "39053344705")
    actor = _actor(funcionario)

    result = AIToolsService.buscar_reservas(actor, per_page=99)

    assert result["status"] == "success"
    data = result["data"]
    assert data["total"] == 1
    assert data["per_page"] == 20
    reserva = data["reservas"][0]
    assert reserva["customer_name"] == "Cliente Cachoeira"
    assert "customer_document" not in reserva
    assert "total_amount" not in reserva
    assert "payment_data" not in reserva


def test_detalhar_reserva_bloqueia_venue_fora_do_escopo(db):
    cachoeira = _source("Cachoeira")
    vinhedo = _source("Vinhedo")
    _reserva(cachoeira, "Cliente Cachoeira")
    bloqueada = _reserva(vinhedo, "Cliente Vinhedo")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "11144477735")
    actor = _actor(funcionario)

    result = AIToolsService.detalhar_reserva(actor, reserva_id=bloqueada.id)

    assert result == {
        "status": "error",
        "message": "Operador sem permissão para ver esta reserva.",
    }


def test_listar_itens_reserva_respeita_escopo_e_permissao_financeira(db):
    cachoeira = _source("Cachoeira")
    vinhedo = _source("Vinhedo")
    item_cachoeira = _item(_category(cachoeira), "Inteira Cachoeira")
    _item(_category(vinhedo), "Inteira Vinhedo")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "64110585900")
    actor = _actor(funcionario)

    result = AIToolsService.listar_itens_reserva(actor)

    assert result["status"] == "success"
    items = result["data"]["items"]
    assert [item["id"] for item in items] == [item_cachoeira.id]
    assert "base_price" not in items[0]
    assert result["data"]["sources"] == [
        {
            "id": cachoeira.id,
            "name": "Cachoeira",
            "categories": [{"id": item_cachoeira.category_id, "name": "Day Use"}],
        }
    ]


def test_listar_itens_reserva_exibe_precos_com_permissao_financeira(db):
    cachoeira = _source("Cachoeira")
    item = _item(_category(cachoeira), "Inteira Cachoeira")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    _scoped(role, "view_financial", cachoeira.id)
    funcionario = _funcionario(role, "07699220030")
    actor = _actor(funcionario)

    result = AIToolsService.listar_itens_reserva(actor, source_id=cachoeira.id)

    item_data = result["data"]["items"][0]
    assert item_data["id"] == item.id
    assert item_data["base_price"] == "120.00"
    assert item_data["price_weekday"] == "100.00"
    assert item_data["price_weekend"] == "140.00"
