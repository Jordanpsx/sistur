# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Testes para o MovimentacaoCaixaService (sangria/suprimento do PDV).

Cobertura mínima por método de mutação (skills/test-service.md):
happy path, AuditLog criado, input inválido, entidade não encontrada,
mais os invariantes específicos: separação sangria/suprimento por tipo,
centro_de_custo_id obrigatório em PAGAMENTO_DESPESA, conta_destino_id
obrigatório em TRANSFERENCIA_INTERNA, exigência de autorizado_por_id acima
do limite, turno precisa estar OPEN para registrar movimentação, e a
integração de calcular_saldo_esperado_gaveta com PdvService._esperados_fechamento.
"""

from decimal import Decimal

import pytest

from app.core.models import Area, AuditAction, AuditLog
from app.models.funcionario import Funcionario
from app.models.pdv import PdvMovimentacaoCaixa, TipoMovimentacaoCaixa
from app.models.reservas import (
    ReservaCategory,
    ReservaItem,
    ReservaSource,
)
from app.services.movimentacao_caixa_service import (
    LIMITE_EXIGE_AUTORIZACAO,
    MovimentacaoCaixaService,
)
from app.services.pdv_service import PdvService


@pytest.fixture
def catalogo_pdv(db):
    """Venue mínimo com um item FIXED em dinheiro (Lenha)."""
    source = ReservaSource(name="Cachoeira")
    cat_loja = ReservaCategory(name="Loja", source=source)
    lenha = ReservaItem(
        name="Lenha (fardo)",
        billing_type="FIXED",
        price=30.00,
        requires_deposit=False,
        category=cat_loja,
    )
    db.session.add_all([source, cat_loja, lenha])
    db.session.commit()
    return {"source": source, "lenha": lenha}


@pytest.fixture
def turno(db, catalogo_pdv):
    """Turno de caixa aberto, fundo de troco R$ 100."""
    return PdvService.abrir_turno(
        source_id=catalogo_pdv["source"].id,
        operador_id=1,
        opening_float_amount=100.0,
        ator_id=1,
    )


@pytest.fixture
def operador(db):
    """Funcionário que executa a movimentação de caixa."""
    f = Funcionario(nome="Operador Caixa", cpf="52998224725", ativo=True)
    db.session.add(f)
    db.session.commit()
    return f


@pytest.fixture
def gerente(db):
    """Funcionário que autoriza movimentações acima do limite."""
    f = Funcionario(nome="Gerente Financeiro", cpf="11144477735", ativo=True)
    db.session.add(f)
    db.session.commit()
    return f


@pytest.fixture
def area_administrativo(db):
    """Centro de custo para despesas administrativas."""
    area = Area(name="Administrativo", slug="administrativo")
    db.session.add(area)
    db.session.commit()
    return area


def _venda_cash(catalogo_pdv, turno, valor=30.0, quantity=1):
    """Registra uma venda CASH para alimentar as vendas do turno."""
    import uuid

    PdvService.registrar_venda(
        client_sale_uuid=str(uuid.uuid4()),
        shift_id=turno.id,
        source_name="Cachoeira",
        category_name="Loja",
        items=[{"item_id": catalogo_pdv["lenha"].id, "quantity": quantity}],
        payment_method="CASH",
        customer_name="Cliente Teste",
        amount_tendered=valor,
        ator_id=1,
    )


class TestRegistrarSangria:
    def test_happy_path_recolhimento_cofre(self, db, turno, operador):
        mov = MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
            valor=Decimal("50.00"),
            funcionario_id=operador.id,
            descricao="Recolhimento para o cofre da administração",
            ator_id=operador.id,
        )
        assert mov.id is not None
        assert mov.tipo_movimentacao == TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE
        assert mov.valor == Decimal("50.00")
        assert mov.centro_de_custo_id is None
        assert mov.conta_destino_id is None

    def test_happy_path_pagamento_despesa(self, db, turno, operador, area_administrativo):
        mov = MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.PAGAMENTO_DESPESA,
            valor=Decimal("40.00"),
            funcionario_id=operador.id,
            descricao="Pagamento de frete de fornecedor",
            centro_de_custo_id=area_administrativo.id,
            ator_id=operador.id,
        )
        assert mov.centro_de_custo_id == area_administrativo.id

    def test_happy_path_transferencia_interna(self, db, turno, operador):
        outro_turno = PdvService.abrir_turno(
            source_id=turno.source_id, operador_id=2, ator_id=2
        )
        mov = MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.TRANSFERENCIA_INTERNA,
            valor=Decimal("20.00"),
            funcionario_id=operador.id,
            descricao="Transferência para caixa da Portaria",
            conta_destino_id=outro_turno.id,
            ator_id=operador.id,
        )
        assert mov.conta_destino_id == outro_turno.id

    def test_audit_log_created(self, db, turno, operador):
        mov = MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
            valor=Decimal("50.00"),
            funcionario_id=operador.id,
            descricao="Recolhimento",
            ator_id=operador.id,
        )
        count = db.session.query(AuditLog).filter_by(
            action=AuditAction.create,
            module="pdv_movimentacao_caixa",
            entity_id=mov.id,
        ).count()
        assert count == 1

    def test_suprimento_rejeitado(self, db, turno, operador):
        with pytest.raises(ValueError, match="registrar_suprimento"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.SUPRIMENTO,
                valor=Decimal("50.00"),
                funcionario_id=operador.id,
                descricao="Não deveria funcionar",
                ator_id=operador.id,
            )

    def test_pagamento_despesa_exige_centro_de_custo(self, db, turno, operador):
        with pytest.raises(ValueError, match="centro_de_custo_id"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.PAGAMENTO_DESPESA,
                valor=Decimal("40.00"),
                funcionario_id=operador.id,
                descricao="Sem centro de custo",
                ator_id=operador.id,
            )

    def test_transferencia_interna_exige_conta_destino(self, db, turno, operador):
        with pytest.raises(ValueError, match="conta_destino_id"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.TRANSFERENCIA_INTERNA,
                valor=Decimal("20.00"),
                funcionario_id=operador.id,
                descricao="Sem conta destino",
                ator_id=operador.id,
            )

    def test_valor_invalido(self, db, turno, operador):
        with pytest.raises(ValueError, match="positivo"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
                valor=Decimal("0.00"),
                funcionario_id=operador.id,
                descricao="Valor zero",
                ator_id=operador.id,
            )

    def test_turno_fechado(self, db, catalogo_pdv, turno, operador):
        PdvService.fechar_turno(
            shift_id=turno.id,
            closing_counted_amount=100.0,
            closing_counted_pix=0.0,
            ator_id=1,
        )
        with pytest.raises(ValueError, match="fechado"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
                valor=Decimal("50.00"),
                funcionario_id=operador.id,
                descricao="Turno já fechado",
                ator_id=operador.id,
            )

    def test_turno_nao_encontrado(self, db, operador):
        with pytest.raises(ValueError, match="não encontrado"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=9999,
                tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
                valor=Decimal("50.00"),
                funcionario_id=operador.id,
                descricao="Turno inexistente",
                ator_id=operador.id,
            )

    def test_funcionario_nao_encontrado(self, db, turno):
        with pytest.raises(ValueError, match="não encontrado"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
                valor=Decimal("50.00"),
                funcionario_id=9999,
                descricao="Funcionário inexistente",
            )

    def test_valor_alto_exige_autorizacao(self, db, turno, operador):
        with pytest.raises(ValueError, match="autorizado_por_id"):
            MovimentacaoCaixaService.registrar_sangria(
                caixa_turno_id=turno.id,
                tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
                valor=LIMITE_EXIGE_AUTORIZACAO,
                funcionario_id=operador.id,
                descricao="Valor alto sem autorização",
                ator_id=operador.id,
            )

    def test_valor_alto_com_autorizacao_funciona(self, db, turno, operador, gerente):
        mov = MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
            valor=LIMITE_EXIGE_AUTORIZACAO,
            funcionario_id=operador.id,
            descricao="Valor alto com autorização",
            autorizado_por_id=gerente.id,
            ator_id=operador.id,
        )
        assert mov.autorizado_por_id == gerente.id


class TestRegistrarSuprimento:
    def test_happy_path(self, db, turno, operador):
        mov = MovimentacaoCaixaService.registrar_suprimento(
            caixa_turno_id=turno.id,
            valor=Decimal("30.00"),
            funcionario_id=operador.id,
            descricao="Reforço de troco",
            ator_id=operador.id,
        )
        assert mov.tipo_movimentacao == TipoMovimentacaoCaixa.SUPRIMENTO
        assert mov.valor == Decimal("30.00")

    def test_audit_log_created(self, db, turno, operador):
        mov = MovimentacaoCaixaService.registrar_suprimento(
            caixa_turno_id=turno.id,
            valor=Decimal("30.00"),
            funcionario_id=operador.id,
            descricao="Reforço de troco",
            ator_id=operador.id,
        )
        count = db.session.query(AuditLog).filter_by(
            action=AuditAction.create,
            module="pdv_movimentacao_caixa",
            entity_id=mov.id,
        ).count()
        assert count == 1

    def test_turno_fechado(self, db, turno, operador):
        PdvService.fechar_turno(
            shift_id=turno.id,
            closing_counted_amount=100.0,
            closing_counted_pix=0.0,
            ator_id=1,
        )
        with pytest.raises(ValueError, match="fechado"):
            MovimentacaoCaixaService.registrar_suprimento(
                caixa_turno_id=turno.id,
                valor=Decimal("30.00"),
                funcionario_id=operador.id,
                descricao="Turno já fechado",
                ator_id=operador.id,
            )


class TestCalcularSaldoEsperadoGaveta:
    def test_apenas_fundo_sem_movimentacoes(self, db, turno):
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("100.00")

    def test_fundo_mais_vendas_cash(self, db, catalogo_pdv, turno):
        _venda_cash(catalogo_pdv, turno, valor=30.0, quantity=1)
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("130.00")

    def test_sangria_subtrai_do_saldo(self, db, turno, operador):
        MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
            valor=Decimal("40.00"),
            funcionario_id=operador.id,
            descricao="Recolhimento",
            ator_id=operador.id,
        )
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("60.00")

    def test_suprimento_soma_ao_saldo(self, db, turno, operador):
        MovimentacaoCaixaService.registrar_suprimento(
            caixa_turno_id=turno.id,
            valor=Decimal("25.00"),
            funcionario_id=operador.id,
            descricao="Reforço",
            ator_id=operador.id,
        )
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("125.00")

    def test_combinacao_completa(self, db, catalogo_pdv, turno, operador, area_administrativo):
        _venda_cash(catalogo_pdv, turno, valor=30.0, quantity=1)  # +30 -> 130
        MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.PAGAMENTO_DESPESA,
            valor=Decimal("50.00"),
            funcionario_id=operador.id,
            descricao="Despesa administrativa",
            centro_de_custo_id=area_administrativo.id,
            ator_id=operador.id,
        )  # -50 -> 80
        MovimentacaoCaixaService.registrar_suprimento(
            caixa_turno_id=turno.id,
            valor=Decimal("15.00"),
            funcionario_id=operador.id,
            descricao="Reforço",
            ator_id=operador.id,
        )  # +15 -> 95
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("95.00")

    def test_funciona_com_turno_fechado(self, db, turno, operador):
        MovimentacaoCaixaService.registrar_sangria(
            caixa_turno_id=turno.id,
            tipo_movimentacao=TipoMovimentacaoCaixa.RECOLHIMENTO_COFRE,
            valor=Decimal("20.00"),
            funcionario_id=operador.id,
            descricao="Recolhimento antes de fechar",
            ator_id=operador.id,
        )
        PdvService.fechar_turno(
            shift_id=turno.id,
            closing_counted_amount=100.0,
            closing_counted_pix=0.0,
            ator_id=1,
        )
        saldo = MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(turno.id)
        assert saldo == Decimal("80.00")

    def test_turno_nao_encontrado(self, db):
        with pytest.raises(ValueError, match="não encontrado"):
            MovimentacaoCaixaService.calcular_saldo_esperado_gaveta(9999)
