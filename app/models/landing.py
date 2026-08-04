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

    id = db.Column(db.BigInteger, primary_key=True)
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

    id = db.Column(db.BigInteger, primary_key=True)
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
