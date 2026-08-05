# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes das tools internas de IA."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from app.core.access_policy import ActorContext
from app.core.models import Area
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.reservas import (
    BillingType,
    Reserva,
    ReservaCategory,
    ReservaItem,
    ReservaItemLink,
    ReservaOrigin,
    ReservaSource,
    ReservaStatus,
)
from app.models.role import Role, RolePermission
from app.services.ai_tools_service import AIToolsService
from app.services.ponto_service import PontoService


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


def _area(nome: str) -> Area:
    area = Area(name=nome, slug=nome.lower(), description=nome, is_active=True)
    db.session.add(area)
    db.session.flush()
    return area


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


def _regra(source: ReservaSource, categoria: str, texto: str):
    """Cria uma linha de Bot Intelligence (regra de negócio) para a venue."""
    from app.models.bot_intelligence import BotIntelligence

    regra = BotIntelligence(
        source_id=source.id, category=categoria, business_rules_text=texto
    )
    db.session.add(regra)
    db.session.flush()
    return regra


def _item_link(reserva: Reserva, item: ReservaItem, quantity: int = 1) -> ReservaItemLink:
    link = ReservaItemLink(
        reserva_id=reserva.id,
        item_id=item.id,
        quantity=quantity,
        locked_price=item.price,
    )
    db.session.add(link)
    db.session.flush()
    return link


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
        "consultar_disponibilidade",
        "cotar_reserva",
        "consultar_regras_negocio",
    }
    assert set(dispatch) == {
        "buscar_reservas",
        "detalhar_reserva",
        "listar_itens_reserva",
        "consultar_disponibilidade",
        "cotar_reserva",
        "consultar_regras_negocio",
    }


def test_all_tool_schemas_e_dispatch_incluem_rh(db):
    role = _role("super", [("funcionarios", "view"), ("folha_ponto", "view")])
    funcionario = _funcionario(role)
    actor = _actor(funcionario)

    schemas = AIToolsService.all_tool_schemas()
    dispatch = AIToolsService.all_dispatch(actor)

    names = {s["function"]["name"] for s in schemas}
    assert {"listar_funcionarios_ativos", "saldo_banco_horas", "folha_ponto_resumo"}.issubset(names)
    assert {"listar_funcionarios_ativos", "saldo_banco_horas", "folha_ponto_resumo"}.issubset(dispatch)


def test_listar_funcionarios_ativos_redige_dados_pessoais_e_traz_trace(db):
    area = _area("Recepcao")
    role = _role("rh_view", [("funcionarios", "view")])
    operador = _funcionario(role, "11144477735")
    funcionario = Funcionario(
        nome="Ana Operacao",
        cpf="39053344705",
        email="ana@example.com",
        telefone="11999999999",
        cargo="Recepcionista",
        area_id=area.id,
        ativo=True,
    )
    db.session.add(funcionario)
    db.session.flush()
    actor = _actor(operador)

    result = AIToolsService.listar_funcionarios_ativos(actor, q="Ana", limit=99)

    assert result["status"] == "success"
    assert result["data"]["limit"] == 20
    item = result["data"]["funcionarios"][0]
    assert item == {
        "id": funcionario.id,
        "nome": "Ana Operacao",
        "cargo": "Recepcionista",
        "area_id": area.id,
        "area": "Recepcao",
        "ativo": True,
    }
    assert "cpf" not in item
    assert "email" not in item
    assert "telefone" not in item
    assert result["trace"]["redactions"] == [
        "cpf",
        "email",
        "telefone",
        "senha",
        "token_qr",
        "documentos_trabalhistas",
    ]
    assert result["trace"]["returned_count"] == 1


def test_saldo_banco_horas_respeita_permissao_e_retorna_saldo(db):
    role_sem = _role("sem_rh")
    operador_sem = _funcionario(role_sem, "49172240769")
    bloqueado = AIToolsService.saldo_banco_horas(_actor(operador_sem), q="Ana")
    assert bloqueado["status"] == "error"
    assert bloqueado["trace"]["permission_blocks"] == ["funcionarios.view"]

    role = _role("rh_view_saldo", [("funcionarios", "view")])
    operador = _funcionario(role, "60727752001")
    funcionario = Funcionario(
        nome="Bruno Banco",
        cpf="97468383000",
        ativo=True,
        banco_horas_acumulado=95,
    )
    db.session.add(funcionario)
    db.session.flush()
    actor = _actor(operador)

    result = AIToolsService.saldo_banco_horas(actor, funcionario_id=funcionario.id)

    assert result["status"] == "success"
    assert result["data"]["funcionario"]["nome"] == "Bruno Banco"
    assert result["data"]["saldo_minutos"] == 95
    assert result["data"]["saldo_formatado"] == "1h 35min"


def test_folha_ponto_resumo_respeita_permissao_e_resume_mes(db):
    role = _role("folha_view", [("folha_ponto", "view")])
    operador = _funcionario(role, "09621288714")
    funcionario = Funcionario(
        nome="Carla Ponto",
        cpf="64110585900",
        ativo=True,
        minutos_esperados_dia=480,
        minutos_almoco=60,
    )
    db.session.add(funcionario)
    db.session.flush()
    PontoService.registrar_batida(
        funcionario_id=funcionario.id,
        punch_time=datetime(2026, 1, 15, 11, 0, tzinfo=timezone.utc),
        ator_id=operador.id,
    )
    PontoService.registrar_batida(
        funcionario_id=funcionario.id,
        punch_time=datetime(2026, 1, 15, 20, 0, tzinfo=timezone.utc),
        ator_id=operador.id,
    )
    actor = _actor(operador)

    result = AIToolsService.folha_ponto_resumo(
        actor,
        funcionario_id=funcionario.id,
        mes=1,
        ano=2026,
    )

    assert result["status"] == "success"
    assert result["data"]["funcionario"]["nome"] == "Carla Ponto"
    assert result["data"]["periodo"] == {"mes": 1, "ano": 2026}
    assert result["data"]["dias_com_revisao"] == 0
    assert result["data"]["linhas"][0]["batidas"]["clock_in"] == "08:00"
    assert result["data"]["linhas"][0]["batidas"]["lunch_start"] == "17:00"
    assert result["trace"]["returned_count"] == 1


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
    assert result["trace"]["filters"]["q"] is None
    assert result["trace"]["limit"] == 20
    assert result["trace"]["returned_count"] == 1
    assert result["trace"]["total_count"] == 1
    assert result["trace"]["redactions"] == ["contact", "financial", "payments"]


def test_buscar_reservas_filtra_por_periodo_de_checkin(db):
    cachoeira = _source("Cachoeira")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "39053344705")
    reserva_julho = _reserva(cachoeira, "Cliente Julho")
    reserva_junho = _reserva(cachoeira, "Cliente Junho")
    reserva_junho.check_in_date = datetime(2026, 6, 15, tzinfo=timezone.utc)
    db.session.flush()
    actor = _actor(funcionario)

    result = AIToolsService.buscar_reservas(
        actor, check_in_de="2026-07-01", check_in_ate="2026-07-31", per_page=20
    )

    assert result["status"] == "success"
    nomes = {r["customer_name"] for r in result["data"]["reservas"]}
    assert nomes == {"Cliente Julho"}
    assert result["trace"]["filters"]["check_in_de"] == "2026-07-01"
    assert result["trace"]["filters"]["check_in_ate"] == "2026-07-31"


def test_buscar_reservas_filtra_por_item_nome_e_traz_item_names_sem_preco(db):
    cachoeira = _source("Cachoeira")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "39053344705")
    categoria = _category(cachoeira)
    item_meia = _item(categoria, "Meia")
    item_inteira = _item(categoria, "Inteira")
    reserva_meia = _reserva(cachoeira, "Cliente Meia")
    _item_link(reserva_meia, item_meia)
    reserva_inteira = _reserva(cachoeira, "Cliente Inteira")
    _item_link(reserva_inteira, item_inteira)
    actor = _actor(funcionario)

    result = AIToolsService.buscar_reservas(actor, item_nome="Meia", per_page=20)

    assert result["status"] == "success"
    reservas = result["data"]["reservas"]
    assert len(reservas) == 1
    assert reservas[0]["customer_name"] == "Cliente Meia"
    assert reservas[0]["item_names"] == ["Meia"]
    assert "unit_price" not in reservas[0]
    assert "items" not in reservas[0]


def test_buscar_reservas_data_invalida_retorna_erro(db):
    role = _role("operador_cachoeira", [("reservas", "view")])
    funcionario = _funcionario(role, "39053344705")
    actor = _actor(funcionario)

    result = AIToolsService.buscar_reservas(actor, check_in_de="não-é-data")

    assert result["status"] == "error"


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

    assert result["status"] == "error"
    assert result["message"] == "Operador sem permissão para ver esta reserva."
    assert result["trace"]["permission_blocks"] == ["reservas.view"]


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
    assert result["trace"]["returned_count"] == 1
    assert result["trace"]["source_count"] == 1
    assert result["trace"]["redactions"] == ["price"]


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


def test_consultar_disponibilidade_respeita_escopo_de_venue(db):
    cachoeira = _source("Cachoeira")
    vinhedo = _source("Vinhedo")
    categoria_cachoeira = _category(cachoeira)
    categoria_vinhedo = _category(vinhedo)
    item = _item(categoria_cachoeira, "Inteira Cachoeira")
    _item(categoria_vinhedo, "Inteira Vinhedo")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "49172240769")
    actor = _actor(funcionario)

    permitido = AIToolsService.consultar_disponibilidade(
        actor,
        category_id=categoria_cachoeira.id,
        check_in="2026-07-01",
        check_out="2026-07-02",
    )
    bloqueado = AIToolsService.consultar_disponibilidade(
        actor,
        category_id=categoria_vinhedo.id,
        check_in="2026-07-01",
        check_out="2026-07-02",
    )

    assert permitido["status"] == "success"
    assert permitido["data"]["items"][0]["item_id"] == item.id
    assert "price_on_date" not in permitido["data"]["items"][0]
    assert bloqueado["status"] == "error"
    assert bloqueado["message"] == "Operador sem permissão para consultar esta venue."
    assert bloqueado["trace"]["permission_blocks"] == ["reservas.view"]


def test_cotar_reserva_bloqueia_operador_sem_permissao_financeira(db):
    cachoeira = _source("Cachoeira")
    item = _item(_category(cachoeira), "Inteira Cachoeira")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    funcionario = _funcionario(role, "60727752001")
    actor = _actor(funcionario)

    result = AIToolsService.cotar_reserva(
        actor,
        source_id=cachoeira.id,
        check_in_date="2026-07-01",
        items=[{"item_id": item.id, "quantity": 2}],
    )

    assert result["status"] == "error"
    assert result["message"] == "Operador sem permissão para ver valores desta venue."
    assert result["trace"]["permission_blocks"] == ["reservas.view_financial"]


def test_cotar_reserva_calcula_pricing_com_permissao_financeira(db):
    cachoeira = _source("Cachoeira")
    categoria = _category(cachoeira)
    item = _item(categoria, "Inteira Cachoeira")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    _scoped(role, "view_financial", cachoeira.id)
    funcionario = _funcionario(role, "97468383000")
    actor = _actor(funcionario)

    result = AIToolsService.cotar_reserva(
        actor,
        check_in_date="2026-07-01",
        check_out_date="2026-07-02",
        items=[{"item_id": item.id, "quantity": 2}],
    )

    assert result["status"] == "success"
    data = result["data"]
    assert data["source"] == {"id": cachoeira.id, "name": "Cachoeira"}
    assert data["category"] == {"id": categoria.id, "name": "Day Use"}
    assert data["check_in_date"] == "2026-07-01"
    assert data["check_out_date"] == "2026-07-02"
    assert data["pricing"]["subtotal"] == 200.0
    assert data["pricing"]["total"] == 200.0
    assert data["pricing"]["items_breakdown"][0]["item_id"] == item.id
    assert result["trace"]["filters"]["items_count"] == 1
    assert result["trace"]["returned_count"] == 1


# ---------------------------------------------------------------------------
# 1.3 — Escopo por área (D17) e novas tools de RH (folgas / escala do dia)
# ---------------------------------------------------------------------------

def _funcionario_em_area(area, nome="Colega", cpf="79798179000", role=None):
    f = Funcionario(nome=nome, cpf=cpf, ativo=True, area_id=area.id, role_id=role.id if role else None)
    db.session.add(f)
    db.session.flush()
    return f


def test_escopo_area_restringe_listagem_de_funcionarios(db):
    area_a = _area("Cozinha")
    area_b = _area("Bar")
    role_supervisor = _role("supervisor_area", [("funcionarios", "view")])
    supervisor = _funcionario(role_supervisor, "35837838045")
    supervisor.area_id = area_a.id
    db.session.flush()

    de_a = _funcionario_em_area(area_a, "Fulano A", "60415494050")
    _funcionario_em_area(area_b, "Fulano B", "20015678090")
    actor = _actor(supervisor)

    result = AIToolsService.listar_funcionarios_ativos(actor)

    nomes = {f["nome"] for f in result["data"]["funcionarios"]}
    assert "Fulano A" in nomes
    assert "Fulano B" not in nomes
    assert result["trace"]["escopo_area_id"] == area_a.id


def test_view_all_ignora_escopo_de_area(db):
    area_a = _area("Cozinha")
    area_b = _area("Bar")
    role_gestor = _role("gestor_rh", [("funcionarios", "view"), ("funcionarios", "view_all")])
    gestor = _funcionario(role_gestor, "16899023003")
    gestor.area_id = area_a.id
    db.session.flush()

    _funcionario_em_area(area_a, "Fulano A", "60415494050")
    _funcionario_em_area(area_b, "Fulano B", "20015678090")
    actor = _actor(gestor)

    result = AIToolsService.listar_funcionarios_ativos(actor)

    nomes = {f["nome"] for f in result["data"]["funcionarios"]}
    assert {"Fulano A", "Fulano B"}.issubset(nomes)
    assert result["trace"]["escopo_area_id"] is None


def test_saldo_banco_horas_fora_do_escopo_responde_nao_encontrado(db):
    area_a = _area("Cozinha")
    area_b = _area("Bar")
    role_supervisor = _role("supervisor_saldo", [("funcionarios", "view")])
    supervisor = _funcionario(role_supervisor, "35837838045")
    supervisor.area_id = area_a.id
    db.session.flush()

    de_fora = _funcionario_em_area(area_b, "Fulano Fora", "20015678090")
    actor = _actor(supervisor)

    result = AIToolsService.saldo_banco_horas(actor, funcionario_id=de_fora.id)

    assert result["status"] == "error"
    assert "não encontrado" in result["message"].lower()


def test_funcionarios_de_folga_respeita_permissao_e_escopo(db):
    from app.models.avisos import AusenciaJustificada, TipoAusencia

    role_sem = _role("sem_rh_folga")
    operador_sem = _funcionario(role_sem, "49172240769")
    bloqueado = AIToolsService.funcionarios_de_folga(_actor(operador_sem))
    assert bloqueado["status"] == "error"
    assert bloqueado["trace"]["permission_blocks"] == ["funcionarios.view"]

    area_a = _area("Cozinha")
    area_b = _area("Bar")
    role = _role("rh_folga_view", [("funcionarios", "view")])
    supervisor = _funcionario(role, "35837838045")
    supervisor.area_id = area_a.id
    db.session.flush()

    de_a = _funcionario_em_area(area_a, "Fulano A", "60415494050")
    _funcionario_em_area(area_b, "Fulano B", "20015678090")
    dia = date(2026, 7, 6)
    db.session.add(AusenciaJustificada(
        funcionario_id=de_a.id, data=dia, tipo=TipoAusencia.FOLGA, aprovado=True,
    ))
    db.session.flush()

    actor = _actor(supervisor)
    result = AIToolsService.funcionarios_de_folga(actor, data="2026-07-06")

    assert result["status"] == "success"
    assert result["data"]["total"] == 1
    assert result["data"]["folgas"][0]["funcionario"]["nome"] == "Fulano A"


def test_escala_do_dia_respeita_permissao_e_filtra_area(db):
    from app.models.escala import EscalaEntrada

    role_sem = _role("sem_rh_escala")
    operador_sem = _funcionario(role_sem, "49172240769")
    bloqueado = AIToolsService.escala_do_dia(_actor(operador_sem))
    assert bloqueado["status"] == "error"

    area_a = _area("Cozinha")
    area_b = _area("Bar")
    role = _role("rh_escala_view", [("funcionarios", "view")])
    gestor = _funcionario(role, "35837838045")
    db.session.flush()

    de_a = _funcionario_em_area(area_a, "Fulano A", "60415494050")
    de_b = _funcionario_em_area(area_b, "Fulano B", "20015678090")
    dia = date(2030, 1, 15)
    db.session.add(EscalaEntrada(funcionario_id=de_a.id, data=dia, tipo="NORMAL", labels=[]))
    db.session.add(EscalaEntrada(funcionario_id=de_b.id, data=dia, tipo="NORMAL", labels=[]))
    db.session.flush()

    actor = _actor(gestor)
    result = AIToolsService.escala_do_dia(actor, data="2030-01-15", area_id=area_a.id)

    assert result["status"] == "success"
    assert result["data"]["total"] == 1
    assert result["data"]["escalados"][0]["funcionario"]["nome"] == "Fulano A"
    assert result["data"]["escalados"][0]["status"] == "pendente"


# ---------------------------------------------------------------------------
# consultar_regras_negocio — recuperação por chave, não semântica
# ---------------------------------------------------------------------------

def test_consultar_regras_negocio_sem_categoria_lista_categorias(db):
    cachoeira = _source("Cachoeira")
    _regra(cachoeira, "reservas", "Check-in a partir das 9h.")
    _regra(cachoeira, "churrasqueira", "Churrasqueira acompanha 2 mesas.")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor)

    assert result["status"] == "success"
    assert result["data"]["categorias"] == ["churrasqueira", "reservas"]
    assert result["data"]["regras"] == []


def test_consultar_regras_negocio_retorna_texto_da_categoria(db):
    cachoeira = _source("Cachoeira")
    _regra(cachoeira, "reservas", "Check-in a partir das 9h.")
    _regra(cachoeira, "churrasqueira", "Churrasqueira acompanha 2 mesas.")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor, categoria="reservas")

    assert result["status"] == "success"
    regras = result["data"]["regras"]
    assert len(regras) == 1
    assert regras[0]["categoria"] == "reservas"
    assert regras[0]["texto"] == "Check-in a partir das 9h."
    assert regras[0]["source_name"] == "Cachoeira"
    assert result["trace"]["returned_count"] == 1


def test_consultar_regras_negocio_categoria_e_case_insensitive(db):
    cachoeira = _source("Cachoeira")
    _regra(cachoeira, "reservas", "Check-in a partir das 9h.")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor, categoria="RESERVAS")

    assert result["status"] == "success"
    assert result["data"]["regras"][0]["categoria"] == "reservas"


def test_consultar_regras_negocio_categoria_inexistente_sugere_disponiveis(db):
    cachoeira = _source("Cachoeira")
    _regra(cachoeira, "reservas", "Check-in a partir das 9h.")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor, categoria="inexistente")

    assert result["status"] == "error"
    assert result["trace"]["categorias_disponiveis"] == ["reservas"]


def test_consultar_regras_negocio_respeita_escopo_de_venue(db):
    cachoeira = _source("Cachoeira")
    vinhedo = _source("Vinhedo")
    _regra(cachoeira, "reservas", "Regra da Cachoeira.")
    _regra(vinhedo, "reservas", "Regra do Vinhedo.")
    role = _role("operador_cachoeira")
    _scoped(role, "view", cachoeira.id)
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor, categoria="reservas")

    regras = result["data"]["regras"]
    assert len(regras) == 1
    assert regras[0]["texto"] == "Regra da Cachoeira."


def test_consultar_regras_negocio_sem_acesso_a_venue_nenhuma_retorna_vazio(db):
    cachoeira = _source("Cachoeira")
    _regra(cachoeira, "reservas", "Regra da Cachoeira.")
    role = _role("sem_reservas")
    actor = _actor(_funcionario(role, "39053344705"))

    result = AIToolsService.consultar_regras_negocio(actor, categoria="reservas")

    assert result["status"] == "success"
    assert result["data"]["regras"] == []
    assert result["trace"]["permission_blocks"] == ["reservas.view"]


def test_consultar_regras_negocio_esta_no_schema_e_no_dispatch(db):
    role = _role("reservas_view_regras", [("reservas", "view")])
    actor = _actor(_funcionario(role, "39053344705"))

    nomes = {s["function"]["name"] for s in AIToolsService.reservas_tool_schemas()}
    assert "consultar_regras_negocio" in nomes
    assert "consultar_regras_negocio" in AIToolsService.reservas_dispatch(actor)
