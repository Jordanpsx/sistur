# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Chatwoot — Painel de atendimento embutido.

Rotas
-----
GET /chatwoot/          → iframe do painel Chatwoot (requer login)
GET /chatwoot/inbox/<id> → abre diretamente em uma conversa específica

Controle de Acesso
------------------
Requer login (funcionário ativo). Super admin e gerentes veem tudo;
demais funcionários veem apenas a interface padrão do Chatwoot com
as permissões configuradas lá.
"""

from __future__ import annotations

from flask import Blueprint, render_template

from app.blueprints.portal.routes import login_required

bp = Blueprint("chatwoot", __name__)

CHATWOOT_URL = "https://atendimento.cachoeiradogirassol.com.br"


@bp.route("/")
@login_required
def index():
    """Renderiza o painel Chatwoot embutido em iframe.

    Returns:
        Template com iframe apontando para a URL do Chatwoot.
    """
    return render_template(
        "chatwoot/index.html",
        chatwoot_url=CHATWOOT_URL,
        page_title="Atendimento",
    )


@bp.route("/conversa/<int:conv_id>")
@login_required
def conversa(conv_id: int):
    """Abre o Chatwoot diretamente em uma conversa específica.

    Args:
        conv_id: ID da conversa no Chatwoot.

    Returns:
        Template com iframe apontando para a conversa.
    """
    url = f"{CHATWOOT_URL}/app/accounts/1/conversations/{conv_id}"
    return render_template(
        "chatwoot/index.html",
        chatwoot_url=url,
        page_title=f"Conversa #{conv_id}",
    )
