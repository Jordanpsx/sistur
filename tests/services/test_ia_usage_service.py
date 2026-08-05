# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes do IAUsageService — leitura paginada/filtrada de IAUsageLog."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_usage_log import IAUsageLog
from app.models.role import Role
from app.services.ia_usage_service import IAUsageService


def _role() -> Role:
    role = Role(nome="op_ia", ativo=True)
    db.session.add(role)
    db.session.flush()
    return role


def _funcionario(role: Role, nome: str, cpf: str) -> Funcionario:
    f = Funcionario(nome=nome, cpf=cpf, role_id=role.id, ativo=True)
    db.session.add(f)
    db.session.flush()
    return f


def _log(
    *,
    modulo: str = "assistente",
    operacao: str = "tool_call",
    ator_id: int | None = None,
    sucesso: bool = True,
    erro: str | None = None,
    created_at: datetime | None = None,
    total_tokens: int = 100,
) -> IAUsageLog:
    log = IAUsageLog(
        operacao=operacao,
        modulo=modulo,
        ator_id=ator_id,
        modelo="gpt-4o-mini",
        prompt_tokens=total_tokens - 20,
        completion_tokens=20,
        total_tokens=total_tokens,
        latencia_ms=850,
        sucesso=sucesso,
        erro=erro,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.session.add(log)
    db.session.flush()
    return log


def test_listar_pagina_e_ordena_por_created_at_desc(db):
    mais_antigo = _log(created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    mais_novo = _log(created_at=datetime(2026, 1, 2, tzinfo=timezone.utc))
    db.session.commit()

    pagination, _, _ = IAUsageService.listar(per_page=10)

    assert pagination.total == 2
    assert [log.id for log in pagination.items] == [mais_novo.id, mais_antigo.id]


def test_listar_filtra_por_modulo(db):
    _log(modulo="assistente")
    _log(modulo="reservas")
    db.session.commit()

    pagination, _, modulos = IAUsageService.listar(modulo="reservas")

    assert pagination.total == 1
    assert pagination.items[0].modulo == "reservas"
    assert set(modulos) == {"assistente", "reservas"}


def test_listar_filtra_por_sucesso(db):
    _log(sucesso=True)
    _log(sucesso=False, erro="timeout")
    db.session.commit()

    pagination, _, _ = IAUsageService.listar(sucesso=False)

    assert pagination.total == 1
    assert pagination.items[0].erro == "timeout"


def test_listar_filtra_por_periodo(db):
    _log(created_at=datetime(2026, 1, 5, tzinfo=timezone.utc))
    _log(created_at=datetime(2026, 2, 10, tzinfo=timezone.utc))
    db.session.commit()

    pagination, _, _ = IAUsageService.listar(
        data_inicio=date(2026, 1, 1), data_fim=date(2026, 1, 31)
    )

    assert pagination.total == 1
    assert pagination.items[0].created_at.month == 1


def test_listar_resolve_nomes_de_operador_sem_n_mais_1(db):
    role = _role()
    ana = _funcionario(role, "Ana Operadora", "52998224725")
    _log(ator_id=ana.id)
    _log(ator_id=None)  # operação de sistema
    db.session.commit()

    pagination, funcionarios_map, _ = IAUsageService.listar()

    assert pagination.total == 2
    assert funcionarios_map == {ana.id: "Ana Operadora"}


def test_listar_sem_registros_retorna_pagination_vazia(db):
    pagination, funcionarios_map, modulos = IAUsageService.listar()

    assert pagination.total == 0
    assert pagination.items == []
    assert funcionarios_map == {}
    assert modulos == []
