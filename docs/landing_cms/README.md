# Landing CMS — Structured JSONB Headless Model

Phase 1 of the headless migration. Sistur stores **semantic content only**; Next.js owns
100% of presentation. No `.tsx` or `.html` file is ever written by a human editor or an AI
agent to publish content — content is data, so a publish cannot produce a syntax error and
does not require a redeploy.

---

## 1. Why this shape

| Concern | How this design answers it |
|---|---|
| AI edits breaking the build | Agents write JSONB through a validated API. They cannot reach `.tsx`. |
| Syntax-error downtime | Content is data. A bad block is rejected at write time with a field path. |
| Slow deploy cycle | Publishing invalidates a cache tag. No rebuild, no container restart. |
| XSS via content | No markup accepted: service-layer rejection + DB `CHECK` + React escaping. |
| Stale prices/images | Outbox + `LISTEN/NOTIFY` → HMAC webhook → `revalidateTag`. |

---

## 2. Components

| File | Role |
|---|---|
| `docs/landing_cms/schema.sql` | Tables, constraints, indexes, trigger, `pg_notify` |
| `app/models/landing.py` | `LandingPage`, `RevalidationOutbox` |
| `app/services/landing_page_service.py` | Block validation — the trust boundary |
| `app/blueprints/api_public/routes.py` | `GET /api/public/pages[/<slug>]` |
| `app/workers/revalidation_worker.py` | Drains the outbox, signs and POSTs |
| `tests/test_landing_block_contract.py` | Guards Python ↔ TypeScript drift |

Next.js side (`sistur-web`):

| File | Role |
|---|---|
| `src/lib/sistur/tags.ts` | Cache tag registry |
| `src/lib/sistur/pages.ts` | Typed fetchers + Zod contract |
| `src/app/(public)/[[...slug]]/page.tsx` | Catch-all ISR renderer |
| `src/components/blocks/index.tsx` | Block → component registry |
| `src/app/api/revalidate/route.ts` | HMAC-verified webhook receiver |

---

## 3. Invalidation flow

```
Editor (Flask form)  ──┐
AI agent (PUT /pages) ─┴─▶ LandingPageService.salvar_conteudo()
                              │  validates blocks, rejects markup
                              ▼
                        UPDATE sistur_landing_pages           ─┐
                              │ (trigger, SAME transaction)    │ atomic
                        INSERT sistur_revalidation_outbox     ─┘
                              │
                        pg_notify('sistur_revalidate', {event_id})   ← wake-up only
                              │
                        revalidation_worker  (separate container)
                              │  SELECT ... FOR UPDATE SKIP LOCKED
                              │  coalesce tags across the batch
                              ▼
                        POST /api/revalidate  + X-Sistur-Signature (HMAC-SHA256)
                              │
                        revalidateTag('page:<slug>')  →  live in < 1s
```

### The two mechanisms are not alternatives

- **Outbox = durability.** Written in the same transaction as the content change, so a
  commit can never exist without its pending invalidation.
- **NOTIFY = latency.** A wake-up ping. It is dropped when no listener is connected and is
  never the only record that work is due. The worker's `POLL_INTERVAL` covers lost pings.

Using NOTIFY alone would lose every invalidation that fires while the worker is restarting.

---

## 4. ⚠️ The worker must not run inside Gunicorn

Sistur runs `gunicorn -k eventlet --workers 1`, and `wsgi.py` calls `eventlet.monkey_patch()`.

`psycopg[binary]` talks to Postgres through libpq — a C socket that eventlet **cannot**
instrument. A blocking `LISTEN` inside the Gunicorn worker would block the process's only
greenthread and freeze **the entire ERP**, not just the landing pages. The same applies to
an APScheduler job doing blocking DB reads on the notify channel.

The worker therefore runs as its own container with its own connection and no eventlet.

```yaml
  revalidation-worker:
    build: .
    restart: unless-stopped          # do not repeat the missing-restart-policy problem
    command: python -m app.workers.revalidation_worker
    depends_on:
      - sistur-pg
    environment:
      - DATABASE_URL=${DATABASE_URL}
      - REVALIDATE_URL=${REVALIDATE_URL}
      - REVALIDATE_SECRET=${REVALIDATE_SECRET}
      - REVALIDATE_POLL_INTERVAL=15
    networks:
      - default
      - rede_integrada_ia
```

---

## 5. Endpoints

### `GET /api/public/pages/<path:slug>`

`<path:slug>` (not `<string:slug>`) is required: legacy WordPress permalinks are nested,
and `<string:>` does not match slashes — every nested legacy URL would 404 and lose its
ranking. The home page is served by `GET /api/public/pages/` (empty slug).

| Response | Meaning |
|---|---|
| `200` | Payload + `ETag` + `Cache-Control: s-maxage=300, stale-while-revalidate=86400` |
| `304` | `If-None-Match` matched the current `content_version` |
| `404` | Not published, soft-deleted, or malformed slug (deliberately not `400`) |

```json
{
  "slug": "turismo/cachoeira",
  "locale": "pt-BR",
  "seo": { "title": "...", "description": "...", "og_image": null,
           "canonical": null, "noindex": false },
  "content": { "blocks": [ { "type": "hero", "props": { "title": "..." } } ] },
  "version": 7,
  "published_at": "2026-08-04T10:00:00+00:00"
}
```

### `GET /api/public/pages`

Published slugs — drives `generateStaticParams` and the sitemap.

---

## 6. Block contract

`LandingPageService.BLOCK_SCHEMAS` (Python) must equal the Zod union in `pages.ts` and the
`switch` in `components/blocks/index.tsx`. Three files, one contract.

Current types: `hero`, `feature_grid`, `gallery`, `rich_text`, `cta_banner`, `faq`,
`perguntas_frequentes`, `experience_selector`, `price_table`, `google_reviews`, `plan_visit`,
`attractions`.

`faq` and `perguntas_frequentes` both hold question/answer pairs but read differently:
`faq` renders the flat "house rules" panel (one line icon per rule, all visible at a
glance), while `perguntas_frequentes` renders an accordion where each answer opens on
click, plus FAQPage JSON-LD built from the same published text.

`hero` accepts an optional `aviso`: one short operational line under the button ("Fechado às
quartas-feiras"). Opening days change without a deploy, so they live in content.

`gallery` takes a media-library `tag` (plus optional `title`/`subtitle`) and shows every
image carrying that tag, newest first. It replaced an unimplemented `resource_id` prop that
no page used.

`google_reviews` takes only `title`/`subtitle`; the Google rating, count and 4–5-star
excerpts are fetched from the Google Places API at render time. Without
`GOOGLE_PLACES_API_KEY` it renders a plain link to the Google reviews, with no number.

`plan_visit` renders the map, address and route buttons (fixed in the Next.js code, shared
with the JSON-LD) next to the house rules, which are content (`items`, with icons).

`attractions` are cards with an optional photo or icon and a short `selo` stating each
item's condition ("Incluso no ingresso", "Pago à parte"). It is its own type so that the
photo `feature_grid` used by /fotos keeps its layout.

Adding a block means changing all three **plus** the test that guards them:

```bash
docker exec sistur-teste-sistur-flask-1 \
  python -m pytest tests/test_landing_block_contract.py -v
```

Rules enforced on write:
- Unknown `type` → rejected (**not** ignored — a silently dropped block renders an empty page)
- Undeclared prop → rejected (strict allowlist)
- Any `<tag`-like string in any prop → rejected
- URL props must match `^(?:https?://|/(?!/))` — blocks `javascript:`, `data:`, and
  protocol-relative `//evil.com`

---

## 7. Deployment order

The trigger and constraints are **not** produced by `flask db migrate` — Alembic autogenerate
does not emit triggers, functions, or partial indexes. Generate the table migration, then
paste the trigger/function/`CHECK` blocks from `schema.sql` into the migration's `upgrade()`
with a matching `downgrade()`.

```bash
cd /root/apps/sistur-teste && docker compose up -d --build
docker exec sistur-teste-sistur-flask-1 flask db migrate -m "landing cms + revalidation outbox"
docker exec sistur-teste-sistur-flask-1 ls -t migrations/versions/ | head -1
docker cp sistur-teste-sistur-flask-1:/app/migrations/versions/<file>.py ./migrations/versions/
# → hand-add the trigger, function and CHECK constraints from schema.sql
docker exec sistur-teste-sistur-flask-1 flask db upgrade
git add app/ docs/ tests/ migrations/ && git commit && git push origin develop
```

Never let a rebuild run between `flask db migrate` and the `docker cp` — see
`.claude/skills/migration.md` (ghost revisions).

---

## 8. Verification performed

Validated against a throwaway PostgreSQL 16 database on `sistur-teste-sistur-pg-1`
(dropped afterwards; the staging schema was never touched):

- Schema applies clean; 50-row bulk insert → **1** coalesced webhook, not 50
- No-op `UPDATE` emits **no** outbox row (storm suppression)
- Slug rename emits **both** old and new tags/paths
- Constraints reject: path traversal, protocol-relative slug, bad status, non-array
  `blocks`, duplicate live slug; soft-deleted slug is reusable
- End-to-end: content change → NOTIFY → worker → **HMAC verified** by the receiver
- **Durability:** with the receiver down, the event stayed pending with backoff and
  `last_error`; on recovery it delivered itself with **no new content change**

Two notes on coverage:
- The `ck_landing_no_markup` regex originally used `\b`, which in PostgreSQL ARE means
  *backspace*, not a word boundary — the guard silently matched nothing. It now uses `\y`
  and is tested against `<script>`, `</iframe>`, `< script`, and the false-positive cases
  `3 < 5` and `manuscrito`.
- The Node side of the HMAC was **not** executed (no Node runtime on the VPS yet, and
  `sistur-web` is not built). Both sides compute HMAC-SHA256 hex over the raw request body
  and the route never re-serialises before verifying, but this needs one live cross-check
  once `sistur-web` runs.
