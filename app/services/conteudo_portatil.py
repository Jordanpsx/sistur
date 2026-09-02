# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Conteúdo do site como arquivo versionado, para viajar no merge.

O problema que isto resolve
---------------------------
As páginas do site vivem no banco, e é assim de propósito: publicar não pode
exigir deploy. O efeito colateral só aparece na promoção — o merge leva o
código e deixa o conteúdo para trás, e alguém teria de recriar as páginas no
admin de produção a cada ciclo.

A saída não é levar o conteúdo para dentro do código, o que desfaria o CMS. É
dar a ele um **retrato versionado**: `exportar` escreve um JSON que entra no
repositório e viaja no merge; `importar` aplica esse JSON no outro ambiente.

Quem manda continua sendo o admin. O arquivo é uma fotografia tirada quando
alguém decide promover, não a fonte da verdade — por isso a importação é
sempre um passo explícito, e nunca roda sozinha ao subir o container.

Regras da importação
--------------------
* **Casa por `slug`**, não por id: os ids de staging e produção não têm relação
  nenhuma, e casar por id escreveria em cima da página errada.
* **Idempotente.** Rodar duas vezes com o mesmo arquivo não muda nada na
  segunda. Isso é o que torna seguro repetir depois de um deploy interrompido.
* **Não apaga.** Uma página que existe no destino e não está no arquivo fica
  onde está. Promoção não é sincronização: quem exportou pode simplesmente não
  ter olhado para aquela página.
* **Preserva o que é do ambiente.** `published_at` e os ids ficam com o
  destino; o que viaja é o conteúdo.
"""

from __future__ import annotations

import json
from datetime import datetime, time
from typing import Any

from app.extensions import db
from app.models.landing import LandingPage
from app.models.midia import MediaAsset
from app.models.reservas import ReservaCategory

#: Sobe quando o formato mudar de um jeito que o importador precise saber.
FORMATO = 1

#: Campos da página que viajam. `published_at` e os ids ficam de fora: são do
#: ambiente, não do conteúdo.
_CAMPOS_PAGINA = (
    "slug", "locale", "status", "seo_title", "meta_description",
    "og_image_url", "canonical_url", "noindex", "content_jsonb",
    "nav_label", "nav_order",
)

#: Da mídia viaja o REGISTRO, nunca os bytes. Os arquivos vivem num diretório
#: do host montado nos dois ambientes, então o mesmo `storage_name` aponta para
#: o mesmo arquivo dos dois lados. Levar os bytes no JSON seria duplicar
#: megabytes num repositório para reproduzir o que o mount já garante.
_CAMPOS_MIDIA = (
    "storage_name", "original_name", "kind", "mime",
    "size_bytes", "width", "height", "alt_text", "tag",
)

#: Da categoria viaja só a apresentação. Preço, estoque e regra de negócio são
#: do ambiente e não têm por que atravessar.
_CAMPOS_CATEGORIA = (
    "internal_slug", "descricao_curta", "imagem_url", "tema",
    "single_day_only", "same_day_cutoff_time",
    "check_in_from", "check_in_until", "check_out_until", "min_stay_hours",
)


def _serializar(valor: Any) -> Any:
    if isinstance(valor, time):
        return valor.strftime("%H:%M")
    if isinstance(valor, datetime):
        return valor.isoformat()
    return valor


def _hora(texto: Any) -> time | None:
    return time.fromisoformat(texto) if texto else None


def exportar() -> dict:
    """Retrato do conteúdo publicável deste ambiente.

    Returns:
        Dict pronto para virar JSON, com páginas e configuração de categoria.
    """
    paginas = (
        db.session.query(LandingPage)
        .filter(LandingPage.deleted_at.is_(None))
        .order_by(LandingPage.slug)
        .all()
    )
    categorias = (
        db.session.query(ReservaCategory)
        .filter(ReservaCategory.deleted_at.is_(None))
        .order_by(ReservaCategory.id)
        .all()
    )

    midias = (
        db.session.query(MediaAsset)
        .filter(MediaAsset.deleted_at.is_(None))
        .order_by(MediaAsset.id)
        .all()
    )

    return {
        "formato": FORMATO,
        "exportado_em": datetime.utcnow().isoformat(timespec="seconds"),
        "paginas": [
            {c: _serializar(getattr(p, c)) for c in _CAMPOS_PAGINA} for p in paginas
        ],
        # A categoria é casada por nome porque `internal_slug` é justamente um
        # dos campos que viajam — em produção ele ainda é nulo, e casar por ele
        # não encontraria nada.
        "categorias": [
            {"nome": c.name, **{k: _serializar(getattr(c, k)) for k in _CAMPOS_CATEGORIA}}
            for c in categorias
        ],
        "midias": [
            {c: _serializar(getattr(m, c)) for c in _CAMPOS_MIDIA} for m in midias
        ],
    }


def importar(dados: dict, *, aplicar: bool = False) -> dict:
    """Aplica um retrato neste ambiente.

    Args:
        dados: O dict lido do JSON.
        aplicar: False apenas relata o que mudaria. É o padrão porque escrever
            em produção sem ver antes é como este tipo de comando estraga o dia
            de alguém.

    Returns:
        Relatório com o que foi criado, atualizado e ignorado.

    Raises:
        ValueError: Se o formato do arquivo for de uma versão desconhecida.
    """
    formato = dados.get("formato")
    if formato != FORMATO:
        raise ValueError(
            f"Formato {formato!r} não reconhecido; este código lê {FORMATO}."
        )

    relatorio: dict[str, list[str]] = {
        "midias_criadas": [], "midias_iguais": [],
        "paginas_criadas": [], "paginas_atualizadas": [], "paginas_iguais": [],
        "categorias_atualizadas": [], "categorias_iguais": [],
        "categorias_nao_encontradas": [],
    }

    # A mídia vem ANTES das páginas: elas referenciam /midia/<nome>, e um
    # registro faltando deixaria a página chegar com imagem quebrada.
    for entrada in dados.get("midias", []):
        nome = entrada["storage_name"]
        existe = (
            db.session.query(MediaAsset)
            .filter(MediaAsset.storage_name == nome, MediaAsset.deleted_at.is_(None))
            .first()
        )
        if existe is None:
            if aplicar:
                db.session.add(MediaAsset(**entrada))
            relatorio["midias_criadas"].append(entrada["original_name"])
        else:
            relatorio["midias_iguais"].append(entrada["original_name"])

    for entrada in dados.get("paginas", []):
        slug = entrada["slug"]
        pagina = (
            db.session.query(LandingPage)
            .filter(LandingPage.slug == slug, LandingPage.deleted_at.is_(None))
            .first()
        )
        if pagina is None:
            if aplicar:
                db.session.add(LandingPage(**entrada))
            relatorio["paginas_criadas"].append(slug or "(home)")
            continue

        mudou = [c for c in _CAMPOS_PAGINA if getattr(pagina, c) != entrada.get(c)]
        if not mudou:
            relatorio["paginas_iguais"].append(slug or "(home)")
            continue
        if aplicar:
            for c in mudou:
                setattr(pagina, c, entrada.get(c))
            pagina.content_version = (pagina.content_version or 0) + 1
        relatorio["paginas_atualizadas"].append(f"{slug or '(home)'} ({', '.join(mudou)})")

    for entrada in dados.get("categorias", []):
        nome = entrada["nome"]
        cat = (
            db.session.query(ReservaCategory)
            .filter(ReservaCategory.name == nome, ReservaCategory.deleted_at.is_(None))
            .first()
        )
        if cat is None:
            # Categoria é criada pelo operador, com fonte, itens e preço. Este
            # comando promove apresentação; inventar uma aqui seria criá-la
            # vazia e sem tarifa nenhuma.
            relatorio["categorias_nao_encontradas"].append(nome)
            continue

        mudou = []
        for campo in _CAMPOS_CATEGORIA:
            novo = entrada.get(campo)
            if campo.startswith(("check_in", "check_out", "same_day")):
                novo = _hora(novo)
            if getattr(cat, campo) != novo:
                mudou.append(campo)
                if aplicar:
                    setattr(cat, campo, novo)

        (relatorio["categorias_atualizadas"] if mudou else relatorio["categorias_iguais"]).append(
            f"{nome} ({', '.join(mudou)})" if mudou else nome
        )

    if aplicar:
        db.session.commit()
    else:
        db.session.rollback()

    return relatorio
