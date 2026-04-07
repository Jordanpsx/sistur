# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Serviço de análise de dados para o módulo de Reservas.

Fornece consultas agregadas (agrupamento por origem, categoria e itens)
sem nenhuma dependência do Flask — apenas SQLAlchemy e os modelos de domínio.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import Date, String, case, cast, func

from app.extensions import db
from app.models.reservas import (
    Reserva,
    ReservaCategory,
    ReservaItem,
    ReservaItemLink,
    ReservaOrigin,
    ReservaStatus,
)

# Status sempre excluídos (ARCHIVED_VERSION é interno de versionamento;
# CANCELED é excluído por padrão mas pode ser incluído via filtro de chips).
_ARCHIVED = ReservaStatus.ARCHIVED_VERSION
_DEFAULT_EXCLUIDOS = [ReservaStatus.ARCHIVED_VERSION, ReservaStatus.CANCELED]

# Status que representam uma intenção NÃO convertida (para a taxa de conversão).
# Qualquer status que não esteja nessa lista é considerado "convertido".
_STATUS_NAO_CONVERTIDOS = ["PENDING", "CANCELED", "ARCHIVED_VERSION"]


def _status_clause(statuses: list[str] | None):
    """Retorna a cláusula SQLAlchemy de filtro de status correta.

    Args:
        statuses: Lista de internal_names selecionados pelo usuário.
                  None = comportamento padrão (exclui CANCELED e ARCHIVED_VERSION).

    Returns:
        Expressão SQLAlchemy para uso em .filter().
    """
    if statuses:
        # Filtro explícito — ARCHIVED_VERSION nunca deve aparecer (é interno)
        clean = [s for s in statuses if s != _ARCHIVED.value]
        return Reserva.status.in_(clean) if clean else Reserva.status.in_(["__none__"])
    return Reserva.status.notin_(_DEFAULT_EXCLUIDOS)


def _calc_growth(atual: float, anterior: float) -> float | None:
    """Calcula o percentual de crescimento entre dois valores.

    Args:
        atual: Valor do período atual.
        anterior: Valor do período anterior (base de comparação).

    Returns:
        Percentual arredondado a 1 casa, ou None quando a base é zero.
    """
    if anterior == 0:
        return None
    return round((atual - anterior) / anterior * 100, 1)


class AnalyticsService:
    """Serviço de análise de dados de reservas.

    Todos os métodos são estáticos e não importam nenhum módulo do Flask.

    Filtros comuns aplicados a todas as consultas:
      - deleted_at IS NULL
      - status conforme _status_clause() — por padrão exclui CANCELED e ARCHIVED_VERSION
      - check_in_date no intervalo solicitado (cast para Date, inclusive)
    """

    # ------------------------------------------------------------------
    # Métodos principais
    # ------------------------------------------------------------------

    @staticmethod
    def resumo_periodo(
        data_inicio: date,
        data_fim: date,
        statuses: list[str] | None = None,
    ) -> dict:
        """Calcula KPIs do período: total de reservas, receita, ticket médio e crescimento.

        Executa duas queries idênticas — período atual e período anterior
        equivalente — e calcula o percentual de variação entre eles.

        O período anterior tem a mesma duração e termina um dia antes de data_inicio.
        Exemplo: período 01/04–07/04 (7 dias) → período anterior = 25/03–31/03.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            statuses: Lista de internal_names para filtrar. None = padrão.

        Returns:
            Dicionário com:
              - total_reservas, receita_total, ticket_medio (período atual)
              - prev_total_reservas, prev_receita_total, prev_ticket_medio
              - growth_reservas, growth_receita, growth_ticket (float | None)
        """
        delta_dias = (data_fim - data_inicio).days + 1
        prev_fim = data_inicio - timedelta(days=1)
        prev_inicio = prev_fim - timedelta(days=delta_dias - 1)

        def _query(d_ini: date, d_fim: date):
            return (
                db.session.query(
                    func.count(Reserva.id).label("total_reservas"),
                    func.coalesce(func.sum(Reserva.total_amount), 0).label("receita_total"),
                    func.coalesce(func.avg(Reserva.total_amount), 0).label("ticket_medio"),
                )
                .filter(
                    Reserva.deleted_at.is_(None),
                    _status_clause(statuses),
                    cast(Reserva.check_in_date, Date) >= d_ini,
                    cast(Reserva.check_in_date, Date) <= d_fim,
                )
                .one()
            )

        atual = _query(data_inicio, data_fim)
        anterior = _query(prev_inicio, prev_fim)

        r_atual = float(atual.receita_total)
        r_ant   = float(anterior.receita_total)
        t_atual = float(atual.ticket_medio)
        t_ant   = float(anterior.ticket_medio)
        n_atual = int(atual.total_reservas)
        n_ant   = int(anterior.total_reservas)

        return {
            "total_reservas":      n_atual,
            "receita_total":       r_atual,
            "ticket_medio":        t_atual,
            "prev_total_reservas": n_ant,
            "prev_receita_total":  r_ant,
            "prev_ticket_medio":   t_ant,
            "growth_reservas":     _calc_growth(n_atual, n_ant),
            "growth_receita":      _calc_growth(r_atual, r_ant),
            "growth_ticket":       _calc_growth(t_atual, t_ant),
        }

    @staticmethod
    def por_origem(
        data_inicio: date,
        data_fim: date,
        statuses: list[str] | None = None,
    ) -> list[dict]:
        """Agrega reservas por origem (WEB / BALCAO) no período informado.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            statuses: Lista de internal_names para filtrar. None = padrão.

        Returns:
            Lista de dicionários com chaves:
              - origem (str): Valor do enum ReservaOrigin (ex: "WEB").
              - count (int): Quantidade de reservas.
              - receita (float): Soma de total_amount.
        """
        rows = (
            db.session.query(
                Reserva.origin,
                func.count(Reserva.id).label("count"),
                func.coalesce(func.sum(Reserva.total_amount), 0).label("receita"),
            )
            .filter(
                Reserva.deleted_at.is_(None),
                _status_clause(statuses),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .group_by(Reserva.origin)
            .all()
        )

        return [
            {
                "origem":  row.origin.value if isinstance(row.origin, ReservaOrigin) else str(row.origin),
                "count":   int(row.count),
                "receita": float(row.receita),
            }
            for row in rows
        ]

    @staticmethod
    def por_categoria(
        data_inicio: date,
        data_fim: date,
        source_id: int | None = None,
        statuses: list[str] | None = None,
    ) -> list[dict]:
        """Agrega reservas por categoria no período informado.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            source_id: ID do venue para filtrar. None = todos.
            statuses: Lista de internal_names para filtrar. None = padrão.

        Returns:
            Lista de dicionários ordenada por receita decrescente, com chaves:
              - categoria (str): Nome da categoria.
              - count (int): Quantidade de reservas.
              - receita (float): Soma de total_amount.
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
                _status_clause(statuses),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
            )
            .group_by(ReservaCategory.name)
            .order_by(func.sum(Reserva.total_amount).desc())
        )

        if source_id is not None:
            query = query.filter(Reserva.source_id == source_id)

        return [
            {
                "categoria": row.categoria,
                "count":     int(row.count),
                "receita":   float(row.receita),
            }
            for row in query.all()
        ]

    @staticmethod
    def itens_mais_vendidos(
        data_inicio: date,
        data_fim: date,
        limit: int = 10,
        statuses: list[str] | None = None,
    ) -> list[dict]:
        """Lista os itens/tarifas mais vendidos por receita no período informado.

        Args:
            data_inicio: Data inicial do filtro (inclusive).
            data_fim: Data final do filtro (inclusive).
            limit: Número máximo de itens retornados. Default: 10.
            statuses: Lista de internal_names para filtrar. None = padrão.

        Returns:
            Lista de dicionários ordenada por receita decrescente, com chaves:
              - item (str): Nome do item/tarifa.
              - categoria (str): Nome da categoria do item.
              - quantidade (int): Soma das quantidades vendidas.
              - receita (float): Soma de item_total.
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
                _status_clause(statuses),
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
                "item":       row.item,
                "categoria":  row.categoria,
                "quantidade": int(row.quantidade) if row.quantidade else 0,
                "receita":    float(row.receita),
            }
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Novos KPIs
    # ------------------------------------------------------------------

    @staticmethod
    def antecedencia_media(
        data_inicio: date,
        data_fim: date,
        statuses: list[str] | None = None,
    ) -> float | None:
        """Calcula a antecedência média de reserva em dias.

        Antecedência = número de dias entre a criação da reserva (criado_em)
        e a data de check-in. Mede com quanto de antecedência os clientes
        costumam reservar no período selecionado.

        Exclui reservas de balcão walk-in (toggle "Reserva de Balcão" ativado),
        pois esses clientes chegam sem reserva prévia e distorcem a métrica.

        Identificação de walk-ins (dois critérios complementares):
          1. metadata_info.is_balcao_mode == true  — reservas criadas após a
             implementação do flag (dados novos).
          2. customer_name LIKE 'Balcão %'          — proxy para dados históricos,
             já que walk-ins recebem nome sequencial gerado automaticamente
             ("Balcão 1", "Balcão 2" etc.).

        Args:
            data_inicio: Data inicial do filtro (check_in_date, inclusive).
            data_fim: Data final do filtro (check_in_date, inclusive).
            statuses: Lista de internal_names para filtrar. None = padrão.

        Returns:
            Média de dias arredondada a 1 casa decimal, ou None se sem dados.
        """
        # Exclui walk-ins pelo nome auto-gerado ("Balcão 1", "Balcão 2" etc.).
        # Cobre dados históricos e futuros: o flag is_balcao_mode=True só é definido
        # exatamente quando o nome sequencial é gerado, tornando os dois critérios
        # equivalentes e o filtro por nome suficiente.
        nao_walkin = ~Reserva.customer_name.like("Balcão %")

        row = (
            db.session.query(
                func.avg(
                    func.datediff(Reserva.check_in_date, Reserva.criado_em)
                ).label("media_dias")
            )
            .filter(
                Reserva.deleted_at.is_(None),
                _status_clause(statuses),
                cast(Reserva.check_in_date, Date) >= data_inicio,
                cast(Reserva.check_in_date, Date) <= data_fim,
                Reserva.criado_em.isnot(None),
                nao_walkin,
            )
            .one()
        )

        if row.media_dias is None:
            return None
        return round(float(row.media_dias), 1)

    @staticmethod
    def taxa_conversao_inteligente(
        data_inicio: date,
        data_fim: date,
    ) -> dict:
        """Calcula a taxa de conversão com deduplicação por CPF + data de check-in.

        Lógica:
          1. Agrupa reservas por (chave_cliente, DATE(check_in_date)).
             chave_cliente = COALESCE(NULLIF(customer_document,''), CONCAT('_id_', id))
             — garante que bookings anônimos (sem CPF) cada um conta como intenção própria.
          2. Cada grupo representa uma "intenção" de reserva.
          3. Uma intenção é considerada CONVERTIDA se pelo menos uma das reservas do
             grupo tem um status que NÃO seja PENDING, CANCELED nem ARCHIVED_VERSION.
             Isso inclui PAID, COMPLETED, PARTIALLY_PAID e qualquer status customizado
             de operador (DEPOSIT, EM_USO etc.).
          4. Taxa de conversão = intenções convertidas / total de intenções × 100.

        O denominador SEMPRE inclui todos os status não-arquivados (PENDING, CANCELED,
        PAID, etc.), independente de qualquer filtro de chips ativo no dashboard.
        Isso garante que a taxa seja semanticamente correta: filtrar por PAID no chip
        não deve artificialmente elevar a conversão para 100%.

        Args:
            data_inicio: Data inicial do filtro (check_in_date, inclusive).
            data_fim: Data final do filtro (check_in_date, inclusive).

        Returns:
            Dicionário com:
              - total_intents (int): Total de intenções únicas (CPF+data).
              - converted_intents (int): Intenções com ao menos uma reserva convertida.
              - taxa (float): Percentual de conversão (0–100).
        """
        # Expressão para a chave de deduplicação por cliente
        doc_key = func.coalesce(
            func.nullif(Reserva.customer_document, ""),
            func.concat("_id_", cast(Reserva.id, String)),
        )

        checkin_day = cast(Reserva.check_in_date, Date)

        # Status não-convertidos (PENDING, CANCELED, ARCHIVED_VERSION em string)
        converted_case = case(
            (Reserva.status.notin_(_STATUS_NAO_CONVERTIDOS), 1),
            else_=0,
        )

        # Denominador fixo: todos os status exceto ARCHIVED_VERSION (artefato interno).
        # Inclui deliberadamente PENDING e CANCELED para que representem intenções
        # não convertidas — essencial para uma taxa de conversão com significado real.
        status_filter = Reserva.status != _ARCHIVED

        subq = (
            db.session.query(
                doc_key.label("doc_key"),
                checkin_day.label("checkin_day"),
                func.max(converted_case).label("is_converted"),
            )
            .filter(
                Reserva.deleted_at.is_(None),
                status_filter,
                checkin_day >= data_inicio,
                checkin_day <= data_fim,
            )
            .group_by(doc_key, checkin_day)
            .subquery()
        )

        row = (
            db.session.query(
                func.count().label("total_intents"),
                func.coalesce(func.sum(subq.c.is_converted), 0).label("converted_intents"),
            )
            .select_from(subq)
            .one()
        )

        total     = int(row.total_intents)
        converted = int(row.converted_intents)
        taxa      = round(converted / total * 100, 1) if total > 0 else 0.0

        return {
            "total_intents":     total,
            "converted_intents": converted,
            "taxa":              taxa,
        }
