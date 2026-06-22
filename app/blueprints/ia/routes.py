# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
IA Interna do Sistur — Assistente in-process + Cofre de Segredos.

Rotas
-----
GET  /admin/ia/                       → painel do assistente (chat)
POST /admin/ia/perguntar              → uma rodada do assistente (JSON, in-process)
GET  /admin/ia/segredos               → cofre de segredos/integrações
POST /admin/ia/segredos/salvar        → grava/atualiza um segredo
POST /admin/ia/segredos/<key>/remover → desativa um segredo

Controle de acesso
------------------
Toda a área é exclusiva para `Role.is_super_admin = True` nesta primeira fase.
O assistente roda **in-process**: o `LLMService` chama a OpenAI diretamente e
despacha as ferramentas read-only de Reservas como chamadas Python, sempre com o
`ActorContext` do operador logado (RBAC/escopo/redação valem para a IA também).
"""

from __future__ import annotations

import functools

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
from app.extensions import db
from app.models.funcionario import Funcionario
from app.services.ai_tools_service import AIToolsService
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
    "dados de reservas, valores ou clientes.\n"
    "- Se não houver ferramenta para a pergunta, diga que ainda não consegue "
    "consultar isso.\n"
    "- Os dados já vêm filtrados pelas permissões do operador; não comente sobre "
    "campos que vieram ocultos.\n"
    "- Ao listar resultados, seja sucinto e cite os totais considerados."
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


def _get_ator_id() -> int:
    """Retorna o ID do funcionário em sessão."""
    return session["funcionario_id"]


# ---------------------------------------------------------------------------
# Assistente (chat)
# ---------------------------------------------------------------------------

@bp.route("/", methods=["GET"])
@_login_required
@_super_admin_required
def index():
    """Exibe o painel do assistente de IA do Sistur.

    Returns:
        Renderização de admin/ia/chat.html com o estado da IA (chave
        configurada e modelo padrão) para orientar o operador.
    """
    return render_template(
        "admin/ia/chat.html",
        ia_habilitada=bool(LLMService._habilitada()),
        chave_configurada=bool(LLMService._api_key()),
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
    if not ator.role or not ator.role.is_super_admin:
        return jsonify({"ok": False, "erro": "Sem permissão para usar o assistente."}), 403

    payload = request.get_json(silent=True) or {}
    mensagem = (payload.get("mensagem") or "").strip()
    if not mensagem:
        return jsonify({"ok": False, "erro": "Mensagem vazia."}), 400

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
    tools = AIToolsService.reservas_tool_schemas()
    dispatch = AIToolsService.reservas_dispatch(actor)

    try:
        resultado = LLMService.chamar_com_ferramentas(
            mensagens,
            tools=tools,
            tool_dispatch=dispatch,
            modulo="assistente",
            ator_id=ator.id,
        )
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

    resposta = resultado.get("resposta") or "(sem resposta do modelo)"
    ferramentas = [
        {"nome": tc.get("nome"), "argumentos": tc.get("argumentos")}
        for tc in resultado.get("tool_calls", [])
    ]
    return jsonify({
        "ok": True,
        "resposta": resposta,
        "tool_calls": ferramentas,
        "rounds": resultado.get("rounds", 0),
    })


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
