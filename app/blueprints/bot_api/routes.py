# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Blueprint bot_api — Endpoint de Contexto para AI Bot (n8n / Gemini).

Rotas
-----
GET  /api/v1/bot/context?category=<cat>   → contexto completo para o bot (API Key)

Autenticação
------------
Header obrigatório:  X-Bot-Api-Key: <valor de BOT_API_KEY no .env>

Configuração
------------
Defina a variável de ambiente ``BOT_API_KEY`` no .env da VPS.
A chave deve ser um valor secreto compartilhado somente com a instância n8n.

Exemplo (n8n HTTP Request node):
    Headers → X-Bot-Api-Key: {{ $env.SISTUR_BOT_API_KEY }}
"""

from __future__ import annotations

import logging
import os
from functools import wraps
from typing import Any

from flask import jsonify, request

from app.blueprints.bot_api import bp

logger = logging.getLogger(__name__)

# Chave lida uma vez ao carregar o módulo (variável de ambiente).
# Nunca logada nem exposta em respostas de erro.
_BOT_API_KEY: str = os.environ.get("BOT_API_KEY", "")


# ---------------------------------------------------------------------------
# Decorator de autenticação via API Key
# ---------------------------------------------------------------------------

def _require_bot_api_key(f):
    """Valida o header X-Bot-Api-Key antes de prosseguir.

    Rejeita a requisição com 401 se a chave estiver ausente ou incorreta.
    Rejeita com 503 se BOT_API_KEY não estiver configurada no servidor.
    """
    @wraps(f)
    def wrapper(*args: Any, **kwargs: Any):
        if not _BOT_API_KEY:
            logger.error(
                "BOT_API_KEY não configurada. Defina a variável de ambiente no servidor."
            )
            return jsonify({"status": "error", "message": "Serviço não configurado."}), 503

        chave_enviada = request.headers.get("X-Bot-Api-Key", "")
        if not chave_enviada or chave_enviada != _BOT_API_KEY:
            logger.warning(
                "Tentativa de acesso ao bot_api com chave inválida. "
                "IP: %s", request.remote_addr
            )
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

    Consumido pelo workflow n8n para montar o prompt de sistema (Level 2 Context)
    antes de chamar o Gemini.  A resposta inclui identidade do bot, regras de
    negócio e dados ao vivo das tabelas de domínio relevantes para a categoria.

    Query Params:
        category (str): Categoria da conversa.
            Valores aceitos: 'reserva', 'gastronomia', 'vinhedo', 'geral'.

    Headers:
        X-Bot-Api-Key (str): Chave secreta de autenticação.

    Returns:
        200 — JSON com ``status``, ``data`` (category, bot_identity, rules, live_info).
        400 — Parâmetro ``category`` ausente ou categoria inválida.
        404 — Contexto não configurado para a categoria informada.
        500 — Erro interno inesperado.

    Example response (200):
        {
            "status": "success",
            "data": {
                "category": "vinhedo",
                "bot_identity": {"name": "Sofia", "tone": "friendly"},
                "rules": "Horário de visitas: Seg a Sex, 10h às 17h.",
                "live_info": {
                    "tours_available": [...],
                    "wine_stock": [...]
                }
            }
        }
    """
    from app.services.bot_context_service import BotContextService

    category = request.args.get("category", "").strip().lower()
    if not category:
        return jsonify({
            "status": "error",
            "message": "Parâmetro 'category' é obrigatório.",
        }), 400

    try:
        contexto = BotContextService.obter_contexto(category)
    except ValueError as exc:
        msg = str(exc)
        # "não encontrado" → 404; categoria inválida → 400
        if "não encontrado" in msg or "não configurado" in msg.lower():
            return jsonify({"status": "error", "message": msg}), 404
        return jsonify({"status": "error", "message": msg}), 400
    except Exception:
        logger.exception("Erro inesperado ao obter contexto bot para categoria '%s'.", category)
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    return jsonify({"status": "success", "data": contexto}), 200
