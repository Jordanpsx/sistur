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
    "nav_label", "nav_order",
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


# Ícones lineares que o site sabe desenhar. É contrato, como os tipos de bloco:
# a mesma lista existe no Next (`src/components/ui/icone.tsx`). Nome e não
# emoji porque o emoji fica colorido, muda de desenho a cada sistema e não
# segue a cor da página — e era digitado dentro do título, misturado ao texto.
ICONES_VALIDOS: tuple[str, ...] = (
    "agua", "gastronomia", "camping", "wifi", "trilha", "sol",
    "som", "silencio", "pet", "vidro", "calendario", "horario",
    "familia", "seguranca", "info",
)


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
            # "aviso": uma linha operacional abaixo do botão ("Fechado às
            # quartas-feiras"). É o que evita alguém dirigir 65 km até um portão
            # fechado, e horário muda sem deploy — por isso é conteúdo.
            "opt": {
                "subtitle": str, "image": str, "cta_label": str, "cta_href": str,
                "aviso": str,
            },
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
                "enum": {"icon": ICONES_VALIDOS},
                "max": 12,
            },
        },
        # Galeria — as fotos vêm da biblioteca de mídia pela etiqueta, não são
        # listadas aqui. Subir ou apagar uma foto com a etiqueta muda a galeria
        # sem editar a página. (Antes pedia um resource_id do Reservas que o
        # site nunca chegou a desenhar; nenhuma página o usava.)
        "gallery": {
            "req": {"tag": str},
            "opt": {"title": str, "subtitle": str},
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
                "opt": {"icon": str},
                "enum": {"icon": ICONES_VALIDOS},
                "max": 30,
            },
        },
        # Perguntas frequentes — pergunta e resposta em sanfona, no fim da
        # página. Separado do "faq", que hoje desenha o painel de regras e
        # avisos: são duas leituras diferentes (uma se abre, a outra se varre
        # de relance) e a mesma lista não serve às duas.
        "perguntas_frequentes": {
            "req": {"items": list},
            "opt": {"title": str, "subtitle": str},
            "items": {
                "field": "items",
                "req": {"question": str, "answer": str},
                "opt": {},
                "max": 20,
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
        # Avaliações do Google — só o título é conteúdo. Nota, total e trechos
        # vêm do Google em tempo de render; uma nota digitada aqui envelheceria
        # e o site anunciaria uma avaliação que não é mais a real.
        "google_reviews": {
            "req": {},
            "opt": {"title": str, "subtitle": str},
        },
        # Planeje sua visita — mapa, endereço e rotas (fatos fixos do código, os
        # mesmos do JSON-LD) ao lado das regras da casa, que são conteúdo.
        # Separado das avaliações: onde fica e o que se pode levar são dúvidas
        # de quem já decidiu ir; prova social é para quem ainda está decidindo.
        "plan_visit": {
            "req": {"items": list},
            "opt": {"title": str, "subtitle": str, "rules_title": str},
            "items": {
                "field": "items",
                "req": {"question": str, "answer": str},
                "opt": {"icon": str},
                "enum": {"icon": ICONES_VALIDOS},
                "max": 12,
            },
        },
        # O que você encontra aqui — cartões com foto (ou ícone) e um selo curto
        # que diz a condição de cada coisa: "Incluso no ingresso", "Pago à parte
        # · só aos domingos", "Outra atração". Tipo próprio, e não o
        # feature_grid, porque o feature_grid com fotos já desenha a galeria da
        # página /fotos e não deve mudar por causa da home.
        "attractions": {
            "req": {"items": list},
            "opt": {"title": str, "subtitle": str},
            "items": {
                "field": "items",
                "req": {"title": str},
                "opt": {"description": str, "image": str, "icon": str, "selo": str},
                "url": ["image"],
                "enum": {"icon": ICONES_VALIDOS},
                "max": 12,
            },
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

    @staticmethod
    def listar_para_admin(locale: str = "pt-BR") -> list[LandingPage]:
        """Todas as páginas não deletadas, inclusive rascunhos.

        Diferente de ``listar_slugs_publicados``, que só enxerga o que está no ar:
        a tela de edição precisa mostrar o rascunho que ainda não foi publicado.

        Args:
            locale: Locale das páginas.

        Returns:
            Páginas ordenadas por posição no menu e depois por slug.
        """
        return (
            db.session.query(LandingPage)
            .filter(
                LandingPage.locale == locale,
                LandingPage.deleted_at.is_(None),
            )
            .order_by(LandingPage.nav_order, LandingPage.slug)
            .all()
        )

    @classmethod
    def obter_para_edicao(cls, slug: str, locale: str = "pt-BR") -> LandingPage | None:
        """Retorna uma página em qualquer status, para edição.

        Args:
            slug: Caminho da página (normalizado internamente).
            locale: Locale da página.

        Returns:
            LandingPage não deletada, ou None.

        Raises:
            BlockValidationError: Se o slug for malformado.
        """
        return (
            db.session.query(LandingPage)
            .filter(
                LandingPage.slug == cls.validar_slug(slug),
                LandingPage.locale == locale,
                LandingPage.deleted_at.is_(None),
            )
            .one_or_none()
        )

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
        nav: dict[str, Any] | None = None,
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
            nav: ``nav_label`` e ``nav_order``. Sem ``nav_label`` a página
                existe e é acessível, mas não aparece no menu.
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

        for campo in ("nav_label", "nav_order"):
            if nav and campo in nav:
                setattr(page, campo, nav[campo])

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

    # ------------------------------------------------------------------
    # Edição bloco a bloco — o que a tela do admin usa
    # ------------------------------------------------------------------
    #
    # A tela edita um bloco por vez, mas o banco guarda a página inteira num
    # JSONB. Estes métodos leem o conteúdo atual, trocam um bloco e regravam
    # tudo por ``salvar_conteudo``, de modo que a validação continua sendo a
    # mesma para o formulário e para a API.
    #
    # ``versao_esperada`` é o travamento otimista. Sem ele, duas abas abertas na
    # mesma página se sobrescreveriam em silêncio: a segunda a salvar gravaria
    # o conteúdo que carregou, apagando o que a primeira acabou de fazer.

    @classmethod
    def _carregar_blocos(
        cls, slug: str, locale: str, versao_esperada: int | None
    ) -> tuple[LandingPage, list[dict[str, Any]]]:
        """Carrega a página e seus blocos, conferindo a versão.

        Args:
            slug: Caminho da página.
            locale: Locale da página.
            versao_esperada: ``content_version`` que a tela carregou, ou None
                para pular a checagem.

        Returns:
            Tupla (página, lista de blocos — cópia rasa, segura para mutar).

        Raises:
            BlockValidationError: Se a página não existir ou tiver mudado.
        """
        page = cls.obter_para_edicao(slug, locale)
        if page is None:
            raise BlockValidationError("Página não encontrada.")
        if versao_esperada is not None and page.content_version != versao_esperada:
            raise BlockValidationError(
                "Esta página foi alterada por outra pessoa enquanto você editava. "
                "Recarregue e refaça a alteração."
            )
        return page, list((page.content_jsonb or {}).get("blocks", []))

    @classmethod
    def salvar_bloco(
        cls,
        slug: str,
        indice: int,
        campos: dict[str, Any],
        *,
        locale: str = "pt-BR",
        versao_esperada: int | None = None,
        ator_id: int | None = None,
    ) -> LandingPage:
        """Substitui um bloco pela versão enviada do formulário.

        Args:
            slug: Caminho da página.
            indice: Posição do bloco (0-based).
            campos: Bloco já montado, no formato ``{"type": …, "props": {…}}``.
            locale: Locale da página.
            versao_esperada: ``content_version`` carregado pela tela.
            ator_id: Funcionário responsável — obrigatório para auditoria.

        Returns:
            A LandingPage persistida.

        Raises:
            BlockValidationError: Se o índice não existir ou o bloco for inválido.
        """
        page, blocos = cls._carregar_blocos(slug, locale, versao_esperada)
        if not 0 <= indice < len(blocos):
            raise BlockValidationError(f"Bloco {indice} não existe nesta página.")
        blocos[indice] = campos
        return cls.salvar_conteudo(
            slug, {"blocks": blocos}, locale=locale, ator_id=ator_id
        )

    @classmethod
    def adicionar_bloco(
        cls,
        slug: str,
        tipo: str,
        *,
        locale: str = "pt-BR",
        versao_esperada: int | None = None,
        ator_id: int | None = None,
    ) -> tuple[LandingPage, int]:
        """Acrescenta um bloco vazio do tipo pedido ao fim da página.

        O bloco nasce com as props obrigatórias preenchidas com um texto
        provisório: um bloco realmente vazio não passaria na própria validação,
        e a alternativa — salvar só depois de preencher — deixaria o operador
        sem ver o bloco na lista enquanto edita.

        Args:
            slug: Caminho da página.
            tipo: Tipo de bloco, presente em BLOCK_SCHEMAS.
            locale: Locale da página.
            versao_esperada: ``content_version`` carregado pela tela.
            ator_id: Funcionário responsável.

        Returns:
            Tupla (página persistida, índice do bloco criado).

        Raises:
            BlockValidationError: Se o tipo for desconhecido ou o limite estourar.
        """
        schema = cls.BLOCK_SCHEMAS.get(tipo)
        if schema is None:
            raise BlockValidationError(f"Tipo de bloco desconhecido: {tipo}.")

        page, blocos = cls._carregar_blocos(slug, locale, versao_esperada)
        if len(blocos) >= cls.MAX_BLOCKS:
            raise BlockValidationError(
                f"A página já tem {cls.MAX_BLOCKS} blocos, que é o limite."
            )

        # Props de URL não aceitam texto livre, então o provisório delas precisa
        # ser uma URL válida — "A preencher" reprovaria na própria validação.
        urls = set(schema.get("url", []))
        props: dict[str, Any] = {}
        for prop, tipo_py in schema.get("req", {}).items():
            if tipo_py is list:
                props[prop] = cls._item_provisorio(schema)
            elif tipo_py is int:
                props[prop] = 0
            elif prop in urls:
                props[prop] = "/"
            else:
                props[prop] = "A preencher"

        blocos.append({"type": tipo, "props": props})
        page = cls.salvar_conteudo(
            slug, {"blocks": blocos}, locale=locale, ator_id=ator_id
        )
        return page, len(blocos) - 1

    @classmethod
    def _item_provisorio(cls, schema: dict[str, Any]) -> list[dict[str, Any]]:
        """Monta a lista inicial de uma prop de lista, com um item preenchido.

        Args:
            schema: Schema do bloco que contém a declaração ``items``.

        Returns:
            Lista com um item provisório, ou lista com um texto se a prop for
            de texto corrido (``rich``).
        """
        item_schema = schema.get("items")
        if item_schema is None:
            return ["A preencher"]
        item: dict[str, Any] = {}
        for prop, tipo_py in item_schema.get("req", {}).items():
            enum = item_schema.get("enum", {}).get(prop)
            item[prop] = enum[0] if enum else ("" if tipo_py is str else 0)
        return [item]

    @classmethod
    def remover_bloco(
        cls,
        slug: str,
        indice: int,
        *,
        locale: str = "pt-BR",
        versao_esperada: int | None = None,
        ator_id: int | None = None,
    ) -> LandingPage:
        """Remove um bloco da página.

        Args:
            slug: Caminho da página.
            indice: Posição do bloco (0-based).
            locale: Locale da página.
            versao_esperada: ``content_version`` carregado pela tela.
            ator_id: Funcionário responsável.

        Returns:
            A LandingPage persistida.

        Raises:
            BlockValidationError: Se o índice não existir.
        """
        page, blocos = cls._carregar_blocos(slug, locale, versao_esperada)
        if not 0 <= indice < len(blocos):
            raise BlockValidationError(f"Bloco {indice} não existe nesta página.")
        blocos.pop(indice)
        return cls.salvar_conteudo(
            slug, {"blocks": blocos}, locale=locale, ator_id=ator_id
        )

    @classmethod
    def mover_bloco(
        cls,
        slug: str,
        indice: int,
        direcao: int,
        *,
        locale: str = "pt-BR",
        versao_esperada: int | None = None,
        ator_id: int | None = None,
    ) -> LandingPage:
        """Troca um bloco de lugar com o vizinho.

        Mover para fora das pontas é ignorado em silêncio, não é erro: o botão
        "subir" do primeiro bloco simplesmente não faz nada.

        Args:
            slug: Caminho da página.
            indice: Posição atual do bloco (0-based).
            direcao: -1 para subir, +1 para descer.
            locale: Locale da página.
            versao_esperada: ``content_version`` carregado pela tela.
            ator_id: Funcionário responsável.

        Returns:
            A LandingPage persistida.

        Raises:
            BlockValidationError: Se o índice não existir.
        """
        page, blocos = cls._carregar_blocos(slug, locale, versao_esperada)
        if not 0 <= indice < len(blocos):
            raise BlockValidationError(f"Bloco {indice} não existe nesta página.")

        destino = indice + direcao
        if not 0 <= destino < len(blocos):
            return page

        blocos[indice], blocos[destino] = blocos[destino], blocos[indice]
        return cls.salvar_conteudo(
            slug, {"blocks": blocos}, locale=locale, ator_id=ator_id
        )

    # ------------------------------------------------------------------
    # Tradução formulário → bloco
    # ------------------------------------------------------------------

    @classmethod
    def bloco_de_formulario(cls, tipo: str, form: dict[str, str]) -> dict[str, Any]:
        """Monta um bloco a partir dos campos achatados de um formulário HTML.

        HTML não sabe enviar estrutura aninhada, então listas viajam com o nome
        ``<prop>__<índice>__<campo>`` (ex.: ``rows__0__slug``). Este método
        remonta o objeto; quem valida continua sendo ``validar_conteudo``.

        Campos vazios são descartados em vez de virarem string vazia — uma prop
        opcional ausente e uma prop opcional em branco devem produzir a mesma
        página, e um ``""`` gravado apareceria como parágrafo fantasma.

        Args:
            tipo: Tipo de bloco, presente em BLOCK_SCHEMAS.
            form: Campos do formulário já achatados (``request.form.to_dict()``).

        Returns:
            Bloco no formato ``{"type": ..., "props": {...}}``, pronto para
            ``salvar_bloco``.

        Raises:
            BlockValidationError: Se o tipo for desconhecido.
        """
        schema = cls.BLOCK_SCHEMAS.get(tipo)
        if schema is None:
            raise BlockValidationError(f"Tipo de bloco desconhecido: {tipo}.")

        props: dict[str, Any] = {}
        listas = set(schema.get("rich", []))
        item_schema = schema.get("items")
        campo_itens = item_schema.get("field") if item_schema else None

        for prop, tipo_py in {**schema.get("req", {}), **schema.get("opt", {})}.items():
            if prop == campo_itens:
                props[prop] = cls._itens_de_formulario(prop, item_schema, form)
            elif prop in listas:
                # Uma linha do textarea = um parágrafo. Linhas em branco somem.
                bruto = form.get(prop, "")
                props[prop] = [ln.strip() for ln in bruto.splitlines() if ln.strip()]
            elif tipo_py is int:
                valor = form.get(prop, "").strip()
                if valor:
                    try:
                        props[prop] = int(valor)
                    except ValueError:
                        raise BlockValidationError(
                            f"{prop}: informe um número inteiro."
                        ) from None
            else:
                valor = form.get(prop, "").strip()
                if valor:
                    props[prop] = valor

        return {"type": tipo, "props": props}

    @staticmethod
    def _itens_de_formulario(
        prop: str, item_schema: dict[str, Any], form: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Remonta a lista aninhada de um bloco a partir do formulário.

        Args:
            prop: Nome da prop de lista (ex.: ``rows``).
            item_schema: Declaração ``items`` do schema do bloco.
            form: Campos achatados do formulário.

        Returns:
            Lista de itens, na ordem dos índices do formulário.
        """
        campos = list(item_schema.get("req", {})) + list(item_schema.get("opt", {}))
        prefixo = f"{prop}__"

        indices: set[int] = set()
        for chave in form:
            if not chave.startswith(prefixo):
                continue
            partes = chave[len(prefixo) :].split("__", 1)
            if len(partes) == 2 and partes[0].isdigit():
                indices.add(int(partes[0]))

        itens: list[dict[str, Any]] = []
        for i in sorted(indices):
            item = {
                campo: form.get(f"{prefixo}{i}__{campo}", "").strip()
                for campo in campos
                if form.get(f"{prefixo}{i}__{campo}", "").strip()
            }
            # Uma linha em que tudo foi apagado é uma remoção, não um item vazio.
            if item:
                itens.append(item)
        return itens
