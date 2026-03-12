# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
ReservaService — Business logic for the Reservas (Bookings) module.

This service handles all mutations and queries on the Reserva data model,
including create, list, detail, availability checks, and source/category
management.

No Flask imports — pure Python, Cython-ready for future compilation.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import contains_eager, selectinload

from app.core.audit import AuditService
from app.extensions import db
from app.models.reservas import (
    Reserva,
    ReservaCategory,
    ReservaItem,
    ReservaItemLink,
    ReservaOrigin,
    ReservaResource,
    ReservaSource,
    ReservaStatus,
)
from app.services.base import BaseService
from app.services.reserva_pricing_service import ReservaPricingService


class ReservaService(BaseService):
    """Serviço de gerenciamento de reservas (bookings)."""

    _CAMPOS_SNAPSHOT = [
        "id",
        "group_id",
        "version",
        "source_id",
        "category_id",
        "customer_name",
        "customer_document",
        "origin",
        "status",
        "check_in_date",
        "check_out_date",
        "expires_at",
        "subtotal_amount",
        "discount_amount",
        "service_fee_amount",
        "total_amount",
    ]

    @classmethod
    def criar(
        cls,
        source_name: str,
        category_name: str,
        customer_name: str,
        customer_document: str | None,
        origin: str | ReservaOrigin,
        check_in_date: date,
        check_out_date: date | None,
        items_payload: list[dict],
        metadata_info: dict | None = None,
        *,
        ator_id: int | None = None,
    ) -> Reserva:
        """Cria uma nova reserva com itens associados e validação de preço server-side.

        Implementa a lógica de booking com:
        - Lookup ou criação dinâmica de fonte e categoria
        - Validação de disponibilidade de estoque
        - Server-side pricing validation via ReservaPricingService (anti-fraud)
        - Soft lock por 15 minutos (expires_at)
        - Versioning (group_id + version=1)
        - Logging de auditoria com snapshots de preço

        Server-side Pricing Validation (Double-Check):
        Antes de persistir, o método:
        1. Chama ReservaPricingService.calculate() para calcular o preço correto
        2. Compara o total calculado contra o total enviado pelo frontend
        3. Se a diferença for > 0.01, levanta ValueError (divergência de preço)
        4. Se válido, salva os snapshots de preço na Reserva e ReservaItemLink

        Args:
            source_name: Nome da fonte/venue (cria se não existir)
            category_name: Nome da categoria dentro da fonte
            customer_name: Nome completo do cliente
            customer_document: CPF ou CNPJ (opcional)
            origin: ReservaOrigin.WEB ou ReservaOrigin.BALCAO
            check_in_date: Data de check-in
            check_out_date: Data de check-out (opcional)
            items_payload: Lista de dicts com "item_id", "quantity", "price_override" (total esperado do frontend)
            metadata_info: Dicionário de metadados genéricos adicionais (opcional)
            ator_id: ID do usuário fazendo a ação (para auditoria)

        Returns:
            Instância de Reserva persistida no banco de dados com snapshots de preço.

        Raises:
            ValueError: Se validação falhar (campos obrigatórios, datas, itens, ou divergência de preço)
        """
        # 1. Validações básicas
        cls._require(source_name, "source_name")
        cls._require(category_name, "category_name")
        cls._require(customer_name, "customer_name")

        # 2. Validar origin
        if isinstance(origin, str):
            try:
                origin_enum = ReservaOrigin[origin.upper()]
            except KeyError:
                raise ValueError(f"origin deve ser 'WEB' ou 'BALCAO', recebido: {origin}")
        else:
            origin_enum = origin

        # 3. Validar datas
        if check_out_date and check_out_date < check_in_date:
            raise ValueError(
                "check_out_date deve ser igual ou posterior a check_in_date."
            )

        # 4. Validar itens_payload não está vazio
        if not items_payload:
            raise ValueError("A reserva deve conter ao menos um item.")

        # 5. Source lookup-or-create
        source = db.session.query(ReservaSource).filter(
            ReservaSource.name == source_name,
            ReservaSource.deleted_at.is_(None),
        ).first()

        if not source:
            try:
                source = ReservaSource(name=source_name)
                db.session.add(source)
                db.session.flush()  # triggers RBAC event listener
            except IntegrityError:
                db.session.rollback()
                source = db.session.query(ReservaSource).filter_by(
                    name=source_name
                ).first()
                if not source:
                    raise ValueError(f"Falha ao criar/recuperar fonte '{source_name}'.")

        # 6. Category lookup-or-create within source
        category = db.session.query(ReservaCategory).filter(
            ReservaCategory.source_id == source.id,
            ReservaCategory.name == category_name,
            ReservaCategory.deleted_at.is_(None),
        ).first()

        if not category:
            try:
                category = ReservaCategory(source_id=source.id, name=category_name)
                db.session.add(category)
                db.session.flush()
            except IntegrityError:
                db.session.rollback()
                category = db.session.query(ReservaCategory).filter(
                    ReservaCategory.source_id == source.id,
                    ReservaCategory.name == category_name,
                ).first()
                if not category:
                    raise ValueError(
                        f"Falha ao criar/recuperar categoria '{category_name}'."
                    )

        # 7. Process items and validate stock
        validated_items = []
        seen_item_ids = set()
        frontend_total_price = Decimal("0.00")
        # Acumulador de consumo por recurso neste payload (previne overbooking
        # quando múltiplos itens do mesmo recurso estão no mesmo pedido)
        resource_consumed_in_payload: dict[int, int] = {}

        for entry in items_payload:
            item_id = entry.get("item_id")
            quantity = entry.get("quantity", 1)
            price_override = entry.get("price_override")

            # Check for duplicates
            if item_id in seen_item_ids:
                raise ValueError(
                    "Itens duplicados no payload: use um único entry por item_id."
                )
            seen_item_ids.add(item_id)

            # Fetch item
            item = db.session.query(ReservaItem).filter(
                ReservaItem.id == item_id,
                ReservaItem.deleted_at.is_(None),
            ).first()

            if not item:
                raise ValueError(f"Item com ID {item_id} não encontrado.")

            # price_override is required
            if not price_override:
                raise ValueError(
                    f"Item {item_id}: campo 'price_override' é obrigatório."
                )

            # Validate stock if not unlimited — passa consumo acumulado do mesmo
            # recurso já processado neste payload para evitar overbooking intra-request
            if item.resource and item.resource.stock_quantity is not None:
                extra = resource_consumed_in_payload.get(item.resource_id, 0)
                cls._verificar_estoque(
                    item, check_in_date, check_out_date, quantity,
                    extra_consumed=extra,
                )
                resource_consumed_in_payload[item.resource_id] = extra + quantity

            price_override_decimal = Decimal(str(price_override))
            frontend_total_price += price_override_decimal

            validated_items.append({
                "item": item,
                "quantity": quantity,
                "price_override": price_override_decimal,
            })

        # 8. Server-side pricing validation (Anti-Fraud)
        # Call ReservaPricingService to calculate the correct total
        pricing_result = ReservaPricingService.calculate(
            source_id=source.id,
            check_in_date=check_in_date,
            check_out_date=check_out_date or check_in_date,
            items=[{"item_id": entry["item"].id, "quantity": entry["quantity"]}
                   for entry in validated_items],
        )

        server_total = Decimal(str(pricing_result["total"]))

        # Compare frontend total against server-calculated total
        # Allow tolerance of 0.01 for floating-point rounding
        price_difference = abs(server_total - frontend_total_price)
        if price_difference > Decimal("0.01"):
            raise ValueError(
                f"Divergência de preço: O valor calculado pelo servidor ({float(server_total):.2f}) "
                f"difere do valor enviado ({float(frontend_total_price):.2f}). "
                f"Diferença: {float(price_difference):.2f}."
            )

        # 9. Create Reserva with pricing snapshots
        group_id = str(uuid.uuid4())
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)

        reserva = Reserva(
            group_id=group_id,
            version=1,
            source_id=source.id,
            category_id=category.id,
            customer_name=customer_name,
            customer_document=customer_document,
            origin=origin_enum,
            status=ReservaStatus.PENDING,
            check_in_date=check_in_date,
            check_out_date=check_out_date,
            expires_at=expires_at,
            metadata_info=metadata_info,
            # Store pricing snapshots from server calculation
            subtotal_amount=Decimal(str(pricing_result["subtotal"])),
            discount_amount=Decimal(str(pricing_result["discount_amount"])),
            service_fee_amount=Decimal(str(pricing_result["service_fee"])),
            total_amount=server_total,
        )
        db.session.add(reserva)
        db.session.flush()  # get PK

        # 10. Create ReservaItemLink rows with pricing snapshots
        # Map item_id to its breakdown from pricing service
        breakdown_map = {item["item_id"]: item for item in pricing_result["items_breakdown"]}

        for entry in validated_items:
            item_id = entry["item"].id
            breakdown = breakdown_map.get(item_id, {})

            link = ReservaItemLink(
                reserva_id=reserva.id,
                item_id=item_id,
                quantity=entry["quantity"],
                locked_price=entry["price_override"],
                # Store pricing breakdown from server calculation
                unit_price=Decimal(str(breakdown.get("unit_price", 0))),
                item_total=Decimal(str(breakdown.get("item_total", 0))),
            )
            db.session.add(link)

        db.session.flush()

        # 10. Log to audit trail
        AuditService.log_create(
            "reservas",
            entity_id=reserva.id,
            new_state=cls._snapshot(reserva, cls._CAMPOS_SNAPSHOT),
            actor_id=ator_id,
        )

        db.session.commit()
        return reserva

    @classmethod
    def listar(
        cls,
        *,
        source_id: int | None = None,
        categoria_id: int | None = None,
        status: str | None = None,
        q: str | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> tuple[list[Reserva], int]:
        """Lista reservas ativas com filtros e paginação.

        Args:
            source_id: Filtro por ID da fonte (opcional)
            categoria_id: Filtro por ID de categoria (opcional)
            status: Filtro por status (PENDING, PAID, CANCELED, COMPLETED)
            q: Busca livre por nome, CPF ou telefone do cliente
            page: Número da página (começa em 1)
            per_page: Quantidade de itens por página

        Returns:
            Tupla (lista de Reserva, total de registros)

        Raises:
            ValueError: Se status inválido
        """
        # Base filter: deleted_at IS NULL AND status != ARCHIVED_VERSION
        query = db.session.query(Reserva).filter(
            Reserva.deleted_at.is_(None),
            Reserva.status != ReservaStatus.ARCHIVED_VERSION,
        )

        # Apply optional filters
        if source_id:
            query = query.filter(Reserva.source_id == source_id)

        if categoria_id:
            query = query.filter(Reserva.category_id == categoria_id)

        if status:
            # Validate status is a valid enum value
            try:
                status_enum = ReservaStatus[status.upper()]
                query = query.filter(Reserva.status == status_enum)
            except KeyError:
                raise ValueError(f"Status inválido: {status}")

        if q:
            q_filter = f"%{q}%"
            query = query.filter(
                or_(
                    Reserva.customer_name.ilike(q_filter),
                    Reserva.customer_document.ilike(q_filter),
                    func.json_unquote(
                        func.json_extract(Reserva.metadata_info, "$.telefone")
                    ).ilike(q_filter),
                )
            )

        # Count total
        total = query.count()

        # Apply ordering and pagination
        reservas = (
            query.order_by(Reserva.criado_em.desc())
            .limit(per_page)
            .offset((page - 1) * per_page)
            .all()
        )

        return reservas, total

    @classmethod
    def detalhe(cls, reserva_id: int) -> Reserva:
        """Retorna os detalhes completos de uma reserva específica.

        Args:
            reserva_id: ID da reserva a recuperar

        Returns:
            Instância de Reserva com itens carregados

        Raises:
            ValueError: Se reserva não encontrada ou foi deletada
        """
        reserva = db.session.get(Reserva, reserva_id)

        if not reserva or reserva.deleted_at is not None:
            raise ValueError("Reserva não encontrada.")

        return reserva

    @classmethod
    def historico_versoes(cls, reserva_id: int) -> list[Reserva]:
        """Retorna todas as versões de uma reserva ordenadas da mais antiga para a mais recente.

        Busca o group_id da reserva indicada e recupera todas as linhas que
        compartilham esse group_id, incluindo versões arquivadas e canceladas.
        Versões soft-deletadas (deleted_at IS NOT NULL) também são incluídas
        para garantir rastreabilidade completa do histórico.

        Args:
            reserva_id: ID de qualquer versão da reserva (atual ou arquivada).

        Returns:
            Lista de Reserva ordenada por version ASC (v1 primeiro, vN atual por último).
            Itens (ReservaItemLink) são carregados via selectinload.

        Raises:
            ValueError: Se nenhuma reserva for encontrada com o ID informado.
        """
        # Busca a reserva alvo — aceita qualquer status (inclusive ARCHIVED_VERSION)
        reserva_ref = db.session.get(Reserva, reserva_id)
        if not reserva_ref:
            raise ValueError("Reserva não encontrada.")

        versoes = (
            db.session.query(Reserva)
            .filter(Reserva.group_id == reserva_ref.group_id)
            .options(selectinload(Reserva.items).selectinload(ReservaItemLink.item))
            .order_by(Reserva.version.asc())
            .all()
        )
        return versoes

    @classmethod
    def atualizar(
        cls,
        reserva_id: int,
        *,
        items_payload: list[dict],
        metadata_info: dict | None = None,
        customer_name: str | None = None,
        customer_document: str | None = None,
        check_in_date: date | None = None,
        check_out_date: date | None = None,
        ator_id: int | None = None,
    ) -> Reserva:
        """Atualiza uma reserva criando nova versão imutável (group_id + version+1).

        Implementa o padrão de versionamento: a versão anterior é arquivada com
        status=ARCHIVED_VERSION e uma nova linha é inserida com version incrementado,
        preservando o group_id original para rastreabilidade histórica.

        Se o total recalculado for diferente do anterior e o status era PAID,
        o sistema automaticamente rebaixa para PENDING (cliente deve diferença).

        Args:
            reserva_id: ID da versão atual da reserva a ser editada.
            items_payload: Lista de dicts com 'item_id', 'quantity', 'price_override'.
            metadata_info: Metadados adicionais (opcional; sobrescreve o anterior se fornecido).
            customer_name: Novo nome do cliente (opcional; copia anterior se omitido).
            customer_document: Novo CPF/CNPJ do cliente (opcional).
            check_in_date: Nova data de check-in (opcional).
            check_out_date: Nova data de check-out (opcional).
            ator_id: ID do usuário executando a ação (para auditoria).

        Returns:
            Nova instância de Reserva persistida (versão N+1).

        Raises:
            ValueError: Se reserva não encontrada, deletada ou já arquivada.
        """
        reserva_anterior = db.session.get(Reserva, reserva_id)

        if not reserva_anterior or reserva_anterior.deleted_at is not None:
            raise ValueError("Reserva não encontrada.")

        if reserva_anterior.status == ReservaStatus.ARCHIVED_VERSION:
            raise ValueError("Não é possível editar uma versão arquivada.")

        snapshot_anterior = cls._snapshot(reserva_anterior, cls._CAMPOS_SNAPSHOT)

        # Resolver datas efetivas (override ou herdar do anterior)
        efetivo_check_in = check_in_date if check_in_date is not None else reserva_anterior.check_in_date
        efetivo_check_out = check_out_date if check_out_date is not None else (reserva_anterior.check_out_date or reserva_anterior.check_in_date)

        # Recalcular preço server-side
        if items_payload:
            item_ids = [it["item_id"] for it in items_payload]
            first_item = db.session.get(ReservaItem, item_ids[0])
            source_id = first_item.category.source_id if first_item else reserva_anterior.source_id

            pricing = ReservaPricingService.calculate(
                source_id=source_id,
                check_in_date=efetivo_check_in,
                check_out_date=efetivo_check_out,
                items=items_payload,
            )
            frontend_total = sum(
                float(it.get("price_override", 0)) for it in items_payload
            )
            server_total = pricing["total"]
            if abs(frontend_total - server_total) > 0.01:
                raise ValueError(
                    f"Divergência de preço: calculado R$ {server_total:.2f}, "
                    f"enviado R$ {frontend_total:.2f}."
                )
        else:
            pricing = None

        # Arquivar versão anterior
        reserva_anterior.status = ReservaStatus.ARCHIVED_VERSION

        # Determinar novo total para análise de status
        novo_total = Decimal(str(pricing["total"])) if pricing else reserva_anterior.total_amount
        total_anterior = reserva_anterior.total_amount or Decimal("0")

        # Criar nova versão
        nova = Reserva(
            group_id=reserva_anterior.group_id,
            version=reserva_anterior.version + 1,
            source_id=reserva_anterior.source_id,
            category_id=reserva_anterior.category_id,
            customer_name=customer_name if customer_name else reserva_anterior.customer_name,
            customer_document=customer_document if customer_document is not None else reserva_anterior.customer_document,
            origin=reserva_anterior.origin,
            status=ReservaStatus.PENDING,  # provisório; corrigido abaixo
            check_in_date=efetivo_check_in,
            check_out_date=efetivo_check_out,
            expires_at=reserva_anterior.expires_at,
            metadata_info=metadata_info if metadata_info is not None else reserva_anterior.metadata_info,
            subtotal_amount=Decimal(str(pricing["subtotal"])) if pricing else reserva_anterior.subtotal_amount,
            discount_amount=Decimal(str(pricing["discount_amount"])) if pricing else reserva_anterior.discount_amount,
            service_fee_amount=Decimal(str(pricing["service_fee"])) if pricing else reserva_anterior.service_fee_amount,
            total_amount=novo_total,
        )
        # Herdar status anterior; rebaixar PAID→PENDING se total aumentou
        status_anterior = snapshot_anterior.get("status")
        try:
            status_herdado = ReservaStatus[status_anterior] if status_anterior else ReservaStatus.PENDING
        except KeyError:
            status_herdado = ReservaStatus.PENDING

        if (
            status_herdado == ReservaStatus.PAID
            and pricing
            and novo_total > total_anterior + Decimal("0.01")
        ):
            nova.status = ReservaStatus.PENDING
        else:
            nova.status = status_herdado

        db.session.add(nova)
        db.session.flush()

        # Migrar item links se não foram fornecidos novos
        if items_payload:
            for it in items_payload:
                item = db.session.get(ReservaItem, it["item_id"])
                if not item:
                    raise ValueError(f"Item {it['item_id']} não encontrado.")
                link = ReservaItemLink(
                    reserva_id=nova.id,
                    item_id=it["item_id"],
                    quantity=it.get("quantity", 1),
                    locked_price=Decimal(str(it.get("price_override", item.price))),
                )
                db.session.add(link)
        else:
            for link_anterior in reserva_anterior.items:
                if link_anterior.deleted_at is None:
                    novo_link = ReservaItemLink(
                        reserva_id=nova.id,
                        item_id=link_anterior.item_id,
                        quantity=link_anterior.quantity,
                        locked_price=link_anterior.locked_price,
                        unit_price=link_anterior.unit_price,
                        item_total=link_anterior.item_total,
                    )
                    db.session.add(novo_link)

        snapshot_novo = cls._snapshot(nova, cls._CAMPOS_SNAPSHOT)
        AuditService.log_update(
            "reservas",
            entity_id=nova.id,
            previous_state=snapshot_anterior,
            new_state=snapshot_novo,
            actor_id=ator_id,
        )

        db.session.commit()
        return nova

    @classmethod
    def cancelar(
        cls,
        reserva_id: int,
        *,
        motivo: str | None = None,
        ator_id: int | None = None,
    ) -> Reserva:
        """Cancela uma reserva criando nova versão com status=CANCELED.

        Preserva o histórico de versões — a versão anterior é arquivada e
        uma nova linha com status CANCELED é inserida.

        Args:
            reserva_id: ID da reserva ativa a ser cancelada.
            motivo: Motivo do cancelamento (armazenado em metadata_info).
            ator_id: ID do usuário executando a ação (para auditoria).

        Returns:
            Nova instância de Reserva com status=CANCELED.

        Raises:
            ValueError: Se reserva não encontrada, deletada ou já cancelada.
        """
        reserva = db.session.get(Reserva, reserva_id)

        if not reserva or reserva.deleted_at is not None:
            raise ValueError("Reserva não encontrada.")

        if reserva.status == ReservaStatus.CANCELED:
            raise ValueError("Reserva já está cancelada.")

        if reserva.status == ReservaStatus.ARCHIVED_VERSION:
            raise ValueError("Não é possível cancelar uma versão arquivada.")

        snapshot_anterior = cls._snapshot(reserva, cls._CAMPOS_SNAPSHOT)

        reserva.status = ReservaStatus.ARCHIVED_VERSION

        nova_meta = dict(reserva.metadata_info or {})
        if motivo:
            nova_meta["motivo_cancelamento"] = motivo

        nova = Reserva(
            group_id=reserva.group_id,
            version=reserva.version + 1,
            source_id=reserva.source_id,
            category_id=reserva.category_id,
            customer_name=reserva.customer_name,
            customer_document=reserva.customer_document,
            origin=reserva.origin,
            status=ReservaStatus.CANCELED,
            check_in_date=reserva.check_in_date,
            check_out_date=reserva.check_out_date,
            expires_at=reserva.expires_at,
            metadata_info=nova_meta,
            subtotal_amount=reserva.subtotal_amount,
            discount_amount=reserva.discount_amount,
            service_fee_amount=reserva.service_fee_amount,
            total_amount=reserva.total_amount,
        )
        db.session.add(nova)
        db.session.flush()

        for link in reserva.items:
            if link.deleted_at is None:
                novo_link = ReservaItemLink(
                    reserva_id=nova.id,
                    item_id=link.item_id,
                    quantity=link.quantity,
                    locked_price=link.locked_price,
                    unit_price=link.unit_price,
                    item_total=link.item_total,
                )
                db.session.add(novo_link)

        snapshot_novo = cls._snapshot(nova, cls._CAMPOS_SNAPSHOT)
        AuditService.log_update(
            "reservas",
            entity_id=nova.id,
            previous_state=snapshot_anterior,
            new_state=snapshot_novo,
            actor_id=ator_id,
        )

        db.session.commit()
        return nova

    @classmethod
    def deletar(
        cls,
        reserva_id: int,
        *,
        ator_id: int | None = None,
    ) -> None:
        """Soft-deleta uma reserva definindo deleted_at (nunca remove a linha).

        Aplica soft delete em todas as versões do mesmo group_id para
        garantir que o histórico completo seja oculto consistentemente.
        Registra AuditService.log_delete() com snapshot da versão ativa.

        Args:
            reserva_id: ID da reserva a ser deletada.
            ator_id: ID do usuário executando a ação (para auditoria).

        Raises:
            ValueError: Se reserva não encontrada ou já deletada.
        """
        reserva = db.session.get(Reserva, reserva_id)

        if not reserva or reserva.deleted_at is not None:
            raise ValueError("Reserva não encontrada.")

        snapshot = cls._snapshot(reserva, cls._CAMPOS_SNAPSHOT)

        agora = datetime.now(timezone.utc)

        # Soft-deleta todas as versões do mesmo grupo
        todas_versoes = db.session.query(Reserva).filter(
            Reserva.group_id == reserva.group_id,
            Reserva.deleted_at.is_(None),
        ).all()

        for versao in todas_versoes:
            versao.deleted_at = agora

        AuditService.log_delete(
            "reservas",
            entity_id=reserva_id,
            previous_state=snapshot,
            actor_id=ator_id,
        )

        db.session.commit()

    @classmethod
    def listar_fontes(cls) -> list[ReservaSource]:
        """Lista todas as fontes (venues) ativas com suas categorias.

        Retorna apenas fontes com `deleted_at IS NULL` e `is_active=True`,
        com categorias ativas aninhadas.

        Returns:
            Lista de ReservaSource com categorias não deletadas carregadas
        """
        sources = (
            db.session.query(ReservaSource)
            .outerjoin(ReservaSource.categories)
            .options(contains_eager(ReservaSource.categories))
            .filter(
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active == True,
                or_(
                    ReservaCategory.deleted_at.is_(None),
                    ReservaCategory.id.is_(None),
                ),
            )
            .order_by(ReservaSource.name)
            .all()
        )

        return sources

    @staticmethod
    def catalogo(source_id: int | None = None) -> list[dict]:
        """Retorna catálogo público de fontes, categorias e itens disponíveis.

        Usado pelo endpoint público GET /reservas/api/public/catalogo.
        Não expõe quantidades de estoque — apenas exclui itens esgotados.

        Regras de inclusão de itens:
          - Incluído: sem resource vinculado (resource_id IS NULL)
          - Incluído: resource com stock_quantity IS NULL (ilimitado)
          - Incluído: resource com stock_quantity > 0
          - Excluído: resource com stock_quantity = 0 (esgotado)

        Args:
            source_id: Se informado, filtra pela fonte específica. Se None,
                       retorna todas as fontes ativas.

        Returns:
            Lista de dicts no formato:
            [{"id": int, "name": str, "categories": [{"id": int, "name": str,
            "items": [{"id": int, "name": str, "price": float,
            "billing_type": str, "requires_deposit": bool}]}]}]
        """
        source_query = (
            db.session.query(ReservaSource)
            .filter(
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active == True,
            )
            .options(
                selectinload(ReservaSource.categories)
                .selectinload(ReservaCategory.items)
                .selectinload(ReservaItem.resource)
            )
            .order_by(ReservaSource.name)
        )

        if source_id is not None:
            source_query = source_query.filter(ReservaSource.id == source_id)

        sources = source_query.all()

        result = []
        for source in sources:
            categories_out = []
            for category in source.categories:
                if category.deleted_at is not None:
                    continue
                items_out = []
                for item in category.items:
                    if item.deleted_at is not None:
                        continue
                    # Excluir itens cujo resource existe e está esgotado (stock_quantity == 0)
                    if item.resource is not None and item.resource.stock_quantity == 0:
                        continue
                    items_out.append({
                        "id": item.id,
                        "internal_slug": item.internal_slug,
                        "name": item.name,
                        "price": float(item.price),
                        "billing_type": item.billing_type.value,
                        "requires_deposit": item.requires_deposit,
                    })
                categories_out.append({
                    "id": category.id,
                    "name": category.name,
                    "items": items_out,
                })
            result.append({
                "id": source.id,
                "name": source.name,
                "categories": categories_out,
            })

        return result

    @classmethod
    def verificar_disponibilidade(
        cls,
        category_id: int,
        check_in: date,
        check_out: date,
    ) -> list[dict]:
        """Calcula a disponibilidade de itens em uma categoria para um período.

        Implementa o motor de disponibilidade: para cada item global,
        calcula estoque consumido por reservas ativas que sobrepõem
        o período solicitado.

        Regras:
        - Respeita `stock_quantity = NULL` como estoque infinito
        - Ignora reservas CANCELED e ARCHIVED_VERSION
        - PENDING incluso apenas se expires_at > agora
        - PAID sempre incluído

        Args:
            category_id: ID da categoria a verificar
            check_in: Data de início (YYYY-MM-DD)
            check_out: Data de término (YYYY-MM-DD)

        Returns:
            Lista de dicts com {"item_id", "name", "billing_type", "requires_deposit",
                                "stock_quantity", "consumed", "available"}
        """
        # Validate dates
        if check_out < check_in:
            raise ValueError("check_out deve ser >= check_in.")

        # Find overlapping reservas
        effective_checkout = func.coalesce(Reserva.check_out_date, Reserva.check_in_date)
        req_out_effective = check_out

        overlapping_ids = (
            db.session.query(Reserva.id)
            .filter(
                Reserva.category_id == category_id,
                Reserva.deleted_at.is_(None),
                Reserva.status != ReservaStatus.ARCHIVED_VERSION,
                Reserva.status != ReservaStatus.CANCELED,
                or_(
                    and_(
                        Reserva.status == ReservaStatus.PENDING,
                        Reserva.expires_at > datetime.now(timezone.utc),
                    ),
                    Reserva.status == ReservaStatus.PAID,
                ),
                Reserva.check_in_date <= req_out_effective,
                effective_checkout >= check_in,
            )
            .all()
        )

        overlapping_ids_list = [row.id for row in overlapping_ids]

        # Agregar consumo por item_id a partir das reservas sobrepostas
        item_consumed_map: dict[int, int] = {}
        if overlapping_ids_list:
            rows = (
                db.session.query(
                    ReservaItemLink.item_id,
                    func.sum(ReservaItemLink.quantity).label("total_consumed"),
                )
                .filter(
                    ReservaItemLink.reserva_id.in_(overlapping_ids_list),
                    ReservaItemLink.deleted_at.is_(None),
                )
                .group_by(ReservaItemLink.item_id)
                .all()
            )
            item_consumed_map = {row.item_id: row.total_consumed for row in rows}

        # Fetch all active items in the category
        items = db.session.query(ReservaItem).filter(
            ReservaItem.category_id == category_id,
            ReservaItem.deleted_at.is_(None)
        ).all()

        # Construir mapa de consumo por recurso (resource_id → total consumido),
        # somando o consumo de todos os itens irmãos que compartilham o mesmo recurso.
        # Isso garante que o campo "consumed" e "available" reflitam o pool real
        # de capacidade, e não apenas o consumo de uma única tarifa.
        resource_consumed_map: dict[int, int] = {}
        for item in items:
            if item.resource_id is not None and item.id in item_consumed_map:
                resource_consumed_map[item.resource_id] = (
                    resource_consumed_map.get(item.resource_id, 0)
                    + item_consumed_map[item.id]
                )

        # Build result
        result = []
        for item in items:
            stock = item.resource.stock_quantity if item.resource else None

            if item.resource_id is not None:
                # Consumo agregado ao nível do recurso (todos os itens irmãos)
                consumed = resource_consumed_map.get(item.resource_id, 0)
            else:
                # Item sem recurso compartilhado: consumo individual
                consumed = item_consumed_map.get(item.id, 0)

            available = (
                None
                if stock is None
                else max(0, stock - consumed)
            )

            result.append({
                "item_id": item.id,
                "name": item.name,
                "billing_type": item.billing_type.value,
                "requires_deposit": item.requires_deposit,
                "stock_quantity": stock,
                "consumed": consumed,
                "available": available,
            })

        return result

    @classmethod
    def _verificar_estoque(
        cls,
        item: ReservaItem,
        check_in: date,
        check_out: date | None,
        requested_qty: int,
        extra_consumed: int = 0,
    ) -> None:
        """Verifica se há estoque suficiente no recurso compartilhado para um período.

        Agrega o consumo de TODOS os itens que referenciam o mesmo ReservaResource,
        evitando overbooking quando múltiplas tarifas (ex: Inteira + Meia) compartilham
        o mesmo pool físico de capacidade.

        Utiliza a mesma lógica de sobreposição de datas que `verificar_disponibilidade`.

        Args:
            item: ReservaItem a verificar (usado para obter resource_id e stock)
            check_in: Data de início
            check_out: Data de término (ou None para 1 dia)
            requested_qty: Quantidade solicitada para este item
            extra_consumed: Quantidade já consumida por itens anteriores no mesmo
                payload de criação (acumulação intra-requisição). Padrão: 0.

        Raises:
            ValueError: Se estoque insuficiente no recurso compartilhado
        """
        stock = item.resource.stock_quantity if item.resource else None

        if stock is None:
            # Estoque infinito
            return

        resource_id = item.resource_id

        # Encontrar todos os item_ids que compartilham o mesmo recurso
        sibling_ids = [
            row.id
            for row in db.session.query(ReservaItem.id).filter(
                ReservaItem.resource_id == resource_id,
                ReservaItem.deleted_at.is_(None),
            ).all()
        ]

        # Encontrar reservas com sobreposição de datas
        effective_checkout = func.coalesce(Reserva.check_out_date, Reserva.check_in_date)
        req_out_effective = check_out or check_in

        overlapping_ids = (
            db.session.query(Reserva.id)
            .filter(
                Reserva.deleted_at.is_(None),
                Reserva.status != ReservaStatus.ARCHIVED_VERSION,
                Reserva.status != ReservaStatus.CANCELED,
                or_(
                    and_(
                        Reserva.status == ReservaStatus.PENDING,
                        Reserva.expires_at > datetime.now(timezone.utc),
                    ),
                    Reserva.status == ReservaStatus.PAID,
                ),
                Reserva.check_in_date <= req_out_effective,
                effective_checkout >= check_in,
            )
            .all()
        )

        overlapping_ids_list = [row.id for row in overlapping_ids]

        # Agregar consumo de TODOS os itens irmãos (mesmo recurso)
        consumed = 0
        if overlapping_ids_list and sibling_ids:
            row = (
                db.session.query(
                    func.sum(ReservaItemLink.quantity).label("total"),
                )
                .filter(
                    ReservaItemLink.reserva_id.in_(overlapping_ids_list),
                    ReservaItemLink.item_id.in_(sibling_ids),
                    ReservaItemLink.deleted_at.is_(None),
                )
                .first()
            )
            consumed = row.total or 0

        # Verificar disponibilidade considerando consumo intra-payload
        total_needed = consumed + extra_consumed + requested_qty
        if total_needed > stock:
            resource_name = item.resource.name
            available = max(0, stock - consumed - extra_consumed)
            raise ValueError(
                f"Estoque insuficiente para o recurso '{resource_name}'. "
                f"Disponível: {available}, solicitado: {requested_qty}."
            )
