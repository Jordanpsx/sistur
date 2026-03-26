# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Rotas de API pública — catálogo de reservas.
"""

from __future__ import annotations

from datetime import date as _date

from flask import jsonify, request

from app.blueprints.api_public import bp
from app.services.reserva_service import ReservaService
from app.services.resource_notice_service import ResourceNoticeService


@bp.route("/reservas/catalogo", methods=["GET"])
def catalogo():
    """Retorna o catálogo aninhado de Fontes -> Categorias -> Itens ativos (Source of Truth).

    Returns:
        JSON detalhado do catálogo para frontends Headless.
    """
    sources = ReservaService.listar_fontes()

    # Pre-fetch all items that don't belong strictly to a category or all items. 
    # For now, items are not nested into categories in schema natively, 
    # but the frontend needs all items available for booking.
    # We will return the sources with categories, and a general list of active items.
    
    from app.models.reservas import ReservaItem
    from app.extensions import db

    active_items = db.session.query(ReservaItem).filter(
        ReservaItem.deleted_at.is_(None)
    ).all()

    return jsonify({
        "sources": [
            {
                "id": s.id,
                "name": s.name,
                "is_active": s.is_active,
                "categories": [
                    {
                        "id": c.id,
                        "name": c.name,
                    }
                    for c in s.categories
                    if c.deleted_at is None
                ],
            }
            for s in sources
        ],
        "items": [
            {
                "id": i.id,
                "name": i.name,
                "internal_slug": i.internal_slug,
                "price": float(i.price),
                "billing_type": i.billing_type.value,
                "stock_quantity": None,  # Resources are now decoupled
                "requires_deposit": i.requires_deposit,
            }
            for i in active_items
        ]
    }), 200


@bp.route("/reservas/api/public/notices", methods=["GET"])
def notices():
    """Retorna avisos de recursos ativos que intersectam o período informado.

    Query params:
        start_date (str): Data de início no formato YYYY-MM-DD (obrigatório).
        end_date (str): Data de fim no formato YYYY-MM-DD (obrigatório).
        source_id (int): ID do source para filtrar avisos locais (opcional).

    Returns:
        JSON com lista de avisos (HTTP 200) ou mensagem de erro (HTTP 400).
    """
    start_str = request.args.get("start_date", "").strip()
    end_str = request.args.get("end_date", "").strip()
    source_id_str = request.args.get("source_id", "").strip()

    if not start_str or not end_str:
        return jsonify({"erro": "Os parâmetros start_date e end_date são obrigatórios."}), 400

    try:
        start_date = _date.fromisoformat(start_str)
        end_date = _date.fromisoformat(end_str)
    except ValueError:
        return jsonify({"erro": "Formato de data inválido. Use YYYY-MM-DD."}), 400

    if start_date > end_date:
        return jsonify({"erro": "start_date não pode ser posterior a end_date."}), 400

    source_id: int | None = None
    if source_id_str:
        try:
            source_id = int(source_id_str)
        except ValueError:
            return jsonify({"erro": "source_id deve ser um número inteiro."}), 400

    notices_data = ResourceNoticeService.avisos_para_api(start_date, end_date, source_id)
    return jsonify({"notices": notices_data}), 200
