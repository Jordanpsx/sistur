# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Blueprint de Tarefas — quadro kanban + CRUD (planning 2.10).

Prefixo: /tarefas
Permissões: tarefas.[view|create|edit|atribuir|concluir|delete]
"""

from __future__ import annotations

import functools
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app.blueprints.portal.routes import login_required
from app.core.models import Area
from app.core.permissions import has_permission, require_permission
from app.extensions import db
from app.models.funcionario import Funcionario
from app.models.tarefa import (
    ORDEM_NIVEL_TAREFA,
    NivelTarefa,
    PrioridadeTarefa,
    StatusTarefa,
    Tarefa,
    TarefaChecklistItem,
    TarefaComentario,
    TarefaMolde,
)
from app.services.organizacao_service import OrganizacaoService
from app.services.tarefa_molde_service import TarefaMoldeService
from app.services.tarefa_service import TarefaService

bp = Blueprint("tarefas", __name__)


def _super_admin_required(fn):
    """Aborta com 403 se o funcionário não for super_admin.

    Restringe a atribuição da árvore de supervisão (2.13c, D26) — fica de
    propósito fora do RBAC granular de `tarefas.*`, para não virar mais uma
    permissão que precisa ser gerida em Roles.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        fid = session.get("funcionario_id")
        if not fid:
            return redirect(url_for("portal.login"))
        ator = db.session.get(Funcionario, fid)
        if not ator or not ator.role or not ator.role.is_super_admin:
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def _get_ator_id() -> int:
    return session["funcionario_id"]


def _visor_id() -> int | None:
    """Escopo de visibilidade (2.10a): None = enxerga tudo (`tarefas.view_all`);
    senão o próprio id, que restringe o quadro às equipes/tarefas do usuário."""
    fid = session["funcionario_id"]
    return None if has_permission(fid, "tarefas", "view_all") else fid


def _fora_do_escopo(tarefa_id: int) -> bool:
    """Guard de IDOR: True se o usuário não pode ver a tarefa.

    Compõe o escopo de equipe (2.10a) com o firewall de tarefas pessoais
    (2.13b/c) via `TarefaService.pode_ver` — ver docstring de lá para a regra
    completa, em especial por que `tarefas.view_all` não bypassa privacidade.
    """
    return not TarefaService.pode_ver(tarefa_id, _get_ator_id(), _visor_id())


def _sem_permissao_de_gerenciar(tarefa_id: int) -> bool:
    """Guard de mutação (2.13b, D25): True se não pode criar/editar/excluir.

    Mais estrito que `_fora_do_escopo` — quem está acima na árvore de
    supervisão VÊ uma tarefa pessoal alheia, mas só o dono pode mexer nela.
    Tarefa de equipe: sempre False aqui (RBAC de `tarefas.*` já cobre).
    """
    return not TarefaService.pode_gerenciar(tarefa_id, _get_ator_id())


def _redirect_quadro():
    """Volta ao quadro preservando os filtros ativos (querystring do referrer).

    Só confia no referrer quando ele aponta para o próprio quadro nesta
    aplicação; qualquer outro caso cai no quadro sem filtros.
    """
    from urllib.parse import urlparse

    partes = urlparse(request.referrer or "")
    if partes.path.startswith("/tarefas") and partes.netloc in ("", request.host):
        return redirect(partes.path + (f"?{partes.query}" if partes.query else ""))
    return redirect(url_for("tarefas.quadro"))


def _contexto_form() -> dict:
    """Listas de apoio dos formulários (áreas, equipes, funcionários ativos)."""
    return {
        "areas": db.session.query(Area).filter_by(is_active=True).order_by(Area.name).all(),
        "equipes": OrganizacaoService.listar_equipes(apenas_ativas=True),
        "funcionarios": (
            db.session.query(Funcionario)
            .filter_by(ativo=True)
            .order_by(Funcionario.nome)
            .all()
        ),
    }


def _referenciaveis(visor_id: int | None) -> list[dict]:
    """Alvos que o `#` do composer pode citar: tarefas e itens de checklist.

    Só entra o que o usuário já poderia ver (mesmo escopo do quadro, 2.10a) —
    o autocomplete não pode virar um índice de tarefas de outras equipes.
    `pessoal=False` de propósito (2.13b): mesmo quem tem `tarefas.view_all`
    (`visor_id=None`, sem filtro de equipe nenhum) não pode ter o picker
    sugerindo tarefas pessoais de terceiros — view_all é bypass de equipe,
    não de privacidade pessoal (D28/D29).

    Args:
        visor_id: Escopo de visibilidade; None enxerga tudo (exceto pessoais).

    Returns:
        Lista de dicts com `token` (o que é inserido no texto), `rotulo` e
        `extra` (contexto exibido em cinza na sugestão).
    """
    tarefas = TarefaService.listar(visor_id=visor_id, pessoal=False)
    alvos: list[dict] = []
    for t in tarefas:
        alvos.append({
            "token": f"#{t.id}",
            "rotulo": t.titulo,
            "extra": f"tarefa #{t.id}",
        })
        for item in t.checklist_itens:
            alvos.append({
                "token": f"#i{item.id}",
                "rotulo": item.descricao,
                "extra": f"item de '{t.titulo}'",
            })
    return alvos


def _parse_date(valor: str | None) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return None


@bp.route("/")
@login_required
@require_permission("tarefas", "view")
def quadro():
    """Quadro kanban: Não iniciada → Em andamento → Concluída.

    Query params:
        area_id (int):        Filtro por área.
        equipe_id (int):      Filtro por equipe.
        responsavel_id (int): Filtro por responsável.
        encerradas (str):     "1" inclui concluídas/canceladas na coluna final.
        periodo (str):        "DIA" | "SEMANA" | "MES" — recorte temporal (2.13a).
                              Vazio/inválido = sem recorte.
        ref (str):            Data ISO de referência do período. Padrão: hoje.
    """
    area_id = int(request.args["area_id"]) if request.args.get("area_id", "").isdigit() else None
    equipe_id = int(request.args["equipe_id"]) if request.args.get("equipe_id", "").isdigit() else None
    responsavel_id = int(request.args["responsavel_id"]) if request.args.get("responsavel_id", "").isdigit() else None

    # Recorte temporal (2.13a) — só aplica quando o usuário escolhe um período
    periodo = (request.args.get("periodo") or "").upper()
    if periodo not in ("DIA", "SEMANA", "MES"):
        periodo = ""
    ref = _parse_date(request.args.get("ref")) or date.today()
    janela_ini = janela_fim = None
    rotulo_periodo = ""
    if periodo:
        janela_ini, janela_fim, rotulo_periodo = TarefaService.janela_periodo(periodo, ref)

    visor = _visor_id()
    # pessoal=False: o quadro de equipe nunca mostra tarefas pessoais (2.13b)
    # — elas têm tela própria em /tarefas/minhas.
    ativas = TarefaService.listar(
        area_id=area_id, equipe_id=equipe_id, responsavel_id=responsavel_id,
        visor_id=visor, janela_inicio=janela_ini, janela_fim=janela_fim,
        pessoal=False,
    )
    concluidas = TarefaService.listar(
        status=StatusTarefa.CONCLUIDA,
        area_id=area_id, equipe_id=equipe_id, responsavel_id=responsavel_id,
        visor_id=visor, janela_inicio=janela_ini, janela_fim=janela_fim,
        pessoal=False,
    )

    colunas = {
        "ABERTA": [t for t in ativas if t.status == StatusTarefa.ABERTA],
        "EM_ANDAMENTO": [t for t in ativas if t.status == StatusTarefa.EM_ANDAMENTO],
        "CONCLUIDA": concluidas[:30],
    }

    contexto = _contexto_form()
    # Usuário escopado filtra apenas entre as próprias equipes
    if visor is not None:
        from app.models.organizacao import EquipeMembro
        minhas = {
            m.equipe_id for m in
            db.session.query(EquipeMembro.equipe_id).filter_by(funcionario_id=visor).all()
        }
        contexto["equipes"] = [eq for eq in contexto["equipes"] if eq.id in minhas]

    contexto["referenciaveis"] = _referenciaveis(visor)

    return render_template(
        "tarefas/quadro.html",
        colunas=colunas,
        area_id_filtro=area_id,
        equipe_id_filtro=equipe_id,
        responsavel_id_filtro=responsavel_id,
        periodo=periodo,
        ref=ref,
        rotulo_periodo=rotulo_periodo,
        ref_anterior=TarefaService.periodo_adjacente(periodo, ref, -1) if periodo else None,
        ref_proximo=TarefaService.periodo_adjacente(periodo, ref, +1) if periodo else None,
        hoje=date.today(),
        # Acerto de contas (2.14f): faixa não-bloqueante, não um modal — a
        # equipe abre o dia mesmo com pendências acumuladas.
        pendencias=TarefaService.pendencias_acerto_de_contas(visor, pessoal=False),
        **contexto,
    )


@bp.route("/minhas")
@login_required
@require_permission("tarefas", "view")
def minhas_tarefas():
    """Minhas Tarefas (2.13b): mesmo kanban do quadro, mas do campo pessoal.

    Reaproveita `tarefas/quadro.html` com `modo_pessoal=True` — mesmas
    colunas, mesmo arrastar-e-soltar, mesmo navegador de período (2.13a) e
    mesmo modal. Duplicar o quadro só para trocar a fonte dos dados levaria
    as duas telas a divergirem na primeira mudança de UI.

    Sempre restrito ao próprio ator — nunca ao bypass de `tarefas.view_all`,
    que é escopo de EQUIPE, não desta tela (D28/D29):

    1. **Pessoais** — no kanban, tarefas que o ator criou com `pessoal=True`.
    2. **Atribuídas a mim** — abaixo do kanban, tarefas de equipe onde o ator
       é responsável. Continuam regidas pelo RBAC normal (2.10a); aparecem
       aqui só para centralizar "o que é meu" num único lugar.

    Query params:
        periodo (str): "DIA" | "SEMANA" | "MES" — recorte temporal (2.13a).
        ref (str): Data ISO de referência do período. Padrão: hoje.
    """
    ator_id = _get_ator_id()

    periodo = (request.args.get("periodo") or "").upper()
    if periodo not in ("DIA", "SEMANA", "MES"):
        periodo = ""
    ref = _parse_date(request.args.get("ref")) or date.today()
    janela_ini = janela_fim = None
    rotulo_periodo = ""
    if periodo:
        janela_ini, janela_fim, rotulo_periodo = TarefaService.janela_periodo(periodo, ref)

    ativas = TarefaService.listar(
        visor_id=ator_id, pessoal=True,
        janela_inicio=janela_ini, janela_fim=janela_fim,
    )
    concluidas = TarefaService.listar(
        status=StatusTarefa.CONCLUIDA, visor_id=ator_id, pessoal=True,
        janela_inicio=janela_ini, janela_fim=janela_fim,
    )
    colunas = {
        "ABERTA": [t for t in ativas if t.status == StatusTarefa.ABERTA],
        "EM_ANDAMENTO": [t for t in ativas if t.status == StatusTarefa.EM_ANDAMENTO],
        "CONCLUIDA": concluidas[:30],
    }

    atribuidas = TarefaService.listar(
        visor_id=_visor_id(), pessoal=False, responsavel_id=ator_id,
        janela_inicio=janela_ini, janela_fim=janela_fim,
    )

    return render_template(
        "tarefas/quadro.html",
        modo_pessoal=True,
        colunas=colunas,
        atribuidas=atribuidas,
        # Filtros de área/equipe/responsável não fazem sentido aqui — a tela
        # é, por definição, de uma pessoa só. O período continua valendo.
        area_id_filtro=None,
        equipe_id_filtro=None,
        responsavel_id_filtro=None,
        periodo=periodo,
        ref=ref,
        rotulo_periodo=rotulo_periodo,
        ref_anterior=TarefaService.periodo_adjacente(periodo, ref, -1) if periodo else None,
        ref_proximo=TarefaService.periodo_adjacente(periodo, ref, +1) if periodo else None,
        hoje=date.today(),
        # D28/D29 — pessoal SEMPRE com o próprio id, nunca `_visor_id()`
        # (que pode ser None com view_all): acerto de contas pessoal é do
        # dono, não um bypass de privacidade.
        pendencias=TarefaService.pendencias_acerto_de_contas(ator_id, pessoal=True),
        referenciaveis=_referenciaveis(_visor_id()),
        # `funcionarios` alimenta o @-picker de menções (2.10f) no modal —
        # precisa da lista real mesmo aqui; os selects de filtro é que somem,
        # via `modo_pessoal` no template.
        **_contexto_form(),
    )


def _criar_via_rotina(pessoal: bool):
    """Cria molde + primeira ocorrência a partir do formulário de tarefa (2.14d).

    O usuário marcou "repetir esta tarefa". Para ele, isto é criar uma tarefa —
    o `TarefaMolde` é detalhe de implementação e não aparece em lugar nenhum
    da tela de criação.

    Args:
        pessoal: Se a tarefa foi marcada como pessoal (2.13b/D35).

    Returns:
        Redirect para o quadro apropriado, com flash descrevendo o que nasceu.
    """
    ator_id = _get_ator_id()

    # Rotina de equipe gera trabalho para os outros indefinidamente; a pessoal
    # é autogerenciamento. O formulário já esconde o toggle, mas um POST forjado
    # não passa por aqui.
    if not pessoal and not _pode_rotina_de_equipe():
        flash("Você não tem permissão para criar tarefas recorrentes de equipe.", "erro")
        return redirect(url_for("tarefas.nova_tarefa"))

    try:
        molde = TarefaMoldeService.criar(
            request.form.get("titulo", ""),
            request.form.get("repetir_periodo") or "",
            descricao=request.form.get("descricao") or None,
            prioridade=request.form.get("prioridade") or PrioridadeTarefa.NORMAL,
            area_id=int(request.form["area_id"]) if request.form.get("area_id", "").isdigit() else None,
            equipe_id=(
                int(request.form["equipe_id"])
                if request.form.get("equipe_id", "").isdigit() and not pessoal
                else None
            ),
            pessoal=pessoal,
            data_inicio=_parse_date(request.form.get("repetir_inicio")) or date.today(),
            data_fim=_parse_date(request.form.get("repetir_fim")),
            ator_id=ator_id,
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("tarefas.nova_tarefa", pessoal=1 if pessoal else None))

    tarefa = TarefaMoldeService.gerar_ocorrencia(molde.id, ator_id=ator_id)

    if tarefa is None:
        # Só acontece com data de início no futuro: a rotina existe, mas ainda
        # não há período vigente. Dizer "tarefa criada" seria mentira — ela não
        # está em quadro nenhum.
        flash(
            f"Rotina “{molde.titulo}” criada. A primeira tarefa nasce quando o "
            f"período de {molde.data_inicio.strftime('%d/%m/%Y')} começar.",
            "aviso",
        )
        return redirect(url_for("tarefas.rotinas"))

    # D34 — o molde nunca congela pessoas, mas descartar em silêncio o que o
    # usuário digitou seria pior: os responsáveis escolhidos valem para esta
    # primeira ocorrência, que é uma tarefa viva como qualquer outra.
    for fid in [int(x) for x in request.form.getlist("responsaveis") if x.isdigit()]:
        try:
            TarefaService.atribuir_responsavel(tarefa.id, fid, ator_id)
        except ValueError:
            pass

    flash(f"Tarefa “{tarefa.titulo}” criada e configurada para repetir.", "sucesso")

    # Aviso de prazo curto: criar uma rotina semanal num sábado faz a primeira
    # ocorrência vencer no dia seguinte. Não bloqueia — só evita a surpresa.
    dias = (tarefa.prazo - date.today()).days if tarefa.prazo else None
    if dias is not None and dias <= 2:
        flash(
            f"Atenção: esta primeira ocorrência vence em "
            f"{'menos de 1 dia' if dias <= 0 else f'{dias} dia(s)'} "
            f"({tarefa.prazo.strftime('%d/%m')}) — o período atual já está terminando. "
            f"A próxima nasce completa no início do período seguinte.",
            "aviso",
        )

    return redirect(url_for("tarefas.minhas_tarefas" if tarefa.pessoal else "tarefas.quadro"))


@bp.route("/nova", methods=["GET", "POST"])
@login_required
@require_permission("tarefas", "create")
def nova_tarefa():
    """Cria uma tarefa.

    Form fields:
        titulo (str): Obrigatório.
        descricao, prioridade, prazo, area_id, equipe_id,
        periodo_tipo, periodo_referencia: Opcionais.
        responsaveis (list[int]): IDs dos responsáveis (multi).
        pessoal (str): "1" = tarefa de autogerenciamento (2.13b) — separada
            do quadro de equipe; incompatível com `equipe_id`.
        repetir (str): "1" = criar como rotina recorrente (2.14d). Quando
            presente, o fluxo desvia para `_criar_via_rotina`: nasce um
            `TarefaMolde` e a primeira ocorrência dele. `periodo_tipo` e
            `periodo_referencia` são ignorados nesse caminho — passam a ser
            derivados da recorrência.
        repetir_periodo (str): DIA | SEMANA | MES. Obrigatório se `repetir`.
        repetir_inicio (str): Data ISO. Padrão: hoje.
        repetir_fim (str): Data ISO opcional (D33).
    """
    if request.method == "GET":
        return render_template(
            "tarefas/form.html", tarefa=None,
            pessoal_padrao=request.args.get("pessoal") == "1",
            pode_gerenciar_rotinas=_pode_rotina_de_equipe(),
            hoje=date.today(),
            **_contexto_form(),
        )

    pessoal = request.form.get("pessoal") == "1"

    # Criação unificada (2.14d): "repetir" transforma o mesmo formulário em
    # criação de rotina. O usuário não escolhe entre duas telas — ele cria uma
    # tarefa e diz que ela se repete; o molde é detalhe de implementação.
    if request.form.get("repetir") == "1":
        return _criar_via_rotina(pessoal)

    try:
        t = TarefaService.criar(
            titulo=request.form.get("titulo", ""),
            descricao=request.form.get("descricao") or None,
            prioridade=request.form.get("prioridade") or "NORMAL",
            prazo=_parse_date(request.form.get("prazo")),
            area_id=int(request.form["area_id"]) if request.form.get("area_id") else None,
            equipe_id=int(request.form["equipe_id"]) if request.form.get("equipe_id") else None,
            periodo_tipo=request.form.get("periodo_tipo") or None,
            periodo_referencia=_parse_date(request.form.get("periodo_referencia")),
            responsaveis_ids=[int(x) for x in request.form.getlist("responsaveis") if x.isdigit()],
            pessoal=pessoal,
            ator_id=_get_ator_id(),
        )
        flash(f"Tarefa '{t.titulo}' criada.", "sucesso")
        # Pessoal não aparece no quadro de equipe — mandar pra lá seria confuso.
        return redirect(url_for("tarefas.minhas_tarefas" if t.pessoal else "tarefas.quadro"))
    except ValueError as exc:
        flash(str(exc), "erro")
        return render_template(
            "tarefas/form.html", tarefa=None, pessoal_padrao=pessoal, **_contexto_form()
        ), 400


@bp.route("/<int:tarefa_id>/editar", methods=["GET", "POST"])
@login_required
@require_permission("tarefas", "edit")
def editar_tarefa(tarefa_id: int):
    """Edita campos da tarefa, gerencia responsáveis e observações.

    Form fields: os mesmos de `nova_tarefa`, mais:
        observacao (str): Se preenchida, é acrescentada ao histórico do coordenador.
    """
    tarefa = db.session.get(Tarefa, tarefa_id)
    if not tarefa or tarefa.deleted_at is not None or _fora_do_escopo(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return redirect(url_for("tarefas.quadro"))
    if _sem_permissao_de_gerenciar(tarefa_id):
        # Quem está acima na árvore de supervisão VÊ a tarefa pessoal (passou
        # em _fora_do_escopo acima), mas só o dono edita (D25) — sem tela de
        # edição própria pra isso ainda, então nega e explica.
        flash("Você pode ver esta tarefa pessoal, mas só o dono pode editá-la.", "erro")
        return redirect(url_for("tarefas.quadro"))

    if request.method == "GET":
        return render_template(
            "tarefas/form.html", tarefa=tarefa,
            arvore=TarefaService.arvore_comentarios(tarefa_id, visor_id=_visor_id()),
            referenciaveis=_referenciaveis(_visor_id()),
            **_contexto_form(),
        )

    ator_id = _get_ator_id()
    try:
        TarefaService.atualizar(
            tarefa_id=tarefa_id,
            titulo=request.form.get("titulo", ""),
            descricao=request.form.get("descricao") or None,
            prioridade=request.form.get("prioridade") or None,
            prazo=_parse_date(request.form.get("prazo")),
            area_id=int(request.form["area_id"]) if request.form.get("area_id") else None,
            equipe_id=int(request.form["equipe_id"]) if request.form.get("equipe_id") else None,
            periodo_tipo=request.form.get("periodo_tipo") or None,
            periodo_referencia=_parse_date(request.form.get("periodo_referencia")),
            ator_id=ator_id,
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return render_template(
            "tarefas/form.html", tarefa=tarefa,
            arvore=TarefaService.arvore_comentarios(tarefa_id, visor_id=_visor_id()),
            referenciaveis=_referenciaveis(_visor_id()),
            **_contexto_form(),
        ), 400

    # Sincroniza responsáveis (adiciona novos, remove ausentes)
    ids_form = {int(x) for x in request.form.getlist("responsaveis") if x.isdigit()}
    ids_atuais = {r.funcionario_id for r in tarefa.responsaveis}
    for fid in ids_form - ids_atuais:
        try:
            TarefaService.atribuir_responsavel(tarefa_id, fid, ator_id)
        except ValueError:
            pass
    for fid in ids_atuais - ids_form:
        try:
            TarefaService.remover_responsavel(tarefa_id, fid, ator_id)
        except ValueError:
            pass

    observacao = (request.form.get("observacao") or "").strip()
    if observacao:
        TarefaService.registrar_observacao(tarefa_id, observacao, ator_id)

    # D32 — segundo caminho do diálogo de edição: "e nas próximas também".
    # Sem a flag, a edição fica só nesta ocorrência (primeiro caminho).
    # Ignorado em silêncio para tarefa avulsa: a flag só faz sentido em
    # ocorrência de rotina, e o formulário é o mesmo nos dois casos.
    propagar = request.form.get("update_molde") in ("1", "true", "on")
    if propagar and tarefa.molde_id:
        try:
            TarefaMoldeService.sincronizar_do_ocorrencia(tarefa_id, ator_id=ator_id)
            flash("Tarefa atualizada — e a rotina, para as próximas ocorrências.", "sucesso")
        except ValueError as exc:
            flash(f"Tarefa atualizada, mas a rotina não: {exc}", "aviso")
        return redirect(url_for("tarefas.minhas_tarefas" if tarefa.pessoal else "tarefas.quadro"))

    flash("Tarefa atualizada.", "sucesso")
    return redirect(url_for("tarefas.minhas_tarefas" if tarefa.pessoal else "tarefas.quadro"))


@bp.route("/<int:tarefa_id>/status", methods=["POST"])
@login_required
@require_permission("tarefas", "concluir")
def mudar_status(tarefa_id: int):
    """Move a tarefa no quadro.

    Form fields:
        status (str): ABERTA | EM_ANDAMENTO | CONCLUIDA | CANCELADA.
    """
    if _fora_do_escopo(tarefa_id) or _sem_permissao_de_gerenciar(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()
    try:
        TarefaService.mudar_status(tarefa_id, request.form.get("status", ""), ator_id=_get_ator_id())
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


@bp.route("/<int:tarefa_id>/deletar", methods=["POST"])
@login_required
@require_permission("tarefas", "delete")
def deletar_tarefa(tarefa_id: int):
    """Exclui (soft-delete) uma tarefa."""
    if _fora_do_escopo(tarefa_id) or _sem_permissao_de_gerenciar(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()
    try:
        TarefaService.deletar(tarefa_id, ator_id=_get_ator_id())
        flash("Tarefa excluída.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


@bp.route("/<int:tarefa_id>/estender", methods=["POST"])
@login_required
@require_permission("tarefas", "edit")
def estender_prazo(tarefa_id: int):
    """Acerto de contas (2.14f): adia o prazo de uma avulsa vencida.

    Form fields:
        novo_prazo (str): Data ISO. Obrigatório.
    """
    if _fora_do_escopo(tarefa_id) or _sem_permissao_de_gerenciar(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()

    novo_prazo = _parse_date(request.form.get("novo_prazo"))
    if novo_prazo is None:
        flash("Informe uma data válida.", "erro")
        return _redirect_quadro()

    try:
        TarefaService.estender_prazo(tarefa_id, novo_prazo, ator_id=_get_ator_id())
        flash(f"Prazo estendido para {novo_prazo.strftime('%d/%m/%Y')}.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


@bp.route("/<int:tarefa_id>/descartar", methods=["POST"])
@login_required
@require_permission("tarefas", "edit")
def descartar_tarefa(tarefa_id: int):
    """Acerto de contas (2.14f): arquiva uma avulsa vencida com justificativa.

    Form fields:
        motivo (str): Justificativa. Obrigatória.
    """
    if _fora_do_escopo(tarefa_id) or _sem_permissao_de_gerenciar(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()

    try:
        TarefaService.descartar(
            tarefa_id, request.form.get("motivo", ""), ator_id=_get_ator_id()
        )
        flash("Tarefa descartada — a justificativa fica no histórico.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


@bp.route("/<int:tarefa_id>/detalhe")
@login_required
@require_permission("tarefas", "view")
def detalhe_tarefa(tarefa_id: int):
    """Fragmento HTML do modal do card (2.10d): detalhes + comentários.

    Consumido via fetch pelo quadro — não é uma página completa.
    """
    tarefa = db.session.get(Tarefa, tarefa_id)
    if not tarefa or tarefa.deleted_at is not None or _fora_do_escopo(tarefa_id):
        return "Tarefa não encontrada.", 404

    fid = session["funcionario_id"]
    return render_template(
        "tarefas/_detalhe.html",
        tarefa=tarefa,
        arvore=TarefaService.arvore_comentarios(tarefa_id, visor_id=_visor_id()),
        pode_editar=has_permission(fid, "tarefas", "edit"),
        pode_moderar=has_permission(fid, "tarefas", "edit"),
        # `pode_editar` é só o RBAC. O atalho de edição no cabeçalho do modal
        # também exige `pode_gerenciar` (D25): numa tarefa pessoal de terceiro,
        # quem está acima na árvore vê e comenta, mas não edita — sem isso o
        # botão apareceria e a rota de edição recusaria logo em seguida.
        pode_gerenciar=TarefaService.pode_gerenciar(tarefa_id, fid),
        hoje=date.today(),
    )


@bp.route("/<int:tarefa_id>/comentar", methods=["POST"])
@login_required
@require_permission("tarefas", "view")
def comentar(tarefa_id: int):
    """Adiciona um comentário à tarefa (2.10b).

    Form fields:
        texto (str): Obrigatório. `@nome` menciona e notifica o colaborador.
        parent_id (int): Opcional — responde outro comentário (thread).
    """
    if _fora_do_escopo(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()
    parent_raw = request.form.get("parent_id", "")
    try:
        TarefaService.comentar(
            tarefa_id,
            request.form.get("texto", ""),
            autor_id=_get_ator_id(),
            parent_id=int(parent_raw) if parent_raw.isdigit() else None,
        )
        flash("Comentário adicionado.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    if has_permission(session["funcionario_id"], "tarefas", "edit"):
        return redirect(url_for("tarefas.editar_tarefa", tarefa_id=tarefa_id) + "#comentarios")
    return _redirect_quadro()


@bp.route("/comentarios/<int:comentario_id>/deletar", methods=["POST"])
@login_required
@require_permission("tarefas", "view")
def deletar_comentario(comentario_id: int):
    """Exclui (soft-delete) um comentário — autor ou moderação (tarefas.edit).

    Form fields:
        tarefa_id (int): Para retornar à tela de edição da tarefa.
    """
    comentario = db.session.get(TarefaComentario, comentario_id)
    if not comentario or comentario.deleted_at is not None or _fora_do_escopo(comentario.tarefa_id):
        flash("Comentário não encontrado.", "erro")
        return _redirect_quadro()

    pode_moderar = has_permission(session["funcionario_id"], "tarefas", "edit")
    try:
        TarefaService.deletar_comentario(comentario_id, ator_id=_get_ator_id(), pode_moderar=pode_moderar)
        flash("Comentário excluído.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")

    tarefa_volta = request.form.get("tarefa_id", "")
    if tarefa_volta.isdigit() and pode_moderar:
        return redirect(url_for("tarefas.editar_tarefa", tarefa_id=int(tarefa_volta)) + "#comentarios")
    return _redirect_quadro()


# ---------------------------------------------------------------------------
# Checklist de subitens (2.10c)
# ---------------------------------------------------------------------------

@bp.route("/<int:tarefa_id>/checklist", methods=["POST"])
@login_required
@require_permission("tarefas", "view")
def adicionar_checklist(tarefa_id: int):
    """Adiciona um subitem ao checklist da tarefa.

    Form fields:
        descricao (str): Texto do item. Obrigatório.
    """
    if _fora_do_escopo(tarefa_id) or _sem_permissao_de_gerenciar(tarefa_id):
        flash("Tarefa não encontrada.", "erro")
        return _redirect_quadro()
    try:
        TarefaService.adicionar_item_checklist(
            tarefa_id, request.form.get("descricao", ""), ator_id=_get_ator_id()
        )
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


def _item_checklist_no_escopo(item_id: int) -> TarefaChecklistItem | None:
    """Resolve o item e aplica os guards de escopo/gerenciar via a tarefa dele.

    Usado só por rotas de MUTAÇÃO (alternar/remover) — por isso checa
    `_sem_permissao_de_gerenciar` também, não só a visibilidade.
    """
    item = db.session.get(TarefaChecklistItem, item_id)
    if not item or _fora_do_escopo(item.tarefa_id) or _sem_permissao_de_gerenciar(item.tarefa_id):
        return None
    return item


@bp.route("/checklist/<int:item_id>/alternar", methods=["POST"])
@login_required
@require_permission("tarefas", "view")
def alternar_checklist(item_id: int):
    """Marca/desmarca um item do checklist."""
    if _item_checklist_no_escopo(item_id) is None:
        flash("Item não encontrado.", "erro")
        return _redirect_quadro()
    try:
        TarefaService.alternar_item_checklist(item_id, ator_id=_get_ator_id())
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


@bp.route("/checklist/<int:item_id>/remover", methods=["POST"])
@login_required
@require_permission("tarefas", "view")
def remover_checklist(item_id: int):
    """Remove um item do checklist (conteúdo preservado na auditoria)."""
    if _item_checklist_no_escopo(item_id) is None:
        flash("Item não encontrado.", "erro")
        return _redirect_quadro()
    try:
        TarefaService.remover_item_checklist(item_id, ator_id=_get_ator_id())
    except ValueError as exc:
        flash(str(exc), "erro")
    return _redirect_quadro()


# ---------------------------------------------------------------------------
# Árvore de supervisão (2.13c) — exclusiva de Tarefas, restrita a super_admin
# ---------------------------------------------------------------------------

def _montar_arvores_por_area() -> list[dict]:
    """Monta a floresta de supervisão de cada área, para a tela de admin.

    Uma área sem ninguém na árvore/com nível atribuído não aparece na lista —
    a tela mostra só o que já tem alguma atribuição, mais o formulário para
    começar uma nova. Raízes sem área (Gerência/Sócios cross-área, por
    natureza do cargo — 2.13c revisão) caem no grupo "Liderança (sem área)".

    Returns:
        Lista de dicts {area, raizes}, onde `area` é None para o grupo sem
        área, e cada raiz é um nó {funcionario, nivel, filhos: [nós...]} —
        quem não tem supervisor é raiz.
    """
    mapa = TarefaService.mapa_supervisao()
    niveis = TarefaService.mapa_niveis()
    ids = set(mapa.keys()) | set(mapa.values()) | set(niveis.keys())
    if not ids:
        return []

    funcionarios = {
        f.id: f
        for f in db.session.query(Funcionario).filter(Funcionario.id.in_(ids)).all()
    }

    filhos_de: dict[int, list[int]] = {}
    for fid, sup_id in mapa.items():
        filhos_de.setdefault(sup_id, []).append(fid)

    def montar_no(fid: int) -> dict:
        f = funcionarios.get(fid)
        filhos = sorted(filhos_de.get(fid, []), key=lambda x: funcionarios[x].nome if x in funcionarios else "")
        return {
            "funcionario": f,
            "nivel": niveis.get(fid, NivelTarefa.FUNCIONARIO),
            "filhos": [montar_no(cid) for cid in filhos if cid in funcionarios],
        }

    raizes_ids = [fid for fid in ids if fid not in mapa]  # sem supervisor = raiz
    por_area: dict[int | None, list[dict]] = {}
    for fid in raizes_ids:
        f = funcionarios.get(fid)
        if not f:
            continue
        por_area.setdefault(f.area_id, []).append(montar_no(fid))

    areas_com_raiz = {aid for aid in por_area if aid is not None}
    areas = {
        a.id: a
        for a in db.session.query(Area).filter(Area.id.in_(areas_com_raiz)).all()
    }
    blocos = [
        {"area": areas[area_id], "raizes": sorted(raizes, key=lambda n: n["funcionario"].nome)}
        for area_id, raizes in por_area.items()
        if area_id is not None and area_id in areas
    ]
    if None in por_area:
        blocos.append({"area": None, "raizes": sorted(por_area[None], key=lambda n: n["funcionario"].nome)})
    return blocos


@bp.route("/supervisao", methods=["GET"])
@login_required
@_super_admin_required
def supervisao():
    """Tela de administração da árvore de supervisão (2.13c).

    Mostra a floresta de supervisão isolada por área e dois formulários:
    atribuição de nível hierárquico e de supervisor direto. O seletor de
    supervisor filtra por JS conforme a regra do nível (mesma área só quando
    o funcionário escolhido é FUNCIONARIO); o service revalida tudo no
    servidor de qualquer forma.
    """
    funcionarios = (
        db.session.query(Funcionario)
        .filter(Funcionario.ativo.is_(True))
        .order_by(Funcionario.nome)
        .all()
    )
    niveis = TarefaService.mapa_niveis()
    return render_template(
        "tarefas/supervisao.html",
        arvores=_montar_arvores_por_area(),
        funcionarios=funcionarios,
        niveis=niveis,
        NivelTarefa=NivelTarefa,
        ordem_nivel=ORDEM_NIVEL_TAREFA,
    )


@bp.route("/supervisao/nivel", methods=["POST"])
@login_required
@_super_admin_required
def supervisao_nivel():
    """Atribui o nível hierárquico de um funcionário na árvore de Tarefas.

    Form fields:
        funcionario_id (int): Obrigatório.
        nivel (str): "FUNCIONARIO" | "SUPERVISOR" | "GERENTE" | "SOCIO".
    """
    try:
        funcionario_id = int(request.form["funcionario_id"])
        nivel = request.form["nivel"]
    except (KeyError, ValueError):
        flash("Selecione o funcionário e o nível.", "erro")
        return redirect(url_for("tarefas.supervisao"))

    try:
        TarefaService.definir_nivel(funcionario_id, nivel, ator_id=_get_ator_id())
        flash("Nível atribuído.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("tarefas.supervisao"))


@bp.route("/supervisao/definir", methods=["POST"])
@login_required
@_super_admin_required
def supervisao_definir():
    """Atribui (ou substitui) o supervisor direto de um funcionário.

    Form fields:
        funcionario_id (int): Obrigatório.
        supervisor_id (int): Obrigatório.
    """
    try:
        funcionario_id = int(request.form["funcionario_id"])
        supervisor_id = int(request.form["supervisor_id"])
    except (KeyError, ValueError):
        flash("Selecione o funcionário e o supervisor.", "erro")
        return redirect(url_for("tarefas.supervisao"))

    try:
        TarefaService.definir_supervisor(funcionario_id, supervisor_id, ator_id=_get_ator_id())
        flash("Supervisor atribuído.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("tarefas.supervisao"))


@bp.route("/supervisao/<int:funcionario_id>/remover", methods=["POST"])
@login_required
@_super_admin_required
def supervisao_remover(funcionario_id: int):
    """Remove o supervisor direto de um funcionário (ele vira raiz)."""
    try:
        TarefaService.remover_supervisor(funcionario_id, ator_id=_get_ator_id())
        flash("Supervisor removido.", "sucesso")
    except ValueError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("tarefas.supervisao"))


# ---------------------------------------------------------------------------
# Rotinas recorrentes (2.14b) — UI do molde
# ---------------------------------------------------------------------------

def _molde_no_escopo(molde) -> bool:
    """Se o ator pode ver/gerir esta rotina.

    Rotina **pessoal** é do dono e de mais ninguém — nem quem tem
    `tarefas.view_all`, mesma regra do 2.13c aplicada à receita: se a
    ocorrência é privada, a receita que a gera também é. Rotina de **equipe**
    segue o escopo do 2.10a (minhas equipes, ou tudo com `view_all`).
    """
    ator_id = _get_ator_id()
    if molde.pessoal:
        return molde.criado_por_id == ator_id
    if _visor_id() is None:            # tarefas.view_all
        return True
    if molde.equipe_id is None:        # rotina geral, sem equipe
        return molde.criado_por_id == ator_id
    from app.models.organizacao import EquipeMembro
    return (
        db.session.query(EquipeMembro.id)
        .filter_by(equipe_id=molde.equipe_id, funcionario_id=ator_id)
        .first()
        is not None
    )


def _pode_rotina_de_equipe() -> bool:
    """`tarefas.gerenciar_rotinas` — criar trabalho recorrente para os outros."""
    return has_permission(_get_ator_id(), "tarefas", "gerenciar_rotinas")


def _form_molde(request_form):
    """Extrai e normaliza os campos do formulário de rotina."""
    pessoal = request_form.get("pessoal") == "1"
    equipe_id = (
        int(request_form["equipe_id"])
        if request_form.get("equipe_id", "").isdigit() and not pessoal
        else None
    )
    return {
        "titulo": request_form.get("titulo", ""),
        "descricao": request_form.get("descricao") or None,
        "prioridade": request_form.get("prioridade") or PrioridadeTarefa.NORMAL,
        "periodo_tipo": request_form.get("periodo_tipo") or "",
        "area_id": int(request_form["area_id"]) if request_form.get("area_id", "").isdigit() else None,
        "equipe_id": equipe_id,
        "pessoal": pessoal,
        "data_inicio": _parse_date(request_form.get("data_inicio")),
        "data_fim": _parse_date(request_form.get("data_fim")),
        "checklist": [
            linha.strip()
            for linha in (request_form.get("checklist") or "").splitlines()
            if linha.strip()
        ],
    }


@bp.route("/rotinas")
@login_required
@require_permission("tarefas", "view")
def rotinas():
    """Lista as rotinas recorrentes visíveis ao ator (2.14b).

    Mostra as de equipe dentro do escopo do 2.10a e as pessoais do próprio
    ator — nunca as pessoais de terceiros, nem para `view_all`.
    """
    todas = TarefaMoldeService.listar()
    visiveis = [m for m in todas if _molde_no_escopo(m)]
    return render_template(
        "tarefas/rotinas.html",
        moldes=visiveis,
        # Streak em lote (2.14e): uma query para todas as rotinas da tela.
        desempenho=TarefaMoldeService.desempenho([m.id for m in visiveis]),
        pode_criar_equipe=_pode_rotina_de_equipe(),
        hoje=date.today(),
    )


@bp.route("/rotinas/<int:molde_id>/editar", methods=["GET", "POST"])
@login_required
@require_permission("tarefas", "edit")
def editar_rotina(molde_id: int):
    """Edita a receita e o checklist-modelo. Não toca em ocorrência gerada (D32).

    Form fields: os mesmos de `nova_rotina`, exceto `pessoal`/`periodo_tipo`
    (imutáveis após a criação — mudar a periodicidade reinterpretaria todo o
    histórico já gerado).
    """
    molde = db.session.get(TarefaMolde, molde_id)
    if not molde or not _molde_no_escopo(molde):
        flash("Rotina não encontrada.", "erro")
        return redirect(url_for("tarefas.rotinas"))
    if not molde.pessoal and not _pode_rotina_de_equipe():
        flash("Você não tem permissão para editar rotinas de equipe.", "erro")
        return redirect(url_for("tarefas.rotinas"))

    if request.method == "GET":
        return render_template(
            "tarefas/rotina_form.html", molde=molde,
            historico=TarefaMoldeService.historico(molde_id),
            pode_criar_equipe=_pode_rotina_de_equipe(),
            hoje=date.today(), **_contexto_form(),
        )

    dados = _form_molde(request.form)
    try:
        TarefaMoldeService.atualizar(
            molde_id,
            {
                "titulo": dados["titulo"], "descricao": dados["descricao"],
                "prioridade": dados["prioridade"], "area_id": dados["area_id"],
                "equipe_id": dados["equipe_id"], "data_fim": dados["data_fim"],
            },
            ator_id=_get_ator_id(),
        )
        TarefaMoldeService.definir_checklist(
            molde_id, dados["checklist"], ator_id=_get_ator_id()
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("tarefas.editar_rotina", molde_id=molde_id))

    flash("Rotina atualizada — vale para as próximas ocorrências.", "sucesso")
    return redirect(url_for("tarefas.editar_rotina", molde_id=molde_id))


@bp.route("/rotinas/<int:molde_id>/alternar", methods=["POST"])
@login_required
@require_permission("tarefas", "edit")
def alternar_rotina(molde_id: int):
    """Pausa ou retoma a recorrência (D33) sem apagar o histórico."""
    molde = db.session.get(TarefaMolde, molde_id)
    if not molde or not _molde_no_escopo(molde):
        flash("Rotina não encontrada.", "erro")
        return redirect(url_for("tarefas.rotinas"))
    if not molde.pessoal and not _pode_rotina_de_equipe():
        flash("Você não tem permissão para alterar rotinas de equipe.", "erro")
        return redirect(url_for("tarefas.rotinas"))

    try:
        TarefaMoldeService.atualizar(
            molde_id, {"ativo": not molde.ativo}, ator_id=_get_ator_id()
        )
        flash(
            "Rotina retomada." if not molde.ativo
            else "Rotina encerrada — as ocorrências já criadas continuam no quadro.",
            "sucesso",
        )
    except ValueError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("tarefas.rotinas"))


@bp.route("/rotinas/<int:molde_id>/gerar", methods=["POST"])
@login_required
@require_permission("tarefas", "edit")
def gerar_rotina_agora(molde_id: int):
    """Materializa a ocorrência do período corrente sem esperar o job (2.14b).

    Serve para o operador não ficar esperando a virada da meia-noite ao montar
    a rotina. Idempotente: se a ocorrência do período já existe, avisa e não
    duplica.
    """
    molde = db.session.get(TarefaMolde, molde_id)
    if not molde or not _molde_no_escopo(molde):
        flash("Rotina não encontrada.", "erro")
        return redirect(url_for("tarefas.rotinas"))

    try:
        tarefa = TarefaMoldeService.gerar_ocorrencia(molde_id, ator_id=_get_ator_id())
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("tarefas.editar_rotina", molde_id=molde_id))

    if tarefa is None:
        flash(
            "Nada a gerar: a ocorrência deste período já existe, ou a rotina "
            "está encerrada/fora da vigência.",
            "aviso",
        )
    else:
        flash("Ocorrência deste período criada.", "sucesso")
    return redirect(url_for("tarefas.editar_rotina", molde_id=molde_id))
