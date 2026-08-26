# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Biblioteca de mídia — entrega pública dos arquivos e gestão pelo operador.

Duas superfícies com regras opostas, no mesmo módulo porque falam do mesmo
arquivo:

* ``GET /midia/<nome>`` é **público**. Tem de ser: as fotos e os vídeos aparecem
  no site para visitante nenhum autenticado. Só entrega bytes, e o nome é
  validado contra o formato que o serviço gera — a URL vem de fora.
* O resto exige sessão e permissão. Subir e apagar mexem no que o site mostra.
"""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from app.core.permissions import require_permission
from app.models.midia import TipoMidia
from app.services.midia_service import MidiaService

bp = Blueprint("midia", __name__)

#: Um ano. O nome do arquivo carrega um UUID, então o conteúdo daquele nome
#: nunca muda — trocar a foto gera outro nome. Cache curto aqui só geraria
#: revalidação inútil para uma resposta que é imutável por construção.
_CACHE_SEGUNDOS = 31_536_000


@bp.route("/midia/<path:nome>", methods=["GET"])
def servir(nome: str):
    """Entrega um arquivo da biblioteca.

    Público e sem sessão: é isto que o ``next/image`` e a tag ``<video>`` do
    site chamam.

    O nome é conferido contra o formato que o serviço gera — 32 hexadecimais
    mais extensão curta — antes de virar caminho. Sem isso, ``..%2f..%2fetc`` na
    URL seria uma tentativa por segundo de ler o disco. O ``send_from_directory``
    já resolve caminho de forma segura; esta é a checagem que vem antes dele.

    Args:
        nome: ``storage_name`` do arquivo.

    Returns:
        200 com os bytes; 404 se o nome não tiver o formato ou o arquivo sumir.
    """
    if not MidiaService.nome_seguro(nome):
        abort(404)
    return send_from_directory(
        MidiaService.DIRETORIO,
        nome,
        max_age=_CACHE_SEGUNDOS,
        # Nunca inline como HTML. Um arquivo que enganasse a checagem de
        # assinatura ainda não executaria no domínio do admin.
        conditional=True,
    )


@bp.route("/admin/midia/", methods=["GET"])
@require_permission("configuracoes", "view")
def biblioteca():
    """Tela da biblioteca: o que existe, com a URL pronta para copiar.

    Query params:
        tag (str): Filtra por rótulo.
        kind (str): Filtra por tipo — image, video, 360.
    """
    itens = MidiaService.listar(
        tag=request.args.get("tag") or None,
        kind=request.args.get("kind") or None,
    )
    tags = sorted({i.tag for i in MidiaService.listar() if i.tag})
    return render_template(
        "admin/midia/index.html",
        itens=itens,
        tags=tags,
        tipos=TipoMidia.TODOS,
        filtro_tag=request.args.get("tag", ""),
        filtro_kind=request.args.get("kind", ""),
    )


@bp.route("/admin/midia/upload", methods=["POST"])
@require_permission("configuracoes", "edit")
def upload():
    """Recebe um arquivo e o adiciona à biblioteca.

    Form fields:
        arquivo (file): O arquivo. Obrigatório.
        alt_text (str): Texto alternativo.
        tag (str): Rótulo de agrupamento.
        panorama (str): "1" marca a imagem como 360°.
    """
    enviado = request.files.get("arquivo")
    if enviado is None or not enviado.filename:
        flash("Escolha um arquivo.", "erro")
        return redirect(url_for("midia.biblioteca"))

    try:
        asset = MidiaService.salvar(
            enviado.stream,
            original_name=enviado.filename,
            alt_text=request.form.get("alt_text", "").strip() or None,
            tag=request.form.get("tag", "").strip() or None,
            eh_panorama=request.form.get("panorama") == "1",
            ator_id=session.get("funcionario_id"),
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("midia.biblioteca"))

    flash(f"{asset.original_name} adicionado à biblioteca.", "success")
    return redirect(url_for("midia.biblioteca"))


@bp.route("/admin/midia/<int:asset_id>/deletar", methods=["POST"])
@require_permission("configuracoes", "edit")
def deletar(asset_id: int):
    """Tira um arquivo da biblioteca. Os bytes ficam — ver o serviço."""
    try:
        MidiaService.deletar(asset_id, ator_id=session.get("funcionario_id"))
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("midia.biblioteca"))
    flash("Arquivo removido da biblioteca.", "success")
    return redirect(url_for("midia.biblioteca"))


@bp.route("/api/public/midia/", methods=["GET"])
def listar_publico():
    """Biblioteca como JSON, para o site montar galeria sem colar URL a mão.

    Pública e só de leitura: devolve o que já está visível em qualquer página
    que use estes arquivos. Nada aqui identifica quem subiu.

    Query params:
        tag (str): Filtra por rótulo.
        kind (str): Filtra por tipo.

    Returns:
        200 com ``{"itens": [...]}``.
    """
    itens = MidiaService.listar(
        tag=request.args.get("tag") or None,
        kind=request.args.get("kind") or None,
    )
    return jsonify({
        "itens": [
            {
                "id": i.id,
                "url": i.url_publica,
                "kind": i.kind,
                "mime": i.mime,
                "width": i.width,
                "height": i.height,
                "alt": i.alt_text,
                "tag": i.tag,
            }
            for i in itens
        ]
    }), 200
