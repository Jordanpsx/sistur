-- Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved
--
-- Landing CMS — schema, outbox and LISTEN/NOTIFY wiring.
-- Target: PostgreSQL 16 (sistur-pg / pgvector:pg16).
--
-- Roles of the two mechanisms (they are NOT alternatives):
--   * sistur_revalidation_outbox  → DURABILITY. Written in the same transaction
--     as the content change, so a commit can never exist without its invalidation.
--   * pg_notify()                 → LATENCY. A wake-up ping so the worker drains
--     the outbox in milliseconds instead of waiting for the next poll tick.
--     NOTIFY is fire-and-forget: it is dropped if no listener is connected.
--     It must never be the only record that an invalidation is due.

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. landing_pages
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS sistur_landing_pages (
    id                BIGSERIAL   PRIMARY KEY,
    slug              TEXT        NOT NULL,
    locale            TEXT        NOT NULL DEFAULT 'pt-BR',
    status            TEXT        NOT NULL DEFAULT 'draft',

    seo_title         TEXT,
    meta_description  TEXT,
    og_image_url      TEXT,
    canonical_url     TEXT,
    noindex           BOOLEAN     NOT NULL DEFAULT FALSE,

    -- Semantic content only. Shape: {"blocks": [{"type": "...", "props": {...}}]}
    content_jsonb     JSONB       NOT NULL DEFAULT '{"blocks": []}'::jsonb,

    -- Bumped on every content write. Lets the API emit a cheap, stable ETag.
    content_version   INTEGER     NOT NULL DEFAULT 1,

    published_at      TIMESTAMPTZ,
    criado_em         TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at        TIMESTAMPTZ,

    CONSTRAINT ck_landing_status
        CHECK (status IN ('draft', 'published', 'archived')),

    -- Slug mirrors the legacy WordPress permalink path, stored WITHOUT leading or
    -- trailing slash. Home page is the empty string. Charset is restricted so a
    -- slug can never introduce path traversal or a protocol-relative URL.
    CONSTRAINT ck_landing_slug_shape
        CHECK (slug = '' OR slug ~ '^[a-z0-9]+(?:[-a-z0-9]+)*(?:/[a-z0-9]+(?:[-a-z0-9]+)*)*$'),

    -- Structural guard: content must be an object exposing a "blocks" ARRAY.
    CONSTRAINT ck_landing_content_shape
        CHECK (jsonb_typeof(content_jsonb) = 'object'
               AND jsonb_typeof(content_jsonb -> 'blocks') = 'array'),

    -- Defence in depth for the "no raw HTML in the database" rule. The primary
    -- control is block-schema validation in LandingPageService; this constraint
    -- only stops the most dangerous payloads from ever landing at rest.
    -- NOTE: Postgres ARE uses \y for a word boundary. \b means BACKSPACE here,
    -- so a \b in this pattern would silently never match and the guard would be
    -- dead code that still looks correct in review.
    CONSTRAINT ck_landing_no_markup
        CHECK (content_jsonb::text !~* '<\s*/?\s*(script|iframe|object|embed|style|link|svg)\y')
);

-- A slug is unique per locale only among live rows, so a soft-deleted page can
-- be superseded by a new one on the same URL.
CREATE UNIQUE INDEX IF NOT EXISTS uq_landing_slug_locale_live
    ON sistur_landing_pages (slug, locale)
    WHERE deleted_at IS NULL;

-- The public read path: slug + locale + published.
CREATE INDEX IF NOT EXISTS ix_landing_published
    ON sistur_landing_pages (slug, locale)
    WHERE deleted_at IS NULL AND status = 'published';

-- Supports block-level querying, e.g. "every page embedding reserva item 42".
CREATE INDEX IF NOT EXISTS ix_landing_content_gin
    ON sistur_landing_pages USING GIN (content_jsonb jsonb_path_ops);


-- ---------------------------------------------------------------------------
-- 2. Revalidation outbox
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS sistur_revalidation_outbox (
    id               BIGSERIAL   PRIMARY KEY,

    -- Idempotency key. Next.js dedupes on this, so a retry after a lost
    -- response can never double-invalidate.
    event_id         UUID        NOT NULL DEFAULT gen_random_uuid(),

    tags             TEXT[]      NOT NULL,
    paths            TEXT[]      NOT NULL DEFAULT '{}',

    entity_table     TEXT,
    entity_id        BIGINT,
    reason           TEXT,

    attempts         INTEGER     NOT NULL DEFAULT 0,
    next_attempt_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    delivered_at     TIMESTAMPTZ,
    last_error       TEXT,
    criado_em        TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT ck_outbox_tags_nonempty CHECK (cardinality(tags) > 0)
);

-- The drainer's hot path: undelivered rows that are due, oldest first.
CREATE INDEX IF NOT EXISTS ix_outbox_pending
    ON sistur_revalidation_outbox (next_attempt_at, id)
    WHERE delivered_at IS NULL;

-- Alerting query: anything stuck.
CREATE INDEX IF NOT EXISTS ix_outbox_stuck
    ON sistur_revalidation_outbox (criado_em)
    WHERE delivered_at IS NULL;


-- ---------------------------------------------------------------------------
-- 3. Trigger — enqueue + notify
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION sistur_landing_pages_revalidate()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_row     sistur_landing_pages%ROWTYPE;
    v_tags    TEXT[];
    v_paths   TEXT[];
    v_event   UUID;
    v_reason  TEXT;
BEGIN
    v_row := COALESCE(NEW, OLD);

    IF TG_OP = 'UPDATE' THEN
        -- Only fire when something a reader can actually observe changed.
        -- Without this, an unrelated column touch (or a no-op save from the
        -- Flask form) triggers a full page rebuild.
        IF  NEW.content_jsonb     IS NOT DISTINCT FROM OLD.content_jsonb
        AND NEW.seo_title         IS NOT DISTINCT FROM OLD.seo_title
        AND NEW.meta_description  IS NOT DISTINCT FROM OLD.meta_description
        AND NEW.og_image_url      IS NOT DISTINCT FROM OLD.og_image_url
        AND NEW.canonical_url     IS NOT DISTINCT FROM OLD.canonical_url
        AND NEW.noindex           IS NOT DISTINCT FROM OLD.noindex
        AND NEW.status            IS NOT DISTINCT FROM OLD.status
        AND NEW.slug              IS NOT DISTINCT FROM OLD.slug
        AND NEW.deleted_at        IS NOT DISTINCT FROM OLD.deleted_at
        THEN
            RETURN NULL;
        END IF;
        v_reason := 'update';
    ELSIF TG_OP = 'INSERT' THEN
        v_reason := 'insert';
    ELSE
        v_reason := 'delete';
    END IF;

    v_tags := ARRAY['page:' || v_row.slug, 'pages:index'];
    v_paths := ARRAY['/' || v_row.slug];

    -- If the slug itself moved, the OLD url must be invalidated too or the
    -- previous path keeps serving a stale page forever.
    IF TG_OP = 'UPDATE' AND NEW.slug IS DISTINCT FROM OLD.slug THEN
        v_tags  := v_tags  || ('page:' || OLD.slug);
        v_paths := v_paths || ('/' || OLD.slug);
    END IF;

    INSERT INTO sistur_revalidation_outbox (tags, paths, entity_table, entity_id, reason)
    VALUES (v_tags, v_paths, TG_TABLE_NAME, v_row.id, v_reason)
    RETURNING event_id INTO v_event;

    -- Wake the worker. Payload is deliberately tiny (the 8 kB NOTIFY ceiling is
    -- a hard error, and content must never travel on this channel).
    PERFORM pg_notify(
        'sistur_revalidate',
        json_build_object('event_id', v_event, 'table', TG_TABLE_NAME)::text
    );

    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_landing_pages_revalidate ON sistur_landing_pages;

CREATE TRIGGER trg_landing_pages_revalidate
    AFTER INSERT OR UPDATE OR DELETE ON sistur_landing_pages
    FOR EACH ROW
    EXECUTE FUNCTION sistur_landing_pages_revalidate();

COMMIT;
