# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
n8n_sync — Dispatcher assíncrono de webhooks para sincronização de cache no n8n.

Arquitetura
-----------
Toda mutação relevante para o bot (BotIntelligence, ReservaItem com slug,
ReservaSource) dispara ``ping()`` que inicia um ``threading.Thread`` daemon.
Como o app usa ``eventlet``, threads são greenlets cooperativos — o dispatch
HTTP libera o GIL durante I/O e não bloqueia o thread principal do Flask.

O endpoint ``POST N8N_SYNC_WEBHOOK`` recebe um payload JSON com::

    {
        "action":  "create" | "update" | "delete" | "sync_all",
        "type":    "context" | "slug" | "location" | "bulk",
        "data":    { ... serialized object ... }
    }

Variáveis de ambiente
---------------------
N8N_SYNC_WEBHOOK — URL completa do webhook n8n (ex: https://n8n.host/webhook/abc123).
                   Se não configurada, todos os pings são ignorados silenciosamente.
BOT_API_KEY      — Chave incluída no header X-Bot-Api-Key para autenticação.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

logger = logging.getLogger(__name__)

# Lidos uma única vez na inicialização do módulo.
# Para recarregar em runtime seria necessário ler os.environ a cada chamada
# — desnecessário para este caso de uso.
_N8N_WEBHOOK_URL: str = os.environ.get("N8N_SYNC_WEBHOOK", "")
_BOT_API_KEY: str = os.environ.get("BOT_API_KEY", "")
_TIMEOUT_SINGLE: int = 5   # segundos para pings individuais
_TIMEOUT_BULK: int = 15    # segundos para sync_all (payload maior)


# ---------------------------------------------------------------------------
# Serializers — convertem objetos ORM para dicts simples (JSON-safe)
# ---------------------------------------------------------------------------

def serialize_context(registro) -> dict[str, Any]:
    """Serializa um BotIntelligence para o payload de ping.

    Args:
        registro: Instância de BotIntelligence.

    Returns:
        Dicionário com id, category, identity (dict), rules, locations (ids), last_updated.
    """
    try:
        from app.services.bot_venue_config_service import BotVenueConfigService
        _vcfg = BotVenueConfigService.obter_ou_criar(registro.source_id)
        identity: dict[str, Any] = BotVenueConfigService.parse_identity(_vcfg.identity_json)
    except Exception:
        identity = {}

    try:
        location_ids = [loc.id for loc in registro.locations]
    except Exception:
        location_ids = []

    return {
        "id": registro.id,
        "source_id": registro.source_id,
        "inbox_id": registro.source.inbox_id if registro.source else None,
        "category": registro.category,
        "identity": identity,
        "rules": registro.business_rules_text or "",
        "locations": location_ids,
        "last_updated": registro.last_updated.isoformat() if registro.last_updated else None,
    }


def serialize_slug(item) -> dict[str, Any]:
    """Serializa um ReservaItem (com internal_slug) para o payload de ping.

    Args:
        item: Instância de ReservaItem com internal_slug preenchido.

    Returns:
        Dicionário com slug, name, category, source, source_id, item_id.
    """
    try:
        category_name = item.category.name if item.category else ""
        source_name = item.category.source.name if item.category and item.category.source else ""
        source_id = item.category.source.id if item.category and item.category.source else None
    except Exception:
        category_name = ""
        source_name = ""
        source_id = None

    return {
        "slug": item.internal_slug,
        "name": item.name,
        "category": category_name,
        "source": source_name,
        "source_id": source_id,
        "item_id": item.id,
    }


def serialize_location(source) -> dict[str, Any]:
    """Serializa um ReservaSource para o payload de ping.

    Args:
        source: Instância de ReservaSource.

    Returns:
        Dicionário com id, name, display_name, slug, inbox_id, inbox_name.
    """
    return {
        "id": source.id,
        "name": source.name,
        "display_name": source.display_name or source.name,
        "slug": source.name,
        "inbox_id": source.inbox_id,
        "inbox_name": source.inbox_name,
    }


# ---------------------------------------------------------------------------
# Dispatcher interno — executa em thread daemon
# ---------------------------------------------------------------------------

def _dispatch(payload: dict[str, Any], timeout: int) -> None:
    """Envia o payload para o webhook n8n via POST.

    Executa em thread daemon — nunca bloqueia o thread principal do Flask.
    Todos os erros são logados silenciosamente; jamais propagam exceções.

    Args:
        payload: Dicionário JSON a enviar.
        timeout: Timeout em segundos para a requisição HTTP.
    """
    if not _N8N_WEBHOOK_URL:
        logger.debug("N8N_SYNC_WEBHOOK não configurado — ping ignorado.")
        return

    try:
        import requests  # noqa: PLC0415 — import local para evitar overhead no boot

        headers = {
            "Content-Type": "application/json",
            "X-Bot-Api-Key": _BOT_API_KEY,
        }
        resp = requests.post(
            _N8N_WEBHOOK_URL,
            json=payload,
            headers=headers,
            timeout=timeout,
        )
        logger.debug(
            "n8n sync: action=%s type=%s HTTP %s",
            payload.get("action"),
            payload.get("type"),
            resp.status_code,
        )
    except Exception:
        # Captura TimeoutError, ConnectionError, JSONDecodeError, qualquer coisa.
        # Falha silenciosa — o webhook n8n nunca deve interromper operações do Sistur.
        logger.warning(
            "n8n sync falhou (silencioso): action=%s type=%s url=%s",
            payload.get("action"),
            payload.get("type"),
            _N8N_WEBHOOK_URL,
            exc_info=True,
        )


def serialize_informativo(informativo) -> dict[str, Any]:
    """Serializa um Informativo para o payload de ping.

    Args:
        informativo: Instância de Informativo.

    Returns:
        Dicionário com id, title, slug, sync_wordpress, sync_bot, updated_at.
    """
    return {
        "id": informativo.id,
        "title": informativo.title,
        "slug": informativo.slug,
        "sync_wordpress": informativo.sync_wordpress,
        "sync_bot": informativo.sync_bot,
        "updated_at": informativo.updated_at.isoformat() if informativo.updated_at else None,
    }


# ---------------------------------------------------------------------------
# API pública — chamada pelos event listeners e pelo endpoint sync-all
# ---------------------------------------------------------------------------

def ping(action: str, type_: str, data: dict[str, Any]) -> None:
    """Dispara um ping individual de sincronização para o n8n em background.

    Se N8N_SYNC_WEBHOOK não estiver configurado, a chamada é um no-op.
    O thread é daemon — termina junto com o processo Flask sem bloquear shutdown.

    Args:
        action: Operação realizada: "create", "update" ou "delete".
        type_: Tipo do objeto: "context", "slug" ou "location".
        data: Dicionário serializado do objeto modificado.
    """
    payload = {"action": action, "type": type_, "data": data}
    t = threading.Thread(
        target=_dispatch,
        args=(payload, _TIMEOUT_SINGLE),
        daemon=True,
        name=f"n8n-sync-{type_}-{action}",
    )
    t.start()


def ping_bulk(
    contexts: list[dict[str, Any]],
    slugs: list[dict[str, Any]],
    locations: list[dict[str, Any]],
    valid_categories: list[str] | None = None,
) -> bool:
    """Envia payload bulk para o n8n com todos os dados ativos.

    Executado de forma SÍNCRONA pois é chamado pelo endpoint manual de sync-all
    que aguarda a resposta antes de confirmar sucesso ao operador.

    Args:
        contexts: Lista serializada de todos os BotIntelligence ativos.
        slugs: Lista serializada de todos os ReservaItem com slug ativo.
        locations: Lista serializada de todos os ReservaSource ativos.
        valid_categories: Lista de slugs de categorias válidas para o n8n
            armazenar no Redis (chave ``sistur:bot:valid_categories``).
            Se None, derivado dos contexts recebidos.

    Returns:
        True se o webhook respondeu com 2xx; False caso contrário.
    """
    if not _N8N_WEBHOOK_URL:
        logger.warning("N8N_SYNC_WEBHOOK não configurado — sync_all ignorado.")
        return False

    cats = valid_categories if valid_categories is not None else sorted(
        {c["category"] for c in contexts if c.get("category")}
    )

    payload = {
        "action": "sync_all",
        "type": "bulk",
        "data": {
            "contexts": contexts,
            "slugs": slugs,
            "locations": locations,
            "valid_categories": cats,
            "totals": {
                "contexts": len(contexts),
                "slugs": len(slugs),
                "locations": len(locations),
            },
        },
    }

    try:
        import requests  # noqa: PLC0415

        headers = {
            "Content-Type": "application/json",
            "X-Bot-Api-Key": _BOT_API_KEY,
        }
        resp = requests.post(
            _N8N_WEBHOOK_URL,
            json=payload,
            headers=headers,
            timeout=_TIMEOUT_BULK,
        )
        resp.raise_for_status()
        logger.info(
            "n8n bulk sync: %d contexts, %d slugs, %d locations → HTTP %s",
            len(contexts),
            len(slugs),
            len(locations),
            resp.status_code,
        )
        return True

    except Exception:
        logger.exception("n8n bulk sync falhou.")
        return False
