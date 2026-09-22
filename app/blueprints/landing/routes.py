# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Landing CMS — telas de edição de conteúdo do site público.

Rotas
-----
GET  /admin/site/                       → lista de páginas
GET  /admin/site/<id>                   → blocos da página
GET  /admin/site/<id>/bloco/<i>         → formulário de um bloco
POST /admin/site/<id>/bloco/<i>         → grava o bloco
POST /admin/site/<id>/bloco/<i>/remover → remove o bloco
POST /admin/site/<id>/bloco/<i>/mover   → sobe ou desce o bloco
POST /admin/site/<id>/bloco/novo        → cria bloco do tipo escolhido
POST /admin/site/<id>/seo               → título, descrição, menu, indexação
POST /admin/site/<id>/publicar          → publica ou volta para rascunho

As telas endereçam a página pelo id, não pelo slug: o slug da home é a string
vazia, que produziria `/admin/site//bloco/0`. O serviço continua trabalhando
por slug, que é a chave que a API pública e o Next.js usam.

Controle de acesso
------------------
landing.view    → ver as telas
landing.edit    → gravar qualquer alteração de conteúdo
landing.publish → colocar no ar / tirar do ar

`edit` e `publish` são separadas porque errar um texto no rascunho é
reversível sem consequência, e publicá-lo alcança o cliente na hora.

Nenhuma rota aqui chama o Next.js. A revalidação sai do trigger
``trg_landing_pages_revalidate``, na mesma transação do UPDATE — ver
Landing_plan.md §3.2. Disparar o webhook daqui tornaria commit e POST não
atômicos: um erro de rede depois do commit deixaria o site servindo conteúdo
velho para sempre.
"""

from __future__ import annotations

import functools

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.core.landing_catalog import (
    FAIXAS_DIA,
    ICONES,
    ajuda_bloco,
    label_bloco,
    label_prop,
    widget_prop,
)
from app.core.landing_catalog import AJUDA_PROP
from app.core.permissions import has_permission
from app.extensions import db
from app.models.funcionario import Funcionario
from app.services.landing_page_service import (
    BlockValidationError,
    LandingPageService,
)

bp = Blueprint("landing", __name__)


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def _ator() -> Funcionario:
    """Carrega o Funcionario da sessão ou aborta com 401.

    Returns:
        Funcionario ativo correspondente à sessão atual.

    Raises:
        HTTP 401: Se não houver sessão ou o funcionário estiver inativo.
    """
    fid = session.get("funcionario_id")
    if not fid:
        abort(401)
    f = db.session.get(Funcionario, fid)
    if not f or not f.ativo:
        session.clear()
        abort(401)
    return f


def _exige(acao: str):
    """Decorator que exige uma permissão do grupo ``landing``.

    Args:
        acao: Ação exigida (``view``, ``edit`` ou ``publish``).

    Returns:
        Decorator que aborta com 403 quando a permissão falta.
    """
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("funcionario_id"):
                return redirect(url_for("portal.login"))
            ator = _ator()
            if not has_permission(ator.id, "landing", acao):
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return deco


# ---------------------------------------------------------------------------
# Montagem do formulário a partir do schema
# ---------------------------------------------------------------------------

def _campos_do_bloco(tipo: str) -> dict:
    """Descreve os controles de formulário de um tipo de bloco.

    O formulário é derivado de ``BLOCK_SCHEMAS``, não escrito à mão, para que um
    bloco novo ganhe tela junto com o contrato em vez de depender de alguém
    lembrar de criá-la.

    Args:
        tipo: Slug do bloco.

    Returns:
        Dicionário com ``simples`` (props diretas), ``lista`` (declaração da
        prop de lista, se houver) e ``rich`` (props de texto multilinha).
    """
    schema = LandingPageService.BLOCK_SCHEMAS[tipo]
    item_schema = schema.get("items")
    campo_lista = item_schema.get("field") if item_schema else None
    rich = set(schema.get("rich", []))

    def descreve(prop, tipo_py, obrigatorio):
        return {
            "nome": prop,
            "label": label_prop(prop),
            "widget": "linhas" if prop in rich else widget_prop(prop, tipo_py),
            "obrigatorio": obrigatorio,
            "ajuda": AJUDA_PROP.get(prop, ""),
        }

    simples = [
        descreve(p, t, True)
        for p, t in schema.get("req", {}).items()
        if p != campo_lista
    ] + [
        descreve(p, t, False)
        for p, t in schema.get("opt", {}).items()
        if p != campo_lista
    ]

    lista = None
    if item_schema:
        lista = {
            "campo": campo_lista,
            "label": label_prop(campo_lista),
            "max": item_schema.get("max"),
            "colunas": [
                descreve(p, t, True) for p, t in item_schema.get("req", {}).items()
            ] + [
                descreve(p, t, False) for p, t in item_schema.get("opt", {}).items()
            ],
        }

    return {"simples": simples, "lista": lista}


def _itens_do_catalogo() -> list[dict]:
    """Itens do Reservas que podem ser referenciados numa tabela de valores.

    Só itens com ``internal_slug`` aparecem: sem slug não há referência estável
    para o bloco guardar.

    Returns:
        Lista de dicionários com ``slug`` e ``nome``, ordenada por nome.
    """
    from app.models.reservas import ReservaItem

    itens = (
        db.session.query(ReservaItem)
        .filter(
            ReservaItem.deleted_at.is_(None),
            ReservaItem.internal_slug.isnot(None),
        )
        .order_by(ReservaItem.name)
        .all()
    )
    return [{"slug": i.internal_slug, "nome": i.name} for i in itens]


def _pagina(page_id: int):
    """Carrega uma página pelo id, ou aborta com 404.

    Args:
        page_id: ID da LandingPage.

    Returns:
        A LandingPage não deletada correspondente.

    Raises:
        HTTP 404: Se não existir ou estiver deletada.
    """
    from app.models.landing import LandingPage

    page = db.session.get(LandingPage, page_id)
    if page is None or page.deleted_at is not None:
        abort(404)
    return page


# ---------------------------------------------------------------------------
# Telas
# ---------------------------------------------------------------------------

@bp.route("/", methods=["GET"])
@_exige("view")
def index():
    """Lista as páginas do site, publicadas e em rascunho.

    Returns:
        Template com as páginas ordenadas pela posição no menu.
    """
    return render_template(
        "admin/landing/index.html",
        paginas=LandingPageService.listar_para_admin(),
    )


@bp.route("/<int:page_id>", methods=["GET"])
@_exige("view")
def editar(page_id: int):
    """Mostra os blocos de uma página, na ordem em que aparecem no site.

    Args:
        page_id: ID da página.

    Returns:
        Template com a lista de blocos e o formulário de SEO.
    """
    page = _pagina(page_id)

    blocos = (page.content_jsonb or {}).get("blocks", [])
    return render_template(
        "admin/landing/editar.html",
        page=page,
        blocos=[
            {
                "indice": i,
                "tipo": b.get("type"),
                "label": label_bloco(b.get("type", "")),
                "resumo": _resumo(b),
            }
            for i, b in enumerate(blocos)
        ],
        tipos_disponiveis=[
            {"slug": t, "label": label_bloco(t), "ajuda": ajuda_bloco(t)}
            for t in LandingPageService.BLOCK_SCHEMAS
        ],
        pode_editar=has_permission(_ator().id, "landing", "edit"),
        pode_publicar=has_permission(_ator().id, "landing", "publish"),
    )


def _resumo(bloco: dict) -> str:
    """Texto curto que identifica um bloco na listagem.

    Args:
        bloco: Dicionário do bloco, no formato ``{"type": …, "props": {…}}``.

    Returns:
        Título do bloco, ou a contagem de itens quando não houver título.
    """
    props = bloco.get("props") or {}
    if props.get("title"):
        return props["title"]
    for campo in ("items", "rows", "paragraphs"):
        if isinstance(props.get(campo), list):
            n = len(props[campo])
            return f"{n} {'item' if n == 1 else 'itens'}"
    return ""


@bp.route("/<int:page_id>/bloco/<int:indice>", methods=["GET"])
@_exige("view")
def bloco(page_id: int, indice: int):
    """Formulário de edição de um bloco.

    Args:
        page_id: ID da página.
        indice: Posição do bloco (0-based).

    Returns:
        Template com os campos derivados do schema do bloco.
    """
    page = _pagina(page_id)

    blocos = (page.content_jsonb or {}).get("blocks", [])
    if not 0 <= indice < len(blocos):
        abort(404)

    atual = blocos[indice]
    tipo = atual.get("type")
    if tipo not in LandingPageService.BLOCK_SCHEMAS:
        abort(404)

    return render_template(
        "admin/landing/bloco.html",
        page=page,
        indice=indice,
        tipo=tipo,
        label=label_bloco(tipo),
        ajuda=ajuda_bloco(tipo),
        campos=_campos_do_bloco(tipo),
        valores=atual.get("props") or {},
        faixas_dia=FAIXAS_DIA,
        icones=ICONES,
        itens_catalogo=_itens_do_catalogo(),
        pode_editar=has_permission(_ator().id, "landing", "edit"),
    )


# ---------------------------------------------------------------------------
# Escritas
# ---------------------------------------------------------------------------

@bp.route("/<int:page_id>/bloco/<int:indice>", methods=["POST"])
@_exige("edit")
def salvar_bloco(page_id: int, indice: int):
    """Grava as alterações de um bloco.

    Campos do formulário:
        tipo: Tipo do bloco (confere com o que está gravado).
        versao: ``content_version`` carregado pela tela — travamento otimista.
        demais: props do bloco, listas achatadas como ``<prop>__<i>__<campo>``.

    Args:
        page_id: ID da página.
        indice: Posição do bloco (0-based).

    Returns:
        Redirect para a lista de blocos, ou o formulário com o erro.
    """
    page = _pagina(page_id)
    ator = _ator()
    tipo = request.form.get("tipo", "")
    versao = request.form.get("versao", type=int)

    try:
        montado = LandingPageService.bloco_de_formulario(tipo, request.form.to_dict())
        LandingPageService.salvar_bloco(
            page.slug, indice, montado, versao_esperada=versao, ator_id=ator.id
        )
    except BlockValidationError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("landing.bloco", page_id=page_id, indice=indice))

    flash("Bloco salvo. Publique a página para o site sair atualizado.", "sucesso")
    return redirect(url_for("landing.editar", page_id=page_id))


@bp.route("/<int:page_id>/bloco/novo", methods=["POST"])
@_exige("edit")
def novo_bloco(page_id: int):
    """Cria um bloco do tipo escolhido, no fim da página.

    Campos do formulário:
        tipo: Tipo de bloco a criar.
        versao: ``content_version`` carregado pela tela.

    Args:
        page_id: ID da página.

    Returns:
        Redirect direto para o formulário do bloco recém-criado.
    """
    page = _pagina(page_id)
    ator = _ator()
    try:
        _, indice = LandingPageService.adicionar_bloco(
            page.slug,
            request.form.get("tipo", ""),
            versao_esperada=request.form.get("versao", type=int),
            ator_id=ator.id,
        )
    except BlockValidationError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("landing.editar", page_id=page_id))

    return redirect(url_for("landing.bloco", page_id=page_id, indice=indice))


@bp.route("/<int:page_id>/bloco/<int:indice>/remover", methods=["POST"])
@_exige("edit")
def remover_bloco(page_id: int, indice: int):
    """Remove um bloco da página.

    Args:
        page_id: ID da página.
        indice: Posição do bloco (0-based).

    Returns:
        Redirect para a lista de blocos.
    """
    page = _pagina(page_id)
    ator = _ator()
    try:
        LandingPageService.remover_bloco(
            page.slug,
            indice,
            versao_esperada=request.form.get("versao", type=int),
            ator_id=ator.id,
        )
        flash("Bloco removido.", "sucesso")
    except BlockValidationError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("landing.editar", page_id=page_id))


@bp.route("/<int:page_id>/bloco/<int:indice>/mover", methods=["POST"])
@_exige("edit")
def mover_bloco(page_id: int, indice: int):
    """Sobe ou desce um bloco uma posição.

    Campos do formulário:
        direcao: ``-1`` para subir, ``1`` para descer.
        versao: ``content_version`` carregado pela tela.

    Args:
        page_id: ID da página.
        indice: Posição atual do bloco (0-based).

    Returns:
        Redirect para a lista de blocos.
    """
    page = _pagina(page_id)
    ator = _ator()
    direcao = -1 if request.form.get("direcao") == "-1" else 1
    try:
        LandingPageService.mover_bloco(
            page.slug,
            indice,
            direcao,
            versao_esperada=request.form.get("versao", type=int),
            ator_id=ator.id,
        )
    except BlockValidationError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("landing.editar", page_id=page_id))


@bp.route("/<int:page_id>/seo", methods=["POST"])
@_exige("edit")
def salvar_seo(page_id: int):
    """Grava título, descrição, posição no menu e indexação.

    Campos do formulário:
        seo_title, meta_description, canonical_url, og_image_url: campos de SEO.
        nav_label: rótulo no menu; vazio esconde a página do menu.
        nav_order: posição no menu.
        noindex: presente = pedir aos buscadores para não indexar.

    Args:
        page_id: ID da página.

    Returns:
        Redirect para a lista de blocos.
    """
    ator = _ator()
    page = _pagina(page_id)

    seo = {
        campo: (request.form.get(campo, "").strip() or None)
        for campo in ("seo_title", "meta_description", "canonical_url", "og_image_url")
    }
    seo["noindex"] = "noindex" in request.form

    try:
        LandingPageService.salvar_conteudo(
            page.slug,
            page.content_jsonb,
            seo=seo,
            nav={
                "nav_label": request.form.get("nav_label", "").strip() or None,
                "nav_order": request.form.get("nav_order", type=int) or 0,
            },
            ator_id=ator.id,
        )
        flash("Informações da página salvas.", "sucesso")
    except BlockValidationError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("landing.editar", page_id=page_id))


@bp.route("/<int:page_id>/publicar", methods=["POST"])
@_exige("publish")
def publicar(page_id: int):
    """Publica a página ou devolve para rascunho.

    Campos do formulário:
        acao: ``publicar`` ou ``despublicar``.

    Args:
        page_id: ID da página.

    Returns:
        Redirect para a lista de blocos.
    """
    ator = _ator()
    page = _pagina(page_id)

    publicar_flag = request.form.get("acao") == "publicar"
    try:
        LandingPageService.salvar_conteudo(
            page.slug, page.content_jsonb, publicar=publicar_flag, ator_id=ator.id
        )
    except BlockValidationError as exc:
        # Um rascunho pode ter sido salvo com um bloco provisório. Publicar é
        # quando isso alcança o cliente, então a validação nega aqui.
        flash(f"Não foi possível publicar: {exc}", "erro")
        return redirect(url_for("landing.editar", page_id=page_id))

    flash(
        "Página publicada. O site atualiza em alguns segundos."
        if publicar_flag
        else "Página voltou para rascunho e saiu do ar.",
        "sucesso",
    )
    return redirect(url_for("landing.editar", page_id=page_id))
