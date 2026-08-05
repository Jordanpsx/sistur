# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do IAConfigService — preço por modelo, política por função e teto diário."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.audit import AuditAction, AuditLog
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_config import IAModelPrice, IARoleConfig
from app.models.ia_usage_log import IAUsageLog
from app.models.role import Role
from app.services.ia_config_service import IAConfigService, LimiteDiarioExcedidoError


def _role(nome: str = "operador") -> Role:
    role = Role(nome=nome, ativo=True)
    db.session.add(role)
    db.session.flush()
    return role


def _funcionario(role: Role, cpf: str = "52998224725") -> Funcionario:
    f = Funcionario(nome="Operador IA", cpf=cpf, role_id=role.id, ativo=True)
    db.session.add(f)
    db.session.flush()
    return f


def _log(ator_id: int, custo: str | None, *, created_at: datetime | None = None) -> IAUsageLog:
    log = IAUsageLog(
        operacao="tool_call",
        modulo="assistente",
        ator_id=ator_id,
        modelo="gpt-4o-mini",
        prompt_tokens=100,
        completion_tokens=20,
        total_tokens=120,
        latencia_ms=500,
        custo_estimado=Decimal(custo) if custo is not None else None,
        sucesso=True,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.session.add(log)
    db.session.flush()
    return log


# ---------------------------------------------------------------------------
# Tabela de preço
# ---------------------------------------------------------------------------

def test_definir_preco_cria_e_audita(db):
    preco = IAConfigService.definir_preco(
        modelo="gpt-4o-mini",
        preco_input_por_milhao="0.85",
        preco_output_por_milhao="3.40",
        ator_id=None,
    )

    assert preco.id is not None
    assert Decimal(preco.preco_input_por_milhao) == Decimal("0.85")
    assert preco.ativo is True

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.create, module="ia_config", entity_id=preco.id,
    ).count()
    assert count == 1


def test_definir_preco_faz_upsert_e_audita_update(db):
    primeiro = IAConfigService.definir_preco(
        modelo="gpt-4o", preco_input_por_milhao="10", preco_output_por_milhao="30", ator_id=None,
    )
    segundo = IAConfigService.definir_preco(
        modelo="gpt-4o", preco_input_por_milhao="12", preco_output_por_milhao="36", ator_id=None,
    )

    assert segundo.id == primeiro.id
    assert Decimal(segundo.preco_input_por_milhao) == Decimal("12")
    assert db.session.query(IAModelPrice).count() == 1

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.update, module="ia_config", entity_id=primeiro.id,
    ).count()
    assert count == 1


def test_definir_preco_aceita_virgula_decimal(db):
    preco = IAConfigService.definir_preco(
        modelo="gpt-4o-mini", preco_input_por_milhao="0,85",
        preco_output_por_milhao="3,40", ator_id=None,
    )
    assert Decimal(preco.preco_input_por_milhao) == Decimal("0.85")


def test_definir_preco_negativo_levanta_valueerror(db):
    with pytest.raises(ValueError, match="negativo"):
        IAConfigService.definir_preco(
            modelo="x", preco_input_por_milhao="-1", preco_output_por_milhao="1", ator_id=None,
        )


def test_definir_preco_nao_numerico_levanta_valueerror(db):
    with pytest.raises(ValueError, match="número"):
        IAConfigService.definir_preco(
            modelo="x", preco_input_por_milhao="abc", preco_output_por_milhao="1", ator_id=None,
        )


def test_definir_preco_modelo_vazio_levanta_valueerror(db):
    with pytest.raises(ValueError):
        IAConfigService.definir_preco(
            modelo="", preco_input_por_milhao="1", preco_output_por_milhao="1", ator_id=None,
        )


def test_remover_preco_e_idempotente(db):
    IAConfigService.definir_preco(
        modelo="gpt-4o-mini", preco_input_por_milhao="1", preco_output_por_milhao="1", ator_id=None,
    )
    IAConfigService.remover_preco(modelo="gpt-4o-mini", ator_id=None)
    assert db.session.query(IAModelPrice).count() == 0

    # Segunda chamada não explode.
    IAConfigService.remover_preco(modelo="gpt-4o-mini", ator_id=None)


# ---------------------------------------------------------------------------
# Cálculo de custo
# ---------------------------------------------------------------------------

def test_custo_estimado_usa_preco_de_entrada_e_saida(db):
    IAConfigService.definir_preco(
        modelo="gpt-4o-mini", preco_input_por_milhao="1.00",
        preco_output_por_milhao="4.00", ator_id=None,
    )

    # 500k tokens de entrada = metade de 1.00 = 0.50
    # 250k tokens de saída  = um quarto de 4.00 = 1.00
    custo = IAConfigService.custo_estimado("gpt-4o-mini", 500_000, 250_000)
    assert custo == Decimal("1.50")


def test_custo_estimado_sem_preco_cadastrado_retorna_none(db):
    assert IAConfigService.custo_estimado("modelo-desconhecido", 1000, 100) is None


# ---------------------------------------------------------------------------
# Política por função
# ---------------------------------------------------------------------------

def test_definir_config_role_cria_e_audita(db):
    role = _role()

    config = IAConfigService.definir_config_role(
        role_id=role.id, modelo="gpt-4o", limite_diario_brl="5.00", ator_id=None,
    )

    assert config.modelo == "gpt-4o"
    assert Decimal(config.limite_diario_brl) == Decimal("5.00")

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.create, module="ia_config", entity_id=config.id,
    ).count()
    assert count == 1


def test_definir_config_role_faz_upsert(db):
    role = _role()
    primeiro = IAConfigService.definir_config_role(role_id=role.id, modelo="gpt-4o", ator_id=None)
    segundo = IAConfigService.definir_config_role(role_id=role.id, modelo="gpt-4o-mini", ator_id=None)

    assert segundo.id == primeiro.id
    assert db.session.query(IARoleConfig).count() == 1
    assert segundo.modelo == "gpt-4o-mini"


def test_definir_config_role_vazio_vira_none(db):
    role = _role()
    config = IAConfigService.definir_config_role(
        role_id=role.id, modelo="   ", limite_diario_brl="  ", ator_id=None,
    )
    assert config.modelo is None
    assert config.limite_diario_brl is None


def test_definir_config_role_inexistente_levanta_valueerror(db):
    with pytest.raises(ValueError, match="não encontrada"):
        IAConfigService.definir_config_role(role_id=99999, modelo="x", ator_id=None)


def test_definir_config_role_limite_negativo_levanta_valueerror(db):
    role = _role()
    with pytest.raises(ValueError, match="negativo"):
        IAConfigService.definir_config_role(
            role_id=role.id, limite_diario_brl="-10", ator_id=None,
        )


# ---------------------------------------------------------------------------
# Resolução de modelo por função
# ---------------------------------------------------------------------------

def test_modelo_para_funcionario_retorna_modelo_da_funcao(db):
    role = _role("supervisor_rh")
    f = _funcionario(role)
    IAConfigService.definir_config_role(role_id=role.id, modelo="gpt-4o", ator_id=None)

    assert IAConfigService.modelo_para_funcionario(f.id) == "gpt-4o"


def test_modelo_para_funcionario_sem_config_retorna_none(db):
    role = _role()
    f = _funcionario(role)
    assert IAConfigService.modelo_para_funcionario(f.id) is None


def test_modelo_para_funcionario_sistema_retorna_none(db):
    assert IAConfigService.modelo_para_funcionario(None) is None


# ---------------------------------------------------------------------------
# Gasto do dia e teto
# ---------------------------------------------------------------------------

def test_gasto_do_dia_soma_apenas_o_dia_e_o_operador(db):
    role = _role()
    f = _funcionario(role)
    outro = _funcionario(_role("outra"), cpf="11144477735")

    _log(f.id, "0.30")
    _log(f.id, "0.20")
    _log(f.id, "1.00", created_at=datetime.now(timezone.utc) - timedelta(days=2))  # ontem-2
    _log(outro.id, "9.99")  # outro operador
    db.session.commit()

    assert IAConfigService.gasto_do_dia(f.id) == Decimal("0.50")


def test_gasto_do_dia_ignora_chamadas_sem_custo(db):
    role = _role()
    f = _funcionario(role)
    _log(f.id, None)
    _log(f.id, "0.10")
    db.session.commit()

    assert IAConfigService.gasto_do_dia(f.id) == Decimal("0.10")


def test_verificar_limite_sem_teto_nao_bloqueia(db):
    role = _role()
    f = _funcionario(role)
    _log(f.id, "999.00")
    db.session.commit()

    IAConfigService.verificar_limite(f.id)  # não levanta


def test_verificar_limite_abaixo_do_teto_nao_bloqueia(db):
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_brl="1.00", ator_id=None)
    _log(f.id, "0.40")
    db.session.commit()

    IAConfigService.verificar_limite(f.id)  # não levanta


def test_verificar_limite_no_teto_bloqueia(db):
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_brl="1.00", ator_id=None)
    _log(f.id, "1.00")
    db.session.commit()

    with pytest.raises(LimiteDiarioExcedidoError, match="Limite diário"):
        IAConfigService.verificar_limite(f.id)


def test_verificar_limite_e_por_pessoa_nao_por_funcao(db):
    """Duas pessoas na mesma função têm cada uma o seu orçamento."""
    role = _role()
    gastador = _funcionario(role, cpf="52998224725")
    colega = _funcionario(role, cpf="11144477735")
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_brl="1.00", ator_id=None)

    _log(gastador.id, "1.00")
    db.session.commit()

    with pytest.raises(LimiteDiarioExcedidoError):
        IAConfigService.verificar_limite(gastador.id)

    # O colega não é afetado pelo consumo do outro.
    IAConfigService.verificar_limite(colega.id)


def test_verificar_limite_operacao_de_sistema_nunca_bloqueia(db):
    IAConfigService.verificar_limite(None)  # não levanta
