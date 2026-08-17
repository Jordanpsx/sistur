# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""
Modelos do Landing CMS — páginas estruturadas em JSONB e outbox de revalidação.

Princípio: o banco guarda apenas conteúdo SEMÂNTICO. Nenhum HTML, nenhum CSS,
nenhum nome de classe Tailwind. O Next.js é o único dono da apresentação.

Ver ``docs/landing_cms/schema.sql`` para os índices, constraints e o trigger
de revalidação — eles são criados via migration Alembic, não por este arquivo.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from app.extensions import db

# Os testes rodam em SQLite in-memory (TestingConfig) e o compilador do SQLite
# não sabe renderizar JSONB, ARRAY nem UUID. Sem estas variantes, o
# ``db.create_all()`` do fixture quebra a suíte INTEIRA — não só os testes
# deste módulo. Em Postgres (produção e staging) os tipos nativos são usados;
# em SQLite cai para JSON/Text, que basta para os testes de serviço.
_JSONB = db.JSON().with_variant(JSONB(), "postgresql")
_TEXT_ARRAY = db.JSON().with_variant(ARRAY(db.Text), "postgresql")
_UUID = db.String(36).with_variant(UUID(as_uuid=True), "postgresql")

# SQLite só auto-incrementa uma coluna declarada exatamente INTEGER PRIMARY KEY;
# um BIGINT PK fica NULL e o INSERT quebra. Produção é Postgres, mas a suíte de
# testes roda em SQLite in-memory, então a PK precisa da variante.
_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class LandingStatus(str, enum.Enum):
    """Ciclo de vida de uma landing page."""

    draft = "draft"
    published = "published"
    archived = "archived"


class LandingPage(db.Model):
    """Página pública renderizada pelo Next.js a partir de JSONB estruturado.

    slug: caminho da URL SEM barra inicial ou final. A home é a string vazia.
        Espelha exatamente o permalink legado do WordPress — ver o mapa de
        redirects em docs/landing_cms/permalink_map.csv.
    content_jsonb: {"blocks": [{"type": ..., "props": {...}}]}. O contrato de
        cada bloco vive em LandingPageService.BLOCK_SCHEMAS e precisa espelhar
        o registry de componentes do Next.js.
    content_version: incrementado a cada escrita de conteúdo. Serve de ETag
        barato para o endpoint público.
    """

    __tablename__ = "sistur_landing_pages"

    # Declarados aqui para que o autogenerate NÃO os proponha como removidos.
    # `.ddl_if(dialect='postgresql')` é obrigatório: a sintaxe é específica do
    # Postgres (::text, !~*, \y, jsonb_typeof) e o create_all() da suíte roda em
    # SQLite, que não a parseia — sem a guarda, a suíte INTEIRA quebra.
    # Foram criados por DDL manual na migration b937ac8c5a82; enquanto não
    # estavam no modelo, todo `flask db migrate` gerava um drop silencioso de
    # cada guarda — ver o cabeçalho de 85b78ec217a6.
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_landing_status",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            r"slug = '' OR slug ~ '^[a-z0-9]+(?:[-a-z0-9]+)*(?:/[a-z0-9]+(?:[-a-z0-9]+)*)*$'",
            name="ck_landing_slug_shape",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "jsonb_typeof(content_jsonb) = 'object' "
            "AND jsonb_typeof(content_jsonb -> 'blocks') = 'array'",
            name="ck_landing_content_shape",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            r"content_jsonb::text !~* '<\s*/?\s*(script|iframe|object|embed|style|link|svg)\y'",
            name="ck_landing_no_markup",
        ).ddl_if(dialect="postgresql"),
        Index(
            "uq_landing_slug_locale_live", "slug", "locale",
            unique=True, postgresql_where=text("deleted_at IS NULL"),
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_landing_published", "slug", "locale",
            postgresql_where=text("deleted_at IS NULL AND status = 'published'"),
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_landing_content_gin", "content_jsonb",
            postgresql_using="gin", postgresql_ops={"content_jsonb": "jsonb_path_ops"},
        ).ddl_if(dialect="postgresql"),
    )

    id = db.Column(_PK, primary_key=True)
    slug = db.Column(db.Text, nullable=False)
    locale = db.Column(db.Text, nullable=False, default="pt-BR")
    status = db.Column(
        db.Text,
        nullable=False,
        default=LandingStatus.draft.value,
        index=True,
    )

    seo_title = db.Column(db.Text, nullable=True)
    meta_description = db.Column(db.Text, nullable=True)
    og_image_url = db.Column(db.Text, nullable=True)
    canonical_url = db.Column(db.Text, nullable=True)
    noindex = db.Column(db.Boolean, nullable=False, default=False)

    # JSONB em Postgres — habilita índice GIN e operadores de contenção.
    content_jsonb = db.Column(
        _JSONB,
        nullable=False,
        default=lambda: {"blocks": []},
    )
    content_version = db.Column(db.Integer, nullable=False, default=1)

    # Navegação. Uma página entra no menu declarando um rótulo; sem rótulo, ela
    # existe e é indexável mas não aparece na navegação.
    #
    # Fica aqui e não no content_jsonb porque navegação é propriedade da página
    # perante o site, não conteúdo dela — e porque o menu precisa ser montado
    # lendo o índice, sem carregar o corpo de cada página.
    nav_label = db.Column(db.Text, nullable=True)
    nav_order = db.Column(db.Integer, nullable=False, default=0)

    published_at = db.Column(db.DateTime(timezone=True), nullable=True)
    criado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    atualizado_em = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<LandingPage id={self.id} slug={self.slug!r} status={self.status}>"

    @property
    def etag(self) -> str:
        """ETag estável — muda somente quando o conteúdo publicado muda."""
        return f'W/"lp-{self.id}-{self.content_version}"'

    def to_public_dict(self) -> dict:
        """Payload consumido pelo Next.js. Somente campos públicos."""
        return {
            "slug": self.slug,
            "locale": self.locale,
            "seo": {
                "title": self.seo_title,
                "description": self.meta_description,
                "og_image": self.og_image_url,
                "canonical": self.canonical_url,
                "noindex": self.noindex,
            },
            "content": self.content_jsonb or {"blocks": []},
            "version": self.content_version,
            "published_at": (
                self.published_at.isoformat() if self.published_at else None
            ),
        }


class RevalidationOutbox(db.Model):
    """Fila durável de invalidações de cache.

    Escrita na MESMA transação da mudança de conteúdo (via trigger no Postgres),
    de modo que um commit nunca pode existir sem sua invalidação correspondente.
    O ``pg_notify`` associado é apenas um sinal de baixa latência — ele é
    descartado se ninguém estiver escutando e NUNCA é a fonte da verdade.
    """

    __tablename__ = "sistur_revalidation_outbox"

    __table_args__ = (
        CheckConstraint(
            "cardinality(tags) > 0", name="ck_outbox_tags_nonempty"
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_outbox_pending", "next_attempt_at", "id",
            postgresql_where=text("delivered_at IS NULL"),
        ).ddl_if(dialect="postgresql"),
        Index(
            "ix_outbox_stuck", "criado_em",
            postgresql_where=text("delivered_at IS NULL"),
        ).ddl_if(dialect="postgresql"),
    )

    id = db.Column(_PK, primary_key=True)
    event_id = db.Column(_UUID, nullable=False)

    tags = db.Column(_TEXT_ARRAY, nullable=False)
    paths = db.Column(_TEXT_ARRAY, nullable=False, default=list)

    entity_table = db.Column(db.Text, nullable=True)
    entity_id = db.Column(db.BigInteger, nullable=True)
    reason = db.Column(db.Text, nullable=True)

    attempts = db.Column(db.Integer, nullable=False, default=0)
    next_attempt_at = db.Column(db.DateTime(timezone=True), nullable=False)
    delivered_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    criado_em = db.Column(db.DateTime(timezone=True), nullable=False)

    def __repr__(self) -> str:
        return f"<RevalidationOutbox id={self.id} tags={self.tags} delivered={bool(self.delivered_at)}>"
