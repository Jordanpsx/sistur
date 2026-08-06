# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do IAConfigService — multiplicadores, modelos por função e cota diária.

O teste mais importante deste arquivo é
`test_trocar_de_modelo_nao_recupera_cota_gasta`: é ele que prova a razão de
existir do desenho (cota única + multiplicador em vez de teto por modelo).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.audit import AuditAction, AuditLog
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_config import IAModelMultiplier, IARoleConfig
from app.models.ia_usage_log import IAUsageLog
from app.models.role import Role
from app.services.ia_config_service import (
    IAConfigService,
    LimiteDiarioExcedidoError,
    ModeloNaoPermitidoError,
)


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


def _log(
    ator_id: int,
    ponderados: str | None,
    *,
    modelo: str = "gpt-4o-mini",
    created_at: datetime | None = None,
) -> IAUsageLog:
    log = IAUsageLog(
        operacao="tool_call",
        modulo="assistente",
        ator_id=ator_id,
        modelo=modelo,
        prompt_tokens=100,
        completion_tokens=20,
        total_tokens=120,
        latencia_ms=500,
        tokens_ponderados=Decimal(ponderados) if ponderados is not None else None,
        sucesso=True,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.session.add(log)
    db.session.flush()
    return log


# ---------------------------------------------------------------------------
# Multiplicadores
# ---------------------------------------------------------------------------

def test_definir_multiplicador_cria_e_audita(db):
    m = IAConfigService.definir_multiplicador(
        modelo="gpt-4o-mini", multiplicador="1.00", ator_id=None
    )

    assert m.id is not None
    assert Decimal(m.multiplicador) == Decimal("1.00")
    assert m.ativo is True

    count = db.session.query(AuditLog).filter_by(
        action=AuditAction.create, module="ia_config", entity_id=m.id,
    ).count()
    assert count == 1


def test_definir_multiplicador_faz_upsert(db):
    primeiro = IAConfigService.definir_multiplicador(
        modelo="gpt-5-pro", multiplicador="30", ator_id=None
    )
    segundo = IAConfigService.definir_multiplicador(
        modelo="gpt-5-pro", multiplicador="25.50", ator_id=None
    )

    assert segundo.id == primeiro.id
    assert Decimal(segundo.multiplicador) == Decimal("25.50")
    assert db.session.query(IAModelMultiplier).count() == 1


def test_definir_multiplicador_aceita_virgula_decimal(db):
    m = IAConfigService.definir_multiplicador(
        modelo="gpt-4o", multiplicador="12,75", ator_id=None
    )
    assert Decimal(m.multiplicador) == Decimal("12.75")


def test_definir_multiplicador_zero_ou_negativo_levanta_valueerror(db):
    with pytest.raises(ValueError, match="maior que zero"):
        IAConfigService.definir_multiplicador(modelo="x", multiplicador="0", ator_id=None)
    with pytest.raises(ValueError, match="maior que zero"):
        IAConfigService.definir_multiplicador(modelo="x", multiplicador="-3", ator_id=None)


def test_definir_multiplicador_nao_numerico_levanta_valueerror(db):
    with pytest.raises(ValueError, match="número"):
        IAConfigService.definir_multiplicador(modelo="x", multiplicador="abc", ator_id=None)


def test_remover_multiplicador_e_idempotente(db):
    IAConfigService.definir_multiplicador(modelo="gpt-4o", multiplicador="10", ator_id=None)
    IAConfigService.remover_multiplicador(modelo="gpt-4o", ator_id=None)
    assert db.session.query(IAModelMultiplier).count() == 0
    IAConfigService.remover_multiplicador(modelo="gpt-4o", ator_id=None)  # não explode


def test_multiplicador_de_modelo_desconhecido_e_um(db):
    assert IAConfigService.multiplicador_de("modelo-nunca-visto") == Decimal("1.00")


# ---------------------------------------------------------------------------
# Consumo ponderado
# ---------------------------------------------------------------------------

def test_tokens_ponderados_aplica_multiplicador(db):
    IAConfigService.definir_multiplicador(modelo="gpt-5-pro", multiplicador="30", ator_id=None)
    assert IAConfigService.tokens_ponderados("gpt-5-pro", 1000) == Decimal("30000")


def test_tokens_ponderados_sem_multiplicador_usa_face(db):
    assert IAConfigService.tokens_ponderados("gpt-4o-mini", 1000) == Decimal("1000")


def test_tokens_ponderados_respeita_duas_casas(db):
    IAConfigService.definir_multiplicador(modelo="gpt-4o", multiplicador="1.25", ator_id=None)
    assert IAConfigService.tokens_ponderados("gpt-4o", 101) == Decimal("126.25")


# ---------------------------------------------------------------------------
# Modelos permitidos e validação server-side
# ---------------------------------------------------------------------------

def test_modelos_permitidos_e_padrao_da_funcao(db):
    role = _role("supervisor_rh")
    f = _funcionario(role)
    IAConfigService.definir_config_role(
        role_id=role.id, modelos_permitidos=["gpt-4o", "gpt-4o-mini"], ator_id=None
    )

    assert IAConfigService.modelos_permitidos_para(f.id) == ["gpt-4o", "gpt-4o-mini"]
    # O primeiro da lista é o padrão da função.
    assert IAConfigService.modelo_padrao_para(f.id) == "gpt-4o"


def test_modelos_permitidos_sem_config_e_vazio(db):
    f = _funcionario(_role())
    assert IAConfigService.modelos_permitidos_para(f.id) == []
    assert IAConfigService.modelo_padrao_para(f.id) is None


def test_definir_config_role_remove_duplicados_preservando_ordem(db):
    role = _role()
    config = IAConfigService.definir_config_role(
        role_id=role.id,
        modelos_permitidos=["gpt-4o", " gpt-4o-mini ", "gpt-4o", "", None],
        ator_id=None,
    )
    assert config.modelos_permitidos == ["gpt-4o", "gpt-4o-mini"]


def test_validar_modelo_aceita_o_que_a_funcao_libera(db):
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_config_role(
        role_id=role.id, modelos_permitidos=["gpt-4o", "gpt-4o-mini"], ator_id=None
    )

    assert IAConfigService.validar_modelo(f.id, "gpt-4o-mini") == "gpt-4o-mini"
    # Vazio devolve None → deixa a resolução padrão agir.
    assert IAConfigService.validar_modelo(f.id, "") is None
    assert IAConfigService.validar_modelo(f.id, None) is None


def test_validar_modelo_rejeita_modelo_fora_da_lista(db):
    """Sem isso, qualquer operador pediria o modelo mais caro forjando o payload."""
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_config_role(
        role_id=role.id, modelos_permitidos=["gpt-4o-mini"], ator_id=None
    )

    with pytest.raises(ModeloNaoPermitidoError, match="não está liberado"):
        IAConfigService.validar_modelo(f.id, "gpt-5-pro")


def test_validar_modelo_rejeita_quando_funcao_nao_tem_lista(db):
    f = _funcionario(_role())
    with pytest.raises(ModeloNaoPermitidoError):
        IAConfigService.validar_modelo(f.id, "gpt-4o")


# ---------------------------------------------------------------------------
# Cota diária
# ---------------------------------------------------------------------------

def test_definir_config_role_limite_nao_inteiro_levanta_valueerror(db):
    role = _role()
    with pytest.raises(ValueError, match="inteiro"):
        IAConfigService.definir_config_role(
            role_id=role.id, limite_diario_tokens="muitos", ator_id=None
        )


def test_definir_config_role_limite_negativo_levanta_valueerror(db):
    role = _role()
    with pytest.raises(ValueError, match="negativo"):
        IAConfigService.definir_config_role(
            role_id=role.id, limite_diario_tokens="-5", ator_id=None
        )


def test_definir_config_role_inexistente_levanta_valueerror(db):
    with pytest.raises(ValueError, match="não encontrada"):
        IAConfigService.definir_config_role(role_id=99999, ator_id=None)


def test_consumo_do_dia_soma_apenas_o_dia_e_o_operador(db):
    role = _role()
    f = _funcionario(role)
    outro = _funcionario(_role("outra"), cpf="11144477735")

    _log(f.id, "300")
    _log(f.id, "200")
    _log(f.id, "9999", created_at=datetime.now(timezone.utc) - timedelta(days=2))
    _log(outro.id, "5000")
    db.session.commit()

    assert IAConfigService.consumo_do_dia(f.id) == Decimal("500")


def test_verificar_limite_sem_cota_nao_bloqueia(db):
    f = _funcionario(_role())
    _log(f.id, "999999")
    db.session.commit()
    IAConfigService.verificar_limite(f.id)  # não levanta


def test_verificar_limite_na_cota_bloqueia(db):
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_tokens="1000", ator_id=None)
    _log(f.id, "1000")
    db.session.commit()

    with pytest.raises(LimiteDiarioExcedidoError, match="Cota diária"):
        IAConfigService.verificar_limite(f.id)


def test_verificar_limite_e_por_pessoa_nao_por_funcao(db):
    role = _role()
    gastador = _funcionario(role, cpf="52998224725")
    colega = _funcionario(role, cpf="11144477735")
    IAConfigService.definir_config_role(role_id=role.id, limite_diario_tokens="1000", ator_id=None)

    _log(gastador.id, "1000")
    db.session.commit()

    with pytest.raises(LimiteDiarioExcedidoError):
        IAConfigService.verificar_limite(gastador.id)
    IAConfigService.verificar_limite(colega.id)  # colega intacto


def test_verificar_limite_operacao_de_sistema_nunca_bloqueia(db):
    IAConfigService.verificar_limite(None)


# ---------------------------------------------------------------------------
# A razão de existir do desenho
# ---------------------------------------------------------------------------

def test_trocar_de_modelo_nao_recupera_cota_gasta(db):
    """Cota única + multiplicador fecha a brecha do teto por modelo.

    Com um teto separado por modelo, bastaria esgotar a cota do modelo barato
    e trocar para o caro para ganhar orçamento novo. Aqui, o consumo é
    acumulado num único saldo: trocar de modelo só muda a velocidade de
    queima, nunca devolve o que já foi gasto.
    """
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_multiplicador(modelo="gpt-4o-mini", multiplicador="1", ator_id=None)
    IAConfigService.definir_multiplicador(modelo="gpt-5-pro", multiplicador="30", ator_id=None)
    IAConfigService.definir_config_role(
        role_id=role.id,
        modelos_permitidos=["gpt-4o-mini", "gpt-5-pro"],
        limite_diario_tokens="1000",
        ator_id=None,
    )

    # Esgota a cota inteira no modelo barato.
    _log(f.id, "1000", modelo="gpt-4o-mini")
    db.session.commit()

    with pytest.raises(LimiteDiarioExcedidoError):
        IAConfigService.verificar_limite(f.id)

    # Trocar para o modelo caro não devolve nada — o saldo é o mesmo.
    assert IAConfigService.validar_modelo(f.id, "gpt-5-pro") == "gpt-5-pro"
    with pytest.raises(LimiteDiarioExcedidoError):
        IAConfigService.verificar_limite(f.id)


def test_modelo_caro_queima_a_cota_mais_rapido(db):
    """Mesma quantidade de tokens reais, consumo de cota proporcional ao multiplicador."""
    role = _role()
    f = _funcionario(role)
    IAConfigService.definir_multiplicador(modelo="gpt-4o-mini", multiplicador="1", ator_id=None)
    IAConfigService.definir_multiplicador(modelo="gpt-5-pro", multiplicador="30", ator_id=None)

    assert IAConfigService.tokens_ponderados("gpt-4o-mini", 500) == Decimal("500")
    assert IAConfigService.tokens_ponderados("gpt-5-pro", 500) == Decimal("15000")
