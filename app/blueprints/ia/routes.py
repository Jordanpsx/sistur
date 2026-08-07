# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
IA Interna do Sistur — Assistente in-process + Cofre de Segredos.

Rotas
-----
GET   /admin/ia/                        → painel do assistente (chat)
POST  /admin/ia/perguntar               → uma rodada do assistente (JSON, in-process)
GET   /admin/ia/chats                   → conversas salvas do operador
POST  /admin/ia/chats                   → cria/atualiza conversa salva
POST  /admin/ia/chats/<id>/favorite     → alterna favorito
PATCH /admin/ia/chats/<id>/titulo       → renomeia conversa
GET   /admin/ia/logs                    → painel de uso (IAUsageLog)
GET   /admin/ia/config                  → multiplicadores e política por função
POST  /admin/ia/config/multiplicador    → grava multiplicador de um modelo
POST  /admin/ia/config/multiplicador/remover → remove multiplicador
POST  /admin/ia/config/funcao           → grava modelos/cota de uma função
GET   /admin/ia/segredos                → cofre de segredos/integrações
POST  /admin/ia/segredos/salvar         → grava/atualiza um segredo
POST  /admin/ia/segredos/<key>/remover  → desativa um segredo

Controle de acesso
------------------
Duas camadas distintas:

- **Usar o assistente** (chat, conversas salvas): permissão RBAC `ia.usar`.
  Concedê-la não amplia o que a pessoa enxerga — as tools recebem o
  `ActorContext` dela e aplicam o mesmo RBAC/escopo/redação das telas normais.
  Muda só o canal de consulta.
- **Administrar a IA** (segredos, logs, multiplicadores e cota por função):
  `Role.is_super_admin = True`.

O assistente roda **in-process**: o `LLMService` chama a OpenAI diretamente e
despacha as ferramentas read-only como chamadas Python, nunca por HTTP/n8n.
"""

from __future__ import annotations

import functools
from datetime import date
from typing import Any

from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.core.access_policy import ActorContext
from app.core.permissions import has_permission
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.role import Role
from app.services.ai_tools_service import AIToolsService
from app.services.ia_chat_session_service import IAChatSessionService
from app.services.ia_usage_service import IAUsageService
from app.services.ia_config_service import (
    IAConfigService,
    LimiteDiarioExcedidoError,
    ModeloNaoPermitidoError,
)
from app.services.llm_service import (
    LLMDesabilitadoError,
    LLMIndisponivelError,
    LLMService,
)
from app.services.secret_service import SecretService

bp = Blueprint("ia", __name__)


# ---------------------------------------------------------------------------
# Catálogo de segredos exposto na UI
# ---------------------------------------------------------------------------

# Cada entrada vira uma linha editável na tela de Segredos. Manter curto e
# explícito — adicionar novas integrações é só acrescentar um item aqui.
SECRETS_CATALOG: list[dict[str, str]] = [
    {
        "key": SecretService.OPENAI_API_KEY,
        "provider": "openai",
        "label": "OpenAI API Key (IA do Sistur)",
        "ajuda": (
            "Chave própria do Sistur para a IA interna, separada da chave do bot "
            "do WhatsApp. Usada para medir o gasto da IA do painel. Formato sk-..."
        ),
        "placeholder": "sk-...",
    },
    {
        "key": SecretService.MERCADOPAGO_ACCESS_TOKEN,
        "provider": "mercadopago",
        "label": "Mercado Pago Access Token",
        "ajuda": (
            "Token privado usado para gerar PIX, links de cartão e processar webhooks. "
            "Substitui gradualmente a configuração legada em Configurações > Mercado Pago."
        ),
        "placeholder": "APP_USR-... ou TEST-...",
    },
]

_SECRETS_POR_KEY = {item["key"]: item for item in SECRETS_CATALOG}

# Limite de mensagens do histórico enviadas ao modelo (controle de custo).
_MAX_HISTORICO = 16

_SYSTEM_PROMPT = (
    "Você é o Assistente interno do Sistur, o ERP de turismo da Cachoeira do "
    "Girassol. Responde ao operador logado no painel, em português do Brasil, de "
    "forma objetiva e cordial.\n"
    "Regras:\n"
    "- Responda SOMENTE com base no que as ferramentas retornarem. Nunca invente "
    "dados de reservas, RH, valores, clientes ou funcionários.\n"
    "- Se não houver ferramenta para a pergunta, diga que ainda não consegue "
    "consultar isso.\n"
    "- Os dados já vêm filtrados pelas permissões do operador; não comente sobre "
    "campos que vieram ocultos.\n"
    "- Ao listar resultados, seja sucinto e cite os totais considerados.\n"
    "- Dados de RH são sensíveis: não peça nem exponha CPF, telefone, email, QR code, "
    "senha, salário, diária, atestado ou documentos trabalhistas.\n"
    "- Use Markdown leve para legibilidade: **negrito** para nomes, status e valores "
    "principais; listas curtas com '-'; subtítulos curtos quando ajudar."
)


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def _ator_sessao() -> Funcionario | None:
    """Carrega o Funcionario ativo da sessão, ou None se não autenticado."""
    fid = session.get("funcionario_id")
    if not fid:
        return None
    f = db.session.get(Funcionario, fid)
    if not f or not f.ativo:
        return None
    return f


def _login_required(fn):
    """Redireciona para o login se não houver sessão ativa."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("funcionario_id"):
            return redirect(url_for("portal.login"))
        return fn(*args, **kwargs)
    return wrapper


def _super_admin_required(fn):
    """Aborta com 403 se o funcionário em sessão não for super_admin."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        ator = _ator_sessao()
        if not ator:
            abort(401)
        if not ator.role or not ator.role.is_super_admin:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def pode_usar_ia(funcionario_id: int | None) -> bool:
    """Indica se o funcionário pode usar o assistente (permissão `ia.usar`).

    Super admin passa pelo bypass padrão de `has_permission`. Conceder
    `ia.usar` não amplia o que a pessoa enxerga: as tools continuam recebendo
    o `ActorContext` dela e aplicando o mesmo RBAC das telas normais — muda
    só o canal de consulta.

    Args:
        funcionario_id: Operador a verificar.

    Returns:
        True se puder usar o assistente.
    """
    if not funcionario_id:
        return False
    return has_permission(funcionario_id, "ia", "usar")


def _ia_usar_required(fn):
    """Aborta com 401/403 se o funcionário não puder usar o assistente."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        ator = _ator_sessao()
        if not ator:
            abort(401)
        if not pode_usar_ia(ator.id):
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def _get_ator_id() -> int:
    """Retorna o ID do funcionário em sessão."""
    return session["funcionario_id"]


# ---------------------------------------------------------------------------
# Fontes / grounding
# ---------------------------------------------------------------------------

def _fontes_from_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extrai fontes clicáveis e metadados a partir do rastro das tools.

    Args:
        tool_calls: Lista interna retornada por `LLMService`, ainda com resultado
            bruto de cada tool.

    Returns:
        Lista curta de fontes serializáveis para o frontend. Links para reservas
        continuam sendo revalidados pela própria tela de destino.
    """
    fontes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(source: dict[str, Any]) -> None:
        """Adiciona uma fonte evitando duplicatas simples."""
        title = str(source.get("title") or "").strip()
        url = str(source.get("url") or "").strip()
        key = (title, url)
        if not title or key in seen:
            return
        seen.add(key)
        fontes.append(source)

    for call in tool_calls:
        nome = call.get("nome")
        args = call.get("argumentos") or {}
        resultado = call.get("resultado") or {}
        if not isinstance(resultado, dict) or resultado.get("status") != "success":
            continue
        data = resultado.get("data") or {}
        if not isinstance(data, dict):
            continue

        if nome == "buscar_reservas":
            reservas = data.get("reservas") or []
            if not isinstance(reservas, list):
                reservas = []
            total = int(data.get("total") or 0)
            if isinstance(reservas, list) and 0 < len(reservas) <= 5:
                for reserva in reservas:
                    if not isinstance(reserva, dict) or not reserva.get("id"):
                        continue
                    add({
                        "type": "reserva",
                        "title": f"Reserva #{reserva['id']}",
                        "subtitle": _reserva_source_subtitle(reserva),
                        "url": url_for("reservas.detalhe", reserva_id=reserva["id"]),
                    })
            if total > 5 or total > len(reservas):
                params = {"view": "lista"}
                if args.get("q"):
                    params["q"] = args["q"]
                if args.get("status"):
                    params["status"] = args["status"]
                add({
                    "type": "busca",
                    "title": "Busca em Reservas",
                    "subtitle": f"{total} registro(s) considerado(s)",
                    "url": url_for("reservas.index", **params),
                })

        elif nome == "detalhar_reserva":
            reserva = data.get("reserva") or {}
            if isinstance(reserva, dict) and reserva.get("id"):
                add({
                    "type": "reserva",
                    "title": f"Reserva #{reserva['id']}",
                    "subtitle": _reserva_source_subtitle(reserva),
                    "url": url_for("reservas.detalhe", reserva_id=reserva["id"]),
                })

        elif nome == "listar_itens_reserva":
            items = data.get("items") or []
            sources = data.get("sources") or []
            add({
                "type": "catalogo",
                "title": "Catálogo de Reservas",
                "subtitle": f"{len(items)} item(ns), {len(sources)} venue(s)",
                "url": url_for("reservas.admin_listar_itens"),
            })

        elif nome == "consultar_disponibilidade":
            category = data.get("category") or {}
            source = data.get("source") or {}
            items = data.get("items") or []
            title = "Disponibilidade consultada"
            if category.get("name"):
                title = f"Disponibilidade: {category['name']}"
            add({
                "type": "disponibilidade",
                "title": title,
                "subtitle": (
                    f"{source.get('name') or 'Venue'} · "
                    f"{data.get('check_in')} a {data.get('check_out')} · "
                    f"{len(items)} item(ns)"
                ),
                "url": url_for("reservas.index"),
            })

        elif nome == "cotar_reserva":
            pricing = data.get("pricing") or {}
            source = data.get("source") or {}
            category = data.get("category") or {}
            total = pricing.get("total")
            add({
                "type": "cotacao",
                "title": "Cotação calculada",
                "subtitle": (
                    f"{source.get('name') or 'Venue'}"
                    f"{' · ' + category['name'] if category.get('name') else ''}"
                    f"{' · R$ %.2f' % total if isinstance(total, (int, float)) else ''}"
                ),
                "url": url_for("reservas.index"),
            })

        elif nome == "listar_funcionarios_ativos":
            funcionarios = data.get("funcionarios") or []
            total = int(data.get("total") or 0)
            if isinstance(funcionarios, list) and 0 < len(funcionarios) <= 5:
                for funcionario in funcionarios:
                    if not isinstance(funcionario, dict) or not funcionario.get("id"):
                        continue
                    add({
                        "type": "funcionario",
                        "title": f"Funcionário: {funcionario.get('nome')}",
                        "subtitle": _funcionario_subtitle(funcionario),
                        "url": url_for("rh.banco_horas_funcionario", funcionario_id=funcionario["id"]),
                    })
            if total > 5 or total > len(funcionarios):
                params = {}
                if args.get("q"):
                    params["q"] = args["q"]
                if args.get("area_id"):
                    params["area_id"] = args["area_id"]
                add({
                    "type": "busca_rh",
                    "title": "Busca em Funcionários",
                    "subtitle": f"{total} funcionário(s) considerado(s)",
                    "url": url_for("rh.listar_funcionarios", **params),
                })

        elif nome == "saldo_banco_horas":
            funcionario = data.get("funcionario") or {}
            if isinstance(funcionario, dict) and funcionario.get("id"):
                add({
                    "type": "banco_horas",
                    "title": f"Banco de horas: {funcionario.get('nome')}",
                    "subtitle": str(data.get("saldo_formatado") or ""),
                    "url": url_for("rh.banco_horas_funcionario", funcionario_id=funcionario["id"]),
                })

        elif nome == "folha_ponto_resumo":
            funcionario = data.get("funcionario") or {}
            periodo = data.get("periodo") or {}
            if isinstance(funcionario, dict) and funcionario.get("id"):
                add({
                    "type": "folha_ponto",
                    "title": f"Folha de ponto: {funcionario.get('nome')}",
                    "subtitle": (
                        f"{periodo.get('mes')}/{periodo.get('ano')} · "
                        f"{data.get('dias_com_revisao', 0)} dia(s) com revisão"
                    ),
                    "url": url_for(
                        "rh.folha_ponto",
                        funcionario_id=funcionario["id"],
                        mes=periodo.get("mes"),
                        ano=periodo.get("ano"),
                    ),
                })

    return fontes[:8]


def _tool_trace_from_tool_calls(tool_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extrai trace operacional das tools sem incluir dados de negócio."""
    traces: list[dict[str, Any]] = []
    for call in tool_calls:
        resultado = call.get("resultado") or {}
        if not isinstance(resultado, dict):
            continue
        trace = resultado.get("trace") or {}
        if not isinstance(trace, dict):
            continue
        traces.append({
            "nome": call.get("nome"),
            "status": resultado.get("status"),
            "filters": trace.get("filters") or {},
            "limit": trace.get("limit"),
            "returned_count": trace.get("returned_count"),
            "total_count": trace.get("total_count"),
            "source_count": trace.get("source_count"),
            "redactions": trace.get("redactions") or [],
            "permission_blocks": trace.get("permission_blocks") or [],
        })
    return traces


def _reserva_source_subtitle(reserva: dict[str, Any]) -> str:
    """Monta subtítulo curto para uma reserva usada como fonte."""
    parts = []
    if reserva.get("customer_name"):
        parts.append(str(reserva["customer_name"]))
    if reserva.get("status"):
        parts.append(str(reserva["status"]))
    if reserva.get("check_in_date"):
        parts.append(str(reserva["check_in_date"])[:10])
    return " · ".join(parts)


def _funcionario_subtitle(funcionario: dict[str, Any]) -> str:
    """Monta subtítulo curto para um funcionário usado como fonte."""
    parts = []
    if funcionario.get("cargo"):
        parts.append(str(funcionario["cargo"]))
    if funcionario.get("area"):
        parts.append(str(funcionario["area"]))
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Assistente (chat)
# ---------------------------------------------------------------------------

@bp.route("/", methods=["GET"])
@_login_required
@_ia_usar_required
def index():
    """Exibe o painel do assistente de IA do Sistur.

    Returns:
        Renderização de admin/ia/chat.html com o estado da IA (chave
        configurada, modelos que a função libera e cota do dia) para
        orientar o operador.
    """
    ator = _ator_sessao()
    return render_template(
        "admin/ia/chat.html",
        ia_habilitada=bool(LLMService._habilitada()),
        chave_configurada=bool(LLMService._api_key()),
        modelos_permitidos=IAConfigService.modelos_permitidos_para(ator.id),
    )


@bp.route("/perguntar", methods=["POST"])
def perguntar():
    """Processa uma rodada do assistente in-process e devolve a resposta.

    Recebe o histórico da conversa do cliente e a nova mensagem, monta o
    `ActorContext` do operador e delega ao `LLMService.chamar_com_ferramentas`
    com as ferramentas read-only de Reservas. Nenhum estado é mantido no
    servidor: o cliente envia o histórico a cada requisição.

    JSON de entrada:
        mensagem (str): Pergunta atual do operador.
        historico (list): Mensagens anteriores [{"role": "user"|"assistant",
            "content": str}] (opcional).

    Returns:
        JSON {"ok": True, "resposta": str, "tool_calls": list, "rounds": int}
        em caso de sucesso; {"ok": False, "erro": str} com HTTP apropriado em
        caso de falha (401/403/400/503).
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not pode_usar_ia(ator.id):
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    payload = request.get_json(silent=True) or {}
    mensagem = (payload.get("mensagem") or "").strip()
    if not mensagem:
        return jsonify({"ok": False, "erro": "Mensagem vazia."}), 400

    # O seletor do chat manda o modelo escolhido pelo cliente — validar aqui é
    # obrigatório, senão qualquer operador pediria o modelo mais caro forjando
    # a requisição.
    try:
        modelo_escolhido = IAConfigService.validar_modelo(ator.id, payload.get("modelo"))
    except ModeloNaoPermitidoError as exc:
        return jsonify({"ok": False, "erro": str(exc)}), 403

    historico_cliente = payload.get("historico") or []
    if not isinstance(historico_cliente, list):
        historico_cliente = []
    mensagens = [{"role": "system", "content": _SYSTEM_PROMPT}]
    for item in historico_cliente[-_MAX_HISTORICO:]:
        if not isinstance(item, dict):
            continue
        papel = item.get("role")
        conteudo = (item.get("content") or "").strip()
        if papel in ("user", "assistant") and conteudo:
            mensagens.append({"role": papel, "content": conteudo})
    mensagens.append({"role": "user", "content": mensagem})

    actor = ActorContext.from_funcionario_id(ator.id)
    tools = AIToolsService.all_tool_schemas()
    dispatch = AIToolsService.all_dispatch(actor)

    try:
        resultado = LLMService.chamar_com_ferramentas(
            mensagens,
            tools=tools,
            tool_dispatch=dispatch,
            modelo=modelo_escolhido,
            modulo="assistente",
            ator_id=ator.id,
        )
    except LimiteDiarioExcedidoError as exc:
        # 429: cota esgotada, não é erro de permissão nem de configuração.
        return jsonify({"ok": False, "erro": str(exc)}), 429
    except LLMDesabilitadoError:
        return jsonify({
            "ok": False,
            "erro": "A IA está desabilitada (kill switch ia.habilitado=false).",
        }), 503
    except LLMIndisponivelError:
        return jsonify({
            "ok": False,
            "erro": (
                "IA indisponível. Configure a chave da OpenAI em "
                "Segredos / Integrações e tente novamente."
            ),
        }), 503

    if resultado.get("erro"):
        # Loop de ferramentas atingiu o limite de rodadas (LLMService.chamar_com_ferramentas)
        # — falha explícita, nunca mais uma resposta vazia sem explicação no chat.
        return jsonify({"ok": False, "erro": resultado["erro"]})

    resposta = resultado.get("resposta") or "(sem resposta do modelo)"
    fontes = _fontes_from_tool_calls(resultado.get("tool_calls", []))
    tool_trace = _tool_trace_from_tool_calls(resultado.get("tool_calls", []))
    ferramentas = [
        {"nome": tc.get("nome"), "argumentos": tc.get("argumentos")}
        for tc in resultado.get("tool_calls", [])
    ]
    return jsonify({
        "ok": True,
        "resposta": resposta,
        "tool_calls": ferramentas,
        "tool_trace": tool_trace,
        "fontes": fontes,
        "rounds": resultado.get("rounds", 0),
    })


# ---------------------------------------------------------------------------
# Histórico de Conversas (barra lateral)
# ---------------------------------------------------------------------------

def _serializar_chat_session(sessao) -> dict[str, Any]:
    """Serializa uma IAChatSession para a barra lateral e para o save/load."""
    return {
        "id": sessao.id,
        "titulo": sessao.titulo,
        "favorito": sessao.favorito,
        "historico": sessao.historico,
        "atualizado_em": sessao.atualizado_em.isoformat() if sessao.atualizado_em else None,
    }


@bp.route("/chats", methods=["GET"])
def listar_chats():
    """Lista as conversas salvas do operador logado, para a barra lateral.

    Sem decorators de página (`@_login_required`/`@_super_admin_required`)
    de propósito — igual a `perguntar()`, esta é uma rota chamada por
    `fetch()` do JS da barra lateral, não por navegação. Um redirect/abort
    devolveria HTML onde o cliente espera JSON.

    Returns:
        JSON {"ok": False, "erro": str} com 401/403 se a sessão for inválida;
        {"favoritos": [...], "recentes": [...]} em caso de sucesso — no
        máximo 5 favoritos e 10 recentes (15 no total), cada item já com o
        `historico` completo para permitir reabrir a conversa sem uma
        segunda chamada.
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not pode_usar_ia(ator.id):
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    resultado = IAChatSessionService.listar_sidebar(funcionario_id=ator.id)
    return jsonify({
        "favoritos": [_serializar_chat_session(s) for s in resultado["favoritos"]],
        "recentes": [_serializar_chat_session(s) for s in resultado["recentes"]],
    })


@bp.route("/chats", methods=["POST"])
def salvar_chat():
    """Cria ou atualiza uma conversa salva do operador logado.

    Sem decorators de página, pelo mesmo motivo de `listar_chats()`.

    JSON de entrada:
        id (int, opcional): ID de uma sessão existente para atualizar. Ausente
            cria uma nova sessão.
        historico (list): Mensagens [{"role": "user"|"assistant", "content": str}].
        titulo (str, opcional): Título explícito. Sem ele, é derivado da
            primeira mensagem do operador.

    Returns:
        JSON {"ok": True, "chat": {...}} ou {"ok": False, "erro": str}.

    Raises:
        HTTP 400: `historico` vazio/inválido, ou `id` não pertence ao operador.
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not pode_usar_ia(ator.id):
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    payload = request.get_json(silent=True) or {}
    session_id = payload.get("id")
    titulo = (payload.get("titulo") or "").strip() or None

    try:
        sessao = IAChatSessionService.criar_ou_atualizar(
            funcionario_id=ator.id,
            historico=payload.get("historico"),
            titulo=titulo,
            session_id=int(session_id) if session_id else None,
            ator_id=ator.id,
        )
    except (ValueError, TypeError) as exc:
        return jsonify({"ok": False, "erro": str(exc)}), 400

    return jsonify({"ok": True, "chat": _serializar_chat_session(sessao)})


@bp.route("/chats/<int:chat_id>/favorite", methods=["POST"])
def favoritar_chat(chat_id: int):
    """Alterna o status de favorito de uma conversa salva do operador logado.

    Sem decorators de página, pelo mesmo motivo de `listar_chats()`.

    Args:
        chat_id: ID da `IAChatSession`.

    Returns:
        JSON {"ok": True, "chat": {...}} ou {"ok": False, "erro": str}.

    Raises:
        HTTP 400: Limite de 5 favoritos atingido.
        HTTP 404: Conversa não encontrada ou não pertence ao operador.
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not pode_usar_ia(ator.id):
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    try:
        sessao = IAChatSessionService.favoritar(
            session_id=chat_id, funcionario_id=ator.id, ator_id=ator.id,
        )
    except ValueError as exc:
        mensagem = str(exc)
        status = 400 if "Limite" in mensagem else 404
        return jsonify({"ok": False, "erro": mensagem}), status

    return jsonify({"ok": True, "chat": _serializar_chat_session(sessao)})


@bp.route("/chats/<int:chat_id>/titulo", methods=["PATCH"])
def renomear_chat(chat_id: int):
    """Renomeia uma conversa salva do operador logado — não altera o histórico.

    Sem decorators de página, pelo mesmo motivo de `listar_chats()`.

    JSON de entrada:
        titulo (str): Novo título (não pode ser vazio).

    Args:
        chat_id: ID da `IAChatSession`.

    Returns:
        JSON {"ok": True, "chat": {...}} ou {"ok": False, "erro": str}.

    Raises:
        HTTP 400: `titulo` vazio.
        HTTP 404: Conversa não encontrada ou não pertence ao operador.
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not pode_usar_ia(ator.id):
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    payload = request.get_json(silent=True) or {}

    try:
        sessao = IAChatSessionService.renomear(
            session_id=chat_id, funcionario_id=ator.id, titulo=payload.get("titulo"), ator_id=ator.id,
        )
    except ValueError as exc:
        mensagem = str(exc)
        status = 400 if "vazio" in mensagem else 404
        return jsonify({"ok": False, "erro": mensagem}), status

    return jsonify({"ok": True, "chat": _serializar_chat_session(sessao)})


# ---------------------------------------------------------------------------
# Logs de Uso (observabilidade)
# ---------------------------------------------------------------------------

def _parse_date_arg(value: str | None) -> date | None:
    """Converte um query param de data (YYYY-MM-DD) em `date`, ignorando lixo."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


@bp.route("/logs", methods=["GET"])
@_login_required
@_super_admin_required
def logs():
    """Painel de observabilidade do uso da IA interna (`IAUsageLog`).

    Somente leitura: lista, pagina e filtra as chamadas já registradas por
    `LLMService._registrar_uso`, sem alterar nenhum comportamento da IA.

    Query params:
        modulo (str, opcional): filtra por módulo de origem (ex.: 'assistente').
        status (str, opcional): 'sucesso' ou 'erro'.
        data_inicio (str, opcional): YYYY-MM-DD — início do período (UTC).
        data_fim (str, opcional): YYYY-MM-DD — fim do período (UTC).
        page (int, opcional): página atual (default 1).

    Returns:
        Renderização de admin/ia/logs.html com paginação, filtros ativos e
        os nomes dos operadores resolvidos para a página atual.
    """
    filtro_modulo = (request.args.get("modulo") or "").strip() or None
    filtro_status = (request.args.get("status") or "").strip() or None
    sucesso = {"sucesso": True, "erro": False}.get(filtro_status)

    filtro_data_inicio_str = request.args.get("data_inicio", "")
    filtro_data_fim_str = request.args.get("data_fim", "")
    page = request.args.get("page", 1, type=int)

    pagination, funcionarios_map, modulos_disponiveis = IAUsageService.listar(
        page=page,
        modulo=filtro_modulo,
        sucesso=sucesso,
        data_inicio=_parse_date_arg(filtro_data_inicio_str),
        data_fim=_parse_date_arg(filtro_data_fim_str),
    )

    return render_template(
        "admin/ia/logs.html",
        pagination=pagination,
        logs=pagination.items,
        funcionarios_map=funcionarios_map,
        modulos_disponiveis=modulos_disponiveis,
        filtro_modulo=filtro_modulo,
        filtro_status=filtro_status,
        filtro_data_inicio=filtro_data_inicio_str,
        filtro_data_fim=filtro_data_fim_str,
    )


# ---------------------------------------------------------------------------
# Configuração comercial da IA (preço, modelo e limite por função)
# ---------------------------------------------------------------------------

@bp.route("/config", methods=["GET"])
@_login_required
@_super_admin_required
def config():
    """Painel de multiplicadores de consumo e política de IA por função.

    Returns:
        Renderização de admin/ia/config.html com a tabela de multiplicadores
        e, por função, os modelos liberados e a cota diária de tokens.
    """
    multiplicadores = IAConfigService.listar_multiplicadores()
    configs = {c.role_id: c for c in IAConfigService.listar_config_roles()}

    roles = db.session.query(Role).filter_by(ativo=True).order_by(Role.nome).all()
    linhas = [
        {
            "role": role,
            "modelos": (configs[role.id].modelos_permitidos if role.id in configs else []) or [],
            "limite": (configs[role.id].limite_diario_tokens if role.id in configs else None),
        }
        for role in roles
    ]

    return render_template(
        "admin/ia/config.html",
        multiplicadores=multiplicadores,
        linhas=linhas,
        modelos_disponiveis=[m.modelo for m in multiplicadores if m.ativo],
        modelo_padrao_global=LLMService._modelo(),
    )


@bp.route("/config/modelos", methods=["GET"])
def config_modelos_disponiveis():
    """Lista os modelos de chat que a chave da OpenAI configurada libera.

    Sob demanda (botão na tela), não a cada carregamento — é uma chamada de
    rede à OpenAI. Sem decorators de página: é endpoint `fetch()`, então
    erros de auth voltam como JSON em vez de redirect/abort HTML.

    A OpenAI **não** expõe preço nessa API, então o retorno traz só os ids,
    marcando quais já têm multiplicador cadastrado no Sistur.

    Returns:
        JSON {"ok": True, "modelos": [{"id": str, "configurado": bool}, ...]}
        ou {"ok": False, "erro": str} com 401/403/503.
    """
    ator = _ator_sessao()
    if not ator:
        return jsonify({"ok": False, "erro": "Sessão expirada. Faça login novamente."}), 401
    if not ator.role or not ator.role.is_super_admin:
        return jsonify({"ok": False, "erro": "Sem permissão."}), 403

    try:
        ids = LLMService.listar_modelos_disponiveis()
    except LLMDesabilitadoError:
        return jsonify({
            "ok": False,
            "erro": "A IA está desabilitada (kill switch ia.habilitado=false).",
        }), 503
    except LLMIndisponivelError as exc:
        return jsonify({"ok": False, "erro": str(exc)}), 503

    configurados = {m.modelo for m in IAConfigService.listar_multiplicadores()}
    return jsonify({
        "ok": True,
        "modelos": [{"id": i, "configurado": i in configurados} for i in ids],
    })


@bp.route("/config/multiplicador", methods=["POST"])
@_login_required
@_super_admin_required
def config_salvar_multiplicador():
    """Cria ou atualiza o multiplicador de consumo de um modelo.

    Form fields:
        modelo (str): Identificador do modelo.
        multiplicador (str): Quantos tokens de cota cada token real consome.
        ativo (str, opcional): presente = modelo aparece nos seletores.

    Returns:
        Redirect para o painel de configuração com flash de resultado.
    """
    try:
        IAConfigService.definir_multiplicador(
            modelo=request.form.get("modelo") or "",
            multiplicador=request.form.get("multiplicador") or "1",
            ativo=bool(request.form.get("ativo")),
            ator_id=_get_ator_id(),
        )
        flash("Multiplicador salvo.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("ia.config"))


@bp.route("/config/multiplicador/remover", methods=["POST"])
@_login_required
@_super_admin_required
def config_remover_multiplicador():
    """Remove o multiplicador de um modelo.

    Form fields:
        modelo (str): Identificador do modelo a remover.

    Returns:
        Redirect para o painel de configuração com flash de resultado.
    """
    IAConfigService.remover_multiplicador(
        modelo=request.form.get("modelo") or "", ator_id=_get_ator_id()
    )
    flash("Multiplicador removido.", "aviso")
    return redirect(url_for("ia.config"))


@bp.route("/config/funcao", methods=["POST"])
@_login_required
@_super_admin_required
def config_salvar_funcao():
    """Define modelos liberados e cota diária de tokens de uma função.

    Form fields:
        role_id (int): Função alvo.
        modelos (list[str]): Ids de modelo liberados (checkboxes). O primeiro
            marcado vira o padrão da função.
        limite_diario (str, opcional): Cota em tokens ponderados. Vazio = sem cota.

    Returns:
        Redirect para o painel de configuração com flash de resultado.
    """
    try:
        IAConfigService.definir_config_role(
            role_id=int(request.form.get("role_id") or 0),
            modelos_permitidos=request.form.getlist("modelos"),
            limite_diario_tokens=request.form.get("limite_diario"),
            ator_id=_get_ator_id(),
        )
        flash("Política da função salva.", "sucesso")
    except (ValueError, TypeError) as exc:
        flash(str(exc), "erro")

    return redirect(url_for("ia.config"))


# ---------------------------------------------------------------------------
# Cofre de Segredos / Integrações
# ---------------------------------------------------------------------------

@bp.route("/segredos", methods=["GET"])
@_login_required
@_super_admin_required
def segredos():
    """Exibe o cofre de segredos/integrações com valores apenas mascarados.

    Returns:
        Renderização de admin/ia/segredos.html com cada integração do catálogo,
        indicando se já está configurada e sua máscara (sem expor o valor bruto).
    """
    itens = []
    for definicao in SECRETS_CATALOG:
        key = definicao["key"]
        itens.append({
            **definicao,
            "configurado": SecretService.exists(key),
            "mascara": SecretService.masked(key),
        })
    return render_template("admin/ia/segredos.html", segredos=itens)


@bp.route("/segredos/salvar", methods=["POST"])
@_login_required
@_super_admin_required
def segredos_salvar():
    """Grava ou atualiza um segredo do catálogo no cofre criptografado.

    Form fields:
        key (str): Chave do segredo (deve pertencer ao catálogo).
        value (str): Valor bruto a criptografar. Vazio é rejeitado.

    Returns:
        Redirect para a tela de segredos com flash de resultado.
    """
    key = (request.form.get("key") or "").strip()
    value = (request.form.get("value") or "").strip()
    definicao = _SECRETS_POR_KEY.get(key)
    if not definicao:
        flash("Integração inválida.", "erro")
        return redirect(url_for("ia.segredos"))
    if not value:
        flash("Informe um valor para salvar.", "erro")
        return redirect(url_for("ia.segredos"))

    try:
        SecretService.set(
            key,
            value,
            ator_id=_get_ator_id(),
            provider=definicao.get("provider"),
            label=definicao.get("label"),
        )
        flash(f"{definicao['label']} salvo com sucesso.", "sucesso")
    except Exception:
        flash("Não foi possível salvar o segredo. Verifique a chave mestra do cofre.", "erro")

    return redirect(url_for("ia.segredos"))


@bp.route("/segredos/<path:key>/remover", methods=["POST"])
@_login_required
@_super_admin_required
def segredos_remover(key: str):
    """Desativa um segredo do catálogo (idempotente).

    Args:
        key: Chave do segredo a remover (deve pertencer ao catálogo).

    Returns:
        Redirect para a tela de segredos com flash de resultado.
    """
    definicao = _SECRETS_POR_KEY.get((key or "").strip())
    if not definicao:
        flash("Integração inválida.", "erro")
        return redirect(url_for("ia.segredos"))

    SecretService.delete(definicao["key"], ator_id=_get_ator_id())
    flash(f"{definicao['label']} removido.", "aviso")
    return redirect(url_for("ia.segredos"))
