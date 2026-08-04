# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Blueprint bot_api — API de Contexto e Consulta em Tempo Real para AI Bot.

Todas as rotas requerem o header  X-Bot-Api-Key: <BOT_API_KEY>.
Configurar a variável de ambiente ``BOT_API_KEY`` no .env da VPS.

Rotas
-----
GET /api/v1/bot/context?inbox_id=<id>   (preferencial — routing automático por venue)
GET /api/v1/bot/context?category=<cat> (fallback — slug direto)
    Contexto estático + live-data da categoria (Level 2 Context).

GET /api/v1/bot/items?source_id=<id>
    Catálogo leve de itens disponíveis para Function Calling do Gemini.

GET /api/v1/bot/availability?item_id=<id>&date=YYYY-MM-DD[&checkout=YYYY-MM-DD][&qty=<n>]
    Disponibilidade e preço real na data (usa ReservaPricingService).

GET /api/v1/bot/resources/availability?item_id=<id>&check_in_date=YYYY-MM-DD[&check_out_date=YYYY-MM-DD]
    Recursos físicos disponíveis no mesmo agrupamento do item comercial.

GET /api/v1/bot/locations
    Lista leve de venues/inboxes ativos (id, name, display_name, slug).

GET /api/v1/bot/slugs?source_id=<id>
    Dicionário completo de internal_slugs → {name, category, source, item_id}.

GET /api/v1/bot/reservations/search
    Busca paginada de reservas por texto livre, venue, status e intervalo de datas.

POST /api/v1/bot/reservations/create
    Cria nova reserva com cálculo de preço server-side automático.
    Retorna 409 se o recurso físico estiver indisponível (overbooking).

GET /api/v1/bot/categories
    Lista de slugs de categorias ativas (ex: ["geral","reserva"]). Consumido pelo
    n8n para popular o Redis e eliminar o array hardcoded de categorias válidas.

GET /api/v1/bot/context-catalog
    Catálogo compacto e versionado para seleção multilabel de contextos.

POST /api/v1/bot/contexts/resolve
    Resolve IDs/slugs selecionados em blocos completos para composição do prompt.

GET /api/v1/bot/now
    Retorna data e hora atual de Brasília (GMT-3) com campo system_prompt_line
    pronto para injeção no system prompt do agente n8n. Chamar ANTES do agente IA.

GET /api/v1/bot/tools-definition
    Schema OpenAPI/Gemini Function Calling que ensina o Gemini a usar esta API.

Exemplo n8n (HTTP Request node):
    URL: https://<vps>/api/v1/bot/now
    Headers: X-Bot-Api-Key: {{ $env.SISTUR_BOT_API_KEY }}
    → injete {{ $json.system_prompt_line }} como primeira linha do system prompt do agente
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from typing import Any

from flask import jsonify, request
from sqlalchemy import func

from app.blueprints.bot_api import bp

logger = logging.getLogger(__name__)

_BOT_API_KEY: str = os.environ.get("BOT_API_KEY", "")


def _bot_effective_checkout(
    category: Any,
    check_in: date,
    requested_check_out: date | None,
) -> tuple[date | None, date]:
    """Normaliza checkout conforme regra da categoria para rotas do bot."""
    if category is not None and getattr(category, "single_day_only", False):
        return None, check_in
    check_out = requested_check_out or (check_in + timedelta(days=1))
    if check_out == check_in:
        check_out = check_in + timedelta(days=1)
    return check_out, check_out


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

    Inclui data e hora atual no fuso de Brasília (GMT-3) para que o agente
    resolva datas implícitas do cliente (amanhã, dia X, próximo sábado etc.)
    sem depender de relógio externo.

    Suporta dois modos de resolução de contexto:
    - ``inbox_id`` (preferencial): resolve diretamente via venue → BotIntelligence,
      sem classificação LLM.  Passar o ``inbox.id`` do payload Chatwoot.
    - ``category`` (fallback): slug da categoria configurada no painel Bot Intelligence.

    Suporta duas versões de payload via parâmetro ``v``:
    - ``v=1`` (padrão, retrocompatível): retorna ``bot_identity``, ``rules``, ``live_info``.
    - ``v=2`` (arquitetura 3 blocos): retorna ``global_block``, ``identity_block``,
      ``context_block``, ``live_info``.  O bloco global contém a data/hora e regras
      fixas; o bloco de identidade contém a persona; o bloco de contexto contém
      regras de negócio e dados em tempo real.  Esta versão habilita cache de prefixo
      no LLM ao manter os blocos mais estáveis antes do bloco dinâmico.

    Query Params:
        inbox_id (int, opcional): ID do inbox Chatwoot. Tem prioridade sobre ``category``.
        category (str, opcional): Slug da categoria. Obrigatório se ``inbox_id`` ausente.
        v (str, opcional): Versão do payload.  ``"1"`` (padrão) ou ``"2"``.
        intent (str, opcional): Intenção da mensagem do cliente.  ``"information"`` (padrão),
            ``"transactional"`` ou ``"social"``.  Para ``v=2``, mensagens ``social`` omitem
            dados de negócio e tempo real, reduzindo o contexto a global + identidade.
        sections (str, opcional): Quando ``"terms_only"``, retorna somente os Informativos
            marcados com sync_bot=True.  Projetado para uso como ferramenta do AI Agent
            (n8n tool ``consultar_termos``): o agente só chama este endpoint quando o
            cliente pergunta sobre condições, políticas, regras ou termos.

    Returns:
        v=1 → 200 — {status, data: {category, bot_identity, rules, live_info, current_datetime}}
        v=2 → 200 — {status, data: {category, global_block, identity_block, context_block,
                                     live_info, current_datetime}}
        sections=terms_only → 200 — {status, data: {category, sections, terms_block}}
        400 — Parâmetros ausentes ou inválidos.
        404 — Categoria/inbox não configurado.
        500 — Erro interno.
    """
    from datetime import datetime, timezone, timedelta

    from app.services.bot_context_service import BotContextService

    inbox_id_raw = request.args.get("inbox_id", "").strip()
    source_id_raw = request.args.get("source_id", "").strip()
    category = request.args.get("category", "").strip().lower()
    versao = request.args.get("v", "1").strip()
    intent = request.args.get("intent", "information").strip().lower()
    sections = request.args.get("sections", "").strip().lower()
    context_slugs_raw = request.args.get("context_slugs", "").strip()
    context_slugs = [s.strip() for s in context_slugs_raw.split(",") if s.strip()] if context_slugs_raw else []

    source_id = None
    if source_id_raw:
        try:
            source_id = int(source_id_raw)
        except ValueError:
            return jsonify({
                "status": "error",
                "message": "'source_id' deve ser um inteiro.",
            }), 400

    if not inbox_id_raw and not category and not context_slugs:
        return jsonify({
            "status": "error",
            "message": "Informe 'inbox_id', 'category' ou 'context_slugs'.",
        }), 400

    # --- sections=terms_only: resposta leve só com informativos -----------------
    if sections == "terms_only":
        try:
            if inbox_id_raw:
                try:
                    inbox_id = int(inbox_id_raw)
                except ValueError:
                    return jsonify({"status": "error", "message": "'inbox_id' deve ser um inteiro."}), 400
                terms = BotContextService.obter_termos_por_inbox(inbox_id)
            else:
                terms = BotContextService.obter_termos(
                    category,
                    source_id=source_id,
                )
        except ValueError as exc:
            msg = str(exc)
            status_code = 404 if "não encontrado" in msg or "não está vinculado" in msg or "Nenhum venue" in msg else 400
            return jsonify({"status": "error", "message": msg}), status_code
        except Exception:
            logger.exception("Erro ao obter termos (inbox_id=%s category=%s).", inbox_id_raw, category)
            return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500
        return jsonify({"status": "success", "data": terms}), 200

    try:
        if versao == "2":
            # Arquitetura 3 blocos: global_block / identity_block / context_block.
            # current_datetime já é embutido dentro de obter_contexto_v2.
            if context_slugs and inbox_id_raw:
                # Seletor multilabel: context_block via catálogo versionado.
                try:
                    inbox_id = int(inbox_id_raw)
                except ValueError:
                    return jsonify({"status": "error", "message": "'inbox_id' deve ser um inteiro."}), 400
                from app.services.bot_venue_config_service import BotVenueConfigService
                source = BotVenueConfigService.obter_source(inbox_id=inbox_id)
                contexto = BotContextService.obter_contexto_v2_multilabel(
                    source_id=source.id,
                    context_slugs=context_slugs,
                    intent=intent,
                )
            elif inbox_id_raw:
                try:
                    inbox_id = int(inbox_id_raw)
                except ValueError:
                    return jsonify({"status": "error", "message": "'inbox_id' deve ser um inteiro."}), 400
                # Se o n8n já realizou o roteamento e enviou category explícito,
                # usa o category recebido diretamente — não reprocessa via inbox.
                if category:
                    from app.services.bot_venue_config_service import BotVenueConfigService
                    source = BotVenueConfigService.obter_source(inbox_id=inbox_id)
                    contexto = BotContextService.obter_contexto_v2(
                        category,
                        intent=intent,
                        source_id=source.id,
                    )
                else:
                    contexto = BotContextService.obter_contexto_v2_por_inbox(inbox_id, intent=intent)
            else:
                contexto = BotContextService.obter_contexto_v2(
                    category,
                    intent=intent,
                    source_id=source_id,
                )
        else:
            # v=1 — payload legado; mantém backward compatibility total com n8n existente.
            if inbox_id_raw:
                try:
                    inbox_id = int(inbox_id_raw)
                except ValueError:
                    return jsonify({"status": "error", "message": "'inbox_id' deve ser um inteiro."}), 400
                contexto = BotContextService.obter_contexto_por_inbox(inbox_id)
            else:
                contexto = BotContextService.obter_contexto(
                    category,
                    source_id=source_id,
                )

            tz_brasilia = timezone(timedelta(hours=-3))
            agora = datetime.now(tz_brasilia)
            _dias_semana = [
                "segunda-feira", "terça-feira", "quarta-feira",
                "quinta-feira", "sexta-feira", "sábado", "domingo",
            ]
            contexto["current_datetime"] = {
                "iso": agora.strftime("%Y-%m-%dT%H:%M:%S"),
                "date": agora.strftime("%Y-%m-%d"),
                "time": agora.strftime("%H:%M"),
                "weekday": _dias_semana[agora.weekday()],
                "timezone": "America/Sao_Paulo (GMT-3)",
            }

    except ValueError as exc:
        msg = str(exc)
        status = 404 if "não encontrado" in msg or "não está vinculado" in msg or "Nenhum venue" in msg else 400
        return jsonify({"status": "error", "message": msg}), status
    except Exception:
        logger.exception("Erro ao obter contexto (inbox_id=%s category=%s v=%s).", inbox_id_raw, category, versao)
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    from app.services.bot_venue_config_service import BotVenueConfigService
    venue_config = BotVenueConfigService.obter_ou_criar(
        contexto["source_id"]
    )
    contexto["bot_ativo"] = venue_config.is_active

    return jsonify({"status": "success", "data": contexto}), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/now
# ---------------------------------------------------------------------------

@bp.route("/status", methods=["GET"])
@_require_bot_api_key
def bot_status():
    """Retorna o estado operacional do bot em uma chamada leve, sem contexto completo.

    Endpoint mínimo usado pelo n8n no início do pipeline para decidir se deve
    prosseguir antes de qualquer chamada cara (Gemini, Redis, Sistur context).

    Returns:
        200 — {"bot_ativo": bool}
    """
    from app.services.bot_venue_config_service import BotVenueConfigService

    source_id_raw = request.args.get("source_id", "").strip()
    inbox_id_raw = request.args.get("inbox_id", "").strip()
    if not source_id_raw and not inbox_id_raw:
        return jsonify({
            "status": "error",
            "message": "Informe 'source_id' ou 'inbox_id'.",
        }), 400
    try:
        if inbox_id_raw:
            source = BotVenueConfigService.obter_source(
                inbox_id=int(inbox_id_raw)
            )
        else:
            source = BotVenueConfigService.obter_source(
                source_id=int(source_id_raw)
            )
        config = BotVenueConfigService.obter_ou_criar(source.id)
    except (TypeError, ValueError) as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    return jsonify({
        "bot_ativo": config.is_active,
        "source_id": source.id,
    }), 200


@bp.route("/conversations/upsert-state", methods=["POST"])
@_require_bot_api_key
def upsert_conversation_state():
    """Cria ou atualiza o estado estruturado de uma conversa do bot.

    O n8n deve chamar este endpoint no começo do fluxo com os dados extraídos
    do payload Chatwoot. Nesta fase, o estado é observacional: persiste fatos
    para debug e contexto, sem ainda comandar decisões do agente.
    """
    from app.services.bot_conversation_state_service import BotConversationStateService

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    try:
        state = BotConversationStateService.upsert_state(body)
        return jsonify({
            "status": "success",
            "data": BotConversationStateService.serialize_with_draft_summary(state),
        }), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao atualizar estado da conversa do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


@bp.route("/conversations/state", methods=["GET"])
@_require_bot_api_key
def get_conversation_state():
    """Consulta o estado estruturado de uma conversa do bot."""
    from app.services.bot_conversation_state_service import BotConversationStateService

    conversation_id = request.args.get("conversation_id", "").strip()
    provider = request.args.get("provider", "chatwoot").strip() or "chatwoot"
    if not conversation_id:
        return jsonify({"status": "error", "message": "Parâmetro 'conversation_id' é obrigatório."}), 400

    try:
        state = BotConversationStateService.get_state(conversation_id, provider)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    if state is None:
        return jsonify({"status": "error", "message": "Estado da conversa não encontrado."}), 404

    return jsonify({
        "status": "success",
        "data": BotConversationStateService.serialize(state),
    }), 200


@bp.route("/conversations/draft", methods=["GET"])
@_require_bot_api_key
def get_conversation_draft():
    """Consulta o rascunho estruturado de reserva da conversa."""
    from app.services.bot_conversation_state_service import BotConversationStateService

    conversation_id = request.args.get("conversation_id", "").strip()
    provider = request.args.get("provider", "chatwoot").strip() or "chatwoot"
    if not conversation_id:
        return jsonify({"status": "error", "message": "Parâmetro 'conversation_id' é obrigatório."}), 400

    try:
        state = BotConversationStateService.get_state(conversation_id, provider)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    if state is None:
        return jsonify({"status": "error", "message": "Estado da conversa não encontrado."}), 404

    return jsonify({
        "status": "success",
        "data": BotConversationStateService.serialize_with_draft_summary(state),
    }), 200


@bp.route("/conversations/draft/upsert", methods=["POST"])
@_require_bot_api_key
def upsert_conversation_draft():
    """Cria ou atualiza o rascunho de reserva da conversa.

    Body JSON:
        provider        (str, opcional): padrão "chatwoot".
        conversation_id (str, obrigatório)
        replace         (bool, opcional): substitui o draft em vez de mesclar.
        draft_patch     (object, obrigatório): campos parciais do rascunho.

    Campos aceitos em draft_patch:
        source_name, category_name, booking_name, booking_name_confirmed,
        reservation_name, customer_name, customer_name_source,
        customer_name_confirmed, customer_document, customer_phone,
        check_in_date, check_out_date, people_count,
        entry_counts, entry_age_details, entry_counts_confirmed,
        children_checked, children_count, children_ages, senior_count,
        guest_ages, items, notes.
    """
    from app.services.bot_conversation_state_service import BotConversationStateService

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    try:
        state = BotConversationStateService.upsert_draft(body)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao atualizar rascunho da conversa do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    return jsonify({
        "status": "success",
        "data": BotConversationStateService.serialize_with_draft_summary(state),
    }), 200


@bp.route("/conversations/draft", methods=["DELETE"])
@_require_bot_api_key
def clear_conversation_draft():
    """Limpa o rascunho de reserva e a última cotação da conversa."""
    from app.services.bot_conversation_state_service import BotConversationStateService

    body = request.get_json(silent=True) or {}
    conversation_id = str(body.get("conversation_id") or request.args.get("conversation_id") or "").strip()
    provider = str(body.get("provider") or request.args.get("provider") or "chatwoot").strip() or "chatwoot"
    if not conversation_id:
        return jsonify({"status": "error", "message": "conversation_id é obrigatório."}), 400

    try:
        state = BotConversationStateService.clear_draft(conversation_id, provider)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 404
    except Exception:
        logger.exception("Erro ao limpar rascunho da conversa do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    return jsonify({
        "status": "success",
        "data": BotConversationStateService.serialize_with_draft_summary(state),
    }), 200


def _bot_fmt_brl(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return f"R$ {amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _bot_fmt_date(value: Any) -> str:
    if not value:
        return "Não informado"
    try:
        parsed = date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value)
    return parsed.strftime("%d/%m/%Y")


def _bot_customer_reservation_summary(
    *,
    draft: dict[str, Any],
    quote: dict[str, Any],
    reservation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    items_source = reservation.get("items") if reservation else quote.get("items_breakdown")
    items_source = items_source or []

    regular_items: list[dict[str, Any]] = []
    barbecue_items: list[dict[str, Any]] = []
    for raw in items_source:
        item_name = raw.get("item_name") or f"Item {raw.get('item_id')}"
        unit_price = raw.get("unit_price")
        quantity = int(raw.get("quantity") or 0)
        item_total = raw.get("item_total")
        if item_total is None:
            item_total = raw.get("locked_price")
        item_data = {
            "name": item_name,
            "quantity": quantity,
            "unit_price": unit_price,
            "total": item_total,
            "resource_id": raw.get("resource_id"),
            "resource_name": raw.get("resource_name") or raw.get("resource"),
            "group_path": raw.get("group_path"),
        }
        if "churrasqueira" in str(item_name).lower():
            barbecue_items.append(item_data)
        else:
            regular_items.append(item_data)

    pricing = reservation.get("pricing") if reservation else quote
    pricing = pricing or {}
    summary = {
        "reservation_id": reservation.get("id") if reservation else None,
        "customer": {
            "name": (reservation.get("customer_name") if reservation else draft.get("customer_name")) or "Não informado",
            "document": draft.get("customer_document") or "Não informado",
            "phone": draft.get("customer_phone") or "Não informado",
        },
        "reservation": {
            "source_name": draft.get("source_name") or "Não informado",
            "category_name": draft.get("category_name") or "Não informado",
            "check_in_date": draft.get("check_in_date"),
            "check_out_date": draft.get("check_out_date"),
        },
        "items": regular_items,
        "barbecues": barbecue_items,
        "pricing": {
            "subtotal": pricing.get("subtotal"),
            "discount": pricing.get("discount", pricing.get("discount_amount", 0.0)),
            "service_fee": pricing.get("service_fee", 0.0),
            "total": pricing.get("total"),
        },
    }

    def item_line(item: dict[str, Any]) -> str:
        unit_price = item.get("unit_price")
        unit_text = "valor unitário variável" if unit_price is None else f"unit. {_bot_fmt_brl(unit_price)}"
        resource_text = f" - {item['resource_name']}" if item.get("resource_name") else ""
        return (
            f"- {item['name']}{resource_text}: {item['quantity']}x "
            f"({unit_text}) = {_bot_fmt_brl(item.get('total'))}"
        )

    item_lines = [item_line(item) for item in regular_items] or ["- Nenhum"]
    barbecue_lines = [item_line(item) for item in barbecue_items] or ["- Nenhuma"]
    title = (
        "Reserva criada com sucesso"
        if reservation
        else "Cotação da sua reserva (nenhuma reserva foi criada ainda)"
    )
    suffix = (
        "\n\nAgora, preciso saber qual método de pagamento você prefere: PIX ou cartão?"
        if reservation
        else "\n\nEsta é apenas uma cotação. Você confirma a criação da reserva com esses dados e valores?"
    )
    reservation_number = f"\nReserva: #{reservation['id']}" if reservation else ""

    _checkin = summary['reservation']['check_in_date']
    _checkout = summary['reservation']['check_out_date']
    if _checkout and _checkout != _checkin:
        _date_lines = (
            f"Check-in: {_bot_fmt_date(_checkin)}\n"
            f"Check-out: {_bot_fmt_date(_checkout)}"
        )
    else:
        _date_lines = f"Data: {_bot_fmt_date(_checkin)}"

    message = (
        f"{title}\n"
        f"{reservation_number}\n"
        f"Nome: {summary['customer']['name']}\n"
        f"CPF: {summary['customer']['document']}\n"
        f"Telefone: {summary['customer']['phone']}\n\n"
        f"Local: {summary['reservation']['source_name']}\n"
        f"Tipo de reserva: {summary['reservation']['category_name']}\n"
        f"{_date_lines}\n\n"
        "Itens de reserva:\n"
        f"{chr(10).join(item_lines)}\n\n"
        "Churrasqueiras:\n"
        f"{chr(10).join(barbecue_lines)}\n\n"
        f"Subtotal: {_bot_fmt_brl(summary['pricing']['subtotal'])}\n"
        f"Desconto: {_bot_fmt_brl(summary['pricing']['discount'])}\n"
        f"Valor total: {_bot_fmt_brl(summary['pricing']['total'])}"
        f"{suffix}"
    )

    summary["customer_message"] = message
    return summary


def _bot_validate_payment_conversation_state(
    *,
    conversation_id: str | None,
    provider: str,
    reserva,
):
    """Valida, quando informado, se a conversa pode gerar pagamento para a reserva."""
    conversation_id = str(conversation_id or "").strip()
    if not conversation_id:
        return None

    from app.extensions import db
    from app.models.reservas import Reserva
    from app.services.bot_conversation_state_service import BotConversationStateService

    state = BotConversationStateService.get_state(conversation_id, provider)
    if state is None:
        return jsonify({
            "status": "error",
            "message": "Estado da conversa não encontrado para gerar pagamento.",
        }), 409

    workflow = BotConversationStateService.summarize_workflow_state(state)
    if workflow["workflow_state"] != "waiting_payment_method":
        return jsonify({
            "status": "error",
            "message": (
                "A conversa não está aguardando forma de pagamento. "
                f"Estado atual: {workflow['workflow_state']}."
            ),
            "workflow": workflow,
        }), 409

    linked_ids = {state.last_reservation_id} if state.last_reservation_id else set()
    linked_reserva = db.session.get(Reserva, state.last_reservation_id) if state.last_reservation_id else None
    if linked_reserva and linked_reserva.group_id:
        linked_ids.update(
            row[0]
            for row in db.session.query(Reserva.id).filter(Reserva.group_id == linked_reserva.group_id)
        )
    if reserva.id not in linked_ids:
        return jsonify({
            "status": "error",
            "message": (
                f"Reserva #{reserva.id} não pertence à reserva aguardando pagamento "
                f"nesta conversa."
            ),
            "workflow": workflow,
        }), 409

    return None


@bp.route("/conversations/draft/quote", methods=["POST"])
@_require_bot_api_key
def quote_conversation_draft():
    """Cota a reserva usando o rascunho persistido da conversa."""
    from flask import current_app

    from app.services.bot_conversation_state_service import BotConversationStateService

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    conversation_id = str(body.get("conversation_id") or "").strip()
    provider = str(body.get("provider") or "chatwoot").strip() or "chatwoot"
    if not conversation_id:
        return jsonify({"status": "error", "message": "conversation_id é obrigatório."}), 400

    try:
        state, draft = BotConversationStateService.get_effective_draft_for_action(
            conversation_id,
            provider,
            action="quote",
        )
    except ValueError as exc:
        # Enriquecer a resposta de erro com o draft_summary para que o bot
        # receba blocking_reason e next_question e saiba o que perguntar.
        state = BotConversationStateService.get_state(conversation_id, provider)
        if state is not None:
            summary = BotConversationStateService.summarize_draft(state)
            return jsonify({
                "status": "error",
                "message": str(exc),
                "blocking_reason": summary.get("blocking_reason"),
                "next_question": summary.get("next_question"),
                "missing_for_quote": summary.get("missing_for_quote", []),
            }), 400
        return jsonify({"status": "error", "message": str(exc)}), 400

    quote_payload = {
        "source_name": draft["source_name"],
        "category_name": draft["category_name"],
        "check_in_date": draft["check_in_date"],
        "check_out_date": draft.get("check_out_date"),
        "items": draft["items"],
    }

    with current_app.test_client() as client:
        response = client.post(
            "/api/v1/bot/reservations/quote",
            json=quote_payload,
            headers={"X-Bot-Api-Key": _BOT_API_KEY},
        )

    response_json = response.get_json(silent=True) or {}
    if response.status_code >= 400 or response_json.get("status") != "success":
        return jsonify(response_json or {"status": "error", "message": "Falha ao cotar rascunho."}), response.status_code

    quote_data = response_json["data"]
    state = BotConversationStateService.store_quote(state, quote_data)
    customer_summary = _bot_customer_reservation_summary(draft=draft, quote=quote_data)
    return jsonify({
        "status": "success",
        "data": {
            "quote": quote_data,
            "customer_summary": customer_summary,
            "customer_message": customer_summary["customer_message"],
            "state": BotConversationStateService.serialize_with_draft_summary(state),
        },
    }), 200


@bp.route("/conversations/draft/create-reservation", methods=["POST"])
@_require_bot_api_key
def create_reservation_from_conversation_draft():
    """Cria reserva usando o rascunho persistido e uma cotação anterior."""
    from flask import current_app

    from app.services.bot_conversation_state_service import BotConversationStateService

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    conversation_id = str(body.get("conversation_id") or "").strip()
    provider = str(body.get("provider") or "chatwoot").strip() or "chatwoot"
    confirmed = bool(body.get("confirmed"))
    if not conversation_id:
        return jsonify({"status": "error", "message": "conversation_id é obrigatório."}), 400
    if not confirmed:
        return jsonify({
            "status": "error",
            "message": "Confirmação explícita é obrigatória para criar reserva a partir do rascunho.",
        }), 400

    try:
        state, draft = BotConversationStateService.get_effective_draft_for_action(
            conversation_id,
            provider,
            action="create",
        )
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400

    if not state.last_quote_json:
        return jsonify({
            "status": "error",
            "message": "Cote o rascunho antes de criar a reserva.",
        }), 409

    if BotConversationStateService.quote_awaits_new_message(state):
        return jsonify({
            "status": "error",
            "message": (
                "A cotação foi gerada nesta mesma mensagem e o cliente ainda não a viu. "
                "Apresente o valor da cotação ao cliente e aguarde a confirmação dele "
                "em uma nova mensagem antes de criar a reserva."
            ),
        }), 409

    workflow = BotConversationStateService.summarize_workflow_state(state)
    if workflow["workflow_state"] != "quoted_waiting_confirmation":
        return jsonify({
            "status": "error",
            "message": (
                "A conversa não está pronta para criar reserva. "
                f"Estado atual: {workflow['workflow_state']}."
            ),
            "workflow": workflow,
        }), 409

    create_payload = {
        "source_name": draft["source_name"],
        "category_name": draft["category_name"],
        "customer_name": draft["customer_name"],
        "customer_document": draft.get("customer_document"),
        "customer_phone": draft.get("customer_phone"),
        "check_in_date": draft["check_in_date"],
        "check_out_date": draft.get("check_out_date"),
        "items": draft["items"],
        "metadata_info": {
            "conversation_id": conversation_id,
            "provider": provider,
            "origem_canal": "bot",
            "booking_name": draft.get("booking_name"),
        },
    }

    with current_app.test_client() as client:
        response = client.post(
            "/api/v1/bot/reservations/create",
            json=create_payload,
            headers={"X-Bot-Api-Key": _BOT_API_KEY},
        )

    response_json = response.get_json(silent=True) or {}
    if response.status_code >= 400 or response_json.get("status") != "success":
        return jsonify(response_json or {"status": "error", "message": "Falha ao criar reserva."}), response.status_code

    reservation_data = response_json["data"]
    state = BotConversationStateService.store_reservation_created(state, reservation_data)
    customer_summary = _bot_customer_reservation_summary(
        draft=draft,
        quote=state.last_quote_json and BotConversationStateService._decode_json(state.last_quote_json) or {},
        reservation=reservation_data,
    )
    return jsonify({
        "status": "success",
        "data": {
            "reservation": reservation_data,
            "customer_summary": customer_summary,
            "customer_message": customer_summary["customer_message"],
            "state": BotConversationStateService.serialize_with_draft_summary(state),
        },
    }), 201


@bp.route("/now", methods=["GET"])
@_require_bot_api_key
def agora():
    """Retorna data e hora atual de Brasília (GMT-3) pronta para injeção no system prompt.

    Endpoint leve chamado pelo n8n antes do agente IA. O campo 'system_prompt_line'
    deve ser inserido como primeira linha do system prompt do agente para garantir
    que o Gemini use a data real e não a data do treinamento.

    Returns:
        200 — {date, time, weekday, iso, system_prompt_line}
    """
    from datetime import datetime, timezone, timedelta

    tz_brasilia = timezone(timedelta(hours=-3))
    agora_brt = datetime.now(tz_brasilia)

    _dias_semana = [
        "segunda-feira", "terça-feira", "quarta-feira",
        "quinta-feira", "sexta-feira", "sábado", "domingo",
    ]
    _meses = [
        "janeiro", "fevereiro", "março", "abril", "maio", "junho",
        "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
    ]

    dia = agora_brt.day
    mes_nome = _meses[agora_brt.month - 1]
    ano = agora_brt.year
    dia_semana = _dias_semana[agora_brt.weekday()]
    hora = agora_brt.strftime("%H:%M")

    system_prompt_line = (
        f"[SISTEMA] Data e hora atual: {dia_semana}, {dia} de {mes_nome} de {ano}, {hora} "
        f"(fuso de Brasília, GMT-3). "
        f"Use esta data como referência absoluta para qualquer cálculo de datas. "
        f"NUNCA use sua memória de treinamento para inferir a data de hoje."
    )

    return jsonify({
        "date": agora_brt.strftime("%Y-%m-%d"),
        "time": hora,
        "weekday": dia_semana,
        "iso": agora_brt.strftime("%Y-%m-%dT%H:%M:%S"),
        "system_prompt_line": system_prompt_line,
    }), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/categories
# ---------------------------------------------------------------------------

@bp.route("/categories", methods=["GET"])
@_require_bot_api_key
def listar_categories():
    """Retorna lista de slugs de categorias de bot ativas no Sistur.

    Consumido pelo n8n para eliminar o array hardcoded de categorias válidas.
    O n8n armazena o resultado no Redis (chave ``sistur:bot:valid_categories``)
    e o lê a cada mensagem para validar a categoria classificada pelo LLM.

    Returns:
        200 — {status, data: {categories: [...slugs], count: int}}
        500 — Erro interno.

    Example response::

        {
          "status": "success",
          "data": {
            "categories": ["geral", "gastronomia", "reserva", "vinhedo"],
            "count": 4
          }
        }
    """
    from app.services.bot_context_service import BotContextService

    source_id_raw = request.args.get("source_id", "").strip()
    inbox_id_raw = request.args.get("inbox_id", "").strip()
    try:
        source_id = None
        if inbox_id_raw:
            from app.services.bot_venue_config_service import BotVenueConfigService
            source = BotVenueConfigService.obter_source(inbox_id=int(inbox_id_raw))
            source_id = source.id
        elif source_id_raw:
            source_id = int(source_id_raw)
        slugs = BotContextService.listar_slugs(source_id=source_id)
        return jsonify({
            "status": "success",
            "data": {
                "categories": slugs,
                "count": len(slugs),
                "source_id": source_id,
            },
        }), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao listar categorias de bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# GET /api/v1/bot/context-catalog
# ---------------------------------------------------------------------------

@bp.route("/context-catalog", methods=["GET"])
@_require_bot_api_key
def listar_context_catalog():
    """Retorna metadados compactos para o seletor multilabel do n8n.

    Query Params:
        applies_to (str, optional): Modalidade, como ``day_use`` ou ``camping``.
        priority (str, optional): Lista separada por vírgulas de prioridades.

    Returns:
        200 — ``{status, data: {contexts, count, source}}``.
        500 — Erro interno.

    O campo ``content`` não é retornado neste endpoint. O texto completo deve
    ser obtido apenas após a seleção, via ``POST /contexts/resolve``.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService
    from app.services.bot_venue_config_service import BotVenueConfigService

    priorities = [
        value.strip()
        for value in request.args.get("priority", "").split(",")
        if value.strip()
    ]
    try:
        source_id_raw = request.args.get("source_id", "").strip()
        inbox_id_raw = request.args.get("inbox_id", "").strip()
        if inbox_id_raw:
            source = BotVenueConfigService.obter_source(
                inbox_id=int(inbox_id_raw)
            )
        elif source_id_raw:
            source = BotVenueConfigService.obter_source(
                source_id=int(source_id_raw)
            )
        else:
            raise ValueError("Informe 'source_id' ou 'inbox_id'.")
        data = BotContextCatalogService.listar_catalogo(
            source_id=source.id,
            applies_to=request.args.get("applies_to"),
            priorities=priorities,
        )
        return jsonify({"status": "success", "data": data}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao listar catálogo de contextos do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# POST /api/v1/bot/contexts/resolve
# ---------------------------------------------------------------------------

@bp.route("/contexts/resolve", methods=["POST"])
@_require_bot_api_key
def resolver_contextos():
    """Resolve múltiplos contextos em conteúdo versionado para o prompt.

    JSON Body:
        context_ids (list[int], optional): IDs selecionados no catálogo.
        context_slugs (list[str], optional): Slugs selecionados no catálogo.
        applies_to (str, optional): Modalidade para validação de aplicabilidade.
        include_base (bool, optional): Inclui ``geral``. Padrão: ``true``.

    Returns:
        200 — Contextos completos, referências e ``merged_content``.
        400 — Corpo ou seleção inválida, desconhecida ou conflitante.
        500 — Erro interno.

    Ao menos uma das listas ``context_ids`` ou ``context_slugs`` é obrigatória.
    Esta rota não persiste contexto na conversa.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService
    from app.services.bot_venue_config_service import BotVenueConfigService

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({
            "status": "error",
            "message": "Corpo JSON deve ser um objeto.",
        }), 400

    context_ids = payload.get("context_ids", [])
    context_slugs = payload.get("context_slugs", [])
    include_base = payload.get("include_base", True)
    applies_to = payload.get("applies_to")
    source_id = payload.get("source_id")
    inbox_id = payload.get("inbox_id")
    if not isinstance(context_ids, list):
        return jsonify({
            "status": "error",
            "message": "'context_ids' deve ser uma lista.",
        }), 400
    if not isinstance(context_slugs, list):
        return jsonify({
            "status": "error",
            "message": "'context_slugs' deve ser uma lista.",
        }), 400
    if not isinstance(include_base, bool):
        return jsonify({
            "status": "error",
            "message": "'include_base' deve ser booleano.",
        }), 400
    if applies_to is not None and not isinstance(applies_to, str):
        return jsonify({
            "status": "error",
            "message": "'applies_to' deve ser uma string.",
        }), 400
    if source_id is None and inbox_id is None:
        return jsonify({
            "status": "error",
            "message": "Informe 'source_id' ou 'inbox_id'.",
        }), 400

    try:
        if inbox_id is not None:
            if isinstance(inbox_id, bool) or not isinstance(inbox_id, int):
                raise ValueError("'inbox_id' deve ser um inteiro.")
            source = BotVenueConfigService.obter_source(inbox_id=inbox_id)
        else:
            if isinstance(source_id, bool) or not isinstance(source_id, int):
                raise ValueError("'source_id' deve ser um inteiro.")
            source = BotVenueConfigService.obter_source(source_id=source_id)
        data = BotContextCatalogService.resolver_contextos(
            source_id=source.id,
            context_ids=context_ids,
            context_slugs=context_slugs,
            applies_to=applies_to,
            include_base=include_base,
        )
        return jsonify({"status": "success", "data": data}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao resolver contextos do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# POST /api/v1/bot/contexts/select  — persistência multilabel de contextos
# GET  /api/v1/bot/contexts          — consulta contextos ativos da conversa
# ---------------------------------------------------------------------------

@bp.route("/contexts/select", methods=["POST"])
@_require_bot_api_key
def selecionar_contextos():
    """Persiste uma seleção multilabel de contextos para uma conversa.

    JSON Body:
        conversation_id (str): ID da conversa no provider.
        provider (str, optional): Provider da conversa. Padrão: ``chatwoot``.
        topic_ids (list[int]): IDs dos BotContextTopic selecionados.
        origin (str, optional): ``selector`` | ``fallback`` | ``rule`` | ``manual``. Padrão: ``selector``.
        confidences (dict[str, float], optional): Score por topic_id (chave como string).
        reserva_id (int, optional): Reserva vinculada ao ciclo de contexto.
        raw_selection_json (str, optional): JSON bruto do seletor para auditoria.
        invalidar_anteriores (bool, optional): Arquiva ativos anteriores. Padrão: ``true``.

    Returns:
        201 — Contextos persistidos.
        400 — Parâmetros inválidos ou conversa não encontrada.
        500 — Erro interno.
    """
    from app.models.bot_conversation_state import BotConversationState
    from app.services.bot_conversation_context_service import BotConversationContextService

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    conversation_id = payload.get("conversation_id")
    provider = payload.get("provider", "chatwoot")
    topic_ids = payload.get("topic_ids", [])
    origin = payload.get("origin", "selector")
    confidences_raw = payload.get("confidences") or {}
    reserva_id = payload.get("reserva_id")
    raw_selection_json = payload.get("raw_selection_json")
    invalidar = payload.get("invalidar_anteriores", True)

    if not conversation_id:
        return jsonify({"status": "error", "message": "'conversation_id' é obrigatório."}), 400
    if not isinstance(topic_ids, list) or not topic_ids:
        return jsonify({"status": "error", "message": "'topic_ids' deve ser uma lista não vazia."}), 400
    if not all(isinstance(t, int) for t in topic_ids):
        return jsonify({"status": "error", "message": "'topic_ids' deve conter apenas inteiros."}), 400

    state = BotConversationState.query.filter_by(
        provider=provider, conversation_id=str(conversation_id)
    ).first()
    if state is None:
        return jsonify({
            "status": "error",
            "message": f"Conversa não encontrada: provider={provider!r} conversation_id={conversation_id!r}",
        }), 400

    confidences = {int(k): float(v) for k, v in confidences_raw.items() if k and v is not None}

    try:
        criados = BotConversationContextService.selecionar(
            conversation_state_id=state.id,
            topic_ids=topic_ids,
            origin=origin,
            confidences=confidences or None,
            reserva_id=reserva_id,
            raw_selection_json=raw_selection_json,
            invalidar_anteriores=bool(invalidar),
        )
        return jsonify({
            "status": "success",
            "data": [BotConversationContextService.to_dict(c) for c in criados],
        }), 201
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao selecionar contextos do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


@bp.route("/contexts", methods=["GET"])
@_require_bot_api_key
def listar_contextos_conversa():
    """Retorna os contextos ativos de uma conversa.

    Query params:
        conversation_id (str): ID da conversa no provider.
        provider (str, optional): Padrão: ``chatwoot``.
        include_history (bool, optional): Inclui histórico e expirados. Padrão: ``false``.

    Returns:
        200 — Lista de contextos (ativos ou todos se include_history=true).
        400 — Parâmetros inválidos.
        404 — Conversa não encontrada.
    """
    from app.models.bot_conversation_state import BotConversationState
    from app.services.bot_conversation_context_service import BotConversationContextService

    conversation_id = request.args.get("conversation_id")
    provider = request.args.get("provider", "chatwoot")
    include_history = request.args.get("include_history", "false").lower() == "true"

    if not conversation_id:
        return jsonify({"status": "error", "message": "'conversation_id' é obrigatório."}), 400

    state = BotConversationState.query.filter_by(
        provider=provider, conversation_id=str(conversation_id)
    ).first()
    if state is None:
        return jsonify({"status": "error", "message": "Conversa não encontrada."}), 404

    if include_history:
        items = BotConversationContextService.historico(conversation_state_id=state.id)
    else:
        items = BotConversationContextService.ativos(conversation_state_id=state.id)

    return jsonify({
        "status": "success",
        "data": [BotConversationContextService.to_dict(c) for c in items],
    }), 200


@bp.route("/contexts/expire", methods=["POST"])
@_require_bot_api_key
def expirar_contextos():
    """Expira contextos ativos de uma conversa por mudança de estado.

    JSON Body:
        conversation_id (str): ID da conversa.
        provider (str, optional): Padrão: ``chatwoot``.
        reason (str): Motivo da expiração (modality_changed, dates_changed,
            checkin, cancellation, completion, manual, new_selection).
        reserva_id (int, optional): Expira somente contextos desta reserva.

    Returns:
        200 — Número de contextos expirados.
        400 — Parâmetros inválidos ou conversa não encontrada.
    """
    from app.models.bot_conversation_state import BotConversationState
    from app.services.bot_conversation_context_service import BotConversationContextService

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    conversation_id = payload.get("conversation_id")
    provider = payload.get("provider", "chatwoot")
    reason = payload.get("reason")
    reserva_id = payload.get("reserva_id")

    if not conversation_id:
        return jsonify({"status": "error", "message": "'conversation_id' é obrigatório."}), 400
    if not reason:
        return jsonify({"status": "error", "message": "'reason' é obrigatório."}), 400

    state = BotConversationState.query.filter_by(
        provider=provider, conversation_id=str(conversation_id)
    ).first()
    if state is None:
        return jsonify({"status": "error", "message": "Conversa não encontrada."}), 400

    try:
        count = BotConversationContextService.expirar(
            conversation_state_id=state.id,
            reason=reason,
            reserva_id=reserva_id,
        )
        return jsonify({"status": "success", "expired_count": count}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao expirar contextos do bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500



# ---------------------------------------------------------------------------
# POST /api/v1/bot/contexts/feedback
# ---------------------------------------------------------------------------

@bp.route("/contexts/feedback", methods=["POST"])
@_require_bot_api_key
def registrar_feedback_contexto():
    """Registra feedback de qualidade em um BotConversationContext.

    JSON Body:
        context_id (int): ID do BotConversationContext a avaliar.
        feedback (str): ``"correct"``, ``"incorrect"``, ``"partial"`` ou ``"irrelevant"``.
        feedback_note (str, optional): Observação livre do operador ou sistema.

    Returns:
        200 — Feedback registrado.
        400 — Parâmetros inválidos ou contexto não encontrado.
    """
    from app.extensions import db
    from app.models.bot_conversation_context import BotConversationContext

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    context_id = payload.get("context_id")
    feedback = payload.get("feedback")
    feedback_note = payload.get("feedback_note")

    if not context_id:
        return jsonify({"status": "error", "message": "'context_id' é obrigatório."}), 400

    VALID_FEEDBACKS = {"correct", "incorrect", "partial", "irrelevant"}
    if not feedback or feedback not in VALID_FEEDBACKS:
        return jsonify({
            "status": "error",
            "message": f"'feedback' inválido. Use: {sorted(VALID_FEEDBACKS)}",
        }), 400

    ctx = db.session.get(BotConversationContext, int(context_id))
    if ctx is None:
        return jsonify({"status": "error", "message": "Contexto não encontrado."}), 400

    try:
        ctx.feedback = feedback
        if feedback_note is not None:
            ctx.feedback_note = str(feedback_note)[:1000]
        db.session.commit()
        return jsonify({"status": "success", "context_id": ctx.id, "feedback": ctx.feedback}), 200
    except Exception:
        logger.exception("Erro ao registrar feedback de contexto.")
        db.session.rollback()
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


# ---------------------------------------------------------------------------
# POST /api/v1/bot/escalations/log   — registra pergunta não respondida
# GET  /api/v1/bot/escalations       — lista escalações (admin)
# PATCH /api/v1/bot/escalations/<id>/status — atualiza status
# ---------------------------------------------------------------------------

@bp.route("/escalations/log", methods=["POST"])
@_require_bot_api_key
def escalation_log_create():
    """Registra uma pergunta que o bot não conseguiu responder."""
    from app.models.bot_escalation_log import BotEscalationLog
    data = request.get_json(silent=True) or {}

    inbox_id        = data.get("inbox_id") or request.args.get("inbox_id")
    conversation_id = data.get("conversation_id", "")
    source_id       = data.get("source_id")
    pergunta        = data.get("pergunta_cliente", "").strip()
    descricao       = data.get("descricao_bot", "").strip()

    if not conversation_id:
        return jsonify({"status": "error", "message": "conversation_id obrigatório"}), 400

    # Resolve source_id via inbox_id se não fornecido
    if not source_id and inbox_id:
        try:
            from app.models.bot_venue_config import BotVenueConfig
            from app.models.reservas import ReservaSource
            src = ReservaSource.query.filter_by(chatwoot_inbox_id=int(inbox_id)).first()
            if src:
                source_id = src.id
        except Exception:
            pass

    from app.extensions import db

    entry = BotEscalationLog(
        source_id=source_id,
        inbox_id=int(inbox_id) if inbox_id else None,
        conversation_id=str(conversation_id),
        pergunta_cliente=pergunta or None,
        descricao_bot=descricao or None,
        status="pending",
    )
    db.session.add(entry)
    db.session.commit()
    return jsonify({"status": "success", "id": entry.id}), 201


@bp.route("/escalations", methods=["GET"])
@_require_bot_api_key
def escalation_log_list():
    """Lista escalações com filtros opcionais."""
    from app.models.bot_escalation_log import BotEscalationLog
    source_id = request.args.get("source_id", type=int)
    status    = request.args.get("status")
    page      = request.args.get("page", 1, type=int)
    per_page  = min(request.args.get("per_page", 50, type=int), 200)

    q = BotEscalationLog.query
    if source_id:
        q = q.filter_by(source_id=source_id)
    if status:
        q = q.filter_by(status=status)
    q = q.order_by(BotEscalationLog.created_at.desc())

    pagination = q.paginate(page=page, per_page=per_page, error_out=False)
    return jsonify({
        "status": "success",
        "data": [e.to_dict() for e in pagination.items],
        "meta": {"page": page, "per_page": per_page, "total": pagination.total},
    }), 200


@bp.route("/escalations/<int:esc_id>/status", methods=["PATCH"])
@_require_bot_api_key
def escalation_log_status(esc_id):
    """Atualiza o status de uma escalação (pending/resolved/added_to_catalog)."""
    from app.extensions import db
    from app.models.bot_escalation_log import BotEscalationLog
    VALID = {"pending", "resolved", "added_to_catalog"}
    data   = request.get_json(silent=True) or {}
    status = data.get("status", "")
    if status not in VALID:
        return jsonify({"status": "error", "message": f"status inválido. Válidos: {VALID}"}), 400
    entry = BotEscalationLog.query.get_or_404(esc_id)
    entry.status = status
    db.session.commit()
    return jsonify({"status": "success", "data": entry.to_dict()}), 200


# ---------------------------------------------------------------------------
# POST   /api/v1/bot/harness/cleanup
# GET    /api/v1/bot/harness/clock
# POST   /api/v1/bot/harness/clock
# DELETE /api/v1/bot/harness/clock
# ---------------------------------------------------------------------------

@bp.route("/harness/cleanup", methods=["POST"])
@_require_bot_api_key
def harness_cleanup():
    """Remove dados gerados pelo harness de testes.

    Deleta BotConversationState (em cascade: BotConversationContext) dos
    conversation_ids informados.  Opcionalmente deleta Reservas por ID.

    JSON Body:
        conversation_ids (list[str]): IDs de conversas a limpar.
        provider (str, optional): Padrão: ``chatwoot``.
        delete_reservas (bool, optional): Se true, deleta reservas em ``reserva_ids``.
        reserva_ids (list[int], optional): IDs de Reserva a deletar.

    Returns:
        200 — Resumo do que foi deletado.
        400 — Parâmetros inválidos.
    """
    from app.extensions import db
    from app.models.bot_conversation_state import BotConversationState

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    conversation_ids = payload.get("conversation_ids", [])
    provider = payload.get("provider", "chatwoot")
    delete_reservas = bool(payload.get("delete_reservas", False))
    reserva_ids = payload.get("reserva_ids", [])

    if not isinstance(conversation_ids, list):
        return jsonify({"status": "error", "message": "'conversation_ids' deve ser uma lista."}), 400

    deleted_states = 0
    deleted_reservas = 0

    try:
        for cid in conversation_ids:
            states = BotConversationState.query.filter_by(
                provider=provider, conversation_id=str(cid)
            ).all()
            for state in states:
                db.session.delete(state)
                deleted_states += 1

        if delete_reservas and reserva_ids:
            from app.models.reservas import Reserva
            for rid in reserva_ids:
                r = db.session.get(Reserva, int(rid))
                if r is not None:
                    db.session.delete(r)
                    deleted_reservas += 1

        db.session.commit()
        return jsonify({
            "status": "success",
            "deleted_states": deleted_states,
            "deleted_reservas": deleted_reservas,
        }), 200
    except Exception:
        logger.exception("Erro ao executar harness cleanup.")
        db.session.rollback()
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


@bp.route("/harness/clock", methods=["GET"])
@_require_bot_api_key
def harness_clock_get():
    """Retorna o datetime efetivo atual (relógio do harness ou sistema).

    Returns:
        200 — ``{effective_now, source}`` onde source é ``"test_clock"`` ou ``"system"``.
    """
    from app.extensions import db
    from app.models.configuracoes import SystemSetting
    from app.services.bot_context_service import BotContextService

    agora = BotContextService._get_effective_now()
    setting = db.session.query(SystemSetting).filter_by(chave="bot.test_clock").first()
    source = "test_clock" if (setting and setting.valor) else "system"
    return jsonify({
        "status": "success",
        "effective_now": agora.isoformat(),
        "source": source,
    }), 200


@bp.route("/harness/clock", methods=["POST"])
@_require_bot_api_key
def harness_clock_set():
    """Define um datetime fixo para testes (relógio controlável).

    JSON Body:
        datetime (str): ISO 8601 — ex: ``"2026-07-15T10:00:00"``.

    Returns:
        200 — Relógio definido com o effective_now calculado.
        400 — Parâmetros inválidos.
    """
    from app.extensions import db
    from app.models.configuracoes import SystemSetting

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    dt_str = payload.get("datetime")
    if not dt_str:
        return jsonify({"status": "error", "message": "'datetime' é obrigatório."}), 400

    try:
        datetime.fromisoformat(str(dt_str))
    except ValueError:
        return jsonify({"status": "error", "message": "Formato de datetime inválido. Use ISO 8601."}), 400

    try:
        setting = db.session.query(SystemSetting).filter_by(chave="bot.test_clock").first()
        if setting is None:
            setting = SystemSetting(chave="bot.test_clock", valor=str(dt_str))
            db.session.add(setting)
        else:
            setting.valor = str(dt_str)
        db.session.commit()

        from app.services.bot_context_service import BotContextService
        effective = BotContextService._get_effective_now()
        return jsonify({
            "status": "success",
            "effective_now": effective.isoformat(),
            "source": "test_clock",
        }), 200
    except Exception:
        logger.exception("Erro ao definir test clock.")
        db.session.rollback()
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500


@bp.route("/harness/clock", methods=["DELETE"])
@_require_bot_api_key
def harness_clock_clear():
    """Remove o relógio de teste, voltando ao datetime real do sistema.

    Returns:
        200 — Relógio removido.
    """
    from app.extensions import db
    from app.models.configuracoes import SystemSetting

    try:
        setting = db.session.query(SystemSetting).filter_by(chave="bot.test_clock").first()
        if setting is not None:
            db.session.delete(setting)
            db.session.commit()
        return jsonify({"status": "success", "source": "system"}), 200
    except Exception:
        logger.exception("Erro ao limpar test clock.")
        db.session.rollback()
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500



# ---------------------------------------------------------------------------
# POST /api/v1/bot/harness/run  — runner de sequência de mensagens
# ---------------------------------------------------------------------------

@bp.route("/harness/run", methods=["POST"])
@_require_bot_api_key
def harness_run():
    """Executa um cenário de múltiplas mensagens em sequência via harness n8n.

    Cada step é enviado ao webhook do harness, mantendo o mesmo ``conversation_id``
    entre mensagens para simular uma conversa real.  O resultado consolida os
    relatórios de cada step e determina a aprovação geral do cenário.

    JSON Body:
        scenario_id       (str): Identificador do cenário.
        run_id            (str, optional): ID desta execução (gerado se omitido).
        harness_url       (str): URL do webhook do harness n8n.
        harness_api_key   (str, optional): API key do harness se protegido.
        conversation_id   (str, optional): ID fixo da conversa (gerado se omitido).
        initial_draft     (object, optional): Rascunho inicial semeado no step 1.
        inbox_id          (int, optional): Padrão 2.
        cleanup_after     (bool, optional): Deleta a conversa após o run (padrão true).
        steps             (list[object]): Lista de steps.
          Cada step:
            message           (str): Mensagem do cliente.
            expectations      (object, optional): Critérios de avaliação deste step.
            step_initial_draft (object, optional): Patch de draft específico deste step.
            timeout_seconds   (int, optional): Timeout em segundos (padrão 120).

    Returns:
        200 — Relatório consolidado do cenário.
        400 — Parâmetros inválidos.
    """
    import urllib.request
    import urllib.error
    import ssl
    import json as _json

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Corpo JSON deve ser um objeto."}), 400

    scenario_id = payload.get("scenario_id", "unnamed-scenario")
    run_id = payload.get("run_id") or f"{scenario_id}-{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    harness_url = payload.get("harness_url", "").strip()
    harness_api_key = payload.get("harness_api_key", "")
    inbox_id = int(payload.get("inbox_id", 2))
    cleanup_after = bool(payload.get("cleanup_after", True))
    initial_draft = payload.get("initial_draft") or {}
    steps_raw = payload.get("steps", [])

    if not harness_url:
        return jsonify({"status": "error", "message": "'harness_url' é obrigatório."}), 400
    if not isinstance(steps_raw, list) or len(steps_raw) == 0:
        return jsonify({"status": "error", "message": "'steps' deve ser lista não-vazia."}), 400

    conversation_id = payload.get("conversation_id") or f"harness-run-{run_id}"

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    step_results = []
    all_passed = True

    for i, step in enumerate(steps_raw):
        msg = str(step.get("message") or "").strip()
        if not msg:
            continue

        step_expectations = step.get("expectations") or {}
        step_draft_patch = step.get("step_initial_draft") or {}
        timeout_s = int(step.get("timeout_seconds", 120))

        # Only first step gets the global initial_draft
        effective_draft = {**initial_draft, **step_draft_patch} if i == 0 else step_draft_patch or None

        req_body = {
            "scenario_id": scenario_id,
            "run_id": f"{run_id}-step{i + 1}",
            "conversation_id": conversation_id,
            "message": msg,
            "inbox_id": inbox_id,
            "expectations": step_expectations,
        }
        if effective_draft:
            req_body["initial_draft"] = effective_draft

        req_json = _json.dumps(req_body).encode("utf-8")
        req = urllib.request.Request(harness_url, data=req_json, method="POST")
        req.add_header("Content-Type", "application/json")
        if harness_api_key:
            req.add_header("Authorization", f"Bearer {harness_api_key}")

        step_result = {
            "step": i + 1,
            "message": msg,
            "passed": False,
            "error": None,
            "report": None,
        }

        try:
            with urllib.request.urlopen(req, timeout=timeout_s, context=ctx) as resp:
                body = resp.read().decode("utf-8")
                report = _json.loads(body)
                step_result["report"] = report
                step_result["passed"] = bool(report.get("passed", False))
        except urllib.error.HTTPError as exc:
            step_result["error"] = f"HTTP {exc.code}: {exc.reason}"
        except urllib.error.URLError as exc:
            step_result["error"] = f"URLError: {exc.reason}"
        except Exception as exc:
            step_result["error"] = str(exc)

        if not step_result["passed"]:
            all_passed = False

        step_results.append(step_result)

    # Cleanup
    if cleanup_after:
        try:
            from app.models.bot_conversation_state import BotConversationState
            from app.extensions import db
            states = BotConversationState.query.filter_by(
                provider="chatwoot", conversation_id=conversation_id
            ).all()
            for s in states:
                db.session.delete(s)
            db.session.commit()
        except Exception:
            logger.exception("Erro ao limpar estado após harness run.")

    passed_count = sum(1 for s in step_results if s["passed"])
    total = len(step_results)

    return jsonify({
        "status": "success",
        "scenario_id": scenario_id,
        "run_id": run_id,
        "passed": all_passed,
        "summary": f"{passed_count}/{total} steps aprovados",
        "steps": step_results,
        "executed_at": datetime.now(timezone.utc).isoformat(),
    }), 200


# ---------------------------------------------------------------------------
# GET /api/v1/bot/items
# ---------------------------------------------------------------------------

@bp.route("/items", methods=["GET"])
@_require_bot_api_key
def listar_itens():
    """Retorna catálogo de itens de reserva visíveis ao bot (Function Calling).

    Filtra apenas itens com visible_to_bot=True por padrão, permitindo que o
    administrador oculte itens internos sem removê-los do catálogo admin.

    Query Params:
        source_id (int, optional):      Filtra por venue ID.
        source_name (str, optional):    Filtra por nome do venue (ex: "Cachoeira").
        category_name (str, optional):  Filtra por nome de categoria (ex: "Camping").
        include_hidden (bool, optional): Se "true", inclui itens com visible_to_bot=False.

    Returns:
        200 — {status, data: {sources: [...], items: [...]}}

        Cada item contém:
            id, name, category, source, base_price, billing_type,
            price_weekday, price_weekend, price_holiday, requires_deposit,
            is_entry_ticket, visible_to_bot, bot_description, group_id, group_name,
            group_path, uses_physical_resource

        400 — parâmetro inválido.
        500 — Erro interno.
    """
    from app.extensions import db
    from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource

    source_id_raw = request.args.get("source_id")
    source_name = request.args.get("source_name", "").strip() or None
    category_name = request.args.get("category_name", "").strip() or None
    include_hidden = request.args.get("include_hidden", "").lower() == "true"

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
                ReservaItem.deleted_at.is_(None),
                ReservaCategory.deleted_at.is_(None),
                ReservaSource.deleted_at.is_(None),
                ReservaSource.is_active.is_(True),
            )
            .order_by(ReservaSource.name, ReservaCategory.name, ReservaItem.name)
        )
        if not include_hidden:
            q = q.filter(ReservaItem.visible_to_bot.is_(True))
        if source_id is not None:
            q = q.filter(ReservaSource.id == source_id)
        if source_name is not None:
            q = q.filter(func.lower(ReservaSource.name) == source_name.lower())
        if category_name is not None:
            q = q.filter(func.lower(ReservaCategory.name) == category_name.lower())

        items = q.all()

        items_data: list[dict[str, Any]] = []
        seen_sources: dict[int, dict[str, Any]] = {}

        for item in items:
            cat = item.category
            src = cat.source

            if src.id not in seen_sources:
                seen_sources[src.id] = {"id": src.id, "name": src.name, "categories": []}
            src_entry = seen_sources[src.id]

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
                "group_id": item.group_id,
                "group_name": item.group.name if item.group and item.group.deleted_at is None else None,
                "group_path": item.group.display_path if item.group and item.group.deleted_at is None else None,
                "uses_physical_resource": item.group_id is not None,
                "base_price": float(item.price) if item.price is not None else None,
                "price_weekday": float(item.price_weekday) if item.price_weekday is not None else None,
                "price_weekend": float(item.price_weekend) if item.price_weekend is not None else None,
                "price_holiday": float(item.price_holiday) if item.price_holiday is not None else None,
                "billing_type": item.billing_type.value if item.billing_type else None,
                "requires_deposit": item.requires_deposit,
                "is_entry_ticket": item.is_entry_ticket,
                "visible_to_bot": item.visible_to_bot,
                "bot_description": item.bot_description,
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
# GET /api/v1/bot/resources/availability
# ---------------------------------------------------------------------------

@bp.route("/resources/availability", methods=["GET"])
@_require_bot_api_key
def listar_recursos_disponiveis_por_item():
    """Lista recursos físicos disponíveis no mesmo agrupamento de um item comercial.

    O contrato operacional do módulo de reservas é que ``ReservaItem.group_id`` e
    ``ReservaResource.group_id`` representam equivalência. Assim, ao selecionar
    "Churrasqueira Pequena (A)", o bot pode consultar este endpoint para obter
    as churrasqueiras físicas disponíveis dentro do mesmo agrupamento.

    Query Params:
        item_id (int): ID do item comercial/tarifa.
        check_in_date (str): Data de início no formato YYYY-MM-DD.
        check_out_date (str, opcional): Data final no formato YYYY-MM-DD. Quando
            ausente ou igual ao check-in, usa check_in + 1 dia.

    Returns:
        JSON com o item, agrupamento e lista de recursos físicos equivalentes.
    """
    from app.extensions import db
    from app.models.reservas import ReservaItem
    from app.services.reserva_service import ReservaService

    item_id_raw = request.args.get("item_id", "").strip()
    check_in_raw = request.args.get("check_in_date", "").strip()
    check_out_raw = request.args.get("check_out_date", "").strip()

    if not item_id_raw:
        return jsonify({"status": "error", "message": "Parâmetro 'item_id' é obrigatório."}), 400
    if not check_in_raw:
        return jsonify({"status": "error", "message": "Parâmetro 'check_in_date' é obrigatório."}), 400

    try:
        item_id = int(item_id_raw)
    except ValueError:
        return jsonify({"status": "error", "message": "item_id deve ser um inteiro."}), 400

    try:
        check_in = date.fromisoformat(check_in_raw)
        check_out = date.fromisoformat(check_out_raw) if check_out_raw else check_in + timedelta(days=1)
    except ValueError:
        return jsonify({"status": "error", "message": "Datas devem usar o formato YYYY-MM-DD."}), 400

    if check_out <= check_in:
        check_out = check_in + timedelta(days=1)

    item = (
        db.session.query(ReservaItem)
        .filter(
            ReservaItem.id == item_id,
            ReservaItem.deleted_at.is_(None),
        )
        .first()
    )
    if item is None:
        return jsonify({"status": "error", "message": f"Item {item_id} não encontrado."}), 404
    if item.category is None or item.category.deleted_at is not None:
        return jsonify({"status": "error", "message": f"Categoria do item {item_id} não encontrada."}), 400
    if item.group_id is None:
        return jsonify({
            "status": "success",
            "data": {
                "item": {
                    "id": item.id,
                    "name": item.name,
                    "category_name": item.category.name,
                    "source_name": item.category.source.name if item.category.source else None,
                    "group_id": None,
                    "group_name": None,
                    "group_path": None,
                    "uses_physical_resource": False,
                },
                "resources": [],
                "available_count": 0,
                "instrucao": "Este item não possui agrupamento e não exige recurso físico específico.",
            },
        }), 200

    recursos = ReservaService.verificar_disponibilidade_recursos(
        source_id=item.category.source_id,
        check_in=check_in,
        check_out=check_out,
    )
    recursos_do_grupo = [
        {
            "resource_id": recurso["resource_id"],
            "name": recurso["name"],
            "description": recurso.get("description"),
            "image_url": recurso.get("image_url"),
            "stock_quantity": recurso.get("stock_quantity"),
            "consumed": recurso.get("consumed"),
            "available": recurso.get("available"),
            "is_available": recurso.get("is_available"),
            "group_id": recurso.get("group_id"),
            "group_name": recurso.get("group_name"),
            "group_path": recurso.get("group_path"),
        }
        for recurso in recursos
        if recurso.get("group_id") == item.group_id
    ]

    return jsonify({
        "status": "success",
        "data": {
            "item": {
                "id": item.id,
                "name": item.name,
                "category_name": item.category.name,
                "source_name": item.category.source.name if item.category.source else None,
                "group_id": item.group_id,
                "group_name": item.group.name if item.group and item.group.deleted_at is None else None,
                "group_path": item.group.display_path if item.group and item.group.deleted_at is None else None,
                "uses_physical_resource": True,
            },
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "resources": recursos_do_grupo,
            "available_count": sum(1 for recurso in recursos_do_grupo if recurso["is_available"]),
            "instrucao": (
                "Use resource_id em AtualizarRascunhoReserva quando o cliente escolher "
                "uma unidade física. Se resource_id for omitido, o Sistur autoaloca "
                "um recurso disponível do mesmo agrupamento ao criar a reserva."
            ),
        },
    }), 200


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

    from app.services.bot_context_service import BotContextService
    valid_cats = BotContextService.listar_slugs()
    success = ping_bulk(contexts, slugs, locations, valid_categories=valid_cats)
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
# GET /api/v1/bot/reservations/search
# ---------------------------------------------------------------------------

@bp.route("/reservations/search", methods=["GET"])
@_require_bot_api_key
def buscar_reservas():
    """Busca reservas com filtros específicos e retorna payload enxuto para o AI Bot.

    Projetado para ser chamado pelo Gemini Function Calling quando o cliente
    perguntar sobre uma reserva existente (status, datas, itens alocados).

    A resposta omite dados sensíveis (CPF, IDs internos, valores de auditoria)
    e expõe apenas o que o bot precisa para informar o cliente.

    Todos os parâmetros são opcionais e combináveis.

    Query Params:
        cpf           (str, optional):  CPF ou CNPJ do cliente. Aceita formato com ou
                                        sem pontuação (ex: "123.456.789-00" ou
                                        "12345678900"). A busca normaliza os dígitos
                                        antes de comparar.
        reservation_id (int, optional): ID exato da reserva (Reserva.id).
        date          (str, optional):  YYYY-MM-DD. Retorna reservas cuja data de
                                        check-in ≤ date ≤ check-out (a data cai dentro
                                        do período da reserva).
        q             (str, optional):  Busca livre: nome do cliente, CPF/CNPJ ou
                                        telefone (metadata_info.telefone).
        source_id     (int, optional):  Filtra pelo venue (ReservaSource.id).
        status        (str, optional):  PENDING | PARTIALLY_PAID | PAID | CANCELED |
                                        COMPLETED. Padrão: todos exceto ARCHIVED_VERSION.
        check_in_from (str, optional):  Início do intervalo de check-in (YYYY-MM-DD).
        check_in_to   (str, optional):  Fim do intervalo de check-in (YYYY-MM-DD).
        page          (int, optional):  Página. Padrão: 1.
        per_page      (int, optional):  Itens por página. Padrão: 10. Máximo: 50.

    Returns:
        200 — {status, data: {reservations: [...], total, page, per_page, total_pages}}
        400 — Parâmetro inválido.
        500 — Erro interno.

    Business rules:
        - ARCHIVED_VERSION sempre excluído (versões antigas de edições).
        - Soft-deletados (deleted_at NOT NULL) sempre excluídos.
        - CPF normalizado para dígitos para comparação; aceita stored com ou sem formatação.
        - date filtra por sobreposição: check_in_date ≤ date ≤ coalesce(check_out_date, check_in_date).
        - Items carregados em 2 queries extras via selectinload (sem N+1).
        - CPF nunca retornado na resposta.
    """
    import re as _re

    from app.extensions import db
    from app.models.reservas import Reserva, ReservaItemLink, ReservaStatus
    from sqlalchemy import func, or_
    from sqlalchemy.orm import selectinload

    # --- Parse & validate query params ---
    cpf_raw       = request.args.get("cpf", "").strip()
    res_id_raw    = request.args.get("reservation_id", "").strip()
    date_raw      = request.args.get("date", "").strip()
    q             = request.args.get("q", "").strip() or None
    source_id_raw = request.args.get("source_id", "").strip()
    status_raw    = request.args.get("status", "").strip().upper() or None
    check_in_from_raw = request.args.get("check_in_from", "").strip()
    check_in_to_raw   = request.args.get("check_in_to", "").strip()
    page_raw      = request.args.get("page", "1").strip()
    per_page_raw  = request.args.get("per_page", "10").strip()

    # cpf — strip all non-digits for normalization
    cpf_digits: str | None = None
    if cpf_raw:
        cpf_digits = _re.sub(r"\D", "", cpf_raw)
        if not cpf_digits:
            return jsonify({"status": "error", "message": "'cpf' não contém dígitos válidos."}), 400

    # reservation_id
    reservation_id: int | None = None
    if res_id_raw:
        try:
            reservation_id = int(res_id_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "'reservation_id' deve ser um inteiro."}), 400

    # date — single date; reservation must overlap with it
    date_filter: date | None = None
    if date_raw:
        try:
            date_filter = date.fromisoformat(date_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "Formato de 'date' inválido. Use YYYY-MM-DD."}), 400

    # source_id
    source_id: int | None = None
    if source_id_raw:
        try:
            source_id = int(source_id_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "'source_id' deve ser um inteiro."}), 400

    # status
    if status_raw:
        valid_statuses = {s.value for s in ReservaStatus if s != ReservaStatus.ARCHIVED_VERSION}
        if status_raw not in valid_statuses:
            return jsonify({
                "status": "error",
                "message": (
                    f"Status inválido: '{status_raw}'. "
                    f"Valores aceitos: {', '.join(sorted(valid_statuses))}."
                ),
            }), 400

    # check_in_from / check_in_to (range on check_in_date column)
    check_in_from: date | None = None
    check_in_to: date | None = None
    if check_in_from_raw:
        try:
            check_in_from = date.fromisoformat(check_in_from_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "Formato de 'check_in_from' inválido. Use YYYY-MM-DD."}), 400
    if check_in_to_raw:
        try:
            check_in_to = date.fromisoformat(check_in_to_raw)
        except ValueError:
            return jsonify({"status": "error", "message": "Formato de 'check_in_to' inválido. Use YYYY-MM-DD."}), 400

    # pagination
    try:
        page = max(1, int(page_raw))
    except ValueError:
        return jsonify({"status": "error", "message": "'page' deve ser um inteiro >= 1."}), 400
    try:
        per_page = min(50, max(1, int(per_page_raw)))
    except ValueError:
        return jsonify({"status": "error", "message": "'per_page' deve ser um inteiro entre 1 e 50."}), 400

    # --- Build query ---
    try:
        query = (
            db.session.query(Reserva)
            .filter(
                Reserva.deleted_at.is_(None),
                Reserva.status != ReservaStatus.ARCHIVED_VERSION,
            )
        )

        # Direct lookup by primary key — short-circuits all other filters when present
        if reservation_id is not None:
            query = query.filter(Reserva.id == reservation_id)

        if source_id is not None:
            query = query.filter(Reserva.source_id == source_id)

        if status_raw:
            query = query.filter(Reserva.status == status_raw)

        # CPF search: customer_document may be stored with or without formatting.
        # We normalise the input to digits-only and build two candidate strings so
        # the comparison works regardless of storage format.
        if cpf_digits:
            # Reconstruct formatted CPF (XXX.XXX.XXX-XX) for comparison when stored formatted
            cpf_formatted: str | None = None
            if len(cpf_digits) == 11:
                cpf_formatted = (
                    f"{cpf_digits[:3]}.{cpf_digits[3:6]}.{cpf_digits[6:9]}-{cpf_digits[9:]}"
                )
            elif len(cpf_digits) == 14:
                cpf_formatted = (
                    f"{cpf_digits[:2]}.{cpf_digits[2:5]}.{cpf_digits[5:8]}/"
                    f"{cpf_digits[8:12]}-{cpf_digits[12:]}"
                )
            doc_conditions = [Reserva.customer_document == cpf_digits]
            if cpf_formatted:
                doc_conditions.append(Reserva.customer_document == cpf_formatted)
            query = query.filter(or_(*doc_conditions))

        # Free-text: name, document substring, or phone stored in metadata_info
        if q:
            q_filter = f"%{q}%"
            query = query.filter(
                or_(
                    Reserva.customer_name.ilike(q_filter),
                    Reserva.customer_document.ilike(q_filter),
                    Reserva.metadata_info["telefone"].as_string().ilike(q_filter),
                )
            )

        # date: reservation must include (overlap) the given date
        if date_filter is not None:
            effective_checkout = func.coalesce(Reserva.check_out_date, Reserva.check_in_date)
            query = query.filter(
                func.date(Reserva.check_in_date) <= date_filter,
                func.date(effective_checkout) >= date_filter,
            )

        # check_in_date range (independent of date filter above)
        if check_in_from is not None:
            query = query.filter(func.date(Reserva.check_in_date) >= check_in_from)
        if check_in_to is not None:
            query = query.filter(func.date(Reserva.check_in_date) <= check_in_to)

        # Default: only return reservations from today onwards when no date filter is set
        if date_filter is None and check_in_from is None and check_in_to is None:
            from datetime import date as _date
            query = query.filter(Reserva.check_in_date >= _date.today())

        total = query.count()

        # Eager-load items → item and items → resource in 2 extra SELECT … IN queries.
        # This eliminates the N+1 pattern: without selectinload, each Reserva.items
        # access and each lk.item / lk.resource access would trigger an individual query.
        reservas = (
            query
            .options(
                selectinload(Reserva.items).selectinload(ReservaItemLink.item),
                selectinload(Reserva.items).selectinload(ReservaItemLink.resource),
            )
            .order_by(
                # PENDING first, then by check_in_date descending (future/recent first)
                db.case((Reserva.status == "PENDING", 0), else_=1),
                Reserva.check_in_date.desc(),
                Reserva.criado_em.desc(),
            )
            .limit(per_page)
            .offset((page - 1) * per_page)
            .all()
        )

    except Exception:
        logger.exception("Erro ao buscar reservas para o bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    def _serialize(r: Reserva) -> dict[str, Any]:
        """Serializa uma Reserva em payload enxuto para o bot.

        Expõe apenas o que o Gemini precisa para informar o cliente:
        status, datas, venue, itens com recurso físico e total pago.
        Omite dados sensíveis (CPF, IDs de versão, valores internos de auditoria).
        """
        from datetime import datetime as _dt
        ci = r.check_in_date
        co = r.check_out_date
        items_out = [
            {
                "name": lk.item.name if lk.item else None,
                "quantity": lk.quantity,
                # resource é o ativo físico alocado (ex: "Churrasqueira A1", "Site 03").
                # null quando o item não reserva um recurso físico específico (ex: Day Use).
                "resource": lk.resource.name if lk.resource else None,
            }
            for lk in r.items
            if lk.deleted_at is None
        ]
        return {
            "id": r.id,
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
            "check_in_date": (
                ci.date().isoformat() if isinstance(ci, _dt) else (ci.isoformat() if ci else None)
            ),
            "check_out_date": (
                co.date().isoformat() if isinstance(co, _dt) else (co.isoformat() if co else None)
            ),
            "customer_name": r.customer_name,
            "source": r.source.name if r.source else None,
            "total_amount": float(r.total_amount) if r.total_amount is not None else None,
            "items": items_out,
        }

    total_pages = (total + per_page - 1) // per_page if total > 0 else 0

    return jsonify({
        "status": "success",
        "data": {
            "reservations": [_serialize(r) for r in reservas],
            "total": total,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
        },
    }), 200


# ---------------------------------------------------------------------------
# POST /api/v1/bot/reservations/create
# ---------------------------------------------------------------------------

@bp.route("/reservations/create", methods=["POST"])
@_require_bot_api_key
def criar_reserva():
    """Cria uma nova reserva via AI Bot com cálculo de preço server-side automático.

    O bot envia apenas item_id e quantity; o servidor calcula o preço correto
    internamente via ReservaPricingService (tarifas dia útil/fim-de-semana/feriado,
    desconto por antecedência e taxa de serviço) antes de persistir.

    A reserva é criada com status PENDING e soft-lock de 15 minutos (expires_at).
    Após expires_at, o slot é liberado automaticamente.

    Body JSON:
        source_name       (str, required):  Nome do venue (ex: "Cachoeira").
        category_name     (str, required):  Nome da categoria (ex: "Day Use").
        customer_name     (str, required):  Nome completo do cliente.
        customer_document (str, optional):  CPF (11 dígitos, com ou sem formatação).
        customer_phone    (str, optional):  Telefone do cliente. Gravado em metadata_info.telefone.
        check_in_date     (str, required):  Data de check-in (YYYY-MM-DD).
        check_out_date    (str, optional):  Data de check-out (YYYY-MM-DD).
                                            Padrão: check_in_date + 1 dia.
        items             (array, required): [{item_id (int), quantity (int, padrão 1),
                                               resource_id (int, opcional)}]
        metadata_info     (object, optional): Metadados extras livres.

    Returns:
        201 — {status, data: {id, group_id, status, customer_name, check_in_date,
                               check_out_date, day_type, expires_at, pricing, items}}
        400 — Parâmetro ausente ou inválido.
        409 — Overbooking: recurso físico indisponível no período solicitado.
               Body: {status, error_code, message, detail: {resource_name, conflicting_reservations}}
        500 — Erro interno.

    Business rules enforced:
        - source_name deve referenciar um ReservaSource ativo (deleted_at IS NULL).
          Retorna 400 se não encontrado — usar GET /locations para listar venues válidos.
        - Preço calculado server-side: o bot não envia price_override.
          A divergência de preço do anti-fraude é satisfeita internamente.
        - Verificação de estoque: bloqueia se recurso físico (ReservaResource) com
          stock_quantity definido já estiver consumido por reservas em status bloqueante.
        - Overbooking: status 409 com error_code "OVERBOOKING", resource_name e lista
          de conflicting_reservations com {reserva_id, customer_name, check_in, check_out, status}.
        - origin é "BOT" para reservas criadas por este endpoint.
        - customer_phone é gravado em metadata_info.telefone; metadata_info.origem_canal é
          sempre "bot" para reservas criadas por este endpoint.
        - customer_document aceita CPF formatado (ex: 123.456.789-09); apenas os dígitos
          são persistidos. Retorna 400 se o total de dígitos for diferente de 11.
        - resource_id por item é opcional; quando informado, vincula o item a um ativo físico
          específico e participa da verificação de estoque.
        - day_type na resposta indica o tipo do dia de check-in: "holiday", "weekend" ou "weekday".
        - expires_at: check_in_date + 15 minutos (soft-lock padrão sem template).
        - Reserva é registrada no log de auditoria (AuditService.log_create).
    """
    from app.extensions import db
    from app.models.reservas import ReservaCategory, ReservaSource
    from app.services.reserva_pricing_service import ReservaPricingService
    from app.services.blacklist_service import ClientBlacklistedError
    from app.services.reserva_service import OverbookingError, ReservaService

    body = request.get_json(silent=True)
    if not body:
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    source_name = (body.get("source_name") or "").strip()
    category_name = (body.get("category_name") or "").strip()
    customer_name = (body.get("customer_name") or "").strip()
    customer_document = (body.get("customer_document") or "").strip() or None
    customer_phone = (body.get("customer_phone") or "").strip() or None
    check_in_raw = (body.get("check_in_date") or "").strip()
    check_out_raw = (body.get("check_out_date") or "").strip()
    items_raw = body.get("items")
    metadata_info = dict(body.get("metadata_info") or {})

    # Validate required fields
    if not source_name:
        return jsonify({"status": "error", "message": "Campo 'source_name' é obrigatório."}), 400
    if not category_name:
        return jsonify({"status": "error", "message": "Campo 'category_name' é obrigatório."}), 400
    if not customer_name:
        return jsonify({"status": "error", "message": "Campo 'customer_name' é obrigatório."}), 400
    if not check_in_raw:
        return jsonify({"status": "error", "message": "Campo 'check_in_date' é obrigatório."}), 400
    if not items_raw or not isinstance(items_raw, list) or len(items_raw) == 0:
        return jsonify({
            "status": "error",
            "message": "Campo 'items' é obrigatório e deve ser uma lista não vazia.",
        }), 400

    # Validate CPF format when provided (exactly 11 digits after stripping formatting)
    if customer_document is not None:
        cpf_digits = "".join(c for c in customer_document if c.isdigit())
        if len(cpf_digits) != 11:
            return jsonify({
                "status": "error",
                "message": "Campo 'customer_document' deve ser um CPF válido com 11 dígitos.",
            }), 400
        customer_document = cpf_digits

    # Parse dates
    try:
        check_in = date.fromisoformat(check_in_raw)
    except ValueError:
        return jsonify({
            "status": "error",
            "message": "Formato de 'check_in_date' inválido. Use YYYY-MM-DD.",
        }), 400

    requested_check_out = None
    if check_out_raw:
        try:
            requested_check_out = date.fromisoformat(check_out_raw)
        except ValueError:
            return jsonify({
                "status": "error",
                "message": "Formato de 'check_out_date' inválido. Use YYYY-MM-DD.",
            }), 400

    if requested_check_out and requested_check_out < check_in:
        return jsonify({
            "status": "error",
            "message": "'check_out_date' deve ser posterior a 'check_in_date'.",
        }), 400

    # Parse and validate items list
    items_list: list[dict[str, Any]] = []
    for idx, it in enumerate(items_raw):
        if not isinstance(it, dict):
            return jsonify({
                "status": "error",
                "message": f"Item #{idx + 1}: deve ser um objeto JSON {{item_id, quantity}}.",
            }), 400
        item_id_raw = it.get("item_id")
        if item_id_raw is None:
            return jsonify({
                "status": "error",
                "message": f"Item #{idx + 1}: campo 'item_id' é obrigatório.",
            }), 400
        try:
            item_id = int(item_id_raw)
        except (ValueError, TypeError):
            return jsonify({
                "status": "error",
                "message": f"Item #{idx + 1}: 'item_id' deve ser um inteiro.",
            }), 400
        qty_raw = it.get("quantity", 1)
        try:
            quantity = int(qty_raw)
            if quantity < 1:
                raise ValueError
        except (ValueError, TypeError):
            return jsonify({
                "status": "error",
                "message": f"Item #{idx + 1}: 'quantity' deve ser um inteiro >= 1.",
            }), 400
        resource_id_raw = it.get("resource_id")
        resource_id: int | None = None
        if resource_id_raw is not None:
            try:
                resource_id = int(resource_id_raw)
            except (ValueError, TypeError):
                return jsonify({
                    "status": "error",
                    "message": f"Item #{idx + 1}: 'resource_id' deve ser um inteiro.",
                }), 400
        items_list.append({"item_id": item_id, "quantity": quantity, "resource_id": resource_id})

    # --- Pre-calculate pricing server-side ---
    # Resolve source and category to compute the correct price.
    # The bot does not submit price_override — the server derives it here
    # so that ReservaService.criar() passes its anti-fraud double-check.
    try:
        source = (
            db.session.query(ReservaSource)
            .filter(
                func.lower(ReservaSource.name) == source_name.lower(),
                ReservaSource.deleted_at.is_(None),
            )
            .first()
        )
        if source is None:
            return jsonify({
                "status": "error",
                "message": (
                    f"Venue '{source_name}' não encontrado ou inativo. "
                    "Use GET /api/v1/bot/locations para listar venues válidos."
                ),
            }), 400

        category = (
            db.session.query(ReservaCategory)
            .filter(
                ReservaCategory.source_id == source.id,
                func.lower(ReservaCategory.name) == category_name.lower(),
                ReservaCategory.deleted_at.is_(None),
            )
            .first()
        )

        # Validate that every submitted item belongs to the requested category.
        # Prevents the AI from accidentally using camping items for a day-use booking.
        if category:
            from app.models.reservas import ReservaItem as _ReservaItem
            for it in items_list:
                item_obj = (
                    db.session.query(_ReservaItem)
                    .filter(
                        _ReservaItem.id == it["item_id"],
                        _ReservaItem.deleted_at.is_(None),
                    )
                    .first()
                )
                if not item_obj:
                    return jsonify({
                        "status": "error",
                        "message": f"Item {it['item_id']} não encontrado.",
                    }), 400
                if item_obj.category_id != category.id:
                    item_cat_name = item_obj.category.name if item_obj.category else "?"
                    return jsonify({
                        "status": "error",
                        "message": (
                            f"Item '{item_obj.name}' (id={item_obj.id}) pertence à categoria "
                            f"'{item_cat_name}', não a '{category_name}'. "
                            f"Use ConsultarItensReserva para obter os item_ids corretos da categoria '{category_name}'."
                        ),
                    }), 400

        check_out, pricing_check_out = _bot_effective_checkout(category, check_in, requested_check_out)

        pricing = ReservaPricingService.calculate(
            source_id=source.id,
            check_in_date=check_in,
            check_out_date=pricing_check_out,
            items=items_list,
            category_id=category.id if category else None,
        )

        # Build items_payload com price_override distribuído proporcionalmente a partir
        # do pricing['total'] (que já inclui descontos e taxa de serviço).
        # Usar item_total bruto causaria divergência no anti-fraude de ReservaService.criar()
        # quando há desconto de antecedência ou taxa de serviço aplicados ao total.
        breakdown_map = {b["item_id"]: b for b in pricing.get("items_breakdown", [])}
        subtotal = pricing.get("subtotal") or 0.0
        total_final = pricing.get("total") or 0.0

        if subtotal > 0:
            # Distribui o total final proporcionalmente pelo peso de cada item no subtotal.
            # O último item absorve o arredondamento para garantir sum(overrides) == total_final.
            overrides: list[float] = []
            acumulado = 0.0
            for idx_it, it in enumerate(items_list):
                item_subtotal = breakdown_map.get(it["item_id"], {}).get("item_total", 0.0)
                if idx_it < len(items_list) - 1:
                    share = round(item_subtotal / subtotal * total_final, 2)
                    overrides.append(share)
                    acumulado += share
                else:
                    overrides.append(round(total_final - acumulado, 2))
        else:
            overrides = [0.0] * len(items_list)

        items_payload = [
            {
                "item_id": it["item_id"],
                "quantity": it["quantity"],
                "price_override": overrides[i],
                "resource_id": it.get("resource_id"),
            }
            for i, it in enumerate(items_list)
        ]

    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao calcular preço para reserva via bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    # Inject phone and channel marker into metadata before persisting.
    final_metadata: dict | None = dict(metadata_info) if metadata_info else {}
    if customer_phone:
        final_metadata["telefone"] = customer_phone
    final_metadata.setdefault("origem_canal", "bot")
    final_metadata.setdefault("canal_detalhe", "whatsapp_bot")
    if not final_metadata:
        final_metadata = None

    # --- Create the reservation ---
    try:
        reserva = ReservaService.criar(
            source_name=source_name,
            category_name=category_name,
            customer_name=customer_name,
            customer_document=customer_document,
            origin="BOT",
            check_in_date=check_in,
            check_out_date=check_out,
            items_payload=items_payload,
            metadata_info=final_metadata,
            ator_id=None,
        )
    except OverbookingError as exc:
        return jsonify({
            "status": "error",
            "error_code": "OVERBOOKING",
            "message": str(exc),
            "detail": {
                "resource_name": exc.resource_name,
                "conflicting_reservations": exc.conflitos,
            },
        }), 409
    except ClientBlacklistedError:
        public_message = "Sem resposta do servidor. Tente novamente em instantes."
        return jsonify({
            "status": "error",
            "error_code": "CLIENT_BANNED",
            "message": public_message,
            "detail": {
                "policy": "BLACKLIST",
                "client_can_book": False,
                "operator_message": public_message,
            },
        }), 403
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Erro ao criar reserva via bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    # --- Serialize response ---
    from datetime import datetime as _dt
    from app.services.calendar_service import CalendarService

    ci = reserva.check_in_date
    co = reserva.check_out_date

    # Compute day_type for the check-in date: holiday > weekend > weekday.
    ci_date = ci.date() if isinstance(ci, _dt) else ci
    if ci_date and CalendarService.eh_feriado(ci_date):
        day_type = "holiday"
    elif ci_date and ci_date.weekday() >= 5:
        day_type = "weekend"
    else:
        day_type = "weekday"

    items_out = [
        {
            "item_id": lk.item_id,
            "item_name": lk.item.name if lk.item else None,
            "quantity": lk.quantity,
            "resource_id": lk.resource_id,
            "resource_name": lk.resource.name if lk.resource else None,
            "group_id": lk.item.group_id if lk.item else None,
            "group_name": (
                lk.item.group.name
                if lk.item and lk.item.group and lk.item.group.deleted_at is None
                else None
            ),
            "group_path": (
                lk.item.group.display_path
                if lk.item and lk.item.group and lk.item.group.deleted_at is None
                else None
            ),
            "locked_price": float(lk.locked_price) if lk.locked_price is not None else None,
            "unit_price": float(lk.unit_price) if lk.unit_price is not None else None,
            "item_total": float(lk.item_total) if lk.item_total is not None else None,
        }
        for lk in reserva.items
        if lk.deleted_at is None
    ]

    return jsonify({
        "status": "success",
        "data": {
            "id": reserva.id,
            "group_id": reserva.group_id,
            "version": reserva.version,
            "customer_name": reserva.customer_name,
            "customer_document": reserva.customer_document,
            "status": reserva.status.value if hasattr(reserva.status, "value") else str(reserva.status),
            "origin": reserva.origin.value if reserva.origin else None,
            "check_in_date": (
                ci.date().isoformat() if isinstance(ci, _dt) else (ci.isoformat() if ci else None)
            ),
            "check_out_date": (
                co.date().isoformat() if isinstance(co, _dt) else (co.isoformat() if co else None)
            ),
            "day_type": day_type,
            "expires_at": reserva.expires_at.isoformat() if reserva.expires_at else None,
            "pricing": {
                "subtotal": float(reserva.subtotal_amount) if reserva.subtotal_amount is not None else None,
                "discount": float(reserva.discount_amount) if reserva.discount_amount is not None else None,
                "service_fee": float(reserva.service_fee_amount) if reserva.service_fee_amount is not None else None,
                "total": float(reserva.total_amount) if reserva.total_amount is not None else None,
            },
            "items": items_out,
        },
    }), 201


# ---------------------------------------------------------------------------
# POST /api/v1/bot/reservations/quote
# ---------------------------------------------------------------------------


@bp.route("/reservations/quote", methods=["POST"])
@_require_bot_api_key
def cotar_reserva():
    """Simula o preço de uma reserva sem criá-la — mesmo cálculo usado pelo /create.

    Usa exatamente a mesma lógica de ReservaPricingService que o endpoint /create,
    garantindo que o valor apresentado ao cliente é o que será cobrado de fato.
    Útil para o bot apresentar o preço (com descontos) antes de confirmar a reserva.

    Body JSON:
        source_name   (str, required): Nome do venue (ex: "Cachoeira").
        category_name (str, required): Nome da categoria (ex: "Day use").
        check_in_date (str, required): Data de check-in (YYYY-MM-DD).
        check_out_date(str, optional): Data de check-out (YYYY-MM-DD). Padrão: check_in + 1 dia.
        items         (array, required): [{item_id (int), quantity (int)}]

    Returns:
        200 — {status, data: {subtotal, discount_amount, discount_details,
                               service_fee, total, items_breakdown, day_type}}
        400 — Parâmetro ausente ou inválido.
        500 — Erro interno.
    """
    from datetime import date, timedelta

    from app.extensions import db
    from app.models.reservas import ReservaCategory, ReservaSource
    from app.services.reserva_pricing_service import ReservaPricingService

    body = request.get_json(silent=True)
    if not body:
        return jsonify({"status": "error", "message": "Body JSON ausente ou inválido."}), 400

    source_name = (body.get("source_name") or "").strip()
    category_name = (body.get("category_name") or "").strip()
    check_in_raw = (body.get("check_in_date") or "").strip()
    check_out_raw = (body.get("check_out_date") or "").strip()
    items_raw = body.get("items")

    if not source_name:
        return jsonify({"status": "error", "message": "Campo 'source_name' é obrigatório."}), 400
    if not category_name:
        return jsonify({"status": "error", "message": "Campo 'category_name' é obrigatório."}), 400
    if not check_in_raw:
        return jsonify({"status": "error", "message": "Campo 'check_in_date' é obrigatório."}), 400
    if not items_raw or not isinstance(items_raw, list) or not items_raw:
        return jsonify({"status": "error", "message": "Campo 'items' é obrigatório e deve ser uma lista não vazia."}), 400

    try:
        check_in = date.fromisoformat(check_in_raw)
        requested_check_out = date.fromisoformat(check_out_raw) if check_out_raw else None
        if requested_check_out and requested_check_out < check_in:
            return jsonify({"status": "error", "message": "'check_out_date' deve ser posterior a 'check_in_date'."}), 400
    except ValueError:
        return jsonify({"status": "error", "message": "Datas inválidas. Use o formato YYYY-MM-DD."}), 400

    items_list = []
    for idx, it in enumerate(items_raw):
        item_id_raw = it.get("item_id")
        if not item_id_raw:
            return jsonify({"status": "error", "message": f"Item #{idx + 1}: campo 'item_id' é obrigatório."}), 400
        try:
            item_id = int(item_id_raw)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": f"Item #{idx + 1}: 'item_id' deve ser um inteiro."}), 400
        quantity = int(it.get("quantity", 1))
        items_list.append({"item_id": item_id, "quantity": quantity})

    try:
        source = (
            db.session.query(ReservaSource)
            .filter(func.lower(ReservaSource.name) == source_name.lower(), ReservaSource.deleted_at.is_(None))
            .first()
        )
        if not source:
            return jsonify({"status": "error", "message": f"Venue '{source_name}' não encontrado."}), 400

        category = (
            db.session.query(ReservaCategory)
            .filter(
                ReservaCategory.source_id == source.id,
                func.lower(ReservaCategory.name) == category_name.lower(),
                ReservaCategory.deleted_at.is_(None),
            )
            .first()
        )

        resolved_items = []
        if category:
            from app.models.reservas import ReservaItem
            for it in items_list:
                item = (
                    db.session.query(ReservaItem)
                    .filter(
                        ReservaItem.id == it["item_id"],
                        ReservaItem.deleted_at.is_(None),
                    )
                    .first()
                )
                if not item:
                    return jsonify({
                        "status": "error",
                        "message": f"Item {it['item_id']} não encontrado.",
                    }), 400
                if item.category_id != category.id:
                    item_cat = item.category.name if item.category else "?"
                    return jsonify({
                        "status": "error",
                        "message": (
                            f"Item '{item.name}' (id={item.id}) pertence à categoria "
                            f"'{item_cat}', não a '{category_name}'. "
                            f"Use os item_ids da categoria '{category_name}' para refazer a cotação."
                        ),
                    }), 400
                resolved_items.append(item)

        check_out, pricing_check_out = _bot_effective_checkout(category, check_in, requested_check_out)

        from app.services.resource_notice_service import ResourceNoticeService
        active_notices = ResourceNoticeService.buscar_avisos_periodo(
            check_in, pricing_check_out or check_in, source.id
        )
        for notice in active_notices:
            if notice.blocks_source:
                return jsonify({
                    "status": "error",
                    "message": (
                        f"Reservas bloqueadas para este local no período selecionado "
                        f"({ResourceNoticeService.formatar_texto(notice)})."
                    ),
                }), 400
            if notice.blocks_items:
                for item in resolved_items:
                    if notice.blocked_item_ids is None or item.id in notice.blocked_item_ids:
                        return jsonify({
                            "status": "error",
                            "message": (
                                f"Item '{item.name}' está bloqueado no período selecionado "
                                f"({ResourceNoticeService.formatar_texto(notice)})."
                            ),
                        }), 400

        pricing = ReservaPricingService.calculate(
            source_id=source.id,
            check_in_date=check_in,
            check_out_date=pricing_check_out,
            items=items_list,
            category_id=category.id if category else None,
        )
    except Exception:
        logger.exception("Erro ao calcular cotação via bot.")
        return jsonify({"status": "error", "message": "Erro interno no servidor."}), 500

    from app.services.calendar_service import CalendarService
    if CalendarService.eh_feriado(check_in):
        day_type = "holiday"
    elif check_in.weekday() >= 5:
        day_type = "weekend"
    else:
        day_type = "weekday"

    return jsonify({
        "status": "success",
        "data": {
            "subtotal": pricing.get("subtotal"),
            "discount_amount": pricing.get("discount_amount", 0.0),
            "discount_details": pricing.get("discount_details", {}),
            "service_fee": pricing.get("service_fee", 0.0),
            "total": pricing.get("total"),
            "items_breakdown": pricing.get("items_breakdown", []),
            "day_type": day_type,
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat() if check_out else None,
            "notices": ResourceNoticeService.avisos_para_api(
                check_in, pricing_check_out or check_in, source.id
            ),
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
                "SEMPRE obtenha o item_id correto usando get_items_catalog antes. "
                "RESOLUÇÃO DE DATAS: converta datas implícitas para YYYY-MM-DD usando a "
                "data de hoje fornecida pelo sistema antes de chamar esta função. "
                "Exemplos: 'amanhã' = hoje+1, 'depois de amanhã' = hoje+2, "
                "'semana que vem' = próxima segunda-feira, "
                "'dia 20' = dia 20 deste mês se ainda não passou, caso contrário dia 20 do próximo mês, "
                "'próximo sábado' = o sábado mais próximo após hoje, "
                "'fim de semana' = o próximo sábado."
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
                            "Data de check-in no formato YYYY-MM-DD após resolver datas implícitas. "
                            "Exemplo: se hoje é 2026-04-29 e o cliente disse 'amanhã', envie '2026-04-30'."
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
        {
            "name": "search_reservations",
            "description": (
                "Busca reservas existentes no sistema com filtros opcionais. "
                "Use quando o cliente quiser consultar, alterar ou cancelar uma reserva "
                "existente, ou quando quiser saber se já tem reserva no período. "
                "Exemplos de uso: 'quero ver minha reserva', 'tenho reserva para sábado?', "
                "'qual o status da minha reserva de João Silva?'. "
                "Combine com o parâmetro 'q' para busca por nome ou CPF do cliente."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "q": {
                        "type": "string",
                        "description": (
                            "Busca livre por nome do cliente, CPF/CNPJ ou telefone. "
                            "Exemplo: 'João Silva' ou '123.456.789-00'."
                        ),
                    },
                    "source_id": {
                        "type": "integer",
                        "description": (
                            "Filtra por venue específico (ReservaSource.id). "
                            "Obtenha o ID via get_locations."
                        ),
                    },
                    "status": {
                        "type": "string",
                        "description": (
                            "Filtra pelo status da reserva. "
                            "Valores: PENDING, PAID, CANCELED, COMPLETED."
                        ),
                    },
                    "check_in_from": {
                        "type": "string",
                        "description": (
                            "Data de início do intervalo de check-in (YYYY-MM-DD). "
                            "Exemplo: '2026-07-01' para reservas a partir de julho."
                        ),
                    },
                    "check_in_to": {
                        "type": "string",
                        "description": (
                            "Data de fim do intervalo de check-in (YYYY-MM-DD). "
                            "Combine com check_in_from para filtrar por período."
                        ),
                    },
                    "page": {
                        "type": "integer",
                        "description": "Número da página (padrão: 1).",
                    },
                    "per_page": {
                        "type": "integer",
                        "description": "Itens por página (padrão: 10, máximo: 50).",
                    },
                },
                "required": [],
            },
        },
        {
            "name": "create_reservation",
            "description": (
                "Cria uma nova reserva no sistema em nome do cliente. "
                "O preço é calculado automaticamente pelo servidor — não é necessário "
                "informar valores monetários. "
                "SEMPRE confirme com o cliente o nome completo do responsável pela reserva, "
                "a data e os itens antes de chamar esta função. "
                "Não use nickname do WhatsApp, nome de empresa ou apelido em customer_name; "
                "customer_name deve ser uma pessoa real com nome e sobrenome. "
                "Se o recurso físico estiver indisponível, a API retornará erro 409 "
                "com os detalhes do conflito — informe o cliente e sugira outra data. "
                "Use get_items_catalog para obter os item_id válidos antes de criar."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_name": {
                        "type": "string",
                        "description": (
                            "Nome exato do venue conforme retornado por get_locations. "
                            "Exemplo: 'Cachoeira'."
                        ),
                    },
                    "category_name": {
                        "type": "string",
                        "description": (
                            "Nome da categoria dentro do venue. "
                            "Exemplo: 'Day Use', 'Camping'."
                        ),
                    },
                    "customer_name": {
                        "type": "string",
                        "description": (
                            "Nome completo do responsável pela reserva. "
                            "Não use nickname do WhatsApp, nome de empresa ou apelido."
                        ),
                    },
                    "customer_document": {
                        "type": "string",
                        "description": (
                            "CPF ou CNPJ do cliente. Opcional — incluir se disponível. "
                            "Aceita formato com ou sem pontuação."
                        ),
                    },
                    "check_in_date": {
                        "type": "string",
                        "description": (
                            "Data de check-in no formato YYYY-MM-DD. "
                            "Exemplo: '2026-07-15'."
                        ),
                    },
                    "check_out_date": {
                        "type": "string",
                        "description": (
                            "Data de check-out no formato YYYY-MM-DD. "
                            "Opcional: se omitido, assume check_in_date + 1 dia para estadias. "
                            "Categorias de dia único, como Day Use configurado no Sistur, ignoram este campo."
                        ),
                    },
                    "items": {
                        "type": "array",
                        "description": (
                            "Lista de itens a reservar. "
                            "Cada item: {item_id (int), quantity (int, padrão 1)}. "
                            "Obtenha item_id via get_items_catalog ou get_slug_dictionary."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "integer"},
                                "quantity": {"type": "integer"},
                            },
                            "required": ["item_id"],
                        },
                    },
                    "metadata_info": {
                        "type": "object",
                        "description": (
                            "Metadados adicionais. Opcional. "
                            "Exemplo: {\"telefone\": \"+55 41 99999-9999\", "
                            "\"canal\": \"whatsapp\"}."
                        ),
                    },
                },
                "required": ["source_name", "category_name", "customer_name", "check_in_date", "items"],
            },
        },
        {
            "name": "lookup_reservation",
            "description": (
                "Consulta reservas existentes no sistema Sistur. "
                "Use quando o cliente quiser saber se tem reserva, verificar status, "
                "checar check-in/check-out, pagamento ou itens reservados. "
                "Passe apenas os parâmetros que o cliente informou — CPF e/ou ID da reserva. "
                "Se ambos forem fornecidos, o servidor filtra pela combinação. "
                "Nunca diga que o sistema está com problema antes de ter chamado esta função."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cpf": {
                        "type": "string",
                        "description": (
                            "CPF do cliente — somente números (ex: '12345678900') "
                            "ou formatado (ex: '123.456.789-00'). "
                            "Usar quando o cliente informar o CPF."
                        ),
                    },
                    "reservation_id": {
                        "type": "integer",
                        "description": (
                            "ID numérico da reserva. "
                            "Usar quando o cliente mencionar o número ou código da reserva."
                        ),
                    },
                },
                "required": [],
            },
        },
        {
            "name": "create_reservation_draft",
            "description": (
                "Cria uma pré-reserva com status PENDING no sistema Sistur em nome do cliente. "
                "FLUXO OBRIGATÓRIO antes de chamar esta função: "
                "1) Resolva a data implícita usando a data de hoje fornecida pelo sistema "
                "   (ex: 'amanhã'=hoje+1, 'dia 20'=próximo dia 20, 'sábado'=próximo sábado). "
                "2) Use check_availability_and_price para calcular o preço real. "
                "3) Apresente o resumo completo ao cliente: nome, data, itens, quantidade e valor total. "
                "   Exemplo: 'Perfeito! Aqui está o resumo da sua reserva:\n"
                "   📅 Data: [data por extenso]\n"
                "   🎫 Item: [nome do item] x [quantidade]\n"
                "   💰 Valor: R$[total]\n"
                "   Confirma a reserva?'. "
                "4) Só chame esta função após o cliente confirmar explicitamente (ex: 'sim', 'confirmo', 'pode fazer'). "
                "Se o recurso físico estiver indisponível, a API retornará erro 409 "
                "com detalhes do conflito — informe o cliente e sugira outra data."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_name": {
                        "type": "string",
                        "description": "Nome completo do cliente.",
                    },
                    "customer_cpf": {
                        "type": "string",
                        "description": (
                            "CPF do cliente somente dígitos (11 caracteres). "
                            "Remova pontuação antes de enviar. "
                            "Exemplo: '12345678901'."
                        ),
                    },
                    "customer_phone": {
                        "type": "string",
                        "description": (
                            "Telefone do cliente em qualquer formato. "
                            "Exemplo: '11999999999' ou '+55 11 99999-9999'."
                        ),
                    },
                    "items": {
                        "type": "array",
                        "description": (
                            "Lista de itens a reservar. "
                            "Cada item deve ter item_id (obrigatório) e quantity (opcional, padrão 1). "
                            "Obtenha item_id via get_items_catalog."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "item_id": {
                                    "type": "integer",
                                    "description": "ID do item/tarifa (ReservaItem.id).",
                                },
                                "quantity": {
                                    "type": "integer",
                                    "description": "Quantidade. Padrão: 1.",
                                },
                            },
                            "required": ["item_id"],
                        },
                    },
                    "check_in": {
                        "type": "string",
                        "description": (
                            "Data de check-in no formato YYYY-MM-DD após resolver datas implícitas. "
                            "Use a data de hoje fornecida pelo sistema como referência. "
                            "Exemplo: se hoje é 2026-04-29 e o cliente disse 'dia 5', envie '2026-05-05'."
                        ),
                    },
                    "check_out": {
                        "type": "string",
                        "description": (
                            "Data de check-out no formato YYYY-MM-DD. "
                            "Opcional: se omitido, assume check_in + 1 dia. "
                            "Para visitas de um dia, omita."
                        ),
                    },
                },
                "required": ["customer_name", "customer_cpf", "customer_phone", "items", "check_in"],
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
        "system_instructions": (
            "RELÓGIO DO SISTEMA: Sempre chame get_bot_context no início de cada conversa. "
            "A resposta contém o campo 'current_datetime' com a data e hora exatas de Brasília (GMT-3): "
            "  current_datetime.date    → data de hoje em YYYY-MM-DD  "
            "  current_datetime.time    → hora atual em HH:MM  "
            "  current_datetime.weekday → dia da semana por extenso  "
            "Use esses valores como referência absoluta para qualquer cálculo de data. "
            "Nunca assuma a data — sempre leia de current_datetime. "
            "\n\n"
            "RESOLUÇÃO DE DATAS IMPLÍCITAS: Converta a intenção do cliente para YYYY-MM-DD "
            "usando current_datetime.date como 'hoje'. Regras:\n"
            "• 'amanhã' → hoje + 1 dia\n"
            "• 'depois de amanhã' → hoje + 2 dias\n"
            "• 'dia X' (ex: 'dia 20') → dia X deste mês se X > dia de hoje, senão dia X do próximo mês\n"
            "• 'próximo [dia da semana]' ou só '[dia da semana]' → o dia da semana mais próximo após hoje\n"
            "• 'fim de semana' / 'sábado' / 'domingo' → o próximo sábado ou domingo\n"
            "• 'semana que vem' → segunda-feira da próxima semana\n"
            "• 'mês que vem' → mesmo dia do próximo mês\n"
            "• Meses por extenso (ex: 'em junho') → dia 1 daquele mês, no ano correto\n"
            "Se a data ainda estiver ambígua, pergunte ao cliente antes de prosseguir. "
            "\n\n"
            "FLUXO DE CONFIRMAÇÃO OBRIGATÓRIO antes de criar qualquer reserva:\n"
            "1. Resolver a data implícita usando current_datetime\n"
            "2. Calcular o preço via check_availability_and_price\n"
            "3. Mostrar resumo completo ao cliente: data por extenso, itens, quantidade e valor total\n"
            "4. Aguardar confirmação explícita do cliente (ex: 'sim', 'confirmo', 'pode fazer')\n"
            "Só então chamar create_reservation_draft."
        ),
    }), 200


# ---------------------------------------------------------------------------
# POST /api/v1/bot/transcriptions/log
# ---------------------------------------------------------------------------

@bp.route("/transcriptions/log", methods=["POST"])
@_require_bot_api_key
def log_transcription():
    """Registra métricas de uma transcrição Whisper para análise futura.

    Chamado automaticamente pelo n8n após cada transcrição de áudio.
    Armazena latência, confiança e metadados para otimização do modelo.

    Request JSON:
        text_length (int): Número de caracteres transcritos.
        language (str): Idioma detectado (ISO 639-1, ex: 'pt').
        duration_seconds (float): Duração do áudio em segundos.
        avg_logprob (float | null): Log-probabilidade média Whisper (proxy de confiança).
        transcription_preview (str): Primeiros 100 chars da transcrição.

    Returns:
        200 — {status: 'success', id: <int>, confidence_pct: <float|null>}
        400 — Payload inválido.
        500 — Erro interno.
    """
    from app.extensions import db
    from app.models.bot_transcription_log import BotTranscriptionLog

    payload = request.get_json(silent=True) or {}

    try:
        entry = BotTranscriptionLog(
            language=str(payload.get("language", ""))[:10] or None,
            duration_seconds=float(payload["duration_seconds"]) if payload.get("duration_seconds") is not None else None,
            text_length=int(payload["text_length"]) if payload.get("text_length") is not None else None,
            avg_logprob=float(payload["avg_logprob"]) if payload.get("avg_logprob") is not None else None,
            transcription_preview=str(payload.get("transcription_preview", ""))[:100] or None,
        )
        db.session.add(entry)
        db.session.commit()
        logger.info("bot_transcription_log: id=%s lang=%s dur=%.1fs conf=%s%%",
                    entry.id, entry.language, entry.duration_seconds or 0, entry.confidence_pct)
        return jsonify({
            "status": "success",
            "id": entry.id,
            "confidence_pct": entry.confidence_pct,
        }), 200
    except Exception as exc:
        db.session.rollback()
        logger.error("log_transcription error: %s", exc)
        return jsonify({"status": "error", "message": "Erro ao registrar transcrição."}), 500


# ---------------------------------------------------------------------------
# GET /api/v1/bot/agent-routing
# ---------------------------------------------------------------------------

@bp.route("/agent-routing", methods=["GET"])
@_require_bot_api_key
def agent_routing():
    """Retorna a tabela de roteamento de agentes/times configurada no Bot Intelligence.

    Consumido pelo n8n antes de escalar uma conversa para um operador humano.
    Cada regra mapeia um tipo de intenção (ex: 'financeiro') para um agente ou
    time do Chatwoot, com palavras-chave que ajudam o AI Agent a identificar o tipo.

    Returns:
        200 — {status: 'success', data: [{tipo, label, agente_id, agente_nome,
                                           team_id, team_nome, keywords}]}

        Retorna lista vazia se nenhuma regra estiver configurada.

    Example response:
        {
          "status": "success",
          "data": [
            {
              "tipo": "financeiro",
              "label": "Financeiro / Pagamentos",
              "agente_id": 5,
              "agente_nome": "Jordan",
              "team_id": null,
              "team_nome": "",
              "keywords": ["pix", "pagamento", "boleto"]
            },
            {
              "tipo": "reservas",
              "label": "Reservas / Atendimento",
              "agente_id": null,
              "agente_nome": "",
              "team_id": 3,
              "team_nome": "Time de Reservas",
              "keywords": ["reserva", "cancelamento"]
            }
          ]
        }
    """
    from app.services.bot_venue_config_service import BotVenueConfigService

    source_id_raw = request.args.get("source_id", "").strip()
    inbox_id_raw = request.args.get("inbox_id", "").strip()
    if not source_id_raw and not inbox_id_raw:
        return jsonify({
            "status": "error",
            "message": "Informe 'source_id' ou 'inbox_id'.",
        }), 400
    try:
        if inbox_id_raw:
            source = BotVenueConfigService.obter_source(
                inbox_id=int(inbox_id_raw)
            )
        else:
            source = BotVenueConfigService.obter_source(
                source_id=int(source_id_raw)
            )
        config = BotVenueConfigService.obter_ou_criar(source.id)
        regras = BotVenueConfigService.parse_json_list(
            config.agent_routing_json
        )
        return jsonify({
            "status": "success",
            "data": regras,
            "source_id": source.id,
        }), 200
    except (TypeError, ValueError) as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400


# ---------------------------------------------------------------------------
# POST /api/v1/bot/payments/generate-pix
# ---------------------------------------------------------------------------

@bp.route("/payments/generate-pix", methods=["POST"])
@_require_bot_api_key
def generate_pix():
    """Gera cobrança PIX via Mercado Pago para uma reserva e retorna o QR Code.

    Cria um PaymentTransaction(PENDING) antes de chamar o MP. O QR Code e o
    código Copia e Cola são persistidos na transação e retornados ao bot para
    envio ao cliente via WhatsApp.

    Body JSON:
        reserva_id (int): ID da versão atual da Reserva.
        nome (str, opcional): Nome do cliente para o campo payer do MP.
        email (str, opcional): Email do pagador. Usa fallback genérico se ausente.

    Returns:
        200 — {status, data: {transaction_id, mp_payment_id, amount, qr_code,
                               qr_code_base64, ticket_url, expires_in_minutes}}
        400 — reserva_id ausente, inválido ou reserva sem total calculado.
        404 — Reserva não encontrada.
        503 — MP_ACCESS_TOKEN não configurado.
        502 — QR Code ausente na resposta do Mercado Pago.
        500 — Erro interno.
    """
    from datetime import datetime, timedelta, timezone

    from app.extensions import db
    from app.models.payment import PaymentTransaction, TransactionStatus
    from app.models.reservas import Reserva
    from app.services.payment_service import MercadoPagoService

    payload = request.get_json(silent=True) or {}
    conversation_id = str(payload.get("conversation_id") or "").strip()
    provider = str(payload.get("provider") or "chatwoot").strip() or "chatwoot"

    reserva_id_raw = payload.get("reserva_id")
    if not reserva_id_raw:
        return jsonify({"status": "error", "message": "reserva_id é obrigatório."}), 400
    try:
        reserva_id = int(reserva_id_raw)
    except (ValueError, TypeError):
        return jsonify({"status": "error", "message": "reserva_id deve ser um número inteiro."}), 400

    reserva = db.session.get(Reserva, reserva_id)
    if not reserva or reserva.deleted_at is not None:
        return jsonify({
            "status": "error",
            "message": (
                f"Reserva {reserva_id} não encontrada. "
                "Você deve chamar CriarReservaDoRascunho primeiro e usar o 'id' retornado antes de gerar pagamento."
            ),
        }), 404

    from app.models.reservas import ReservaStatus
    if reserva.status == ReservaStatus.PAID:
        return jsonify({
            "status": "error",
            "message": f"Reserva #{reserva_id} já está paga. Não é necessário gerar novo pagamento.",
        }), 400
    if reserva.status == ReservaStatus.CANCELED:
        return jsonify({
            "status": "error",
            "message": f"Reserva #{reserva_id} está cancelada e não pode receber pagamento.",
        }), 400
    if reserva.status not in (ReservaStatus.PENDING, ReservaStatus.PARTIALLY_PAID):
        return jsonify({
            "status": "error",
            "message": (
                f"Reserva #{reserva_id} está em status '{reserva.status.value}' "
                "e não aceita pagamento no momento."
            ),
        }), 400

    state_error = _bot_validate_payment_conversation_state(
        conversation_id=conversation_id,
        provider=provider,
        reserva=reserva,
    )
    if state_error is not None:
        return state_error

    # Reutiliza PIX válido se existir (evita gerar duplicatas desnecessárias).
    # PIX expira em 12 min; usa margem de 10 min para garantir tempo útil ao cliente.
    pix_valido_cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
    existing_pix = (
        db.session.query(PaymentTransaction)
        .filter(
            PaymentTransaction.reserva_id == reserva_id,
            PaymentTransaction.payment_method == "pix",
            PaymentTransaction.status == TransactionStatus.PENDING,
            PaymentTransaction.qr_code.isnot(None),
            PaymentTransaction.created_at >= pix_valido_cutoff,
        )
        .order_by(PaymentTransaction.created_at.desc())
        .first()
    )
    if existing_pix:
        segundos_decorridos = (datetime.now(timezone.utc) - existing_pix.created_at).total_seconds()
        minutos_restantes = max(1, int((600 - segundos_decorridos) / 60))
        return jsonify({
            "status": "success",
            "data": {
                "transaction_id": existing_pix.id,
                "mp_payment_id": existing_pix.mp_payment_id or "",
                "amount": float(reserva.total_amount or 0),
                "qr_code": existing_pix.qr_code,
                "qr_code_base64": existing_pix.qr_code_base64 or "",
                "ticket_url": existing_pix.ticket_url or "",
                "expires_in_minutes": minutos_restantes,
                "reused": True,
            },
        }), 200

    nome = (payload.get("nome") or reserva.customer_name or "Cliente").strip()
    email = (payload.get("email") or "teste@cachoeira.com").strip()

    nome_parts = nome.split()
    dados_pix = {
        "payment_method_id": "pix",
        "payment_type": "bank_transfer",
        "payer": {
            "email": email,
            "first_name": nome_parts[0] if nome_parts else "Cliente",
            "last_name": " ".join(nome_parts[1:]) if len(nome_parts) > 1 else ".",
        },
    }

    try:
        response = MercadoPagoService.processar_pagamento(reserva_id, dados_pix)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 503
    except Exception as exc:
        logger.error("generate_pix: reserva_id=%d | %s", reserva_id, exc)
        return jsonify({"status": "error", "message": "Erro interno ao gerar PIX."}), 500

    # Extrai QR Code da resposta do MP
    point = response.get("point_of_interaction", {})
    td = point.get("transaction_data", {})
    qr_code = td.get("qr_code") or ""
    qr_code_base64 = td.get("qr_code_base64") or ""
    ticket_url = td.get("ticket_url") or ""

    # Fallback: busca da PaymentTransaction persistida (MP às vezes omite no response)
    if not qr_code:
        txn_id = response.get("_transaction_id")
        if txn_id:
            txn = db.session.get(PaymentTransaction, txn_id)
            if txn:
                qr_code = txn.qr_code or ""
                qr_code_base64 = txn.qr_code_base64 or ""
                ticket_url = txn.ticket_url or ""

    if not qr_code:
        return jsonify({
            "status": "error",
            "message": "PIX gerado mas QR Code ausente na resposta do Mercado Pago.",
        }), 502

    return jsonify({
        "status": "success",
        "data": {
            "transaction_id": response.get("_transaction_id"),
            "mp_payment_id": str(response.get("id", "")),
            "amount": float(reserva.total_amount or 0),
            "qr_code": qr_code,
            "qr_code_base64": qr_code_base64,
            "ticket_url": ticket_url,
            "expires_in_minutes": 12,
        },
    }), 200


# ---------------------------------------------------------------------------
# POST /api/v1/bot/payments/generate-card-link
# ---------------------------------------------------------------------------

@bp.route("/payments/generate-card-link", methods=["POST"])
@_require_bot_api_key
def generate_card_link():
    """Gera link de pagamento por cartão via Mercado Pago Preferences para uma reserva.

    Reutiliza link válido existente (criado há menos de 20h) para evitar Preferences
    duplicadas. Caso não exista ou esteja expirado, gera uma nova Preference via
    MercadoPagoService.gerar_link_pagamento_cartao().

    Body JSON:
        reserva_id (int): ID da versão atual da Reserva.
        email (str, opcional): Email do pagador. Usa placeholder genérico se ausente.

    Returns:
        200 — {status, data: {checkout_url, amount, expires_at, reused}}
        400 — reserva_id ausente, inválido ou reserva sem total calculado.
        404 — Reserva não encontrada.
        503 — MP_ACCESS_TOKEN não configurado.
        500 — Erro interno.
    """
    from datetime import datetime, timedelta, timezone

    from app.extensions import db
    from app.models.payment import PaymentTransaction, TransactionStatus
    from app.models.reservas import Reserva
    from app.services.payment_service import MercadoPagoService

    payload = request.get_json(silent=True) or {}
    conversation_id = str(payload.get("conversation_id") or "").strip()
    provider = str(payload.get("provider") or "chatwoot").strip() or "chatwoot"

    reserva_id_raw = payload.get("reserva_id")
    if not reserva_id_raw:
        return jsonify({"status": "error", "message": "reserva_id é obrigatório."}), 400
    try:
        reserva_id = int(reserva_id_raw)
    except (ValueError, TypeError):
        return jsonify({"status": "error", "message": "reserva_id deve ser um número inteiro."}), 400

    reserva = db.session.get(Reserva, reserva_id)
    if not reserva or reserva.deleted_at is not None:
        return jsonify({
            "status": "error",
            "message": (
                f"Reserva {reserva_id} não encontrada. "
                "Você deve chamar CriarReservaDoRascunho primeiro e usar o 'id' retornado antes de gerar pagamento."
            ),
        }), 404

    from app.models.reservas import ReservaStatus
    if reserva.status == ReservaStatus.PAID:
        return jsonify({
            "status": "error",
            "message": f"Reserva #{reserva_id} já está paga. Não é necessário gerar novo pagamento.",
        }), 400
    if reserva.status == ReservaStatus.CANCELED:
        return jsonify({
            "status": "error",
            "message": f"Reserva #{reserva_id} está cancelada e não pode receber pagamento.",
        }), 400
    if reserva.status not in (ReservaStatus.PENDING, ReservaStatus.PARTIALLY_PAID):
        return jsonify({
            "status": "error",
            "message": (
                f"Reserva #{reserva_id} está em status '{reserva.status.value}' "
                "e não aceita pagamento no momento."
            ),
        }), 400

    state_error = _bot_validate_payment_conversation_state(
        conversation_id=conversation_id,
        provider=provider,
        reserva=reserva,
    )
    if state_error is not None:
        return state_error

    # Reutiliza link de cartão válido se existir (Preference expira em 24h; margem de 4h).
    card_valido_cutoff = datetime.now(timezone.utc) - timedelta(hours=20)
    existing_card = (
        db.session.query(PaymentTransaction)
        .filter(
            PaymentTransaction.reserva_id == reserva_id,
            PaymentTransaction.payment_method == "credit_card",
            PaymentTransaction.status == TransactionStatus.PENDING,
            PaymentTransaction.ticket_url.isnot(None),
            PaymentTransaction.created_at >= card_valido_cutoff,
        )
        .order_by(PaymentTransaction.created_at.desc())
        .first()
    )
    if existing_card:
        snapshot = existing_card.mp_response_snapshot or {}
        expires_at = snapshot.get("expires_at", "")
        return jsonify({
            "status": "success",
            "data": {
                "checkout_url": existing_card.ticket_url,
                "amount": float(reserva.total_amount or 0),
                "expires_at": expires_at,
                "reused": True,
            },
        }), 200

    email = (payload.get("email") or "").strip() or None

    try:
        result = MercadoPagoService.gerar_link_pagamento_cartao(reserva_id, payer_email=email)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 503
    except Exception as exc:
        logger.error("generate_card_link: reserva_id=%d | %s", reserva_id, exc)
        return jsonify({"status": "error", "message": "Erro interno ao gerar link de pagamento."}), 500

    return jsonify({
        "status": "success",
        "data": {
            "checkout_url": result["checkout_url"],
            "amount": result["amount"],
            "expires_at": result["expires_at"],
            "reused": False,
        },
    }), 200
