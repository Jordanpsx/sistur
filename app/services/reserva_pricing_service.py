# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Serviço de Precificação para Reservas — cálculos de carrinho sem persistência.

Responsabilidade única: calcular totais de reservas com base em:
  1. Base: preço × quantidade × dias/horas (conforme billing_type)
  2. Descontos dinâmicos: early bird, promoções, etc. (via ReservaConfig)
  3. Taxas: taxa de serviço, taxa de processamento (via ReservaConfig)

Resultado: breakdown detalhado sem salvar nada no banco (read-only).

Billing types suportados:
  FIXED                 — preço fixo por quantidade (sem multiplicador temporal)
  PER_DAY               — diária × dias; cada dia tarifado individualmente (tiered)
  PER_HOUR              — por hora × horas totais
  DAILY_PRORATED_HOURLY — 1ª diária inteira + pró-rata horário para horas excedentes
                          (modalidade camping / estadas com horário variável)
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Union

from app.extensions import db
from app.models.reservas import ReservaItem, ReservaConfig, BillingType
from app.models.calendario import GlobalEvent, TipoEvento
from sqlalchemy import or_


class ReservaPricingService:
    """Serviço de precificação — cálculos de carrinho puro, sem side effects."""

    @staticmethod
    def calculate(
        source_id: int,
        check_in_date: Union[date, datetime],
        check_out_date: Union[date, datetime],
        items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Calcula total da reserva com descontos e taxas.

        Aceita tanto `date` quanto `datetime` para check_in_date / check_out_date.
        Quando `datetime` é fornecido, a precisão de hora é usada pelo billing type
        DAILY_PRORATED_HOURLY. Os demais tipos (FIXED, PER_DAY, PER_HOUR) continuam
        operando normalmente com a parte de data extraída do datetime.

        Args:
            source_id:      ID da ReservaSource (venue).
            check_in_date:  Data (ou datetime) de entrada.
            check_out_date: Data (ou datetime) de saída.
            items:          Lista de dicts com {'item_id': int, 'quantity': int}.

        Returns:
            Dict com:
                - items_breakdown: lista detalhada de items com preço calculado
                - subtotal: soma dos items
                - discount_amount: desconto aplicado (early bird, etc.)
                - discount_details: dict explicando descontos
                - service_fee: taxa de serviço calculada
                - service_fee_details: dict com percent e amount
                - total: subtotal - desconto + taxa

        Raises:
            ValueError: Se item_id não existir, datas inválidas, billing_type desconhecido.
        """
        # ------------------------------------------------------------------ #
        # 0. Normalização de entrada — datetime interno unificado             #
        # ------------------------------------------------------------------ #
        # Converte date → datetime(date, 00:00:00) para cálculos de hora.
        # Datetime passado diretamente é usado com precisão total.
        _ci: datetime = (
            check_in_date
            if isinstance(check_in_date, datetime)
            else datetime.combine(check_in_date, time.min)
        )
        _co: datetime = (
            check_out_date
            if isinstance(check_out_date, datetime)
            else datetime.combine(check_out_date, time.min)
        )

        # Versões date puras para iteração de diárias e carregamento de feriados
        ci_date: date = _ci.date()
        co_date: date = _co.date()

        # ------------------------------------------------------------------ #
        # 1. Validações básicas                                               #
        # ------------------------------------------------------------------ #
        if not items:
            raise ValueError("Items list cannot be empty")

        if _ci > _co:
            raise ValueError("check_in_date não pode ser posterior a check_out_date.")

        # ------------------------------------------------------------------ #
        # 2. Pré-carrega feriados do range (uma única query)                  #
        # ------------------------------------------------------------------ #
        holiday_set = ReservaPricingService._load_holidays(ci_date, co_date)

        # ------------------------------------------------------------------ #
        # 3. Calcular base de cada item                                       #
        # ------------------------------------------------------------------ #
        items_breakdown: list[dict[str, Any]] = []
        subtotal = Decimal("0.00")

        for item_spec in items:
            item_id = item_spec.get("item_id")
            quantity = item_spec.get("quantity", 1)

            if not item_id:
                raise ValueError("Each item must have item_id")

            if quantity <= 0:
                raise ValueError(f"Quantity must be > 0 for item {item_id}")

            item = db.session.query(ReservaItem).filter_by(
                id=item_id, deleted_at=None
            ).first()

            if not item:
                raise ValueError(f"ReservaItem {item_id} not found or deleted")

            if item.category.source_id != source_id:
                raise ValueError(
                    f"Item {item_id} belongs to different source "
                    f"(expected {source_id}, got {item.category.source_id})"
                )

            # -------------------------------------------------------------- #
            # FIXED — preço fixo; tiered pricing por data de check-in         #
            # -------------------------------------------------------------- #
            if item.billing_type == BillingType.FIXED:
                item_price = ReservaPricingService._price_for_day(
                    ci_date, item, holiday_set
                )
                item_total = item_price * Decimal(quantity)
                items_breakdown.append({
                    "item_id": item_id,
                    "item_name": item.name,
                    "quantity": quantity,
                    "unit_price": float(item_price),
                    "billing_type": item.billing_type.value,
                    "num_days": None,
                    "item_total": float(item_total),
                })

            # -------------------------------------------------------------- #
            # PER_DAY — diária; cada dia tarifado individualmente (tiered)    #
            # -------------------------------------------------------------- #
            elif item.billing_type == BillingType.PER_DAY:
                daily_breakdown: dict[str, int] = {
                    "holiday_days": 0,
                    "weekend_days": 0,
                    "weekday_days": 0,
                }
                item_total = Decimal("0.00")
                current_day = ci_date
                while current_day < co_date:
                    day_price = ReservaPricingService._price_for_day(
                        current_day, item, holiday_set
                    )
                    item_total += day_price * Decimal(quantity)

                    if current_day in holiday_set:
                        daily_breakdown["holiday_days"] += 1
                    elif current_day.weekday() in (5, 6):
                        daily_breakdown["weekend_days"] += 1
                    else:
                        daily_breakdown["weekday_days"] += 1

                    current_day += timedelta(days=1)

                num_days = (co_date - ci_date).days
                items_breakdown.append({
                    "item_id": item_id,
                    "item_name": item.name,
                    "quantity": quantity,
                    "unit_price": None,  # varia por dia — ver daily_breakdown
                    "billing_type": item.billing_type.value,
                    "num_days": num_days,
                    "daily_breakdown": daily_breakdown,
                    "item_total": float(item_total),
                })

            # -------------------------------------------------------------- #
            # PER_HOUR — por hora; usa precisão de datetime quando disponível  #
            # -------------------------------------------------------------- #
            elif item.billing_type == BillingType.PER_HOUR:
                item_price = Decimal(str(item.price))
                num_hours = (_co - _ci).total_seconds() / 3600
                item_total = item_price * Decimal(quantity) * Decimal(str(num_hours))
                items_breakdown.append({
                    "item_id": item_id,
                    "item_name": item.name,
                    "quantity": quantity,
                    "unit_price": float(item_price),
                    "billing_type": item.billing_type.value,
                    "num_days": None,
                    "total_hours": round(num_hours, 4),
                    "item_total": float(item_total),
                })

            # -------------------------------------------------------------- #
            # DAILY_PRORATED_HOURLY — diária + pró-rata horário               #
            #                                                                  #
            # Lógica:                                                          #
            #   - Cobranças mínimas: 1 diária completa (primeiras 24h).        #
            #   - Horas excedentes: (tarifa / 24) por hora adicional.          #
            #   - Fórmula: se horas > 24 →                                    #
            #       total = tarifa + ((horas - 24) × (tarifa / 24))           #
            #   - A tarifa diária usa tiered pricing do dia de check-in        #
            #     (feriado > fim-de-semana > dia-útil).                        #
            #   - Requer datetime com hora para precisão sub-diária;           #
            #     com date puro, total_hours = dias × 24 (diárias inteiras).   #
            # ---------------------------------------------------------------- #
            elif item.billing_type == BillingType.DAILY_PRORATED_HOURLY:
                # Tarifa aplicável ao dia de check-in (tiered pricing)
                daily_rate = ReservaPricingService._price_for_day(
                    ci_date, item, holiday_set
                )

                # Duração total em horas (precisão de datetime)
                total_seconds = (_co - _ci).total_seconds()
                total_hours = total_seconds / 3600

                # Cálculo do total com pró-rata horário
                if total_hours <= 24:
                    # Dentro da primeira diária — cobra tarifa cheia × quantidade
                    unit_total = daily_rate
                else:
                    # Horas excedentes após a primeira diária completa
                    hourly_rate = daily_rate / Decimal("24")
                    extra_hours = Decimal(str(total_hours - 24))
                    unit_total = daily_rate + (extra_hours * hourly_rate)

                # Arredonda para 2 casas decimais (moeda) e aplica quantidade
                unit_total = unit_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                item_total = unit_total * Decimal(quantity)

                items_breakdown.append({
                    "item_id": item_id,
                    "item_name": item.name,
                    "quantity": quantity,
                    "unit_price": float(daily_rate),
                    "billing_type": item.billing_type.value,
                    "num_days": None,
                    "total_hours": round(total_hours, 4),
                    "unit_total": float(unit_total),
                    "item_total": float(item_total),
                })

            else:
                raise ValueError(f"Unknown billing_type: {item.billing_type}")

            subtotal += item_total

        # ------------------------------------------------------------------ #
        # 4. Descontos dinâmicos                                              #
        # ------------------------------------------------------------------ #
        discount_amount = Decimal("0.00")
        discount_details: dict[str, Any] = {}

        pricing_rules = ReservaPricingService._get_config_value(
            source_id, "pricing_rules", {}
        )

        if pricing_rules.get("early_bird_enabled"):
            early_bird_discount = ReservaPricingService._calculate_early_bird(
                ci_date, pricing_rules
            )
            if early_bird_discount:
                discount_amount += early_bird_discount["amount"]
                discount_details["early_bird"] = early_bird_discount

        if pricing_rules.get("flat_discount_percent"):
            flat_discount = subtotal * Decimal(
                str(pricing_rules["flat_discount_percent"]) or "0"
            ) / Decimal("100")
            if flat_discount > 0:
                discount_amount += flat_discount
                discount_details["flat_discount"] = {
                    "percent": pricing_rules["flat_discount_percent"],
                    "amount": float(flat_discount),
                }

        discount_amount = min(discount_amount, subtotal)

        # ------------------------------------------------------------------ #
        # 5. Taxas de serviço                                                 #
        # ------------------------------------------------------------------ #
        subtotal_after_discount = subtotal - discount_amount
        service_fee = Decimal("0.00")
        service_fee_details = None

        service_fee_percent = ReservaPricingService._get_config_value(
            source_id, "service_fee_percent", 0
        )
        if service_fee_percent:
            service_fee = subtotal_after_discount * Decimal(
                str(service_fee_percent)
            ) / Decimal("100")
            service_fee_details = {
                "percent": service_fee_percent,
                "amount": float(service_fee),
            }

        # ------------------------------------------------------------------ #
        # 6. Total final                                                       #
        # ------------------------------------------------------------------ #
        total = subtotal_after_discount + service_fee

        return {
            "items_breakdown": items_breakdown,
            "subtotal": float(subtotal),
            "discount_amount": float(discount_amount),
            "discount_details": discount_details,
            "service_fee": float(service_fee),
            "service_fee_details": service_fee_details,
            "total": float(total),
        }

    @staticmethod
    def _get_config_value(source_id: int, config_key: str, default: Any = None) -> Any:
        """Busca valor de config com fallback para configuração global (source_id=NULL).

        Args:
            source_id:  ID da fonte. Prioridade sobre config global.
            config_key: Chave de configuração a buscar.
            default:    Valor padrão quando a chave não existir em nenhuma camada.

        Returns:
            Valor da configuração ou `default` quando não encontrado.
        """
        config = db.session.query(ReservaConfig).filter_by(
            source_id=source_id, config_key=config_key
        ).first()

        if config:
            return config.config_value

        global_config = db.session.query(ReservaConfig).filter_by(
            source_id=None, config_key=config_key
        ).first()

        if global_config:
            return global_config.config_value

        return default

    @staticmethod
    def _load_holidays(check_in: date, check_out: date) -> set[date]:
        """Retorna conjunto de datas de feriado no intervalo [check_in, check_out).

        Consulta a tabela GlobalEvent uma única vez para todo o range, evitando
        N queries ao banco (uma por dia). Respeita feriados recorrentes anuais.

        Obedece ao mandato do CLAUDE.md: toda consulta de feriados deve usar
        CalendarService/GlobalEvent — nunca tabelas próprias de feriado por módulo.

        Args:
            check_in:  Primeira diária cobrada (inclusive).
            check_out: Último dia do booking (exclusive — checkout não é cobrado).

        Returns:
            Set de `date` que são feriados dentro do intervalo.
        """
        _HOLIDAY_TYPES = (TipoEvento.NATIONAL_HOLIDAY, TipoEvento.LOCAL_HOLIDAY)

        rows = (
            db.session.query(GlobalEvent.data_evento, GlobalEvent.recorrente_anual)
            .filter(
                GlobalEvent.tipo.in_(_HOLIDAY_TYPES),
                or_(
                    db.and_(
                        GlobalEvent.data_evento >= check_in,
                        GlobalEvent.data_evento < check_out,
                    ),
                    GlobalEvent.recorrente_anual.is_(True),
                ),
            )
            .all()
        )

        holiday_set: set[date] = set()
        current = check_in
        while current < check_out:
            for row_date, recorrente in rows:
                if recorrente:
                    if row_date.month == current.month and row_date.day == current.day:
                        holiday_set.add(current)
                        break
                else:
                    if row_date == current:
                        holiday_set.add(current)
                        break
            current += timedelta(days=1)

        return holiday_set

    @staticmethod
    def _price_for_day(day: date, item: ReservaItem, holiday_set: set[date]) -> Decimal:
        """Retorna o preço correto para um dia específico respeitando tiered pricing.

        Ordem de prioridade:
            1. Feriado   → item.price_holiday  (prioridade máxima)
            2. Fim de semana (Sáb=5, Dom=6) → item.price_weekend
            3. Dia de semana (Seg–Sex, weekday 0–4) → item.price_weekday
        Cada nível faz fallback para item.price quando o campo for NULL.
        Sexta-feira (weekday=4) é dia útil — NÃO é fim de semana.

        Usado por FIXED (check-in como referência), PER_DAY (cada diária),
        e DAILY_PRORATED_HOURLY (check-in como referência da tarifa base).

        Args:
            day:         Data de referência para o lookup de tarifa.
            item:        ReservaItem com os campos de preço opcionais.
            holiday_set: Conjunto de datas de feriado pré-carregado.

        Returns:
            Decimal com o preço aplicável para o dia.
        """
        base = Decimal(str(item.price))

        if day in holiday_set:
            return Decimal(str(item.price_holiday)) if item.price_holiday is not None else base

        if day.weekday() in (5, 6):  # 5=Sábado, 6=Domingo
            return Decimal(str(item.price_weekend)) if item.price_weekend is not None else base

        # Dias úteis: weekday 0 (Seg) a 4 (Sex)
        return Decimal(str(item.price_weekday)) if item.price_weekday is not None else base

    @staticmethod
    def _calculate_early_bird(check_in_date: date, pricing_rules: dict) -> dict | None:
        """Calcula desconto early bird se o booking for feito com antecedência suficiente.

        Estrutura esperada em pricing_rules:
        {
            "early_bird_enabled": true,
            "early_bird_days": 30,
            "early_bird_discount_percent": 10
        }

        Args:
            check_in_date: Data de check-in da reserva.
            pricing_rules: Dict de regras de precificação da ReservaConfig.

        Returns:
            Dict com detalhes do desconto (name, percent, days_in_advance,
            required_days, amount) ou None se o desconto não se aplicar.
        """
        if not pricing_rules.get("early_bird_enabled"):
            return None

        early_bird_days = pricing_rules.get("early_bird_days", 0)
        early_bird_discount_percent = pricing_rules.get("early_bird_discount_percent", 0)

        if early_bird_days <= 0 or early_bird_discount_percent <= 0:
            return None

        today = date.today()
        days_until_checkin = (check_in_date - today).days

        if days_until_checkin >= early_bird_days:
            return {
                "name": "Early Bird",
                "percent": early_bird_discount_percent,
                "days_in_advance": days_until_checkin,
                "required_days": early_bird_days,
            }

        return None
