# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Blueprint bot_api — API de Contexto e Consulta em Tempo Real para AI Bot.

Todas as rotas requerem o header  X-Bot-Api-Key: <BOT_API_KEY>.
Configurar a variável de ambiente ``BOT_API_KEY`` no .env da VPS.

Rotas
-----
GET /api/v1/bot/context?category=<cat>
    Contexto estático + live-data da categoria (Level 2 Context).

GET /api/v1/bot/items?source_id=<id>
    Catálogo leve de itens disponíveis para Function Calling do Gemini.

GET /api/v1/bot/availability?item_id=<id>&date=YYYY-MM-DD[&checkout=YYYY-MM-DD][&qty=<n>]
    Disponibilidade e preço real na data (usa ReservaPricingService).

GET /api/v1/bot/locations
    Lista leve de venues/inboxes ativos (id, name, display_name, slug).

GET /api/v1/bot/slugs?source_id=<id>
    Dicionário completo de internal_slugs → {name, category, source, item_id}.

GET /api/v1/bot/tools-definition
    Schema OpenAPI/Gemini Function Calling que ensina o Gemini a usar esta API.

Exemplo n8n (HTTP Request node):
    URL: https://<vps>/api/v1/bot/items
    Headers: X-Bot-Api-Key: {{ $env.SISTUR_BOT_API_KEY }}
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from functools import wraps
from typing import Any

from flask import jsonify, request

from app.blueprints.bot_api import bp

logger = logging.getLogger(__name__)

_BOT_API_KEY: str = os.environ.get("BOT_API_KEY", "")


# ---------------------------------------------------------------------------
# Auth decorator — shared by all routes in this blueprint
# ---------------------------------------------------------------------------

def _require_bot_api_key(f):
    """Valida o header X-Bot-Api-Key antes de prosseguir.

    Rejeita com 401 se a chave estiver ausente ou incorreta.
    Rejeita com 503 se BOT_API_KEY não estiver configurada no servidor.
    """
    @wraps(f)
    def wrapper(*args: Any, **kwargs: Any):
        if not _BOT_API_KEY:
            logger.error("BOT_API_KEY não configurada no servidor.")
            return jsonify({"status": "error", "message": "Serviço não configurado."}), 503
        chave_enviada = request.headers.get("X-Bot-Api-Key", "")
        if not chave_enviada or chave_enviada != _BOT_API_KEY:
            logger.warning("bot_api: chave inválida. IP=%s", request.remote_addr)
            return jsonify({"status": "error", "message": "Não autorizado."}), 401
        return f(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# GET /api/v1/bot/context
# ---------------------------------------------------------------------------

@bp.route("/context", methods=["GET"])
@_require_bot_api_key
def obter_contexto():
    """Retorna o contexto completo (estático + tempo real) para o AI Bot.

    Query Params:
        category (str): Slug da categoria configurada no painel Bot Intelligence.

    Returns:
        200 — {status, data: {category, bot_identity, rules, live_info}}
        400 — Parâmetro ausente.
        404 — Categoria não configurada.
        500 — Erro interno.
    """
    from app.services.bot_context_service import BotContextService

    category = request.args.get("category", "").strip().lower()
    if not category:
        return jsonify({"status": "error", "message": "Parâmetro 'category' é obrigatório."}), 400

    try:
        contexto = BotContextService.obter_contexto(category)
    except ValueError as exc:
        msg = str(exc)
        status = 404 if "não encontrado" in msg else 400
        return jsonify({"status": "error", "message": msg}), status
    except Exception:
        logger.exception("Erro ao obter contexto para categoria '%s'.", category)
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    return jsonify({"status": "success", "data": contexto}), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/items
# ---------------------------------------------------------------------------

@bp.route("/items", methods=["GET"])
@_require_bot_api_key
def listar_itens():
    """Retorna catálogo leve de itens de reserva para Function Calling do Gemini.

    Projetado para ser cacheável no n8n (dados mudam raramente).
    Retorna apenas campos necessários para o bot citar preços e nomes.

    Query Params:
        source_id (int, optional): Filtra por venue específico. Omitir = todos os venues.

    Returns:
        200 — {status, data: {sources: [...], items: [...]}}

        Cada item contém:
            id, name, category, source, base_price, billing_type,
            price_weekday, price_weekend, price_holiday, requires_deposit

        Cada source contém:
            id, name, categories: [{id, name}]

        400 — source_id não é inteiro válido.
        500 — Erro interno.

    Example response:
        {
          "status": "success",
          "data": {
            "sources": [{"id": 1, "name": "Cachoeira", "categories": [...]}],
            "items": [
              {
                "id": 3,
                "name": "Day Use Inteira",
                "category": "Day Use",
                "source": "Cachoeira",
                "source_id": 1,
                "category_id": 2,
                "base_price": 120.0,
                "price_weekday": 100.0,
                "price_weekend": 120.0,
                "price_holiday": 150.0,
                "billing_type": "FIXED",
                "requires_deposit": false
              }
            ]
          }
        }
    """
    from app.extensions import db
    from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource

    # Optional filter by source
    source_id_raw = request.args.get("source_id")
    source_id: int | None = None
    if source_id_raw is not None:
        try:
            source_id = int(source_id_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "source_id deve ser um inteiro."}), 400

    try:
        # Single query joining source → category → item
        q = (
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
        if source_id is not None:
            q = q.filter(ReservaSource.id == source_id)

        items = q.all()

        # Build flat items list
        items_data: list[dict[str, Any]] = []
        seen_sources: dict[int, dict[str, Any]] = {}

        for item in items:
            cat = item.category
            src = cat.source

            # Track sources
            if src.id not in seen_sources:
                seen_sources[src.id] = {"id": src.id, "name": src.name, "categories": []}
            src_entry = seen_sources[src.id]

            # Add category once per source
            cat_ids = [c["id"] for c in src_entry["categories"]]
            if cat.id not in cat_ids:
                src_entry["categories"].append({"id": cat.id, "name": cat.name})

            items_data.append({
                "id": item.id,
                "name": item.name,
                "category": cat.name,
                "source": src.name,
                "source_id": src.id,
                "category_id": cat.id,
                "base_price": float(item.price) if item.price is not None else None,
                "price_weekday": float(item.price_weekday) if item.price_weekday is not None else None,
                "price_weekend": float(item.price_weekend) if item.price_weekend is not None else None,
                "price_holiday": float(item.price_holiday) if item.price_holiday is not None else None,
                "billing_type": item.billing_type.value if item.billing_type else None,
                "requires_deposit": item.requires_deposit,
            })

        return jsonify({
            "status": "success",
            "data": {
                "sources": list(seen_sources.values()),
                "items": items_data,
            },
        }), 200

    except Exception:
        logger.exception("Erro ao listar itens para o bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# GET /api/v1/bot/availability
# ---------------------------------------------------------------------------

@bp.route("/availability", methods=["GET"])
@_require_bot_api_key
def verificar_disponibilidade():
    """Verifica disponibilidade e calcula o preço real para um item em uma data.

    Usa ReservaPricingService com toda a lógica de tiered pricing (feriado /
    fim-de-semana / dia-útil) e desconto por antecedência.
    Não verifica lotação — só calcula o preço correto para o dia.

    Query Params:
        item_id  (int, required): ID do ReservaItem.
        date     (str, required): Data de check-in no formato YYYY-MM-DD.
        checkout (str, optional): Data de checkout. Default: date + 1 dia.
        qty      (int, optional): Quantidade. Default: 1.

    Returns:
        200 — {status, data: {available, item_id, item_name, check_in,
                               check_out, qty, price_on_date, billing_type,
                               pricing_detail}}
        400 — Parâmetros ausentes ou inválidos.
        404 — Item não encontrado.
        500 — Erro interno.

    Example response:
        {
          "status": "success",
          "data": {
            "available": true,
            "item_id": 3,
            "item_name": "Day Use Inteira",
            "check_in": "2026-06-14",
            "check_out": "2026-06-15",
            "qty": 2,
            "price_on_date": 240.00,
            "unit_price": 120.00,
            "billing_type": "FIXED",
            "day_type": "weekend",
            "pricing_detail": {
              "subtotal": 240.00,
              "discount_amount": 0.0,
              "discount_details": {},
              "service_fee": 0.0,
              "total": 240.00
            }
          }
        }
    """
    from app.extensions import db
    from app.models.reservas import ReservaItem
    from app.services.reserva_pricing_service import ReservaPricingService

    # --- Parse & validate params ---
    item_id_raw = request.args.get("item_id", "").strip()
    date_raw    = request.args.get("date", "").strip()
    checkout_raw = request.args.get("checkout", "").strip()
    qty_raw     = request.args.get("qty", "1").strip()

    if not item_id_raw:
        return jsonify({"status": "error", "message": "Parâmetro 'item_id' é obrigatório."}), 400
    if not date_raw:
        return jsonify({"status": "error", "message": "Parâmetro 'date' é obrigatório."}), 400

    try:
        item_id = int(item_id_raw)
    except ValueError:
        return jsonify({"status": "error", "message": "item_id deve ser um inteiro."}), 400

    try:
        check_in = date.fromisoformat(date_raw)
    except ValueError:
        return jsonify({"status": "error", "message": "Formato de 'date' inválido. Use YYYY-MM-DD."}), 400

    if checkout_raw:
        try:
            check_out = date.fromisoformat(checkout_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "Formato de 'checkout' inválido. Use YYYY-MM-DD."}), 400
    else:
        check_out = check_in + timedelta(days=1)

    if check_out <= check_in:
        return jsonify({"status": "error", "message": "'checkout' deve ser posterior a 'date'."}), 400

    try:
        qty = int(qty_raw)
        if qty < 1:
            raise ValueError
    except ValueError:
        return jsonify({"status": "error", "message": "'qty' deve ser um inteiro >= 1."}), 400

    # --- Load item ---
    try:
        item = (
            db.session.query(ReservaItem)
            .filter(ReservaItem.id == item_id, ReservaItem.deleted_at.is_(None))
            .first()
        )
    except Exception:
        logger.exception("Erro ao buscar ReservaItem %s.", item_id)
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    if item is None:
        return jsonify({"status": "error", "message": f"Item {item_id} não encontrado."}), 404

    source_id  = item.category.source_id
    category_id = item.category_id

    # --- Calculate price via ReservaPricingService ---
    try:
        pricing = ReservaPricingService.calculate(
            source_id=source_id,
            check_in_date=check_in,
            check_out_date=check_out,
            items=[{"item_id": item_id, "quantity": qty}],
            category_id=category_id,
        )
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao calcular preço para item %s.", item_id)
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    # --- Determine day type for transparency ---
    from app.services.reserva_pricing_service import ReservaPricingService as _PS
    _holiday_end = check_out if check_out > check_in else check_in + timedelta(days=1)
    holiday_set = _PS._load_holidays(check_in, _holiday_end)

    if check_in in holiday_set:
        day_type = "holiday"
    elif check_in.weekday() in (5, 6):
        day_type = "weekend"
    else:
        day_type = "weekday"

    # Extract per-item unit price from breakdown (first item)
    breakdown = pricing["items_breakdown"][0] if pricing["items_breakdown"] else {}
    unit_price = breakdown.get("unit_price")  # None for PER_DAY (varies per day)

    return jsonify({
        "status": "success",
        "data": {
            "available": True,
            "item_id": item.id,
            "item_name": item.name,
            "source": item.category.source.name,
            "category": item.category.name,
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
            "qty": qty,
            "price_on_date": pricing["total"],
            "unit_price": unit_price,
            "billing_type": item.billing_type.value if item.billing_type else None,
            "day_type": day_type,
            "pricing_detail": {
                "subtotal": pricing["subtotal"],
                "discount_amount": pricing["discount_amount"],
                "discount_details": pricing["discount_details"],
                "service_fee": pricing["service_fee"],
                "total": pricing["total"],
            },
        },
    }), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/locations
# ---------------------------------------------------------------------------

@bp.route("/locations", methods=["GET"])
@_require_bot_api_key
def listar_locations():
    """Retorna lista leve de todos os venues (ReservaSource) ativos registrados.

    Projetado para ser cacheável por ferramentas externas (n8n, workflows) que
    precisam mapear nomes de locais para IDs antes de chamar outros endpoints.

    Returns:
        200 — {status, data: [{id, name, display_name, slug}]}

        Cada location contém:
            id          — chave primária (inteiro)
            name        — identificador imutável de sistema (usado em integrações)
            display_name — nome de exibição editável pelo operador
            slug        — alias de name (para compatibilidade com workflows externos)

        500 — Erro interno.

    Example response:
        {
          "status": "success",
          "data": [
            {
              "id": 1,
              "name": "Cachoeira",
              "display_name": "Parque Cachoeira",
              "slug": "Cachoeira"
            }
          ]
        }
    """
    from app.extensions import db
    from app.models.reservas import ReservaSource

    try:
        sources = (
            db.session.query(ReservaSource)
            .filter(
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.display_name)
            .all()
        )

        data = [
            {
                "id": src.id,
                "name": src.name,
                "display_name": src.display_name or src.name,
                "slug": src.name,
            }
            for src in sources
        ]

        return jsonify({"status": "success", "data": data}), 200

    except Exception:
        logger.exception("Erro ao listar locations para o bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# GET /api/v1/bot/slugs
# ---------------------------------------------------------------------------

@bp.route("/slugs", methods=["GET"])
@_require_bot_api_key
def listar_slugs():
    """Retorna dicionário completo de slugs internos de itens de reserva.

    Permite que o LLM mapeie linguagem natural diretamente para variáveis
    do sistema.  Retorna apenas itens com ``internal_slug`` preenchido.

    Query Params:
        source_id (int, optional): Filtra por venue. Omitir = todos os venues.

    Returns:
        200 — {status, data: [{slug, name, category, source, source_id, item_id}]}

        Cada entrada contém:
            slug      — ReservaItem.internal_slug (identificador para o LLM)
            name      — nome legível do item (ex: "Day Use Inteira")
            category  — nome da categoria pai (ex: "Day Use")
            source    — nome do venue pai (ex: "Cachoeira")
            source_id — ID do venue
            item_id   — ReservaItem.id (usar em check_availability_and_price)

        400 — source_id não é inteiro válido.
        500 — Erro interno.

    Example response:
        {
          "status": "success",
          "data": [
            {
              "slug": "day-use-inteira",
              "name": "Day Use Inteira",
              "category": "Day Use",
              "source": "Cachoeira",
              "source_id": 1,
              "item_id": 3
            }
          ]
        }
    """
    from app.extensions import db
    from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource

    source_id_raw = request.args.get("source_id")
    source_id: int | None = None
    if source_id_raw is not None:
        try:
            source_id = int(source_id_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "source_id deve ser um inteiro."}), 400

    try:
        q = (
            db.session.query(ReservaItem)
            .join(ReservaCategory, ReservaItem.category_id == ReservaCategory.id)
            .join(ReservaSource, ReservaCategory.source_id == ReservaSource.id)
            .filter(
                ReservaItem.internal_slug.isnot(None),
                ReservaItem.deleted_at.is_(None),
                ReservaCategory.deleted_at.is_(None),
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.name, ReservaCategory.name, ReservaItem.internal_slug)
        )
        if source_id is not None:
            q = q.filter(ReservaSource.id == source_id)

        items = q.all()

        data = [
            {
                "slug": item.internal_slug,
                "name": item.name,
                "category": item.category.name,
                "source": item.category.source.name,
                "source_id": item.category.source.id,
                "item_id": item.id,
            }
            for item in items
        ]

        return jsonify({"status": "success", "data": data}), 200

    except Exception:
        logger.exception("Erro ao listar slugs para o bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# POST /api/v1/bot/sync-all
# ---------------------------------------------------------------------------

@bp.route("/sync-all", methods=["POST"])
@_require_bot_api_key
def sync_all():
    """Agrega todos os dados ativos e envia payload bulk para o webhook n8n.

    Aciona sincronização completa de contextos, slugs e locations de uma só vez.
    Útil para inicialização do cache n8n ou recuperação após downtime.

    Returns:
        200 — {status, message, totals: {contexts, slugs, locations}}
        503 — N8N_SYNC_WEBHOOK não configurado.
        502 — Webhook n8n não respondeu com sucesso.
        500 — Erro interno ao agregar dados.

    Example response:
        {
          "status": "success",
          "message": "Sincronização enviada com sucesso.",
          "totals": {"contexts": 3, "slugs": 12, "locations": 2}
        }
    """
    from app.extensions import db
    from app.models.bot_intelligence import BotIntelligence
    from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource
    from app.services.n8n_sync import (
        ping_bulk,
        serialize_context,
        serialize_location,
        serialize_slug,
    )
    import os

    if not os.environ.get("N8N_SYNC_WEBHOOK"):
        return jsonify({
            "status": "error",
            "message": "N8N_SYNC_WEBHOOK não configurado no servidor.",
        }), 503

    try:
        # Contexts
        contexts = [
            serialize_context(r)
            for r in db.session.query(BotIntelligence).order_by(BotIntelligence.category).all()
        ]

        # Locations
        locations = [
            serialize_location(s)
            for s in (
                db.session.query(ReservaSource)
                .filter(ReservaSource.deleted_at.is_(None), ReservaSource.is_active.is_(True))
                .order_by(ReservaSource.display_name)
                .all()
            )
        ]

        # Slugs — itens com internal_slug preenchido
        slug_items = (
            db.session.query(ReservaItem)
            .join(ReservaCategory, ReservaItem.category_id == ReservaCategory.id)
            .join(ReservaSource, ReservaCategory.source_id == ReservaSource.id)
            .filter(
                ReservaItem.internal_slug.isnot(None),
                ReservaItem.deleted_at.is_(None),
                ReservaCategory.deleted_at.is_(None),
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaItem.internal_slug)
            .all()
        )
        slugs = [serialize_slug(item) for item in slug_items]

    except Exception:
        logger.exception("Erro ao agregar dados para sync-all.")
        return jsonify({"status": "error", "message": "Erro interno ao agregar dados."}), 500

    success = ping_bulk(contexts, slugs, locations)
    if not success:
        return jsonify({
            "status": "error",
            "message": "Webhook n8n não respondeu com sucesso. Verifique os logs do servidor.",
        }), 502

    return jsonify({
        "status": "success",
        "message": "Sincronização enviada com sucesso.",
        "totals": {
            "contexts": len(contexts),
            "slugs": len(slugs),
            "locations": len(locations),
        },
    }), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/tools-definition
# ---------------------------------------------------------------------------

@bp.route("/tools-definition", methods=["GET"])
@_require_bot_api_key
def tools_definition():
    """Retorna o schema de Function Calling do Gemini para esta API.

    O n8n injeta este schema no campo ``tools`` da requisição ao Gemini,
    ensinando o modelo quais funções ele pode chamar e quais parâmetros
    cada uma aceita.

    Compatível com o formato ``tools[].function_declarations`` da API
    Gemini 1.5 (Google AI / Vertex AI).

    Returns:
        200 — {status, tools: [...function_declarations]}
    """
    # Base URL is not embedded in the schema — n8n resolves calls dynamically.
    # The schema describes *what* the functions do; n8n maps them to real HTTP calls.
    tools = [
        {
            "name": "get_items_catalog",
            "description": (
                "Retorna o catálogo completo de itens disponíveis para reserva, "
                "incluindo nomes, categorias, preços base e tipo de cobrança. "
                "Use esta função quando o usuário perguntar 'quais opções existem', "
                "'o que vocês oferecem', 'quais são os ingressos disponíveis' ou "
                "antes de calcular um preço específico para obter o item_id correto."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_id": {
                        "type": "integer",
                        "description": (
                            "ID do venue (local de reserva). Opcional. "
                            "Omitir retorna todos os venues disponíveis."
                        ),
                    },
                },
                "required": [],
            },
        },
        {
            "name": "check_availability_and_price",
            "description": (
                "Verifica a disponibilidade de um item de reserva em uma data específica "
                "e retorna o preço real com toda a lógica de precificação aplicada: "
                "tarifa de dia útil, fim de semana, feriado, desconto por antecipação e "
                "taxa de serviço. "
                "Use esta função quando o usuário perguntar 'qual o preço para o dia X', "
                "'está disponível no final de semana', 'quanto custa para 2 pessoas em abril'. "
                "SEMPRE obtenha o item_id correto usando get_items_catalog antes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "item_id": {
                        "type": "integer",
                        "description": (
                            "ID do item de reserva (ReservaItem.id). "
                            "Obtenha via get_items_catalog."
                        ),
                    },
                    "date": {
                        "type": "string",
                        "description": (
                            "Data de check-in no formato YYYY-MM-DD. "
                            "Exemplo: '2026-12-25' para Natal."
                        ),
                    },
                    "checkout": {
                        "type": "string",
                        "description": (
                            "Data de checkout no formato YYYY-MM-DD. "
                            "Opcional: se omitido, assume check-in + 1 dia (visita de um dia). "
                            "Para camping ou hospedagem, informe a data de saída real."
                        ),
                    },
                    "qty": {
                        "type": "integer",
                        "description": (
                            "Número de unidades / pessoas. "
                            "Padrão: 1. Informe quando o usuário mencionar quantidade."
                        ),
                    },
                },
                "required": ["item_id", "date"],
            },
        },
        {
            "name": "get_bot_context",
            "description": (
                "Retorna o contexto de negócio configurado pelo operador para uma categoria "
                "de conversa: identidade do bot, regras de negócio (horários, restrições, "
                "políticas) e dados ao vivo. "
                "Use no início de cada conversa para carregar as instruções específicas "
                "do domínio. Categorias típicas: 'reserva', 'gastronomia', 'vinhedo', 'geral'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": (
                            "Slug da categoria de conversa. "
                            "Exemplos: 'reserva', 'gastronomia', 'vinhedo', 'geral', 'hospedagem'."
                        ),
                    },
                },
                "required": ["category"],
            },
        },
        {
            "name": "get_locations",
            "description": (
                "Retorna a lista de venues/locais cadastrados no sistema. "
                "Use para identificar o source_id correto antes de filtrar itens "
                "ou verificar disponibilidade por venue específico."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
        {
            "name": "get_slug_dictionary",
            "description": (
                "Retorna o dicionário completo de slugs internos de itens de reserva. "
                "Cada entrada mapeia um slug (variável de sistema) para o nome legível, "
                "categoria, venue e item_id correspondente. "
                "Use para converter linguagem natural (ex: 'day use inteira') "
                "para o item_id correto antes de verificar preço ou disponibilidade."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_id": {
                        "type": "integer",
                        "description": (
                            "Filtra slugs de um venue específico. Opcional — "
                            "omitir retorna todos os venues."
                        ),
                    },
                },
                "required": [],
            },
        },
    ]

    return jsonify({
        "status": "success",
        "tools": tools,
        "usage_note": (
            "Injete 'tools' no campo tools[] da requisição ao Gemini 1.5. "
            "Configure o n8n para mapear cada 'name' ao endpoint HTTP correspondente "
            "usando o header X-Bot-Api-Key."
        ),
    }), 200
