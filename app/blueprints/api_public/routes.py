# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Rotas de API pública — catálogo de reservas.
"""

from __future__ import annotations

from flask import jsonify

from app.blueprints.api_public import bp
from app.services.reserva_service import ReservaService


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
