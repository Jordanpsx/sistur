# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""IAUsageService — leitura paginada e filtrada do log de uso da IA interna.

Camada de apresentação sobre `app/models/ia_usage_log.py`, que é gravado por
`LLMService._registrar_uso` a cada chamada à OpenAI. Este service é
estritamente de leitura — não grava, não chama a IA, sem imports do Flask.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone

from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.ia_usage_log import IAUsageLog
from app.services.base import BaseService


class IAUsageService(BaseService):
    """Consultas de observabilidade sobre `IAUsageLog`."""

    PER_PAGE_PADRAO = 50

    @staticmethod
    def listar(
        *,
        page: int = 1,
        per_page: int = PER_PAGE_PADRAO,
        modulo: str | None = None,
        sucesso: bool | None = None,
        data_inicio: date | None = None,
        data_fim: date | None = None,
    ):
        """Lista chamadas de IA paginadas, com filtros e nomes de operador resolvidos.

        `IAUsageLog.ator_id` não possui FK por design (ver docstring do model —
        o log de uso nunca deve falhar por integridade referencial). Os nomes dos
        operadores são resolvidos em uma única query em lote por página, para não
        gerar N+1 nem depender de um relacionamento ORM sobre uma coluna sem
        integridade referencial.

        Args:
            page: Página atual (1-indexed).
            per_page: Registros por página.
            modulo: Filtra por módulo de origem (ex.: 'assistente', 'reservas').
            sucesso: Filtra por sucesso (True) ou erro (False). None não filtra.
            data_inicio: Filtra por created_at >= início do dia informado (UTC).
            data_fim: Filtra por created_at <= fim do dia informado (UTC).

        Returns:
            Tupla (pagination, funcionarios_map, modulos_disponiveis):
                pagination: objeto `Pagination` do SQLAlchemy (.items, .pages, ...).
                funcionarios_map: dict {ator_id: nome} para os logs da página atual.
                modulos_disponiveis: lista de módulos distintos já registrados,
                    para popular o filtro.
        """
        query = db.session.query(IAUsageLog)

        if modulo:
            query = query.filter(IAUsageLog.modulo == modulo)
        if sucesso is not None:
            query = query.filter(IAUsageLog.sucesso == sucesso)
        if data_inicio:
            inicio_dt = datetime.combine(data_inicio, time.min, tzinfo=timezone.utc)
            query = query.filter(IAUsageLog.created_at >= inicio_dt)
        if data_fim:
            fim_dt = datetime.combine(data_fim, time.max, tzinfo=timezone.utc)
            query = query.filter(IAUsageLog.created_at <= fim_dt)

        query = query.order_by(IAUsageLog.created_at.desc())
        pagination = query.paginate(page=max(page, 1), per_page=per_page, error_out=False)

        ator_ids = {log.ator_id for log in pagination.items if log.ator_id is not None}
        funcionarios_map: dict[int, str] = {}
        if ator_ids:
            funcionarios_map = {
                f.id: f.nome
                for f in db.session.query(Funcionario.id, Funcionario.nome)
                .filter(Funcionario.id.in_(ator_ids))
                .all()
            }

        modulos_disponiveis = [
            row[0]
            for row in db.session.query(IAUsageLog.modulo).distinct().order_by(IAUsageLog.modulo).all()
        ]

        return pagination, funcionarios_map, modulos_disponiveis
