# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
LandingPageService — leitura e escrita validada de landing pages estruturadas.

Este serviço é a fronteira de confiança do Landing CMS. Toda escrita — de um
formulário Flask ou de um agente de IA via PUT — passa por ``validar_conteudo``.

Regras não negociáveis:
  - Somente tipos de bloco presentes em BLOCK_SCHEMAS são aceitos.
  - Somente props declaradas no schema do bloco são aceitas (allowlist estrita).
  - Nenhuma string pode conter markup. O banco tem um CHECK como rede de
    segurança, mas a rejeição precisa acontecer AQUI, com mensagem útil.
  - Um bloco desconhecido é ERRO, não algo a ignorar: se o Next.js não sabe
    renderizar, a página sai quebrada em produção sem ninguém perceber.

BLOCK_SCHEMAS espelha src/components/blocks/registry.ts no repositório do
Next.js. Os dois precisam ser alterados juntos — ver o teste de contrato em
tests/test_landing_block_contract.py.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.core.audit import AuditService
from app.core.models import AuditAction
from app.extensions import db
from app.models.landing import LandingPage, LandingStatus
from app.services.base import BaseService

_AUDIT_MODULE = "landing_pages"
_SNAPSHOT_FIELDS = [
    "id", "slug", "locale", "status", "seo_title", "meta_description",
    "og_image_url", "canonical_url", "noindex", "content_version",
]

# Qualquer coisa que se pareça com uma tag HTML. Deliberadamente amplo: o campo
# é texto semântico, então um "<" seguido de letra nunca é legítimo.
_MARKUP_RE = re.compile(r"<\s*/?\s*[a-zA-Z]")

# Protocolos aceitos em props de URL. Bloqueia javascript:, data:, vbscript:.
# O (?!/) é essencial: sem ele, "//evil.com" passa como se fosse caminho local
# e vira um link protocol-relative para um host de terceiros.
_URL_RE = re.compile(r"^(?:https?://|/(?!/))")

_SLUG_RE = re.compile(r"^$|^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)*$")


class BlockValidationError(ValueError):
    """Conteúdo JSONB rejeitado. A mensagem aponta o caminho exato do erro."""


class LandingPageService(BaseService):
    """Regras de negócio do Landing CMS."""

    # ------------------------------------------------------------------
    # Contrato de blocos — espelha o registry do Next.js
    # ------------------------------------------------------------------
    # "req" = props obrigatórias, "opt" = opcionais, "url" = validar protocolo,
    # "rich" = lista de strings (parágrafos), "items" = schema de lista aninhada.
    BLOCK_SCHEMAS: dict[str, dict[str, Any]] = {
        "hero": {
            "req": {"title": str},
            "opt": {"subtitle": str, "image": str, "cta_label": str, "cta_href": str},
            "url": ["image", "cta_href"],
        },
        "feature_grid": {
            "req": {"items": list},
            "opt": {"title": str},
            "items": {
                "field": "items",
                "req": {"title": str},
                "opt": {"description": str, "icon": str, "image": str},
                "url": ["image"],
                "max": 12,
            },
        },
        "gallery": {
            "req": {"resource_id": int},
            "opt": {"title": str},
        },
        "rich_text": {
            "req": {"paragraphs": list},
            "opt": {"title": str},
            "rich": ["paragraphs"],
        },
        "cta_banner": {
            "req": {"title": str, "cta_label": str, "cta_href": str},
            "opt": {"subtitle": str},
            "url": ["cta_href"],
        },
        "faq": {
            "req": {"items": list},
            "opt": {"title": str},
            "items": {
                "field": "items",
                "req": {"question": str, "answer": str},
                "opt": {},
                "max": 30,
            },
        },
        # Seletor de experiência — a ponte entre a landing page e o funil.
        #
        # NÃO declara quais experiências existem: elas vêm do catálogo do Sistur,
        # filtradas por ter internal_slug. Listar as opções aqui significaria que
        # criar uma categoria nova exigiria editar conteúdo, e que desativar uma
        # deixaria um botão apontando para uma rota morta.
        "experience_selector": {
            "req": {},
            "opt": {"title": str, "subtitle": str},
        },
        # Tabela de preços — NUNCA guarda valor. Guarda apenas a referência ao
        # item (internal_slug) e qual faixa de dia exibir; o número vem do
        # Sistur em tempo de render.
        #
        # Existe porque a home do WordPress trazia preços digitados à mão em
        # campos ACF, e eles divergiram: o site anunciava R$ 35,00 para fim de
        # semana enquanto o motor cobrava R$ 40,00. Pelo CDC Art. 30 a
        # publicidade obriga o fornecedor. Preço em CMS é preço que desatualiza.
        "price_table": {
            "req": {"rows": list},
            "opt": {"title": str, "nota": str},
            "items": {
                "field": "rows",
                "req": {"slug": str, "label": str, "dia": str},
                "opt": {"prefixo": str},
                "enum": {"dia": ("semana", "fds", "feriado")},
                "max": 20,
            },
        },
    }

    # Faixas de dia aceitas em price_table.rows[].dia
    DIAS_VALIDOS = {"semana", "fds", "feriado"}

    MAX_BLOCKS = 40

    # ------------------------------------------------------------------
    # Leitura
    # ------------------------------------------------------------------

    @staticmethod
    def obter_publicada(slug: str, locale: str = "pt-BR") -> LandingPage | None:
        """Retorna a página publicada de um slug, ou None.

        Args:
            slug: Caminho sem barra inicial/final. Home = "".
            locale: Locale da página.

        Returns:
            LandingPage publicada e não deletada, ou None.
        """
        return (
            db.session.query(LandingPage)
            .filter(
                LandingPage.slug == slug,
                LandingPage.locale == locale,
                LandingPage.status == LandingStatus.published.value,
                LandingPage.deleted_at.is_(None),
            )
            .one_or_none()
        )

    @staticmethod
    def listar_slugs_publicados(locale: str = "pt-BR") -> list[dict[str, Any]]:
        """Slugs publicados — alimenta generateStaticParams e o sitemap."""
        rows = (
            db.session.query(
                LandingPage.slug,
                LandingPage.atualizado_em,
                LandingPage.noindex,
                LandingPage.nav_label,
                LandingPage.nav_order,
                LandingPage.seo_title,
            )
            .filter(
                LandingPage.locale == locale,
                LandingPage.status == LandingStatus.published.value,
                LandingPage.deleted_at.is_(None),
            )
            .order_by(LandingPage.nav_order, LandingPage.slug)
            .all()
        )
        return [
            {
                "slug": r.slug,
                "updated_at": r.atualizado_em.isoformat() if r.atualizado_em else None,
                "noindex": r.noindex,
                "title": r.seo_title,
                # Sem nav_label a página existe mas não aparece no menu.
                "nav_label": r.nav_label,
                "nav_order": r.nav_order,
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Validação
    # ------------------------------------------------------------------

    @classmethod
    def validar_conteudo(cls, content: Any) -> dict[str, Any]:
        """Valida o payload JSONB inteiro contra BLOCK_SCHEMAS.

        Args:
            content: Estrutura recebida do formulário ou do agente de IA.

        Returns:
            O conteúdo normalizado, seguro para persistir.

        Raises:
            BlockValidationError: Com o caminho exato do campo problemático.
        """
        if not isinstance(content, dict):
            raise BlockValidationError("content precisa ser um objeto JSON.")

        blocks = content.get("blocks")
        if not isinstance(blocks, list):
            raise BlockValidationError("content.blocks precisa ser uma lista.")
        if len(blocks) > cls.MAX_BLOCKS:
            raise BlockValidationError(
                f"content.blocks excede o máximo de {cls.MAX_BLOCKS} blocos."
            )

        return {"blocks": [cls._validar_bloco(b, i) for i, b in enumerate(blocks)]}

    @classmethod
    def _validar_bloco(cls, block: Any, idx: int) -> dict[str, Any]:
        onde = f"blocks[{idx}]"
        if not isinstance(block, dict):
            raise BlockValidationError(f"{onde} precisa ser um objeto.")

        tipo = block.get("type")
        if not isinstance(tipo, str) or tipo not in cls.BLOCK_SCHEMAS:
            conhecidos = ", ".join(sorted(cls.BLOCK_SCHEMAS))
            raise BlockValidationError(
                f"{onde}.type={tipo!r} é desconhecido. Tipos válidos: {conhecidos}."
            )

        schema = cls.BLOCK_SCHEMAS[tipo]
        props = block.get("props")
        if not isinstance(props, dict):
            raise BlockValidationError(f"{onde}.props precisa ser um objeto.")

        limpos = cls._validar_props(props, schema, f"{onde}.props")

        nested = schema.get("items")
        if nested:
            campo = nested["field"]
            itens = props.get(campo) or []
            if len(itens) > nested["max"]:
                raise BlockValidationError(
                    f"{onde}.props.{campo} excede o máximo de {nested['max']} itens."
                )
            limpos[campo] = [
                cls._validar_props(
                    item if isinstance(item, dict) else {},
                    nested,
                    f"{onde}.props.{campo}[{j}]",
                )
                for j, item in enumerate(itens)
            ]

        return {"type": tipo, "props": limpos}

    @classmethod
    def _validar_props(
        cls, props: dict, schema: dict[str, Any], onde: str
    ) -> dict[str, Any]:
        req: dict[str, type] = schema.get("req", {})
        opt: dict[str, type] = schema.get("opt", {})
        permitidas = set(req) | set(opt)

        desconhecidas = set(props) - permitidas
        if desconhecidas:
            raise BlockValidationError(
                f"{onde} tem props não permitidas: {', '.join(sorted(desconhecidas))}."
            )

        faltando = set(req) - set(props)
        if faltando:
            raise BlockValidationError(
                f"{onde} está sem props obrigatórias: {', '.join(sorted(faltando))}."
            )

        urls = set(schema.get("url", []))
        ricos = set(schema.get("rich", []))
        nested_field = (schema.get("items") or {}).get("field")

        limpos: dict[str, Any] = {}
        for chave, valor in props.items():
            if chave == nested_field:
                continue  # validado separadamente como lista aninhada

            esperado = req.get(chave) or opt.get(chave)
            # bool é subclasse de int em Python — rejeitar explicitamente.
            if esperado is int and isinstance(valor, bool):
                raise BlockValidationError(f"{onde}.{chave} precisa ser int, não bool.")
            if not isinstance(valor, esperado):
                raise BlockValidationError(
                    f"{onde}.{chave} precisa ser {esperado.__name__}, "
                    f"recebido {type(valor).__name__}."
                )

            if chave in ricos:
                for k, par in enumerate(valor):
                    if not isinstance(par, str):
                        raise BlockValidationError(f"{onde}.{chave}[{k}] precisa ser str.")
                    cls._rejeitar_markup(par, f"{onde}.{chave}[{k}]")
            elif isinstance(valor, str):
                cls._rejeitar_markup(valor, f"{onde}.{chave}")
                if chave in urls and not _URL_RE.match(valor):
                    raise BlockValidationError(
                        f"{onde}.{chave} precisa começar com http://, https:// ou /."
                    )

            enums: dict = schema.get("enum", {})
            if chave in enums and valor not in enums[chave]:
                aceitos = ", ".join(sorted(enums[chave]))
                raise BlockValidationError(
                    f"{onde}.{chave}={valor!r} é inválido. Aceitos: {aceitos}."
                )

            limpos[chave] = valor

        return limpos

    @staticmethod
    def _rejeitar_markup(valor: str, onde: str) -> None:
        if _MARKUP_RE.search(valor):
            raise BlockValidationError(
                f"{onde} contém markup. O banco armazena apenas texto semântico — "
                "a apresentação pertence aos componentes do Next.js."
            )

    @staticmethod
    def validar_slug(slug: str) -> str:
        """Normaliza e valida um slug (sem barras nas pontas; home = "")."""
        normalizado = (slug or "").strip().strip("/").lower()
        if not _SLUG_RE.match(normalizado):
            raise BlockValidationError(
                f"slug {slug!r} é inválido. Use apenas [a-z0-9-] separados por '/'."
            )
        return normalizado

    # ------------------------------------------------------------------
    # Escrita
    # ------------------------------------------------------------------

    @classmethod
    def salvar_conteudo(
        cls,
        slug: str,
        content: Any,
        *,
        locale: str = "pt-BR",
        seo: dict[str, Any] | None = None,
        publicar: bool | None = None,
        ator_id: int | None = None,
    ) -> LandingPage:
        """Cria ou atualiza uma página, validando antes de tocar no banco.

        O trigger ``trg_landing_pages_revalidate`` enfileira a invalidação na
        mesma transação — este serviço NÃO dispara webhook. Nunca chame o
        Next.js daqui: o commit e o POST não seriam atômicos.

        Args:
            slug: Caminho da página (normalizado internamente).
            content: Payload {"blocks": [...]} a ser validado.
            locale: Locale da página.
            seo: Campos de SEO a sobrescrever.
            publicar: True publica, False volta para rascunho, None mantém.
            ator_id: ID do funcionário responsável — obrigatório para auditoria.

        Returns:
            A LandingPage persistida.

        Raises:
            BlockValidationError: Se o slug ou o conteúdo forem inválidos.
        """
        slug = cls.validar_slug(slug)
        limpo = cls.validar_conteudo(content)

        page = (
            db.session.query(LandingPage)
            .filter(
                LandingPage.slug == slug,
                LandingPage.locale == locale,
                LandingPage.deleted_at.is_(None),
            )
            .one_or_none()
        )
        criando = page is None
        if criando:
            page = LandingPage(slug=slug, locale=locale, content_version=0)
            db.session.add(page)
            anterior = None
        else:
            anterior = cls._snapshot(page, _SNAPSHOT_FIELDS)

        page.content_jsonb = limpo
        page.content_version = (page.content_version or 0) + 1

        for campo in ("seo_title", "meta_description", "og_image_url", "canonical_url", "noindex"):
            if seo and campo in seo:
                setattr(page, campo, seo[campo])

        if publicar is True:
            page.status = LandingStatus.published.value
            page.published_at = page.published_at or datetime.now(timezone.utc)
        elif publicar is False:
            page.status = LandingStatus.draft.value

        # flush antes do snapshot para que page.id exista no caso de criação.
        db.session.flush()

        AuditService.log(
            AuditAction.create if criando else AuditAction.update,
            _AUDIT_MODULE,
            entity_id=page.id,
            previous_state=anterior,
            new_state=cls._snapshot(page, _SNAPSHOT_FIELDS),
            actor_id=ator_id,
        )

        db.session.commit()
        return page
