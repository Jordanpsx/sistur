# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""AIToolsService — ferramentas internas para a IA do Sistur.

As ferramentas são wrappers finos sobre services/policies existentes e rodam
in-process. Elas não importam Flask, não leem sessão e sempre recebem
`ActorContext` explicitamente para garantir que a IA opere com permissões iguais
ou menores que as do operador.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import func

from app.core.access_policy import ActorContext, ReservaAccessPolicy
from app.extensions import db
from app.models.reservas import Reserva, ReservaCategory, ReservaItem, ReservaSource
from app.services.reserva_service import ReservaService


class AIToolsService:
    """Registro e execução de tools internas de IA.

    Nesta fase inicial, o service expõe apenas ferramentas read-only de Reservas.
    Mutações devem ser adicionadas em fases posteriores, com confirmação humana e
    auditoria explícita.
    """

    _RESERVAS_MAX_PER_PAGE = 20

    @classmethod
    def reservas_tool_schemas(cls) -> list[dict[str, Any]]:
        """Retorna schemas OpenAI das tools read-only de Reservas.

        Returns:
            Lista no formato aceito por `chat.completions.create(tools=...)`.
        """
        return [
            {
                "type": "function",
                "function": {
                    "name": "buscar_reservas",
                    "description": (
                        "Busca reservas visíveis ao operador logado. Respeita "
                        "escopo por venue e remove campos sensíveis sem permissão."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "q": {
                                "type": "string",
                                "description": "Busca por nome, documento ou telefone.",
                            },
                            "source_id": {
                                "type": "integer",
                                "description": "Filtra por ID da venue/fonte.",
                            },
                            "status": {
                                "type": "string",
                                "description": "Status da reserva, como PENDING ou PAID.",
                            },
                            "page": {"type": "integer", "minimum": 1},
                            "per_page": {"type": "integer", "minimum": 1, "maximum": 20},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "detalhar_reserva",
                    "description": (
                        "Obtém detalhes de uma reserva visível ao operador. "
                        "Campos de contato, financeiro e pagamento são redigidos "
                        "conforme as permissões do operador."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "reserva_id": {
                                "type": "integer",
                                "description": "ID da reserva no Sistur.",
                            },
                        },
                        "required": ["reserva_id"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "listar_itens_reserva",
                    "description": (
                        "Lista itens/catálogos de reserva por venue e categoria. "
                        "Preços aparecem somente quando o operador pode ver dados financeiros."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "source_id": {
                                "type": "integer",
                                "description": "Filtra por ID da venue/fonte.",
                            },
                            "source_name": {
                                "type": "string",
                                "description": "Filtra por nome exato da venue/fonte.",
                            },
                            "category_name": {
                                "type": "string",
                                "description": "Filtra por nome exato da categoria.",
                            },
                            "include_hidden": {
                                "type": "boolean",
                                "description": "Inclui itens ocultos do bot quando permitido.",
                            },
                        },
                    },
                },
            },
        ]

    @classmethod
    def reservas_dispatch(cls, actor: ActorContext) -> dict[str, Callable[..., dict[str, Any]]]:
        """Monta o mapa nome → callable para o `LLMService`.

        Args:
            actor: Contexto de autorização do operador logado.

        Returns:
            Dicionário com funções já fechadas sobre o `actor`.
        """
        return {
            "buscar_reservas": lambda **kwargs: cls.buscar_reservas(actor, **kwargs),
            "detalhar_reserva": lambda **kwargs: cls.detalhar_reserva(actor, **kwargs),
            "listar_itens_reserva": lambda **kwargs: cls.listar_itens_reserva(actor, **kwargs),
        }

    @classmethod
    def buscar_reservas(
        cls,
        actor: ActorContext,
        *,
        q: str | None = None,
        source_id: int | None = None,
        status: str | None = None,
        page: int = 1,
        per_page: int = 10,
    ) -> dict[str, Any]:
        """Busca reservas visíveis ao operador.

        Args:
            actor: Contexto de autorização.
            q: Busca livre por cliente/documento/telefone.
            source_id: Fonte/venue específica.
            status: Status de reserva.
            page: Página de resultados.
            per_page: Quantidade por página, limitada para evitar exportação.

        Returns:
            Dict serializável com status, paginação e reservas redigidas.
        """
        page = max(int(page or 1), 1)
        per_page = min(max(int(per_page or 10), 1), cls._RESERVAS_MAX_PER_PAGE)
        try:
            reservas, total = ReservaService.listar(
                source_id=source_id,
                status=status,
                q=(q or "").strip() or None,
                page=page,
                per_page=per_page,
                actor=actor,
            )
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}

        return {
            "status": "success",
            "data": {
                "total": total,
                "page": page,
                "per_page": per_page,
                "reservas": [
                    cls._serializar_reserva(reserva, actor=actor, include_items=False)
                    for reserva in reservas
                ],
            },
        }

    @classmethod
    def detalhar_reserva(
        cls,
        actor: ActorContext,
        *,
        reserva_id: int,
    ) -> dict[str, Any]:
        """Detalha uma reserva, aplicando RBAC e redação de campos.

        Args:
            actor: Contexto de autorização.
            reserva_id: ID da reserva.

        Returns:
            Dict serializável com status e reserva redigida, ou erro.
        """
        reserva = db.session.get(Reserva, int(reserva_id))
        if not reserva or reserva.deleted_at is not None:
            return {"status": "error", "message": "Reserva não encontrada."}
        if not ReservaAccessPolicy.can_view(actor, reserva):
            return {"status": "error", "message": "Operador sem permissão para ver esta reserva."}
        return {
            "status": "success",
            "data": {
                "reserva": cls._serializar_reserva(reserva, actor=actor, include_items=True),
            },
        }

    @classmethod
    def listar_itens_reserva(
        cls,
        actor: ActorContext,
        *,
        source_id: int | None = None,
        source_name: str | None = None,
        category_name: str | None = None,
        include_hidden: bool = False,
    ) -> dict[str, Any]:
        """Lista itens de reserva respeitando escopo de venue.

        Args:
            actor: Contexto de autorização.
            source_id: Filtro por venue.
            source_name: Filtro por nome de venue.
            category_name: Filtro por nome de categoria.
            include_hidden: Se True, inclui itens ocultos do bot.

        Returns:
            Dict serializável com fontes e itens permitidos.
        """
        visible_source_ids = ReservaAccessPolicy.visible_source_ids(actor)
        if visible_source_ids == []:
            return {"status": "success", "data": {"sources": [], "items": []}}

        query = (
            db.session.query(ReservaItem)
            .join(ReservaCategory, ReservaItem.category_id == ReservaCategory.id)
            .join(ReservaSource, ReservaCategory.source_id == ReservaSource.id)
            .filter(
                ReservaItem.deleted_at.is_(None),
                ReservaCategory.deleted_at.is_(None),
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.name, ReservaCategory.name, ReservaItem.name)
        )
        if visible_source_ids is not None:
            query = query.filter(ReservaSource.id.in_(visible_source_ids))
        if source_id is not None:
            query = query.filter(ReservaSource.id == int(source_id))
        if source_name:
            query = query.filter(func.lower(ReservaSource.name) == source_name.strip().lower())
        if category_name:
            query = query.filter(func.lower(ReservaCategory.name) == category_name.strip().lower())
        if not include_hidden:
            query = query.filter(ReservaItem.visible_to_bot.is_(True))

        items_data: list[dict[str, Any]] = []
        sources_by_id: dict[int, dict[str, Any]] = {}
        for item in query.all():
            category = item.category
            source = category.source
            source_entry = sources_by_id.setdefault(
                source.id,
                {"id": source.id, "name": source.name, "categories": []},
            )
            if category.id not in {c["id"] for c in source_entry["categories"]}:
                source_entry["categories"].append({"id": category.id, "name": category.name})

            can_view_financial = actor.has("reservas", "view_financial", source.id)
            item_data = {
                "id": item.id,
                "name": item.name,
                "category": category.name,
                "source": source.name,
                "source_id": source.id,
                "category_id": category.id,
                "group_id": item.group_id,
                "group_name": item.group.name if item.group and item.group.deleted_at is None else None,
                "group_path": item.group.display_path if item.group and item.group.deleted_at is None else None,
                "uses_physical_resource": item.group_id is not None,
                "billing_type": item.billing_type.value if item.billing_type else None,
                "requires_deposit": item.requires_deposit,
                "is_entry_ticket": item.is_entry_ticket,
                "visible_to_bot": item.visible_to_bot,
                "bot_description": item.bot_description,
            }
            if can_view_financial:
                item_data.update({
                    "base_price": cls._decimal(item.price),
                    "price_weekday": cls._decimal(item.price_weekday),
                    "price_weekend": cls._decimal(item.price_weekend),
                    "price_holiday": cls._decimal(item.price_holiday),
                })
            items_data.append(item_data)

        return {
            "status": "success",
            "data": {
                "sources": list(sources_by_id.values()),
                "items": items_data,
            },
        }

    @classmethod
    def _serializar_reserva(
        cls,
        reserva: Reserva,
        *,
        actor: ActorContext,
        include_items: bool,
    ) -> dict[str, Any]:
        """Serializa uma reserva para uso por tools de IA.

        Args:
            reserva: Reserva persistida.
            actor: Contexto de autorização.
            include_items: Se True, inclui linhas de itens da reserva.

        Returns:
            Dict redigido por `ReservaAccessPolicy`.
        """
        data: dict[str, Any] = {
            "id": reserva.id,
            "group_id": reserva.group_id,
            "version": reserva.version,
            "source_id": reserva.source_id,
            "category_id": reserva.category_id,
            "customer_name": reserva.customer_name,
            "customer_document": reserva.customer_document,
            "metadata_info": reserva.metadata_info or {},
            "origin": reserva.origin.value if reserva.origin else None,
            "status": reserva.status.value if hasattr(reserva.status, "value") else str(reserva.status),
            "check_in_date": reserva.check_in_date.isoformat() if reserva.check_in_date else None,
            "check_out_date": reserva.check_out_date.isoformat() if reserva.check_out_date else None,
            "subtotal_amount": cls._decimal(reserva.subtotal_amount),
            "discount_amount": cls._decimal(reserva.discount_amount),
            "service_fee_amount": cls._decimal(reserva.service_fee_amount),
            "total_amount": cls._decimal(reserva.total_amount),
            "payment_data": reserva.payment_data,
            "pix_data": reserva.pix_data,
            "expires_at": reserva.expires_at.isoformat() if reserva.expires_at else None,
            "criado_em": reserva.criado_em.isoformat() if reserva.criado_em else None,
        }
        if include_items:
            data["items"] = [
                {
                    "item_id": link.item_id,
                    "item_name": link.item.name if link.item else None,
                    "quantity": link.quantity,
                    "unit_price": cls._decimal(link.unit_price),
                    "item_total": cls._decimal(link.item_total),
                    "locked_price": cls._decimal(link.locked_price),
                    "resource_id": link.resource_id,
                    "resource_name": link.resource.name if link.resource else None,
                }
                for link in reserva.items
                if link.deleted_at is None
            ]
        return ReservaAccessPolicy.redact_dict(actor, data)

    @staticmethod
    def _decimal(value: Decimal | None) -> str | None:
        """Serializa Decimal como string preservando precisão monetária."""
        return str(value) if value is not None else None
