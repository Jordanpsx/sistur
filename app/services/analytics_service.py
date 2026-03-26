# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Serviço de análise de dados para o módulo de Reservas.

Fornece consultas agregadas (agrupamento por origem, categoria e itens)
sem nenhuma dependência do Flask — apenas SQLAlchemy e os modelos de domínio.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, cast, func

from app.extensions import db
from app.models.reservas import (
    Reserva,
    ReservaCategory,
    ReservaItem,
    ReservaItemLink,
    ReservaOrigin,
    ReservaStatus,
)

# Status excluídos de todas as consultas analíticas
_STATUS_EXCLUIDOS = [ReservaStatus.ARCHIVED_VERSION, ReservaStatus.CANCELED]


class AnalyticsService:
    """Serviço de análise de dados de reservas.

    Todos os métodos são estáticos e não importam nenhum módulo do Flask.
    Filtros globais aplicados a todas as consultas:
      - deleted_at IS NULL
      - status NOT IN (ARCHIVED_VERSION, CANCELED)
      - check_in_date no intervalo solicitado (cast para Date, inclusive)
    """

    @staticmethod
    def por_origem(data_inicio: date, data_fim: date) -> list[dict]:
        """Agrega reservas por origem (WEB / BALCAO) no período informado.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).

        Returns:
            Lista de dicionários com chaves:
              - origem (str): Valor do enum ReservaOrigin (ex: "WEB").
              - count (int): Quantidade de reservas.
              - receita (float): Soma de total_amount, 0.0 se nenhum valor.
        """
        rows = (
            db.session.query(
                Reserva.origin,
                func.count(Reserva.id).label("count"),
                func.coalesce(func.sum(Reserva.total_amount), 0).label("receita"),
            )
            .filter(
                Reserva.deleted_at.is_(None),
                Reserva.status.notin_(_STATUS_EXCLUIDOS),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .group_by(Reserva.origin)
            .all()
        )

        resultado = []
        for row in rows:
            origem_valor = row.origin.value if isinstance(row.origin, ReservaOrigin) else str(row.origin)
            resultado.append({
                "origem": origem_valor,
                "count": int(row.count),
                "receita": float(row.receita),
            })
        return resultado

    @staticmethod
    def por_categoria(
        data_inicio: date,
        data_fim: date,
        source_id: int | None = None,
    ) -> list[dict]:
        """Agrega reservas por categoria no período informado.

        Faz JOIN de Reserva → ReservaCategory para obter o nome da categoria.
        Opcionalmente filtra por source_id (venue). Ordena por receita decrescente.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            source_id: ID do source/venue para filtrar. None = todos os venues.

        Returns:
            Lista de dicionários ordenada por receita decrescente, com chaves:
              - categoria (str): Nome da categoria.
              - count (int): Quantidade de reservas.
              - receita (float): Soma de total_amount, 0.0 se nenhum valor.
        """
        query = (
            db.session.query(
                ReservaCategory.name.label("categoria"),
                func.count(Reserva.id).label("count"),
                func.coalesce(func.sum(Reserva.total_amount), 0).label("receita"),
            )
            .join(ReservaCategory, Reserva.category_id == ReservaCategory.id)
            .filter(
                Reserva.deleted_at.is_(None),
                Reserva.status.notin_(_STATUS_EXCLUIDOS),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .group_by(ReservaCategory.name)
            .order_by(func.sum(Reserva.total_amount).desc())
        )

        if source_id is not None:
            query = query.filter(Reserva.source_id == source_id)

        rows = query.all()

        return [
            {
                "categoria": row.categoria,
                "count": int(row.count),
                "receita": float(row.receita),
            }
            for row in rows
        ]

    @staticmethod
    def itens_mais_vendidos(
        data_inicio: date,
        data_fim: date,
        limit: int = 10,
    ) -> list[dict]:
        """Lista os itens/tarifas mais vendidos por receita no período informado.

        Faz JOIN de ReservaItemLink → ReservaItem → Reserva → ReservaCategory
        para obter nome do item e nome da categoria.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            limit: Número máximo de itens retornados. Default: 10.

        Returns:
            Lista de dicionários ordenada por receita decrescente, com chaves:
              - item (str): Nome do item/tarifa.
              - categoria (str): Nome da categoria do item.
              - quantidade (int): Soma das quantidades vendidas.
              - receita (float): Soma de item_total, 0.0 se nenhum valor.
        """
        rows = (
            db.session.query(
                ReservaItem.name.label("item"),
                ReservaCategory.name.label("categoria"),
                func.sum(ReservaItemLink.quantity).label("quantidade"),
                func.coalesce(func.sum(ReservaItemLink.item_total), 0).label("receita"),
            )
            .join(ReservaItem, ReservaItemLink.item_id == ReservaItem.id)
            .join(Reserva, ReservaItemLink.reserva_id == Reserva.id)
            .join(ReservaCategory, ReservaItem.category_id == ReservaCategory.id)
            .filter(
                ReservaItemLink.deleted_at.is_(None),
                Reserva.deleted_at.is_(None),
                Reserva.status.notin_(_STATUS_EXCLUIDOS),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .group_by(ReservaItem.id, ReservaItem.name, ReservaCategory.name)
            .order_by(func.sum(ReservaItemLink.item_total).desc())
            .limit(limit)
            .all()
        )

        return [
            {
                "item": row.item,
                "categoria": row.categoria,
                "quantidade": int(row.quantidade) if row.quantidade else 0,
                "receita": float(row.receita),
            }
            for row in rows
        ]

    @staticmethod
    def resumo_periodo(data_inicio: date, data_fim: date) -> dict:
        """Calcula o resumo geral do período: total de reservas, receita e ticket médio.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).

        Returns:
            Dicionário com chaves:
              - total_reservas (int): Quantidade total de reservas no período.
              - receita_total (float): Soma de total_amount, 0.0 se nenhuma reserva.
              - ticket_medio (float): Média de total_amount, 0.0 se nenhuma reserva.
        """
        row = (
            db.session.query(
                func.count(Reserva.id).label("total_reservas"),
                func.coalesce(func.sum(Reserva.total_amount), 0).label("receita_total"),
                func.coalesce(func.avg(Reserva.total_amount), 0).label("ticket_medio"),
            )
            .filter(
                Reserva.deleted_at.is_(None),
                Reserva.status.notin_(_STATUS_EXCLUIDOS),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .one()
        )

        return {
            "total_reservas": int(row.total_reservas),
            "receita_total": float(row.receita_total),
            "ticket_medio": float(row.ticket_medio),
        }
