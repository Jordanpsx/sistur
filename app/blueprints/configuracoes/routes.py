# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Configurações — Painel de Controle Global.

Rotas
-----
GET  /admin/configuracoes/                        → painel principal (módulos, branding)
POST /admin/configuracoes/modulos/<chave>/toggle  → liga/desliga módulo (JSON)
POST /admin/configuracoes/branding                → salva identidade visual
GET  /admin/configuracoes/roles                   → lista de roles (RBAC)
POST /admin/configuracoes/roles/criar             → cria novo role
GET  /admin/configuracoes/roles/<id>/permissoes   → editor de permissões do role
POST /admin/configuracoes/roles/<id>/permissoes   → salva permissões (bulk)
POST /admin/configuracoes/roles/<id>/desativar    → desativa role

Controle de Acesso
------------------
Configurações globais permanecem exclusivas para super_admin. O editor de
permissões de roles também aceita supervisores delegados por domínio, limitado
ao subconjunto de permissões que o próprio operador possui e pode administrar.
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

from app.core.access_policy import ActorContext, ReservaAccessPolicy, RoleDelegationPolicy
from app.core.permission_catalog import (
    PERMISSOES_DO_SISTEMA,
    label_acao,
    label_modulo,
)
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.reservas import ReservaSource
from app.models.role import Role
from app.services.configuracao_service import (
    CHAVE_BRANDING_EMPRESA_LOGO,
    CHAVE_BRANDING_EMPRESA_NOME,
    CHAVE_BOT_DRAFT_CLEANUP_ENABLED,
    CHAVE_BOT_DRAFT_KEEP_PAYMENT_PENDING,
    CHAVE_BOT_DRAFT_LAST_CLEANUP_AT,
    CHAVE_BOT_DRAFT_RESERVATION_TTL_HOURS,
    CHAVE_BOT_DRAFT_TTL_HOURS,
    CHAVE_EMPRESA_RAZAO_SOCIAL,
    CHAVE_EMPRESA_CNPJ,
    CHAVE_EMPRESA_ENDERECO,
    CHAVE_IA_HABILITADO,
    CHAVE_IA_MODELO,
    CHAVE_MP_ACCESS_TOKEN,
    CHAVE_MP_PUBLIC_KEY,
    CHAVE_SYSTEM_TIMEZONE,
    ConfiguracaoService,
)
from app.models.calendario import TipoEvento
from app.models.geofence import GeofenceLocation
from app.services.role_service import RoleService

bp = Blueprint("configuracoes", __name__)

# Aninhado por módulo: o mesmo slug de ação pode ter rótulos diferentes conforme
# o grupo (ex.: `configurar` em `ia` e em `reservas`).
_LABELS_ACAO = {
    modulo: {acao: label_acao(acao, modulo) for acao in acoes}
    for modulo, acoes in PERMISSOES_DO_SISTEMA.items()
}
_LABELS_MODULO = {modulo: label_modulo(modulo) for modulo in PERMISSOES_DO_SISTEMA}

# Sugestões para o dropdown de modelo do Assistente de IA — apenas UI, a lista
# não limita o que pode ser salvo (o campo "personalizado" aceita qualquer string).
_IA_MODELOS_SUGERIDOS = ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"]


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def _get_ator_sessao() -> Funcionario:
    """Carrega o Funcionario autenticado na sessão ou aborta.

    Returns:
        Instância de Funcionario ativa correspondente à sessão atual.

    Raises:
        HTTP 401: Se não houver sessão ativa ou o funcionário estiver inativo.
    """
    fid = session.get("funcionario_id")
    if not fid:
        abort(401)
    f = db.session.get(Funcionario, fid)
    if not f or not f.ativo:
        session.clear()
        abort(401)
    return f


def _login_required(fn):
    """Redireciona para login se não houver sessão ativa."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("funcionario_id"):
            return redirect(url_for("portal.login"))
        return fn(*args, **kwargs)
    return wrapper


def _super_admin_required(fn):
    """Aborta com 403 se o funcionário não for super_admin.

    Deve ser usado após @_login_required para garantir que a sessão existe.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        ator = _get_ator_sessao()
        if not ator.role or not ator.role.is_super_admin:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def _get_ator_id() -> int:
    """Retorna o ID do funcionário em sessão.

    Returns:
        ID do funcionário autenticado.
    """
    return session["funcionario_id"]


def _get_actor_context() -> ActorContext:
    """Monta o contexto de autorização do funcionário autenticado."""
    return ActorContext.from_funcionario_id(_get_ator_id())


def _permissoes_editaveis_para_role(actor: ActorContext, role: Role) -> dict[str, list[str]]:
    """Filtra o catálogo para o conjunto que o ator pode alterar no role."""
    if actor.is_super_admin:
        return PERMISSOES_DO_SISTEMA

    permissoes: dict[str, list[str]] = {}
    for modulo, acoes in PERMISSOES_DO_SISTEMA.items():
        acoes_editaveis = [
            acao
            for acao in acoes
            if RoleDelegationPolicy.can_grant_permission(actor, role, modulo, acao)
        ]
        if acoes_editaveis:
            permissoes[modulo] = acoes_editaveis
    return permissoes


def _reserva_sources_editaveis(actor: ActorContext) -> list[ReservaSource]:
    """Lista venues que o ator pode usar no escopo de permissões de Reservas.

    Returns:
        Lista de `ReservaSource` ativas e não removidas. Super admins e atores
        com `reservas.view` global veem todas; atores com escopo por venue veem
        somente as fontes já visíveis por sua política.
    """
    query = db.session.query(ReservaSource).filter(
        ReservaSource.deleted_at.is_(None),
        ReservaSource.is_active.is_(True),
    )
    source_ids = ReservaAccessPolicy.visible_source_ids(actor)
    if source_ids is not None:
        if not source_ids:
            return []
        query = query.filter(ReservaSource.id.in_(source_ids))
    return query.order_by(ReservaSource.display_name, ReservaSource.name).all()


def _reservas_acoes_escopadas_editaveis(
    actor: ActorContext,
    role: Role,
    sources: list[ReservaSource],
) -> dict[str, set[int]]:
    """Mapeia ações de Reservas que o ator pode administrar por venue.

    Args:
        actor: Contexto do operador autenticado.
        role: Role alvo da edição.
        sources: Venues candidatas para edição.

    Returns:
        Dicionário `acao -> {source_id}`. Super admins recebem todas as ações
        em todas as venues; supervisores delegados recebem apenas pares
        ação/venue nos quais já possuem a mesma permissão.
    """
    if not RoleDelegationPolicy.can_manage_role(actor, role):
        return {}
    if not RoleDelegationPolicy.can_manage_domain(actor, "reservas"):
        return {}

    source_ids = {source.id for source in sources}
    if actor.is_super_admin:
        return {
            acao: set(source_ids)
            for acao in PERMISSOES_DO_SISTEMA.get("reservas", [])
        }

    acoes_por_source: dict[str, set[int]] = {}
    for acao in PERMISSOES_DO_SISTEMA.get("reservas", []):
        ids_permitidos = {
            source_id
            for source_id in source_ids
            if actor.has("reservas", acao, source_id)
        }
        if ids_permitidos:
            acoes_por_source[acao] = ids_permitidos
    return acoes_por_source


# ---------------------------------------------------------------------------
# Painel principal
# ---------------------------------------------------------------------------

@bp.route("/", methods=["GET"])
@_login_required
@_super_admin_required
def index():
    """Exibe o painel de controle com módulos, regras globais e identidade visual.

    Returns:
        Renderização de admin/configuracoes/index.html com todas as
        configurações atuais e o estado de cada módulo.
    """
    todas = ConfiguracaoService.get_all()

    modulos_info = [
        {
            "chave":    f"modulo.{nome}",
            "nome":     nome,
            "label":    nome.capitalize(),
            "ativo":    ConfiguracaoService.is_module_enabled(nome),
        }
        for nome in ConfiguracaoService.MODULOS
    ]

    # Nomes de exibição configuráveis (2.12): valor customizado atual (ou vazio)
    nomes_modulos_info = [
        {
            "modulo": modulo,
            "padrao": padrao,
            "atual": (ConfiguracaoService.get(f"modulo.{modulo}.nome") or "").strip(),
        }
        for modulo, padrao in ConfiguracaoService.NOMES_MODULOS_PADRAO.items()
    ]

    geofence_locations = (
        db.session.query(GeofenceLocation)
        .order_by(GeofenceLocation.name)
        .all()
    )

    from app.models.calendario import GlobalEvent
    eventos_calendario = (
        db.session.query(GlobalEvent)
        .order_by(GlobalEvent.data_evento.desc())
        .all()
    )

    return render_template(
        "admin/configuracoes/index.html",
        modulos_info=modulos_info,
        nomes_modulos_info=nomes_modulos_info,
        empresa_nome=todas.get(CHAVE_BRANDING_EMPRESA_NOME) or "",
        empresa_logo=todas.get(CHAVE_BRANDING_EMPRESA_LOGO) or "",
        empresa_razao_social=todas.get(CHAVE_EMPRESA_RAZAO_SOCIAL) or "",
        empresa_cnpj=todas.get(CHAVE_EMPRESA_CNPJ) or "",
        empresa_endereco=todas.get(CHAVE_EMPRESA_ENDERECO) or "",
        mp_access_token=todas.get(CHAVE_MP_ACCESS_TOKEN) or "",
        mp_public_key=todas.get(CHAVE_MP_PUBLIC_KEY) or "",
        system_timezone=todas.get(CHAVE_SYSTEM_TIMEZONE) or "America/Sao_Paulo",
        fusos_disponiveis=FUSOS_DISPONIVEIS,
        geofence_locations=geofence_locations,
        eventos_calendario=eventos_calendario,
        ia_habilitado=todas.get(CHAVE_IA_HABILITADO, True),
        ia_modelo=todas.get(CHAVE_IA_MODELO) or "",
        ia_modelos_sugeridos=_IA_MODELOS_SUGERIDOS,
    )


# ---------------------------------------------------------------------------
# Toggle de módulo (AJAX)
# ---------------------------------------------------------------------------

@bp.route("/modulos/<chave>/toggle", methods=["POST"])
@_login_required
@_super_admin_required
def toggle_modulo(chave: str):
    """Liga ou desliga um módulo pelo seu toggle switch.

    Recebe a chave no formato 'modulo.<nome>' e inverte o estado atual.
    Retorna JSON para que o frontend atualize a UI sem recarregar.

    Args:
        chave: Chave de configuração do módulo (e.g. 'modulo.ponto').

    Returns:
        JSON com o novo estado: {"ativo": bool, "chave": str}.

    Raises:
        HTTP 400: Se a chave não pertencer a um módulo válido.
        HTTP 403: Se o usuário não for super_admin.
    """
    modulos_validos = [f"modulo.{m}" for m in ConfiguracaoService.MODULOS]
    if chave not in modulos_validos:
        return jsonify({"erro": "Chave inválida."}), 400

    estado_atual = ConfiguracaoService.is_module_enabled(chave.replace("modulo.", ""))
    novo_estado = not estado_atual

    ConfiguracaoService.set(chave, novo_estado, ator_id=_get_ator_id())

    return jsonify({"ativo": novo_estado, "chave": chave})


# ---------------------------------------------------------------------------
# Nomes de exibição dos módulos (2.12)
# ---------------------------------------------------------------------------

@bp.route("/modulos/nomes", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_nomes_modulos():
    """Salva os nomes de exibição dos módulos (white-label interno, 2.12).

    A chave interna do módulo (permissões, rotas, auditoria) nunca muda —
    apenas o rótulo exibido em cards, títulos e telas.

    Form fields:
        nome_<modulo> (str): Novo rótulo do módulo. Vazio volta ao padrão.
    """
    ator_id = _get_ator_id()
    alterados = 0
    for modulo in ConfiguracaoService.NOMES_MODULOS_PADRAO:
        novo = (request.form.get(f"nome_{modulo}") or "").strip()
        chave = f"modulo.{modulo}.nome"
        atual = (ConfiguracaoService.get(chave) or "").strip()
        if novo == atual:
            continue
        ConfiguracaoService.set(chave, novo or None, ator_id=ator_id)
        alterados += 1

    if alterados:
        flash(f"Nomes de {alterados} módulo(s) atualizados.", "sucesso")
    else:
        flash("Nenhum nome foi alterado.", "info")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Branding
# ---------------------------------------------------------------------------

@bp.route("/branding", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_branding():
    """Salva as configurações de identidade visual da empresa.

    Form fields:
        empresa_nome (str): Nome da empresa exibido no portal.
                            Vazio mantém a variável de ambiente.
        empresa_logo (str): URL do logotipo. Vazio usa a variável de ambiente.

    Returns:
        Redirect para o painel de configurações com mensagem de sucesso.
    """
    ator_id = _get_ator_id()
    nome = (request.form.get("empresa_nome") or "").strip() or None
    logo = (request.form.get("empresa_logo") or "").strip() or None

    ConfiguracaoService.set(CHAVE_BRANDING_EMPRESA_NOME, nome, ator_id=ator_id)
    ConfiguracaoService.set(CHAVE_BRANDING_EMPRESA_LOGO, logo, ator_id=ator_id)

    flash("Identidade visual salva com sucesso.", "sucesso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Dados da Empresa (para cabeçalho da Folha de Ponto)
# ---------------------------------------------------------------------------

@bp.route("/dados-empresa", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_dados_empresa():
    """Salva CNPJ e endereço da empresa nos system settings.

    Esses dados são exibidos no cabeçalho do PDF da Folha de Ponto.

    Form fields:
        empresa_razao_social (str): Razão Social exibida no PDF da Folha.
        empresa_cnpj (str): CNPJ no formato XX.XXX.XXX/XXXX-XX. Pode ser vazio.
        empresa_endereco (str): Endereço completo. Pode ser vazio.

    Returns:
        Redirect para o painel de configurações com flash de confirmação.
    """
    ator_id = _get_ator_id()
    ConfiguracaoService.set(
        CHAVE_EMPRESA_RAZAO_SOCIAL,
        (request.form.get("empresa_razao_social") or "").strip() or None,
        ator_id=ator_id,
    )
    ConfiguracaoService.set(
        CHAVE_EMPRESA_CNPJ,
        (request.form.get("empresa_cnpj") or "").strip() or None,
        ator_id=ator_id,
    )
    ConfiguracaoService.set(
        CHAVE_EMPRESA_ENDERECO,
        (request.form.get("empresa_endereco") or "").strip() or None,
        ator_id=ator_id,
    )
    flash("Dados da empresa salvos com sucesso.", "sucesso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Mercado Pago — credenciais de integração
# ---------------------------------------------------------------------------

@bp.route("/mercadopago", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_mercadopago():
    """Salva as credenciais do Mercado Pago no banco de configurações.

    O Access Token é armazenado no banco de dados e lido pelo MercadoPagoService
    em tempo de execução para processar pagamentos. A Public Key é retornada
    ao frontend para inicializar o MP Bricks.

    Form fields:
        mp_access_token (str): Access Token do MP (APP_USR-... ou TEST-...).
                               Vazio = remove a configuração (usa env var de fallback).
        mp_public_key (str):   Public Key do MP (APP_USR-... ou TEST-...).
                               Vazio = remove a configuração.

    Returns:
        Redirect para o painel de configurações com mensagem de sucesso.
    """
    ator_id = _get_ator_id()
    access_token = (request.form.get("mp_access_token") or "").strip() or None
    public_key = (request.form.get("mp_public_key") or "").strip() or None

    ConfiguracaoService.set(CHAVE_MP_ACCESS_TOKEN, access_token, ator_id=ator_id)
    ConfiguracaoService.set(CHAVE_MP_PUBLIC_KEY, public_key, ator_id=ator_id)

    flash("Credenciais do Mercado Pago salvas com sucesso.", "sucesso")
    return redirect(url_for("configuracoes.index") + "#tab-mercadopago")


# ---------------------------------------------------------------------------
# Fuso Horário do Sistema
# ---------------------------------------------------------------------------

# Fusos comuns para o seletor na UI
FUSOS_DISPONIVEIS = [
    ("America/Sao_Paulo",       "America/Sao_Paulo (Brasília, GMT-3)"),
    ("America/Manaus",          "America/Manaus (AM, GMT-4)"),
    ("America/Belem",           "America/Belem (PA/MA, GMT-3)"),
    ("America/Fortaleza",       "America/Fortaleza (CE/RN, GMT-3)"),
    ("America/Recife",          "America/Recife (PE, GMT-3)"),
    ("America/Bahia",           "America/Bahia (BA, GMT-3)"),
    ("America/Cuiaba",          "America/Cuiaba (MT, GMT-4)"),
    ("America/Porto_Velho",     "America/Porto_Velho (RO, GMT-4)"),
    ("America/Boa_Vista",       "America/Boa_Vista (RR, GMT-4)"),
    ("America/Noronha",         "America/Noronha (Fernando de Noronha, GMT-2)"),
    ("America/Rio_Branco",      "America/Rio_Branco (AC, GMT-5)"),
    ("UTC",                     "UTC (Coordenado Universal)"),
]


@bp.route("/fuso-horario", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_fuso_horario():
    """Salva o fuso horário global do sistema.

    O fuso é aplicado a todos os módulos que exibem ou processam datas/horas:
    Ponto Eletrônico, Reservas, Avisos/Agendador e filtros de template.

    Form fields:
        system_timezone (str): Identificador IANA do fuso (ex: America/Sao_Paulo).

    Returns:
        Redirect para o painel de configurações com flash de confirmação.

    Raises:
        HTTP 400: Se o fuso informado não for válido.
    """
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    ator_id = _get_ator_id()
    tz_str = (request.form.get("system_timezone") or "").strip()
    if not tz_str:
        flash("Informe um fuso horário válido.", "erro")
        return redirect(url_for("configuracoes.index"))
    try:
        ZoneInfo(tz_str)
    except (ZoneInfoNotFoundError, KeyError):
        flash(f"Fuso horário inválido: {tz_str}", "erro")
        return redirect(url_for("configuracoes.index"))

    ConfiguracaoService.set(CHAVE_SYSTEM_TIMEZONE, tz_str, ator_id=ator_id)
    flash(f"Fuso horário atualizado para {tz_str}.", "sucesso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Assistente de IA — kill switch e modelo
# ---------------------------------------------------------------------------

@bp.route("/ia/toggle", methods=["POST"])
@_login_required
@_super_admin_required
def toggle_ia():
    """Liga ou desliga o Assistente de IA interno (kill switch).

    Inverte `ia.habilitado`. Efeito imediato: com a IA desligada, toda
    chamada a `/admin/ia/perguntar` passa a responder 503 sem consumir a
    API da OpenAI — sem precisar de deploy nem acesso ao banco.

    Returns:
        JSON com o novo estado: {"habilitado": bool}.
    """
    estado_atual = bool(ConfiguracaoService.get(CHAVE_IA_HABILITADO, True))
    novo_estado = not estado_atual

    ConfiguracaoService.set(CHAVE_IA_HABILITADO, novo_estado, ator_id=_get_ator_id())

    return jsonify({"habilitado": novo_estado})


@bp.route("/ia/modelo", methods=["POST"])
@_login_required
@_super_admin_required
def salvar_ia_modelo():
    """Salva o modelo OpenAI usado pelo Assistente de IA.

    Form fields:
        ia_modelo (str): Identificador do modelo (ex.: 'gpt-4o-mini').
            Vazio limpa a configuração e volta a usar o padrão do sistema
            (env `SISTUR_OPENAI_MODEL` ou o hardcoded em `LLMService`).

    Returns:
        Redirect para o painel de configurações com flash de confirmação.
    """
    ator_id = _get_ator_id()
    modelo = (request.form.get("ia_modelo") or "").strip()

    if not modelo:
        ConfiguracaoService.set(CHAVE_IA_MODELO, None, ator_id=ator_id)
        flash("Modelo da IA restaurado para o padrão do sistema.", "sucesso")
        return redirect(url_for("configuracoes.index"))

    ConfiguracaoService.set(CHAVE_IA_MODELO, modelo, ator_id=ator_id)
    flash(f"Modelo da IA atualizado para {modelo}.", "sucesso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Roles — listagem
# ---------------------------------------------------------------------------

@bp.route("/roles", methods=["GET"])
@_login_required
def listar_roles():
    """Lista roles administráveis pelo ator.

    Super admin vê todos os roles. Supervisores delegados veem apenas roles com
    ao menos uma permissão editável dentro de seu domínio.

    Returns:
        Renderização de admin/configuracoes/roles.html com a lista
        de roles e flash messages de operações anteriores.
    """
    actor = _get_actor_context()
    roles = RoleService.listar(apenas_ativos=False)
    editable_role_ids: set[int] = set()

    if actor.is_super_admin:
        editable_role_ids = {role.id for role in roles}
    else:
        reserva_sources = _reserva_sources_editaveis(actor)
        roles = [
            role
            for role in roles
            if (
                _permissoes_editaveis_para_role(actor, role)
                or _reservas_acoes_escopadas_editaveis(actor, role, reserva_sources)
            )
        ]
        editable_role_ids = {role.id for role in roles}
        if not roles:
            abort(403)

    return render_template(
        "admin/configuracoes/roles.html",
        roles=roles,
        editable_role_ids=editable_role_ids,
        is_delegated_admin=not actor.is_super_admin,
    )


# ---------------------------------------------------------------------------
# Roles — criação
# ---------------------------------------------------------------------------

@bp.route("/roles/criar", methods=["POST"])
@_login_required
@_super_admin_required
def criar_role():
    """Cria um novo role a partir do formulário inline na listagem.

    Form fields:
        nome (str):     Slug único do role (snake_case).
        descricao (str): Descrição legível.
        is_super_admin (checkbox): Presente se deve ser super_admin.

    Returns:
        Redirect para a listagem de roles com mensagem de resultado.
    """
    nome = (request.form.get("nome") or "").strip()
    descricao = (request.form.get("descricao") or "").strip() or None
    is_super_admin = request.form.get("is_super_admin") == "on"

    try:
        RoleService.criar(
            nome=nome,
            descricao=descricao,
            is_super_admin=is_super_admin,
            ator_id=_get_ator_id(),
        )
        flash(f"Role '{nome}' criado com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.listar_roles"))


# ---------------------------------------------------------------------------
# Roles — editor de permissões
# ---------------------------------------------------------------------------

@bp.route("/roles/<int:role_id>/permissoes", methods=["GET"])
@_login_required
def editar_permissoes(role_id: int):
    """Exibe o editor de permissões de um role específico.

    Args:
        role_id: PK do role a editar.

    Returns:
        Renderização de admin/configuracoes/role_permissoes.html com
        o grid de toggles organizado por módulo.

    Raises:
        HTTP 403: Se o ator não puder administrar nenhuma permissão desse role.
        HTTP 404: Se o role não existir.
    """
    role = RoleService.buscar_por_id(role_id)
    if not role:
        abort(404)

    actor = _get_actor_context()
    permissoes_editaveis = _permissoes_editaveis_para_role(actor, role)
    reserva_sources = _reserva_sources_editaveis(actor)
    reservas_acoes_escopadas = _reservas_acoes_escopadas_editaveis(actor, role, reserva_sources)
    if not permissoes_editaveis and not reservas_acoes_escopadas:
        abort(403)

    # Conjunto de permissões atuais do role
    perms_atuais = {
        (p.modulo, p.acao)
        for p in role.permissoes
        if p.source_id is None
    }
    scoped_perms_atuais = {
        (p.acao, p.source_id)
        for p in role.permissoes
        if p.modulo == "reservas" and p.source_id is not None
    }
    reservas_acoes_escopaveis = [
        acao
        for acao in PERMISSOES_DO_SISTEMA.get("reservas", [])
        if acao in reservas_acoes_escopadas
    ]

    # Nomes de exibição customizados (2.12) sobrepõem os rótulos do catálogo
    labels_modulo = dict(_LABELS_MODULO)
    labels_modulo.update({
        modulo: nome
        for modulo, nome in ConfiguracaoService.get_nomes_modulos().items()
        if modulo in labels_modulo
    })

    return render_template(
        "admin/configuracoes/role_permissoes.html",
        role=role,
        permissoes_sistema=permissoes_editaveis,
        perms_atuais=perms_atuais,
        scoped_perms_atuais=scoped_perms_atuais,
        reserva_sources=reserva_sources,
        reservas_acoes_escopaveis=reservas_acoes_escopaveis,
        reservas_acoes_escopadas=reservas_acoes_escopadas,
        labels_modulo=labels_modulo,
        labels_acao=_LABELS_ACAO,
        is_delegated_editor=not actor.is_super_admin,
    )


@bp.route("/roles/<int:role_id>/permissoes", methods=["POST"])
@_login_required
def salvar_permissoes(role_id: int):
    """Salva permissões de um role respeitando o escopo do ator.

    Para super_admin, opera sobre o catálogo completo. Para supervisores
    delegados, opera apenas no subconjunto de permissões administrável pelo
    ator e preserva permissões fora desse escopo.

    Args:
        role_id: PK do role a editar.

    Returns:
        Redirect para o editor de permissões com mensagem de resultado.

    Raises:
        HTTP 403: Se o ator não puder administrar nenhuma permissão desse role.
        HTTP 404: Se o role não existir.
    """
    role = RoleService.buscar_por_id(role_id)
    if not role:
        abort(404)

    ator_id = _get_ator_id()
    actor = ActorContext.from_funcionario_id(ator_id)
    permissoes_editaveis = _permissoes_editaveis_para_role(actor, role)
    reserva_sources = _reserva_sources_editaveis(actor)
    reservas_acoes_escopadas = _reservas_acoes_escopadas_editaveis(actor, role, reserva_sources)
    if not permissoes_editaveis and not reservas_acoes_escopadas:
        abort(403)

    permissoes_editaveis_set: set[tuple[str, str]] = {
        (modulo, acao)
        for modulo, acoes in permissoes_editaveis.items()
        for acao in acoes
    }

    # Permissões editáveis que devem estar ativas (vindas dos checkboxes).
    perms_desejadas: set[tuple[str, str]] = set()
    for modulo, acoes in permissoes_editaveis.items():
        for acao in acoes:
            campo = f"perm_{modulo}_{acao}"
            if request.form.get(campo) == "on":
                perms_desejadas.add((modulo, acao))

    # Permissões atualmente existentes no role
    perms_atuais: set[tuple[str, str]] = {
        (p.modulo, p.acao)
        for p in role.permissoes
        if p.source_id is None
    }
    perms_atuais_editaveis = perms_atuais & permissoes_editaveis_set

    # Adicionar as que estão faltando
    for modulo, acao in perms_desejadas - perms_atuais_editaveis:
        try:
            RoleService.adicionar_permissao(role_id, modulo, acao, ator_id=ator_id)
        except ValueError:
            pass

    # Remover apenas permissões editáveis que não deveriam mais existir.
    for modulo, acao in perms_atuais_editaveis - perms_desejadas:
        try:
            RoleService.remover_permissao(role_id, modulo, acao, ator_id=ator_id)
        except ValueError:
            pass

    # Reservas também aceita permissões escopadas por venue. Para cada ação,
    # permissão global e permissões por venue são alternativas: se a global
    # estiver marcada, os escopos redundantes daquela ação são removidos.
    reservas_acoes_editaveis = set(reservas_acoes_escopadas)
    if reservas_acoes_editaveis:
        source_ids_editaveis = {
            source_id
            for source_ids in reservas_acoes_escopadas.values()
            for source_id in source_ids
        }
        scoped_desejadas: set[tuple[str, int]] = set()
        for acao in reservas_acoes_editaveis:
            if ("reservas", acao) in perms_desejadas:
                continue
            for source_id in reservas_acoes_escopadas[acao]:
                campo = f"scoped_reservas_{acao}_{source_id}"
                if request.form.get(campo) == "on":
                    scoped_desejadas.add((acao, source_id))

        scoped_atuais: set[tuple[str, int]] = {
            (p.acao, int(p.source_id))
            for p in role.permissoes
            if (
                p.modulo == "reservas"
                and p.source_id is not None
                and p.acao in reservas_acoes_editaveis
                and int(p.source_id) in reservas_acoes_escopadas[p.acao]
            )
        }

        for acao, source_id in scoped_desejadas - scoped_atuais:
            try:
                RoleService.adicionar_permissao(
                    role_id,
                    "reservas",
                    acao,
                    source_id=source_id,
                    ator_id=ator_id,
                )
            except ValueError:
                pass

        for acao, source_id in scoped_atuais - scoped_desejadas:
            try:
                RoleService.remover_permissao(
                    role_id,
                    "reservas",
                    acao,
                    source_id=source_id,
                    ator_id=ator_id,
                )
            except ValueError:
                pass

    flash(f"Permissões do role '{role.nome}' atualizadas.", "sucesso")
    return redirect(url_for("configuracoes.editar_permissoes", role_id=role_id))


# ---------------------------------------------------------------------------
# Roles — desativação
# ---------------------------------------------------------------------------

@bp.route("/roles/<int:role_id>/desativar", methods=["POST"])
@_login_required
@_super_admin_required
def desativar_role(role_id: int):
    """Desativa um role (soft-delete).

    Bloqueado para roles de super_admin para evitar lockout total.

    Args:
        role_id: PK do role a desativar.

    Returns:
        Redirect para a listagem de roles com mensagem de resultado.
    """
    try:
        role = RoleService.desativar(role_id, ator_id=_get_ator_id())
        flash(f"Role '{role.nome}' desativado.", "aviso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.listar_roles"))


# ---------------------------------------------------------------------------
# Geofencing CRUD
# ---------------------------------------------------------------------------

_GEO_FIELDS = ["id", "name", "latitude", "longitude", "radius_meters", "is_active"]


@bp.route("/geofence/criar", methods=["POST"])
@_login_required
@_super_admin_required
def geofence_criar():
    """Cria uma nova zona de geofence e registra no log de auditoria.

    Form fields:
        name (str): Nome descritivo da zona.
        latitude (float): Latitude do centro da zona em graus decimais.
        longitude (float): Longitude do centro da zona em graus decimais.
        radius_meters (int): Raio da zona em metros.

    Returns:
        Redirect para configuracoes.index.
    """
    from app.core.audit import AuditService
    from app.services.base import BaseService

    try:
        name          = request.form["name"].strip()
        latitude      = float(request.form["latitude"])
        longitude     = float(request.form["longitude"])
        radius_meters = int(request.form["radius_meters"])
    except (KeyError, ValueError):
        flash("Dados inválidos. Verifique latitude, longitude e raio.", "erro")
        return redirect(url_for("configuracoes.index"))

    if not name:
        flash("O nome da zona é obrigatório.", "erro")
        return redirect(url_for("configuracoes.index"))

    zona = GeofenceLocation(
        name=name,
        latitude=latitude,
        longitude=longitude,
        radius_meters=radius_meters,
        is_active=True,
    )
    db.session.add(zona)
    db.session.flush()

    snapshot = BaseService._snapshot(zona, _GEO_FIELDS)
    db.session.commit()

    AuditService.log_create(
        module="geofence",
        entity_id=zona.id,
        new_state=snapshot,
        actor_id=_get_ator_id(),
    )

    flash(f"Zona '{zona.name}' criada com sucesso.", "sucesso")
    return redirect(url_for("configuracoes.index"))


@bp.route("/geofence/<int:loc_id>/editar", methods=["POST"])
@_login_required
@_super_admin_required
def geofence_editar(loc_id: int):
    """Atualiza os dados de uma zona de geofence existente.

    Args:
        loc_id: PK da GeofenceLocation a editar.

    Form fields:
        name (str): Novo nome da zona.
        latitude (float): Nova latitude.
        longitude (float): Nova longitude.
        radius_meters (int): Novo raio em metros.
        is_active (str): '1' para ativa, ausente para inativa.

    Returns:
        Redirect para configuracoes.index.
    """
    from app.core.audit import AuditService
    from app.services.base import BaseService

    zona = db.session.get(GeofenceLocation, loc_id)
    if not zona:
        flash("Zona não encontrada.", "erro")
        return redirect(url_for("configuracoes.index"))

    try:
        name          = request.form["name"].strip()
        latitude      = float(request.form["latitude"])
        longitude     = float(request.form["longitude"])
        radius_meters = int(request.form["radius_meters"])
        is_active     = request.form.get("is_active") == "1"
    except (KeyError, ValueError):
        flash("Dados inválidos. Verifique os campos do formulário.", "erro")
        return redirect(url_for("configuracoes.index"))

    if not name:
        flash("O nome da zona é obrigatório.", "erro")
        return redirect(url_for("configuracoes.index"))

    antes = BaseService._snapshot(zona, _GEO_FIELDS)

    zona.name          = name
    zona.latitude      = latitude
    zona.longitude     = longitude
    zona.radius_meters = radius_meters
    zona.is_active     = is_active
    db.session.commit()

    depois = BaseService._snapshot(zona, _GEO_FIELDS)

    AuditService.log_update(
        module="geofence",
        entity_id=zona.id,
        previous_state=antes,
        new_state=depois,
        actor_id=_get_ator_id(),
    )

    flash(f"Zona '{zona.name}' atualizada.", "sucesso")
    return redirect(url_for("configuracoes.index"))


@bp.route("/geofence/<int:loc_id>/deletar", methods=["POST"])
@_login_required
@_super_admin_required
def geofence_deletar(loc_id: int):
    """Remove permanentemente uma zona de geofence.

    Args:
        loc_id: PK da GeofenceLocation a remover.

    Returns:
        Redirect para configuracoes.index.
    """
    from app.core.audit import AuditService
    from app.services.base import BaseService

    zona = db.session.get(GeofenceLocation, loc_id)
    if not zona:
        flash("Zona não encontrada.", "erro")
        return redirect(url_for("configuracoes.index"))

    snapshot = BaseService._snapshot(zona, _GEO_FIELDS)
    nome = zona.name

    db.session.delete(zona)
    db.session.commit()

    AuditService.log_delete(
        module="geofence",
        entity_id=loc_id,
        previous_state=snapshot,
        actor_id=_get_ator_id(),
    )

    flash(f"Zona '{nome}' removida.", "aviso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Calendário Global — CRUD de eventos/feriados
# ---------------------------------------------------------------------------

_TIPO_EVENTO_MAP = {
    "NATIONAL_HOLIDAY": TipoEvento.NATIONAL_HOLIDAY,
    "LOCAL_HOLIDAY": TipoEvento.LOCAL_HOLIDAY,
    "MAINTENANCE": TipoEvento.MAINTENANCE,
    "HIGH_SEASON": TipoEvento.HIGH_SEASON,
}


@bp.route("/calendario/criar", methods=["POST"])
@_login_required
@_super_admin_required
def calendario_criar():
    """Cria um novo evento global no calendário do sistema.

    Form fields:
        titulo (str): Nome descritivo do evento.
        data_evento (str): Data inicial no formato YYYY-MM-DD.
        data_fim (str): Data final no formato YYYY-MM-DD. Opcional — vazio
            significa evento de um dia só.
        tipo (str): Tipo do evento (NATIONAL_HOLIDAY, LOCAL_HOLIDAY, etc.).
        afeta_precificacao (str): '1' se afeta precificação.
        afeta_folha (str): '1' se afeta folha de pagamento.
        recorrente_anual (str): '1' se o evento é recorrente anual.

    Returns:
        Redirect para configuracoes.index.
    """
    from datetime import date as date_type

    from app.services.calendar_service import CalendarService

    try:
        titulo = request.form["titulo"].strip()
        data_str = request.form["data_evento"]
        data_evento = date_type.fromisoformat(data_str)
        data_fim_str = (request.form.get("data_fim") or "").strip()
        data_fim = date_type.fromisoformat(data_fim_str) if data_fim_str else None
        tipo_str = request.form["tipo"]
        tipo = _TIPO_EVENTO_MAP.get(tipo_str)
        if not tipo:
            raise ValueError(f"Tipo inválido: {tipo_str}")
    except (KeyError, ValueError) as exc:
        flash(f"Dados inválidos: {exc}", "erro")
        return redirect(url_for("configuracoes.index"))

    afeta_precificacao = request.form.get("afeta_precificacao") == "1"
    afeta_folha = request.form.get("afeta_folha") == "1"
    recorrente_anual = request.form.get("recorrente_anual") == "1"

    try:
        CalendarService.criar(
            titulo=titulo,
            data_evento=data_evento,
            data_fim=data_fim,
            tipo=tipo,
            afeta_precificacao=afeta_precificacao,
            afeta_folha=afeta_folha,
            recorrente_anual=recorrente_anual,
            ator_id=_get_ator_id(),
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("configuracoes.index"))

    flash(f"Evento '{titulo}' criado com sucesso.", "sucesso")
    return redirect(url_for("configuracoes.index"))


@bp.route("/calendario/<int:event_id>/editar", methods=["POST"])
@_login_required
@_super_admin_required
def calendario_editar(event_id: int):
    """Atualiza um evento existente no calendário do sistema.

    Args:
        event_id: PK do GlobalEvent a editar.

    Form fields:
        titulo (str): Novo nome do evento.
        data_evento (str): Nova data inicial no formato YYYY-MM-DD.
        data_fim (str): Nova data final. Vazio volta o evento a um dia só.
        tipo (str): Novo tipo do evento.
        afeta_precificacao (str): '1' se afeta precificação.
        afeta_folha (str): '1' se afeta folha de pagamento.
        recorrente_anual (str): '1' se o evento é recorrente anual.

    Returns:
        Redirect para configuracoes.index.
    """
    from datetime import date as date_type

    from app.services.calendar_service import CalendarService

    try:
        titulo = request.form["titulo"].strip()
        data_str = request.form["data_evento"]
        data_evento = date_type.fromisoformat(data_str)
        data_fim_str = (request.form.get("data_fim") or "").strip()
        data_fim = date_type.fromisoformat(data_fim_str) if data_fim_str else None
        tipo_str = request.form["tipo"]
        tipo = _TIPO_EVENTO_MAP.get(tipo_str)
        if not tipo:
            raise ValueError(f"Tipo inválido: {tipo_str}")
    except (KeyError, ValueError) as exc:
        flash(f"Dados inválidos: {exc}", "erro")
        return redirect(url_for("configuracoes.index"))

    afeta_precificacao = request.form.get("afeta_precificacao") == "1"
    afeta_folha = request.form.get("afeta_folha") == "1"
    recorrente_anual = request.form.get("recorrente_anual") == "1"

    try:
        CalendarService.atualizar(
            event_id=event_id,
            titulo=titulo,
            data_evento=data_evento,
            data_fim=data_fim,
            limpar_data_fim=data_fim is None,
            tipo=tipo,
            afeta_precificacao=afeta_precificacao,
            afeta_folha=afeta_folha,
            recorrente_anual=recorrente_anual,
            ator_id=_get_ator_id(),
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("configuracoes.index"))

    flash(f"Evento '{titulo}' atualizado.", "sucesso")
    return redirect(url_for("configuracoes.index"))

@bp.route("/calendario/<int:event_id>/deletar", methods=["POST"])
@_login_required
@_super_admin_required
def calendario_deletar(event_id: int):
    """Remove um evento do calendário do sistema.

    Args:
        event_id: PK do GlobalEvent a remover.

    Returns:
        Redirect para configuracoes.index.
    """
    from app.services.calendar_service import CalendarService

    try:
        CalendarService.deletar(event_id=event_id, ator_id=_get_ator_id())
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("configuracoes.index"))

    flash("Evento removido.", "aviso")
    return redirect(url_for("configuracoes.index"))


# ---------------------------------------------------------------------------
# Bot Intelligence — gerenciamento dinâmico de contexto de IA
# ---------------------------------------------------------------------------

@bp.route("/bot", methods=["GET"])
@_login_required
@_super_admin_required
def bot_index():
    """Exibe o painel de gerenciamento de contexto do AI Bot.

    Renderiza um card para cada registro existente em sistur_bot_intelligence,
    ordenados alfabeticamente.  Não há categorias hardcoded — tudo vem do banco.

    Returns:
        Renderização de admin/configuracoes/bot_index.html com a lista de registros.
    """
    from app.extensions import db
    from app.models.reservas import ReservaSource
    from app.services.bot_context_service import BotContextService
    from app.services.bot_venue_config_service import BotVenueConfigService
    from app.services.bot_conversation_state_service import BotConversationStateService
    from app.services.configuracao_service import (
        CHAVE_BOT_DRAFT_CLEANUP_ENABLED,
        CHAVE_BOT_DRAFT_KEEP_PAYMENT_PENDING,
        CHAVE_BOT_DRAFT_LAST_CLEANUP_AT,
        CHAVE_BOT_DRAFT_RESERVATION_TTL_HOURS,
        CHAVE_BOT_DRAFT_TTL_HOURS,
        ConfiguracaoService,
    )

    import json as _json
    from datetime import datetime, timedelta, timezone

    venue_entries = BotVenueConfigService.listar_sources_com_config()
    sources = [entry[0] for entry in venue_entries]
    selected_source_id_raw = request.args.get("source_id", "").strip()
    selected_source = None
    if selected_source_id_raw.isdigit():
        selected_source = next(
            (
                source
                for source in sources
                if source.id == int(selected_source_id_raw)
            ),
            None,
        )
    if selected_source is None and sources:
        selected_source = sources[0]
    selected_config = (
        BotVenueConfigService.obter_ou_criar(selected_source.id)
        if selected_source
        else None
    )
    registros = (
        BotContextService.listar_todos(source_id=selected_source.id)
        if selected_source
        else []
    )
    # Identidade e ferramentas agora estão no BotVenueConfig (nível venue)
    venue_identity: dict = {}
    venue_tools: dict = {}
    if selected_config:
        from app.services.bot_venue_config_service import BotVenueConfigService as _VCS
        venue_identity = _VCS.parse_identity(selected_config.identity_json)
        venue_tools = _VCS.parse_tools(selected_config.tools_json)

    raw_rules = selected_config.global_rules_json if selected_config else ""
    try:
        parsed = _json.loads(raw_rules) if raw_rules else []
        if not isinstance(parsed, list):
            # Texto puro legado — migra para uma única seção sem título
            global_sections = [{"titulo": "", "texto": raw_rules}]
        else:
            global_sections = parsed
    except (_json.JSONDecodeError, ValueError):
        global_sections = [{"titulo": "", "texto": raw_rules}] if raw_rules else []

    raw_routing = selected_config.agent_routing_json if selected_config else ""
    try:
        agent_routing = _json.loads(raw_routing) if raw_routing else []
        if not isinstance(agent_routing, list):
            agent_routing = []
    except (_json.JSONDecodeError, ValueError):
        agent_routing = []

    bot_ativo = bool(selected_config and selected_config.is_active)
    draft_cleanup_settings = {
        "enabled": bool(ConfiguracaoService.get(CHAVE_BOT_DRAFT_CLEANUP_ENABLED, False)),
        "ttl_hours": int(ConfiguracaoService.get(CHAVE_BOT_DRAFT_TTL_HOURS, 24) or 24),
        "reservation_ttl_hours": int(
            ConfiguracaoService.get(CHAVE_BOT_DRAFT_RESERVATION_TTL_HOURS, 48) or 48
        ),
        "keep_payment_pending": bool(
            ConfiguracaoService.get(CHAVE_BOT_DRAFT_KEEP_PAYMENT_PENDING, True)
        ),
        "last_cleanup_at": ConfiguracaoService.get(CHAVE_BOT_DRAFT_LAST_CLEANUP_AT),
    }
    if draft_cleanup_settings["enabled"]:
        last_cleanup_raw = draft_cleanup_settings["last_cleanup_at"]
        should_cleanup = True
        if last_cleanup_raw:
            try:
                last_cleanup_at = datetime.fromisoformat(str(last_cleanup_raw))
                if last_cleanup_at.tzinfo is None:
                    last_cleanup_at = last_cleanup_at.replace(tzinfo=timezone.utc)
                should_cleanup = last_cleanup_at >= datetime.now(timezone.utc) - timedelta(hours=1)
                should_cleanup = not should_cleanup
            except (TypeError, ValueError):
                should_cleanup = True
        if should_cleanup:
            BotConversationStateService.cleanup_stale_drafts(
                ttl_hours=draft_cleanup_settings["ttl_hours"],
                reservation_ttl_hours=draft_cleanup_settings["reservation_ttl_hours"],
                keep_payment_pending=draft_cleanup_settings["keep_payment_pending"],
                dry_run=False,
                ator_id=None,
            )
            cleanup_at = datetime.now(timezone.utc).isoformat()
            ConfiguracaoService.set(CHAVE_BOT_DRAFT_LAST_CLEANUP_AT, cleanup_at, ator_id=None)
            draft_cleanup_settings["last_cleanup_at"] = cleanup_at

    draft_filters = {
        "search": (request.args.get("draft_search") or "").strip(),
        "status": (request.args.get("draft_status") or "").strip(),
        "stale_hours": request.args.get("draft_stale_hours") or draft_cleanup_settings["ttl_hours"],
    }
    try:
        stale_hours = int(draft_filters["stale_hours"])
    except (TypeError, ValueError):
        stale_hours = draft_cleanup_settings["ttl_hours"]
    draft_filters["stale_hours"] = stale_hours
    bot_drafts = BotConversationStateService.list_drafts(
        search=draft_filters["search"],
        status=draft_filters["status"],
        stale_hours=stale_hours,
        limit=200,
    )
    draft_stats = BotConversationStateService.draft_stats(bot_drafts)

    from app.services.bot_context_catalog_service import BotContextCatalogService as _BCCS

    context_topics_raw = (
        _BCCS.listar_admin(source_id=selected_source.id)
        if selected_source
        else []
    )
    context_catalog = [
        {
            "id": t.id,
            "slug": t.slug,
            "title": t.title,
            "selector_summary": t.selector_summary,
            "content": t.content,
            "priority": t.priority,
            "version": t.version,
            "is_active": t.is_active,
            "topics": _BCCS._json_list(t.topics_json),
            "negative_topics": _BCCS._json_list(t.negative_topics_json),
            "sample_questions": _BCCS._json_list(t.sample_questions_json),
            "applies_to": _BCCS._json_list(t.applies_to_json),
            "dependencies": _BCCS._json_list(t.dependencies_json),
            "conflicts": _BCCS._json_list(t.conflicts_json),
            "created_at": t.created_at.strftime("%d/%m/%Y %H:%M") if t.created_at else None,
        }
        for t in context_topics_raw
    ]

    # Escalações pendentes (perguntas que o bot não conseguiu responder)
    from app.models.bot_escalation_log import BotEscalationLog
    esc_status_filter = request.args.get("esc_status", "pending")
    esc_q = BotEscalationLog.query
    if selected_source:
        esc_q = esc_q.filter_by(source_id=selected_source.id)
    if esc_status_filter and esc_status_filter != "all":
        esc_q = esc_q.filter_by(status=esc_status_filter)
    escalation_logs = esc_q.order_by(BotEscalationLog.created_at.desc()).limit(100).all()
    escalation_status_filter = esc_status_filter

    return render_template(
        "admin/configuracoes/bot_index.html",
        registros=registros,
        sources=sources,
        selected_source=selected_source,
        selected_config=selected_config,
        venue_identity=venue_identity,
        venue_tools=venue_tools,
        global_sections=global_sections,
        agent_routing=agent_routing,
        bot_ativo=bot_ativo,
        bot_drafts=bot_drafts,
        draft_stats=draft_stats,
        draft_filters=draft_filters,
        draft_cleanup_settings=draft_cleanup_settings,
        context_catalog=context_catalog,
        escalation_logs=escalation_logs,
        escalation_status_filter=escalation_status_filter,
    )


@bp.route("/bot/global-rules/salvar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_global_rules_salvar():
    """Salva as regras globais do Bloco 1 como array JSON de seções nomeadas.

    Cada seção tem um título (vira cabeçalho no prompt) e um corpo de texto.
    O array é serializado como JSON e gravado em ``SystemSetting[bot.global_rules]``.
    Seções com título e texto ambos vazios são ignoradas.
    Array vazio restaura o fallback padrão do serviço.

    Form fields:
        section_title[] (str[]): Títulos das seções (podem ser vazios).
        section_text[]  (str[]): Textos das seções (paralelos a section_title[]).

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    import json as _json

    from app.services.bot_venue_config_service import BotVenueConfigService

    titulos = request.form.getlist("section_title[]")
    textos  = request.form.getlist("section_text[]")

    secoes = [
        {"titulo": t.strip(), "texto": tx.strip()}
        for t, tx in zip(titulos, textos)
        if t.strip() or tx.strip()
    ]

    valor = _json.dumps(secoes, ensure_ascii=False) if secoes else None
    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)
    try:
        BotVenueConfigService.atualizar(
            source_id,
            global_rules_json=valor or "[]",
            ator_id=_get_ator_id(),
        )
        flash(f"Bloco Global salvo — {len(secoes)} seção(ões) configurada(s).", "sucesso")
    except Exception:
        flash("Erro ao salvar regras globais.", "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


@bp.route("/bot/atribuicoes/salvar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_atribuicoes_salvar():
    """Salva a tabela de roteamento de agentes/times do Chatwoot.

    Cada regra associa um tipo de intenção a um agente ou time.
    O array é serializado como JSON em ``SystemSetting[bot.agent_routing]``.
    Regras com tipo vazio são ignoradas.

    Form fields:
        routing_tipo[]       (str[]): Slug do tipo de intenção (ex: financeiro).
        routing_label[]      (str[]): Nome legível (ex: Financeiro / Pagamentos).
        routing_agente_id[]  (str[]): ID numérico do agente no Chatwoot (pode ser vazio).
        routing_agente_nome[](str[]): Nome do agente (para exibição).
        routing_team_id[]    (str[]): ID numérico do time no Chatwoot (pode ser vazio).
        routing_team_nome[]  (str[]): Nome do time (para exibição).
        routing_keywords[]   (str[]): Palavras-chave separadas por vírgula.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    import json as _json
    from app.services.bot_venue_config_service import BotVenueConfigService

    tipos       = request.form.getlist("routing_tipo[]")
    labels      = request.form.getlist("routing_label[]")
    agente_ids  = request.form.getlist("routing_agente_id[]")
    agente_nomes= request.form.getlist("routing_agente_nome[]")
    team_ids    = request.form.getlist("routing_team_id[]")
    team_nomes  = request.form.getlist("routing_team_nome[]")
    keywords    = request.form.getlist("routing_keywords[]")

    regras = []
    for i, tipo in enumerate(tipos):
        tipo = tipo.strip()
        if not tipo:
            continue

        def _safe(lst, idx, default=""):
            try:
                return lst[idx].strip()
            except IndexError:
                return default

        agente_id_raw = _safe(agente_ids, i)
        team_id_raw   = _safe(team_ids, i)
        regras.append({
            "tipo":        tipo,
            "label":       _safe(labels, i) or tipo,
            "agente_id":   int(agente_id_raw) if agente_id_raw.isdigit() else None,
            "agente_nome": _safe(agente_nomes, i),
            "team_id":     int(team_id_raw) if team_id_raw.isdigit() else None,
            "team_nome":   _safe(team_nomes, i),
            "keywords":    [k.strip() for k in _safe(keywords, i).split(",") if k.strip()],
        })

    valor = _json.dumps(regras, ensure_ascii=False) if regras else None
    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)
    try:
        BotVenueConfigService.atualizar(
            source_id,
            agent_routing_json=valor or "[]",
            ator_id=_get_ator_id(),
        )
        flash(f"Atribuições salvas — {len(regras)} regra(s) configurada(s).", "sucesso")
    except Exception:
        flash("Erro ao salvar atribuições.", "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


@bp.route("/bot/rascunhos/configuracoes", methods=["POST"])
@_login_required
@_super_admin_required
def bot_rascunhos_configuracoes_salvar():
    """Salva a política de retenção dos rascunhos de reservas do bot.

    Returns:
        Redirect para o painel de Bot Intelligence com flash de resultado.
    """
    enabled = request.form.get("cleanup_enabled") == "on"
    keep_payment_pending = request.form.get("keep_payment_pending") == "on"
    try:
        ttl_hours = max(1, min(int(request.form.get("ttl_hours") or 24), 720))
        reservation_ttl_hours = max(1, min(int(request.form.get("reservation_ttl_hours") or 48), 720))
    except (TypeError, ValueError):
        flash("Informe prazos de limpeza válidos.", "erro")
        return redirect(url_for("configuracoes.bot_index") + "#rascunhos")

    ator_id = _get_ator_id()
    ConfiguracaoService.set(CHAVE_BOT_DRAFT_CLEANUP_ENABLED, enabled, ator_id=ator_id)
    ConfiguracaoService.set(CHAVE_BOT_DRAFT_TTL_HOURS, ttl_hours, ator_id=ator_id)
    ConfiguracaoService.set(
        CHAVE_BOT_DRAFT_RESERVATION_TTL_HOURS,
        reservation_ttl_hours,
        ator_id=ator_id,
    )
    ConfiguracaoService.set(
        CHAVE_BOT_DRAFT_KEEP_PAYMENT_PENDING,
        keep_payment_pending,
        ator_id=ator_id,
    )
    flash("Configurações de rascunhos salvas.", "sucesso")
    return redirect(url_for("configuracoes.bot_index") + "#rascunhos")


@bp.route("/bot/rascunhos/limpeza", methods=["POST"])
@_login_required
@_super_admin_required
def bot_rascunhos_limpeza():
    """Simula ou executa a limpeza de rascunhos antigos do bot.

    Returns:
        JSON com o relatório da limpeza.
    """
    from app.services.bot_conversation_state_service import BotConversationStateService

    dry_run = request.form.get("dry_run", "true") != "false"
    ttl_hours = int(ConfiguracaoService.get(CHAVE_BOT_DRAFT_TTL_HOURS, 24) or 24)
    reservation_ttl_hours = int(
        ConfiguracaoService.get(CHAVE_BOT_DRAFT_RESERVATION_TTL_HOURS, 48) or 48
    )
    keep_payment_pending = bool(
        ConfiguracaoService.get(CHAVE_BOT_DRAFT_KEEP_PAYMENT_PENDING, True)
    )
    report = BotConversationStateService.cleanup_stale_drafts(
        ttl_hours=ttl_hours,
        reservation_ttl_hours=reservation_ttl_hours,
        keep_payment_pending=keep_payment_pending,
        dry_run=dry_run,
        ator_id=_get_ator_id(),
    )
    if not dry_run:
        from datetime import datetime, timezone

        ConfiguracaoService.set(
            CHAVE_BOT_DRAFT_LAST_CLEANUP_AT,
            datetime.now(timezone.utc).isoformat(),
            ator_id=_get_ator_id(),
        )
    return jsonify({"success": True, "report": report})


@bp.route("/bot/rascunhos/limpar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_rascunhos_limpar():
    """Limpa um ou mais rascunhos selecionados pelo painel administrativo.

    Returns:
        Redirect para o painel de Bot Intelligence com flash de resultado.
    """
    from app.services.bot_conversation_state_service import BotConversationStateService

    provider = request.form.get("provider") or "chatwoot"
    conversation_ids = request.form.getlist("conversation_ids")
    single = (request.form.get("conversation_id") or "").strip()
    if single:
        conversation_ids.append(single)
    conversation_ids = [cid.strip() for cid in conversation_ids if cid and cid.strip()]
    if not conversation_ids:
        flash("Selecione ao menos um rascunho para limpar.", "aviso")
        return redirect(url_for("configuracoes.bot_index") + "#rascunhos")

    cleared = 0
    for conversation_id in dict.fromkeys(conversation_ids):
        try:
            BotConversationStateService.clear_draft_admin(
                conversation_id,
                provider,
                ator_id=_get_ator_id(),
                reason="admin_clear",
            )
            cleared += 1
        except ValueError:
            continue

    flash(f"{cleared} rascunho(s) limpo(s).", "sucesso" if cleared else "aviso")
    return redirect(url_for("configuracoes.bot_index") + "#rascunhos")


@bp.route("/bot/rascunhos/verificar-pagamentos", methods=["POST"])
@_login_required
@_super_admin_required
def bot_rascunhos_verificar_pagamentos():
    """Verifica quais rascunhos em 'aguardando pagamento' já foram pagos e os marca como concluídos.

    Estratégia por caso:

    1. Versão apontada já está PAID/COMPLETED ou tem status customizado (EM_USO, etc.)
       → marcar_concluido() direto (funciona via group_id como fallback).

    2. Versão apontada é ARCHIVED_VERSION (admin editou depois do bot criar):
       - Busca a versão mais recente do grupo via group_id.
       - Se versão mais recente indica pagamento (não-PENDING/CANCELED/ARCHIVED/PARTIALLY_PAID)
         → marcar_concluido() com ID da versão mais recente.
       - Se alguma versão do grupo tem payment_id → tenta processar_webhook() do MP.

    3. Versão ainda PENDING/PARTIALLY_PAID com payment_id → processar_webhook() do MP.

    4. Sem payment_id em nenhuma versão → registra para acompanhamento manual.

    Returns:
        JSON com contadores: verificadas, concluidas, erros e lista de detalhes.
    """
    from app.services.bot_conversation_state_service import BotConversationStateService
    report = BotConversationStateService.verify_pending_payments()
    return jsonify({"success": True, **report})


@bp.route("/bot/toggle-ativo", methods=["POST"])
@_login_required
@_super_admin_required
def bot_toggle_ativo():
    """Liga ou desliga o bot de IA do local selecionado.

    Inverte o estado atual de ``bot.ativo`` e retorna JSON para que o
    frontend atualize o botão sem recarregar a página.

    Returns:
        JSON com o novo estado: {"ativo": bool}.
    """
    from app.services.bot_venue_config_service import BotVenueConfigService

    payload = request.get_json(silent=True) or {}
    source_id = payload.get("source_id")
    if isinstance(source_id, bool) or not isinstance(source_id, int):
        return jsonify({"erro": "source_id inválido."}), 400
    config = BotVenueConfigService.obter_ou_criar(source_id)
    estado_atual = config.is_active
    novo_estado = not estado_atual
    BotVenueConfigService.atualizar(
        source_id,
        is_active=novo_estado,
        ator_id=_get_ator_id(),
    )
    return jsonify({"ativo": novo_estado, "source_id": source_id})


@bp.route("/bot/criar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_criar():
    """Cria uma nova categoria de contexto de bot.

    Form fields:
        category (str): Slug da nova categoria (letras minúsculas, dígitos, hífen, underscore).

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_service import BotContextService

    category = (request.form.get("category") or "").strip().lower()
    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)
    try:
        BotContextService.criar(
            category=category,
            source_id=source_id,
            ator_id=_get_ator_id(),
        )
        flash(f"Categoria '{category}' criada com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


@bp.route("/bot/<categoria>/editar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_editar(categoria: str):
    """Salva as regras de negócio de uma categoria existente.

    Args:
        categoria: Slug da categoria a atualizar.

    Form fields:
        business_rules_text (str): Texto livre com regras de negócio.
        source_id (int): Local proprietário da categoria.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_service import BotContextService

    business_rules_text = request.form.get("business_rules_text") or None
    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)

    try:
        BotContextService.upsert(
            category=categoria,
            business_rules_text=business_rules_text,
            source_id=source_id,
            ator_id=_get_ator_id(),
        )
        flash(f"Categoria '{categoria}' salva com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


@bp.route("/bot/identidade/salvar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_identidade_salvar():
    """Salva a identidade do bot no nível do local (BotVenueConfig).

    Esses campos são globais por venue — afetam todas as categorias do local.

    Form fields:
        source_id (int): Local proprietário.
        bot_name (str): Nome do bot.
        bot_tone (str): Tom de comunicação.
        bot_language (str): Código de idioma (ex: pt-BR).
        bot_persona (str): Descrição da persona.
        bot_style_guide (str): Guia de estilo.
        bot_system_instructions (str): Instruções de sistema.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    import json as _json
    from app.services.bot_venue_config_service import BotVenueConfigService

    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)

    raw_identity = {
        "name": (request.form.get("bot_name") or "").strip(),
        "tone": (request.form.get("bot_tone") or "").strip(),
        "language": (request.form.get("bot_language") or "pt-BR").strip(),
        "persona": (request.form.get("bot_persona") or "").strip(),
        "style_guide": (request.form.get("bot_style_guide") or "").strip(),
        "system_instructions": (request.form.get("bot_system_instructions") or "").strip(),
    }
    identity = {k: v for k, v in raw_identity.items() if v}
    identity_json = _json.dumps(identity, ensure_ascii=False) if identity else None

    try:
        BotVenueConfigService.atualizar(
            source_id,
            identity_json=identity_json,
            ator_id=_get_ator_id(),
        )
        flash("Identidade salva com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


@bp.route("/bot/status", methods=["GET"])
@_login_required
@_super_admin_required
def bot_status():
    """Retorna o estado atual da integração bot: reachability do n8n e categorias no Redis.

    Chamado via AJAX pelo painel de Bot Intelligence para popular a barra de status.

    Returns:
        200 JSON — {n8n_ok (bool), n8n_url (str), categories (list[str]), webhook_configured (bool)}.
    """
    import os
    from app.services.bot_context_service import BotContextService

    webhook_url = os.environ.get("N8N_SYNC_WEBHOOK", "")
    n8n_ok = False

    if webhook_url:
        try:
            import requests as _req
            # Deriva URL base do n8n a partir do webhook (remove path)
            from urllib.parse import urlparse
            parsed = urlparse(webhook_url)
            health_url = f"{parsed.scheme}://{parsed.netloc}/healthz"
            resp = _req.get(health_url, timeout=3)
            n8n_ok = resp.status_code < 400
        except Exception:
            n8n_ok = False

    try:
        source_id_raw = request.args.get("source_id", "")
        source_id = int(source_id_raw) if source_id_raw.isdigit() else None
        categories = BotContextService.listar_slugs(source_id=source_id)
    except Exception:
        categories = []

    return jsonify({
        "webhook_configured": bool(webhook_url),
        "n8n_ok": n8n_ok,
        "n8n_url": webhook_url,
        "categories": categories,
    }), 200


@bp.route("/bot/sincronizar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_sincronizar():
    """Aciona sincronização manual de todos os dados bot para o n8n.

    Agrega contextos, slugs e locations e envia um payload bulk para
    o webhook configurado em N8N_SYNC_WEBHOOK.
    Retorna JSON para consumo via fetch() pelo botão da UI.

    Returns:
        200 JSON — {success, message, totals} em caso de êxito.
        503 JSON — N8N_SYNC_WEBHOOK não configurado.
        502 JSON — Webhook n8n não respondeu com sucesso.
        500 JSON — Erro interno ao agregar dados.
    """
    import os
    from app.extensions import db
    from app.models.bot_intelligence import BotIntelligence
    from app.models.reservas import ReservaCategory, ReservaItem, ReservaSource
    from app.services.n8n_sync import (
        ping_bulk,
        serialize_context,
        serialize_location,
        serialize_slug,
    )

    if not os.environ.get("N8N_SYNC_WEBHOOK"):
        return jsonify({
            "success": False,
            "message": "N8N_SYNC_WEBHOOK não configurado no servidor.",
        }), 503

    try:
        contexts = [
            serialize_context(r)
            for r in db.session.query(BotIntelligence).order_by(BotIntelligence.category).all()
        ]
        locations = [
            serialize_location(s)
            for s in (
                db.session.query(ReservaSource)
                .filter(ReservaSource.deleted_at.is_(None), ReservaSource.is_active.is_(True))
                .order_by(ReservaSource.display_name)
                .all()
            )
        ]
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
        return jsonify({
            "success": False,
            "message": "Erro interno ao agregar dados.",
        }), 500

    valid_cats = sorted({c["category"] for c in contexts if c.get("category")})
    success = ping_bulk(contexts, slugs, locations, valid_categories=valid_cats)
    if not success:
        return jsonify({
            "success": False,
            "message": "Webhook n8n não respondeu. Verifique N8N_SYNC_WEBHOOK e os logs.",
        }), 502

    return jsonify({
        "success": True,
        "message": f"Sincronizado: {len(contexts)} contextos · {len(slugs)} slugs · {len(locations)} locations.",
        "totals": {"contexts": len(contexts), "slugs": len(slugs), "locations": len(locations)},
    }), 200


@bp.route("/bot/<categoria>/deletar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_deletar(categoria: str):
    """Remove permanentemente uma categoria de contexto de bot.

    Args:
        categoria: Slug da categoria a remover.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_service import BotContextService

    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)
    try:
        BotContextService.deletar(
            category=categoria,
            source_id=source_id,
            ator_id=_get_ator_id(),
        )
        flash(f"Categoria '{categoria}' removida.", "aviso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id))


# ---------------------------------------------------------------------------
# Bot Catálogo de Contextos — CRUD do catálogo multilabel
# ---------------------------------------------------------------------------

@bp.route("/bot/catalogo/criar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_catalogo_criar():
    """Cria um novo tópico no catálogo de contextos (versão 1).

    Form fields:
        source_id (int): ID do ReservaSource proprietário.
        slug (str): Identificador legível único.
        title (str): Nome de exibição.
        selector_summary (str): Resumo para o seletor multilabel.
        content (str): Conteúdo completo injetado no prompt.
        topics (str): Tópicos cobertos, separados por vírgula.
        negative_topics (str): Tópicos que não pertencem, separados por vírgula.
        sample_questions (str): Exemplos de perguntas, separados por vírgula.
        applies_to (str): Modalidades aplicáveis, separadas por vírgula.
        dependencies (str): Slugs dependentes, separados por vírgula.
        conflicts (str): Slugs incompatíveis, separados por vírgula.
        priority (str): critical | operational | informational.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService

    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)

    try:
        topic = BotContextCatalogService.criar(
            source_id=source_id,
            slug=request.form.get("slug", ""),
            title=request.form.get("title", ""),
            selector_summary=request.form.get("selector_summary", ""),
            content=request.form.get("content", ""),
            topics=request.form.get("topics", ""),
            negative_topics=request.form.get("negative_topics", ""),
            sample_questions=request.form.get("sample_questions", ""),
            applies_to=request.form.get("applies_to", ""),
            dependencies=request.form.get("dependencies", ""),
            conflicts=request.form.get("conflicts", ""),
            priority=request.form.get("priority", "informational"),
            ator_id=_get_ator_id(),
        )
        flash(f"Contexto '{topic.slug}' criado com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id) + "#catalogo")


@bp.route("/bot/catalogo/<int:topic_id>/nova-versao", methods=["POST"])
@_login_required
@_super_admin_required
def bot_catalogo_nova_versao(topic_id: int):
    """Salva uma nova versão de um tópico do catálogo, desativando as anteriores.

    Args:
        topic_id: ID do BotContextTopic base.

    Form fields:
        source_id (int): ID do ReservaSource (para redirect).
        title, selector_summary, content, topics, negative_topics,
        sample_questions, applies_to, dependencies, conflicts, priority.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService

    source_id_raw = request.form.get("source_id", "")
    source_id = int(source_id_raw) if source_id_raw.isdigit() else None

    try:
        nova = BotContextCatalogService.nova_versao(
            topic_id=topic_id,
            title=request.form.get("title", ""),
            selector_summary=request.form.get("selector_summary", ""),
            content=request.form.get("content", ""),
            topics=request.form.get("topics", ""),
            negative_topics=request.form.get("negative_topics", ""),
            sample_questions=request.form.get("sample_questions", ""),
            applies_to=request.form.get("applies_to", ""),
            dependencies=request.form.get("dependencies", ""),
            conflicts=request.form.get("conflicts", ""),
            priority=request.form.get("priority", "informational"),
            ator_id=_get_ator_id(),
        )
        flash(f"Nova versão v{nova.version} de '{nova.slug}' salva.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    base = url_for("configuracoes.bot_index", source_id=source_id) if source_id else url_for("configuracoes.bot_index")
    return redirect(base + "#catalogo")


@bp.route("/bot/catalogo/<int:topic_id>/arquivar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_catalogo_arquivar(topic_id: int):
    """Desativa (arquiva) um tópico do catálogo.

    Args:
        topic_id: ID do BotContextTopic a arquivar.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService

    source_id_raw = request.form.get("source_id", "")
    source_id = int(source_id_raw) if source_id_raw.isdigit() else None

    try:
        topic = BotContextCatalogService.arquivar(topic_id=topic_id, ator_id=_get_ator_id())
        flash(f"Contexto '{topic.slug}' v{topic.version} arquivado.", "aviso")
    except ValueError as exc:
        flash(str(exc), "erro")

    base = url_for("configuracoes.bot_index", source_id=source_id) if source_id else url_for("configuracoes.bot_index")
    return redirect(base + "#catalogo")


@bp.route("/bot/catalogo/<int:topic_id>/restaurar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_catalogo_restaurar(topic_id: int):
    """Reativa um tópico arquivado do catálogo.

    Args:
        topic_id: ID do BotContextTopic a restaurar.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_catalog_service import BotContextCatalogService

    source_id_raw = request.form.get("source_id", "")
    source_id = int(source_id_raw) if source_id_raw.isdigit() else None

    try:
        topic = BotContextCatalogService.restaurar(topic_id=topic_id, ator_id=_get_ator_id())
        flash(f"Contexto '{topic.slug}' v{topic.version} restaurado.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    base = url_for("configuracoes.bot_index", source_id=source_id) if source_id else url_for("configuracoes.bot_index")
    return redirect(base + "#catalogo")


# ---------------------------------------------------------------------------
# Assistente de autoria de contexto (1.4) — a IA propõe, o humano publica
# POST /admin/configuracoes/bot/assistente/gerar    (JSON, AJAX)
# POST /admin/configuracoes/bot/assistente/publicar (form)
# ---------------------------------------------------------------------------

@bp.route("/bot/assistente/gerar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_assistente_gerar():
    """Gera um rascunho estruturado de contexto a partir de texto livre.

    Nada é persistido: o rascunho volta para o operador revisar na tela.

    JSON body:
        source_id (int): ID do ReservaSource proprietário.
        texto (str): Regra escrita em linguagem natural.

    Returns:
        JSON {ok, rascunho, avisos} em caso de sucesso; {ok: false, erro}
        com 400 (entrada inválida) ou 503 (IA desligada/indisponível).
    """
    from app.services.bot_context_author_service import BotContextAuthorService
    from app.services.llm_service import LLMDesabilitadoError, LLMIndisponivelError

    dados = request.get_json(silent=True) or {}
    source_id = dados.get("source_id")
    if not isinstance(source_id, int):
        return jsonify({"ok": False, "erro": "Local inválido."}), 400

    try:
        rascunho = BotContextAuthorService.gerar_rascunho(
            dados.get("texto", ""),
            source_id=source_id,
            ator_id=_get_ator_id(),
        )
        avisos = BotContextAuthorService.analisar_rascunho(rascunho, source_id=source_id)
    except ValueError as exc:
        return jsonify({"ok": False, "erro": str(exc)}), 400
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

    return jsonify({"ok": True, "rascunho": rascunho, "avisos": avisos})


@bp.route("/bot/assistente/publicar", methods=["POST"])
@_login_required
@_super_admin_required
def bot_assistente_publicar():
    """Publica no catálogo o rascunho já revisado e aprovado pelo operador.

    Slug novo cria um contexto (v1); slug existente cria uma nova versão.

    Form fields:
        source_id (int): ID do ReservaSource proprietário.
        slug, title, selector_summary, content (str): campos obrigatórios.
        topics, negative_topics, sample_questions, applies_to,
        dependencies, conflicts (str): listas separadas por vírgula.
        priority (str): critical | operational | informational.

    Returns:
        Redirect para configuracoes.bot_index com mensagem de resultado.
    """
    from app.services.bot_context_author_service import BotContextAuthorService

    source_id_raw = request.form.get("source_id", "")
    if not source_id_raw.isdigit():
        flash("Local inválido.", "erro")
        return redirect(url_for("configuracoes.bot_index"))
    source_id = int(source_id_raw)

    rascunho = {
        campo: request.form.get(campo, "")
        for campo in (
            "slug", "title", "selector_summary", "content", "priority",
            "topics", "negative_topics", "sample_questions",
            "applies_to", "dependencies", "conflicts",
        )
    }

    try:
        topico = BotContextAuthorService.publicar(
            rascunho, source_id=source_id, ator_id=_get_ator_id()
        )
        flash(
            f"Contexto '{topico.slug}' v{topico.version} publicado a partir do assistente.",
            "sucesso",
        )
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.bot_index", source_id=source_id) + "#catalogo")


# ---------------------------------------------------------------------------
# Escalações — atualização de status pelo painel admin
# POST /admin/configuracoes/bot/escalacoes/<id>/status
# ---------------------------------------------------------------------------

@bp.route("/bot/escalacoes/<int:esc_id>/status", methods=["POST"])
@_login_required
@_super_admin_required
def bot_escalacao_status(esc_id: int):
    """Atualiza o status de uma escalação (pending → resolved / added_to_catalog)."""
    from app.models.bot_escalation_log import BotEscalationLog
    VALID = {"pending", "resolved", "added_to_catalog"}
    novo_status = request.form.get("status", "").strip()
    source_id   = request.form.get("source_id", "")

    if novo_status not in VALID:
        flash("Status inválido.", "erro")
    else:
        entry = BotEscalationLog.query.get_or_404(esc_id)
        entry.status = novo_status
        db.session.commit()
        flash("Status atualizado.", "sucesso")

    base = url_for("configuracoes.bot_index", source_id=source_id) if source_id.isdigit() else url_for("configuracoes.bot_index")
    return redirect(base + "#escalacoes")


# ---------------------------------------------------------------------------
# Informativos — Gerenciamento Centralizado de Informações
# GET  /admin/configuracoes/informativos                    → painel CRUD
# POST /admin/configuracoes/informativos/criar              → cria informativo
# POST /admin/configuracoes/informativos/<id>/editar        → atualiza informativo
# POST /admin/configuracoes/informativos/<id>/deletar       → remove informativo
# ---------------------------------------------------------------------------

@bp.route("/informativos", methods=["GET"])
@_login_required
@_super_admin_required
def informativos_index():
    """Exibe o painel de gerenciamento de Informativos.

    Lista todos os snippets de informação com seus flags de sincronização
    (WordPress e Bot).  Oferece interface CRUD completa.

    Returns:
        Renderização de admin/configuracoes/informativos_index.html com a
        lista de todos os Informativos ordenados por título.
    """
    from app.services.informativo_service import InformativoService

    registros = InformativoService.listar_todos()
    return render_template(
        "admin/configuracoes/informativos_index.html",
        registros=registros,
    )


@bp.route("/informativos/criar", methods=["POST"])
@_login_required
@_super_admin_required
def informativos_criar():
    """Cria um novo Informativo a partir do formulário.

    Form fields:
        title (str): Título do snippet.
        slug (str): Slug único (letras minúsculas, dígitos, hífen, underscore).
        content (str): Corpo do conteúdo em texto livre / HTML.
        sync_wordpress (str): Presente se o checkbox estiver marcado.
        sync_bot (str): Presente se o checkbox estiver marcado.

    Returns:
        Redirect para configuracoes.informativos_index com mensagem de resultado.
    """
    from app.services.informativo_service import InformativoService

    title = (request.form.get("title") or "").strip()
    slug = (request.form.get("slug") or "").strip().lower()
    content = request.form.get("content") or None
    sync_wordpress = "sync_wordpress" in request.form
    sync_bot = "sync_bot" in request.form

    try:
        InformativoService.criar(
            title=title,
            slug=slug,
            content=content,
            sync_wordpress=sync_wordpress,
            sync_bot=sync_bot,
            ator_id=_get_ator_id(),
        )
        flash(f"Informativo '{title}' criado com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.informativos_index"))


@bp.route("/informativos/<int:informativo_id>/editar", methods=["POST"])
@_login_required
@_super_admin_required
def informativos_editar(informativo_id: int):
    """Atualiza um Informativo existente a partir do formulário.

    Args:
        informativo_id: Chave primária do Informativo a atualizar.

    Form fields:
        title (str): Novo título.
        content (str): Novo conteúdo.
        sync_wordpress (str): Presente se o checkbox estiver marcado.
        sync_bot (str): Presente se o checkbox estiver marcado.

    Returns:
        Redirect para configuracoes.informativos_index com mensagem de resultado.
    """
    from app.services.informativo_service import InformativoService

    title = (request.form.get("title") or "").strip()
    content = request.form.get("content") or None
    sync_wordpress = "sync_wordpress" in request.form
    sync_bot = "sync_bot" in request.form

    try:
        InformativoService.atualizar(
            informativo_id=informativo_id,
            title=title,
            content=content,
            sync_wordpress=sync_wordpress,
            sync_bot=sync_bot,
            ator_id=_get_ator_id(),
        )
        flash(f"Informativo salvo com sucesso.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.informativos_index"))


@bp.route("/informativos/<int:informativo_id>/deletar", methods=["POST"])
@_login_required
@_super_admin_required
def informativos_deletar(informativo_id: int):
    """Remove permanentemente um Informativo.

    Args:
        informativo_id: Chave primária do Informativo a remover.

    Returns:
        Redirect para configuracoes.informativos_index com mensagem de resultado.
    """
    from app.services.informativo_service import InformativoService

    try:
        InformativoService.deletar(informativo_id=informativo_id, ator_id=_get_ator_id())
        flash("Informativo removido.", "aviso")
    except ValueError as exc:
        flash(str(exc), "erro")

    return redirect(url_for("configuracoes.informativos_index"))
