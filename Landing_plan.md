# Landing Plan — Sistur Headless Frontend (Next.js)

> **Status:** Living document. Phase 1a (Landing CMS + revalidation) is **committed and applied to
> staging** (`8d34ff8`, migration `b937ac8c5a82`). Not pushed; production untouched.
> `sistur-web` is deliberately **not** committed or deployed — it becomes a separate project later.
> Phases 1b–3 remain proposals.
> **Author:** Frontend Architecture
> **Date:** 2026-08-03 · **Last revised:** 2026-08-04
> **Backend of record:** `sistur-teste` (Flask + **PostgreSQL 16**) → `sistur-python` (production)
>
> **Revision 1 (2026-08-04):** the original draft stated MariaDB. That was wrong —
> `sistur-pg` (pgvector/pg16) has been the live database for weeks and `DATABASE_URL` is
> `postgresql+psycopg://…`. MariaDB is retained only as rollback. This correction is load-bearing:
> it is what makes `LISTEN/NOTIFY` and JSONB available to the design in §4.
>
> **Revision 2 (2026-08-04, later):** the plan was rewritten against **measured facts** rather than
> assumptions, after auditing the live WordPress database, the plugin source and the host itself.
> Four of this document's own claims turned out to be wrong and are corrected in place:
>
> | Claim in the original draft | Reality |
> |---|---|
> | Booking funnel has duplicated price logic (§6.1) | **False.** The plugin delegates 100% to Sistur (`simulate_price`, `create_booking`). Pricing has been Sistur-only since ~March 2026. |
> | A botched SEO cutover could cost months of organic traffic (§6.7) | **Overstated.** ~8 real URLs, site is 11 months old, no SEO plugin installed. It is a checklist, not a project. |
> | Host capacity must be verified before adding Node (§6.5) | **Non-issue.** 8.6 GiB available, load 0.17. The migration *frees* ~1 GiB net. |
> | A CDN must be decided now because it changes invalidation (§6.5) | **Retrofittable.** Origin is in São Paulo; asset-only edge caching removes the ordering problem entirely. |
>
> The migration is still worth doing — but the justification changed from *"fix a correctness bug"*
> to *"delete a redundant runtime"*, which lowers its urgency. See §6.1 and Appendix D.

---

## 1. Executive Summary

### 1.1 The Vision

**The headless split already exists and already works.** WordPress is the head; Sistur is the body.
The booking forms call `simulate_price()` and `create_booking()` against Sistur and post reservations
straight to `/api/internal/reservas/ingest`. Sistur has been the single source of truth for catalog,
pricing and persistence since roughly **March 2026** — the last reservation ever written into
WordPress is dated **2026-03-22** (Appendix D).

So this is **not** a plan to fix a broken architecture. The architecture is correct. What is wrong is
the *weight of the head*: a full WordPress + MariaDB + Elementor + WooCommerce + ACF + JetEngine
stack, across four containers, exists to serve **one landing page and two forms**. Its database alone
(`cachoeira-db-prod`, 1.55 GiB) is the single largest memory consumer on the VPS — larger than the
entire Sistur ERP (139 MiB).

This plan therefore proposes collapsing the public surface into **one Next.js application**, so that
the WordPress runtime can be **deleted**, while Sistur stays exactly what it already is: a
**pure REST/JSON backend**.

### 1.2 Goals

| # | Goal | Success metric |
|---|---|---|
| G1 | Instant public pages | LCP < 1.2s on 4G; Lighthouse Performance ≥ 95 |
| G2 | Maximum SEO | Lighthouse SEO = 100; all landing routes server-rendered HTML, never client-only |
| G3 | Interactive client area | Reservation management, profile, payment status — sub-200ms perceived interaction |
| G4 | Strict decoupling | Zero business rules in Next.js. Zero HTML in Sistur (public surface) |
| G5 | Fresh cache | Price/image/availability change in Sistur → live on the landing page in < 10s |
| G6 | Single checkout path | Port the two forms to React. *(Note: the funnel is already canonical — Sistur owns pricing and persistence. This is a port, not a de-duplication.)* |
| G7 | No `.tsx` edits to publish content | Editors and AI agents write structured JSONB. A publish cannot cause a syntax error and never needs a redeploy. |
| G8 | **Delete the WordPress runtime** | 4 containers removed; ~2.0 GiB freed against ~0.6–1.1 GiB added. **This is the primary justification** — see §6.1. |

### 1.3 Non-Goals (explicitly out of scope)

- **The ERP admin UI is not migrated.** `administrativo.cachoeiradogirassol.com.br` (RH, ponto, escala, estoque, PDV, tarefas, relatórios) stays Jinja2. Migrating it is a separate multi-quarter project and is not justified by SEO or load-time arguments.
- **The employee portal (`/portal`, CPF login) is not migrated.** Different audience, different auth, no public exposure.
- **The n8n / WhatsApp bot pipeline is untouched.** It talks to `sistur-flask:5000` over the Docker network and is unaffected by anything here.

### 1.4 The Boundary (non-negotiable)

```
┌─────────────────────────────┐        ┌──────────────────────────────┐
│  Next.js (sistur-web)       │        │  Sistur (Flask + PostgreSQL) │
│                             │        │                              │
│  • UI / components          │  HTTP  │  • Business logic            │
│  • Client + server routing  │ ─────▶ │  • Pricing engine            │
│  • Cache orchestration      │  JSON  │  • Availability / overbooking│
│  • Session cookie (its own) │ ◀───── │  • Data validation           │
│  • Form UX (not validation) │        │  • DB access                 │
│  • SEO / metadata / OG      │        │  • Audit log                 │
└─────────────────────────────┘        └──────────────────────────────┘
```

**Rule:** if a rule can change the money charged, the stock consumed, or the row written — it lives in Sistur. Next.js may *mirror* a rule for UX responsiveness (e.g. disabling a date), but Sistur re-validates every write and its answer wins.

---

## 2. Tech Stack & Tooling

### 2.1 Core

| Layer | Choice | Rationale |
|---|---|---|
| Framework | **Next.js 15+, App Router** | RSC + granular caching (`revalidateTag`) is the whole reason for this migration. Pages Router cannot do on-demand tag invalidation. |
| Language | **TypeScript (strict)** | The API contract with Sistur is the highest-risk seam; types are the cheapest guard. |
| Runtime | **Node.js 20 (standalone output)** | `output: "standalone"` → small container, no `node_modules` in the image. Edge runtime is unusable here: the backend is on a private Docker network. |
| Styling | **Tailwind CSS v4 + CSS custom properties** | Matches the existing Sistur design-token approach (`--c-*` tokens). Tokens are the shared vocabulary between the ERP and the new site. |
| Components | **Radix UI primitives + local `components/ui`** | Accessible primitives, zero visual opinion. No component library lock-in. |
| Server data | **RSC `fetch` + Next Data Cache** | Native tag-based caching. No third-party layer on the server side. |
| Client data | **TanStack Query v5** | Client Area only. Chosen over SWR for mutation lifecycle, optimistic updates, and query invalidation — the reservation flow needs all three. |
| Forms | **React Hook Form + Zod** | Zod schemas are *UX validation only*, generated from / kept in sync with Sistur's contract. Sistur remains the validation authority. |
| Dates | **date-fns + date-fns-tz** | All reservation logic is `America/Sao_Paulo`. Timezone bugs here are revenue bugs. |
| Payments | **Mercado Pago JS SDK (client-side brick)** | Card tokenization must never touch our servers. Token → `POST /api/v1/payments/process`. |
| Images | **`next/image` + `remotePatterns`** | `ResourceImage.image_url` points at Sistur/WordPress-hosted files; they must be allowlisted, not proxied blindly. |
| Testing | **Vitest + Testing Library + Playwright** | Playwright covers the booking funnel end-to-end against `sistur-teste`. |
| Lint/format | **ESLint (flat) + Prettier + `eslint-plugin-tailwindcss`** | |

### 2.2 Deployment

| Item | Decision |
|---|---|
| Container | New service `sistur-web` in `/root/apps/sistur-web/docker-compose.yml` |
| Networks | **`sistur-web` → `sisturPROD_shared_net`** · **`sistur-web-teste` → `sistur_shared_net`** (+ the NPM `proxy` network). Decided 2026-08-04. |
| ⚠️ Never resolve `sistur-flask` | **That alias is registered by both projects on `rede_integrada_ia` and resolves to two addresses** — `172.21.0.9` (production) and `172.21.0.8` (staging). Always use the container-specific host: `sistur-python-sistur-flask-1:5000` from production, `sistur-teste-sistur-flask-1:5000` from staging. See the note below §2.3. |
| Port | `3001` internal (3000 is taken by `chatwoot-rails-1`) |
| TLS / routing | Nginx Proxy Manager (`proxy-app-1`), same as every other service |
| Domains | **`cachoeiradogirassol.com.br` — the apex is canonical** · `next.cachoeiradogirassol.com.br` (staging) |
| Apex vs `www` | Use the apex: WordPress `home` and `siteurl` are both `https://cachoeiradogirassol.com.br`, so it is what Google has indexed. *(Correction: an earlier revision called `www.` a serious risk. It is not — Nginx Proxy Manager already serves `cachoeiradogirassol.com.br` **and** `www.cachoeiradogirassol.com.br` on the same proxy host, so `www` resolves today. Preferring the apex is about keeping one canonical host, not about avoiding breakage.)* |
| `trailingSlash` | **`true`** in `next.config.ts`. WP permalinks end in `/`; Next defaults to no trailing slash. Without this every legacy URL 404s. |
| CI/CD | GitHub Actions → `docker compose up -d --build`, mirroring the `sistur-teste` develop-branch flow |
| **Restart policy** | `restart: unless-stopped` — **mandatory**. Existing Sistur containers lack this and do not come back after a host reboot; do not repeat that mistake here. |
| ISR cache store | **Custom `cacheHandler` backed by `redis_sistur:6379`** (see §4.5 — this is not optional if we ever run >1 replica) |

### 2.3 Environment Variables

```bash
# Server-only — never prefixed NEXT_PUBLIC_
#
# ⚠️ Use the CONTAINER-SPECIFIC host, never the `sistur-flask` alias — see the note below.
#   sistur-web       (prod, on sisturPROD_shared_net):
SISTUR_API_URL=http://sistur-python-sistur-flask-1:5000
#   sistur-web-teste (staging, on sistur_shared_net):
# SISTUR_API_URL=http://sistur-teste-sistur-flask-1:5000
SISTUR_PUBLIC_TOKEN=<token>                   # Authorization: Bearer — see note below
SISTUR_INTERNAL_TOKEN=<QR_SERVICE_TOKEN>      # Bearer, for /api/internal writes
REVALIDATE_SECRET=<hmac-shared-secret>        # verifies Sistur → Next webhooks
SESSION_COOKIE_SECRET=<32b>                   # signs/encrypts the Next session cookie
REDIS_URL=redis://redis_sistur:6379/3         # ISR cache handler (db 3, isolated from n8n)

# Client-exposed
NEXT_PUBLIC_SITE_URL=https://cachoeiradogirassol.com.br
NEXT_PUBLIC_MP_PUBLIC_KEY=<mercadopago-public-key>
```

> **Use `Authorization: Bearer`, not `X-Api-Key`.** The original draft invented an `X-Api-Key`
> header. The existing WordPress plugin already authenticates to Sistur with
> `Authorization: Bearer <token>` (`class-sistur-api-client.php::request()`, configured under
> *Settings → Sistur API*). Introducing a second scheme would break the plugin the moment the
> public endpoints start enforcing auth, and would leave two auth mechanisms on the same surface.
> Match what already works.

**On the Sistur side**, the `revalidation-worker` container (§4.4) needs:

```bash
DATABASE_URL=postgresql+psycopg://…@sistur-pg:5432/sistur_db
REVALIDATE_URL=https://cachoeiradogirassol.com.br/api/revalidate/   # ⚠️ trailing slash
REVALIDATE_SECRET=<same shared secret as above>
REVALIDATE_POLL_INTERVAL=15                   # safety poll for lost NOTIFYs
REVALIDATE_MAX_ATTEMPTS=12                    # then the row is left for alerting
```

⚠️ `REVALIDATE_SECRET` and `SESSION_COOKIE_SECRET` must never inherit the pattern of Sistur's
`SECRET_KEY`, which defaults to the literal `"change-me-in-production"` (§6.6).

> #### ⚠️ `sistur-flask` is an ambiguous hostname — never use it
>
> Both compose projects register the alias `sistur-flask`, and both attach to `rede_integrada_ia`.
> Inside that network the name resolves to **two** A records — verified by `nslookup`:
>
> ```
> sistur-flask → 172.21.0.9   (sistur-python-sistur-flask-1  — PRODUCTION)
> sistur-flask → 172.21.0.8   (sistur-teste-sistur-flask-1   — staging)
> ```
>
> A client gets whichever the resolver hands back. `sistur-pg` does **not** have this problem: each
> project aliases it only inside its own default network, and those are disjoint. The collision is
> specific to `sistur-flask`.
>
> **This is why §2.2 assigns each frontend to its environment's shared network.** `sistur_shared_net`
> holds staging only and `sisturPROD_shared_net` holds production only — verified, with zero
> cross-membership — so the two frontends are physically unable to reach the wrong backend. The
> topology also mirrors what WordPress already does: `cachoeira-wordpress-test` sits on the former
> and `cachoeira-wordpress-prod` on the latter, so `sistur-web` slots into the position WordPress
> vacates.
>
> **Pre-existing issue, unrelated to this project but found while wiring it:** n8n defines both
> `SISTUR_TESTE_API_URL=http://sistur-teste-sistur-flask-1:5000` (unambiguous) and
> `SISTUR_API_URL=http://sistur-flask:5000` (ambiguous). The **active** workflow
> *Sistur Bot flow PROD* has **8 nodes** resolving the ambiguous name. All are `GET`, so nothing is
> being written to the wrong environment — but the production bot may be reading context, inventory
> and business rules from **staging**. Worth pointing `SISTUR_API_URL` at
> `sistur-python-sistur-flask-1:5000`. *(Verified: two A records, 8 GET nodes on the active
> workflow. Not measured: which address requests actually land on.)*

---

## 3. Directory & Routing Architecture

```
sistur-web/
├── docker-compose.yml
├── Dockerfile                          # multi-stage → standalone
├── next.config.ts                      # cacheHandler, remotePatterns, headers
├── cache-handler.mjs                   # Redis-backed ISR store
│
├── src/
│   ├── app/
│   │   │
│   │   ├── (public)/                   # ── STATIC / ISR — no auth, no cookies ──
│   │   │   ├── layout.tsx              # public shell: nav, footer, JSON-LD org
│   │   │   ├── [[...slug]]/            # ◀── CMS-driven pages (§4.2b)  ✅ built
│   │   │   │   └── page.tsx            # optional catch-all: home + nested WP permalinks
│   │   │   ├── galeria/
│   │   │   │   └── [resourceSlug]/page.tsx   # derived from ResourceImage, not the CMS
│   │   │   └── contato/page.tsx        # fully static
│   │   │
│   │   │   # NOTE: turismo/, restaurante/, estrutura/, politicas/ are NOT separate
│   │   │   # routes. They are rows in sistur_landing_pages served by [[...slug]].
│   │   │   # A single [slug] segment cannot match nested legacy permalinks — see §4.2b.
│   │   │
│   │   ├── (booking)/                  # ── DYNAMIC — pricing & availability ──
│   │   │   ├── layout.tsx              # minimal chrome, no nav distractions
│   │   │   └── reservar/
│   │   │       ├── page.tsx            # date/party picker — shell is static
│   │   │       ├── [itemSlug]/page.tsx # quote step — force-dynamic
│   │   │       ├── checkout/page.tsx   # MP brick — client component
│   │   │       └── confirmacao/[groupId]/page.tsx
│   │   │
│   │   ├── (client-area)/              # ── AUTHENTICATED ──
│   │   │   ├── layout.tsx              # calls requireSession(); redirects on 401
│   │   │   └── minha-conta/
│   │   │       ├── page.tsx            # dashboard — RSC, dynamic
│   │   │       ├── reservas/
│   │   │       │   ├── page.tsx        # list — RSC
│   │   │       │   └── [groupId]/
│   │   │       │       ├── page.tsx    # detail — RSC shell
│   │   │       │       └── pagamento/page.tsx  # PIX/status — client, polled
│   │   │       ├── perfil/page.tsx
│   │   │       └── documentos/page.tsx
│   │   │
│   │   ├── (auth)/
│   │   │   ├── entrar/page.tsx
│   │   │   ├── cadastrar/page.tsx
│   │   │   └── recuperar/page.tsx
│   │   │
│   │   ├── api/                        # ── BFF: the ONLY place tokens exist ──
│   │   │   ├── auth/
│   │   │   │   ├── login/route.ts      # → Sistur, sets HttpOnly cookie
│   │   │   │   ├── logout/route.ts
│   │   │   │   └── refresh/route.ts
│   │   │   ├── proxy/[...path]/route.ts # authenticated passthrough for TanStack Query
│   │   │   └── revalidate/route.ts     # ◀── Sistur webhook (HMAC-verified)
│   │   │
│   │   ├── sitemap.ts                  # generated from the Sistur catalog
│   │   ├── robots.ts
│   │   └── not-found.tsx
│   │
│   ├── lib/
│   │   ├── sistur/
│   │   │   ├── client.ts               # typed fetch wrapper, injects keys + tags
│   │   │   ├── tags.ts                 # SINGLE SOURCE OF TRUTH for cache tags  ✅ built
│   │   │   ├── pages.ts                # Landing CMS fetchers + Zod contract    ✅ built
│   │   │   ├── public.ts               # catalog, notices, gallery  (cached)
│   │   │   ├── booking.ts              # quote, availability        (uncached)
│   │   │   └── account.ts              # reservations, profile      (session)
│   │   ├── auth/
│   │   │   ├── session.ts              # iron-session style sealed cookie
│   │   │   └── require-session.ts
│   │   └── schemas/                    # Zod — mirrors Sistur contracts
│   │
│   ├── components/
│   │   ├── ui/                         # primitives
│   │   ├── blocks/index.tsx            # CMS block registry (§4.2b)  ✅ built
│   │   ├── public/                     # Hero, GalleryGrid, PriceFromBadge
│   │   ├── booking/                    # DateRangePicker, QuoteSummary
│   │   └── account/                    # ReservationCard, PaymentStatus
│   │
│   └── styles/tokens.css               # --c-* tokens shared with the ERP
│
└── tests/
    ├── unit/
    └── e2e/                            # Playwright → staging Sistur
```

### 3.1 Route Group Contract

| Group | Rendering | Cookies read? | Cache | Notes |
|---|---|---|---|---|
| `(public)` | SSG + ISR | **Never** | Full Route Cache + Data Cache | Reading a cookie here silently opts the route into dynamic rendering and destroys the entire performance argument. Enforced by lint rule + review. |
| `(booking)` | Dynamic (`force-dynamic`) on quote/checkout | Anonymous booking cookie only | None | Prices and availability must never be cached. |
| `(client-area)` | Dynamic RSC + client islands | Yes | None (`no-store`) | |
| `api/*` | Route handlers | Yes | None | |

---

## 4. Data Fetching & Caching Strategy

### 4.1 The Three Tiers

```
Tier 1 — STATIC (ISR)          Tier 2 — DYNAMIC (no cache)     Tier 3 — CLIENT (TanStack)
─────────────────────          ───────────────────────────     ──────────────────────────
Catalog, descriptions,         Live quote, availability,       Reservation list refresh,
gallery images, "from"         notices for a date range,       payment status polling,
prices, menus, policies        checkout totals                 profile mutations

fetch(url, {                   fetch(url, {                    useQuery({
  next: {                        cache: "no-store"               queryKey: [...],
    revalidate: 3600,          })                                queryFn: → /api/proxy
    tags: ["catalog"]                                          })
  }
})
```

### 4.2 Tier 1 — Landing Pages (ISR)

Public pages are built from `GET /api/public/reservas/catalogo`, which already returns the nested `sources → categories` tree plus active items with `price`, `internal_slug`, and `billing_type`.

```ts
// lib/sistur/public.ts
export async function getCatalog() {
  const res = await fetch(`${process.env.SISTUR_API_URL}/api/public/reservas/catalogo`, {
    headers: { Authorization: `Bearer ${process.env.SISTUR_PUBLIC_TOKEN}` },
    next: { revalidate: 300, tags: [TAGS.catalog] },
  });
  if (!res.ok) throw new SisturError(res);
  return CatalogSchema.parse(await res.json());   // fail loudly on contract drift
}
```

Marketing pages do **not** use this route — they come from the CMS (§4.2b) via `[[...slug]]`.
The catalog feeds gallery/item pages and the booking funnel's "from" prices.

**Time-based revalidation is the safety net, not the mechanism.** The primary mechanism is §4.4. The TTL exists only so a dropped webhook self-heals instead of never healing. Per §6.2 it is **300s for price- and content-bearing tags** (implemented), not the 3600s originally drafted.

### 4.2b Tier 1 — Landing CMS (structured JSONB)

*Added 2026-08-04. The original §4.2 assumed every public page was derived from the reservas
catalog. That covers item and gallery pages but not marketing copy — hero text, features, FAQ,
policies. Those now come from a dedicated CMS.*

**The rule that drives the design:** no human editor and no AI agent may edit a `.tsx` or `.html`
file to publish content. Content is **data**, not markup, so a publish cannot produce a syntax
error, cannot break the build, and never requires a redeploy (G7).

```
sistur_landing_pages
  slug            TEXT     -- mirrors the legacy WP permalink, no leading slash; home = ''
  locale          TEXT
  status          TEXT     -- draft | published | archived
  seo_*           TEXT     -- title, description, og_image, canonical, noindex
  content_jsonb   JSONB    -- {"blocks": [{"type": "hero", "props": {...}}]}
  content_version INTEGER  -- bumped per write; backs a cheap ETag
```

**No raw HTML or CSS is ever stored.** That is enforced at three layers, deliberately redundant:

| Layer | Control |
|---|---|
| `LandingPageService.validar_conteudo()` | Strict allowlist: unknown block type → rejected; undeclared prop → rejected; any `<tag`-like string in any prop → rejected; URL props must match `^(?:https?://\|/(?!/))` |
| Postgres `CHECK` | `ck_landing_no_markup` — a backstop at rest, not the primary control |
| React | Props render as text nodes. No `dangerouslySetInnerHTML` exists anywhere in the block registry. |

**Block contract lives in three files and must stay identical:**

```
LandingPageService.BLOCK_SCHEMAS   (Python — write validation)
   ≡  z.discriminatedUnion(...)    (Zod — fetch boundary)
   ≡  switch (block.type)          (React — the registry)
```

Types today: `hero`, `feature_grid`, `gallery`, `rich_text`, `cta_banner`, `faq`.

Drift between the three is the failure mode this design is most exposed to — a block accepted by
Python but absent from the registry renders an **empty page in production, with no error**.
`tests/test_landing_block_contract.py` asserts all three agree and fails CI otherwise. This is the
mitigation §6.2/F3 said was missing.

**Routing:** `app/(public)/[[...slug]]/page.tsx` — an optional catch-all.

> A single `[slug]` segment (as drafted in §3) **cannot match a path containing slashes**, and the
> live permalink structure is `/%year%/%monthnum%/%day%/%postname%/` — four levels deep. The
> optional catch-all also serves the home page, so the CMS owns `/` too.

**Measured permalink reality** (verified against `wp_options` / `wp_posts`, 2026-08-04):

| Type | URL shape | Count | Impact |
|---|---|---|---|
| `page` | `/pagename/` — flat, one level | 12 published *(≈5 are junk: `hello-world`, `elementor-1696`, `elementor-2440`, `pagina-teste`, `2457-2`)* | Trivial to mirror |
| `post` | `/2026/01/11/postname/` — four levels | 2 published, one is `hello-world` | **One real URL** |

So the date-based structure — which looks alarming — affects exactly one page worth keeping. The
catch-all handles it without special-casing. **Every URL ends in `/`**, hence `trailingSlash: true`.

Correspondingly, `GET /api/public/pages/<path:slug>` uses Flask's `<path:>` converter, not
`<string:>`, for the same reason.

### 4.3 Price Display on Static Pages — the honest constraint

Sistur's pricing is **not a scalar**. `AdvanceDiscountRule`, `AdvanceDiscountStayTier`, `CalendarDiscount`, `CalendarDiscountAdvanceTier` and `desconto_percentual_manual` mean the real price is a function of `(item, check_in, check_out, party, booking_date)`. That function cannot be statically rendered.

**Therefore:**

- Static pages render **`ReservaItem.price` as a "a partir de" (from) badge only**, never a total.
- The moment a user picks dates, the page transitions to Tier 2 and calls the live quote endpoint. The displayed number is always Sistur's number.
- Structured data (`schema.org/Offer`) uses `priceSpecification` with `minPrice`, not `price`. Publishing a hard `price` we cannot honour is both an SEO liability and a consumer-law liability.

### 4.4 On-Demand Revalidation (Sistur → Next.js)

**Tag registry** — one file, imported by both the fetchers and the webhook handler, so a typo cannot silently disable invalidation:

```ts
// lib/sistur/tags.ts
export const TAGS = {
  // Landing CMS (§4.2b) — emitted by the Postgres trigger
  pagesIndex:         "pages:index",
  page:   (slug: string) => `page:${slug}`,
  // Reservas catalog
  catalog:            "catalog",
  item:   (id: number | string) => `item:${id}`,
  resource: (id: number | string) => `resource:${id}`,
  gallery:(id: number | string) => `gallery:${id}`,
  menu:               "menu",
  notices:            "notices",
} as const;
```

An unknown tag arriving at the webhook is rejected with `422`, not silently accepted. A `200`
on a tag this app does not recognise would hide a Python↔TypeScript drift until someone noticed
a stale page by eye.

**Webhook receiver:**

```ts
// app/api/revalidate/route.ts
export async function POST(req: Request) {
  const raw = await req.text();
  const sig = req.headers.get("x-sistur-signature") ?? "";
  const expected = createHmac("sha256", process.env.REVALIDATE_SECRET!)
    .update(raw).digest("hex");

  // constant-time compare; length mismatch must not throw
  const a = Buffer.from(sig), b = Buffer.from(expected);
  if (a.length !== b.length || !timingSafeEqual(a, b)) {
    return Response.json({ error: "bad signature" }, { status: 401 });
  }

  const { tags, event_id } = RevalidatePayload.parse(JSON.parse(raw));
  if (await seen(event_id)) return Response.json({ ok: true, deduped: true });

  for (const tag of tags) revalidateTag(tag);
  await markSeen(event_id);
  return Response.json({ ok: true, revalidated: tags });
}
```

**Sistur side — the part that must be built carefully.** A naive `requests.post(...)` inside the request handler is the wrong shape: it couples response latency to Next.js availability, and it fires *before* the transaction is durable if placed wrong. The implemented pattern:

1. A **Postgres `AFTER` trigger** writes a row in `sistur_revalidation_outbox` in the **same transaction** as the content change, then calls `pg_notify('sistur_revalidate', …)`.
2. A worker **in its own container** drains the outbox and POSTs to `https://cachoeiradogirassol.com.br/api/revalidate` with HMAC + retry + exponential backoff.
3. Rows are marked `delivered_at` only on `2xx`. Undelivered rows older than N minutes raise an alert.

> #### ⚠️ Correction (2026-08-04): the drainer must NOT be an APScheduler job
>
> The original draft of this section suggested *"a worker (APScheduler tick, or reuse of the
> existing background job mechanism)"*. **That is unsafe and must not be implemented.**
>
> Sistur runs `gunicorn -k eventlet --workers 1`, and `wsgi.py` calls `eventlet.monkey_patch()`
> before any other import. `psycopg[binary]` reaches Postgres through libpq — a C socket that
> eventlet **cannot** instrument. A blocking `LISTEN`, or an APScheduler job doing blocking DB
> reads, would block the process's only greenthread and **freeze the entire ERP** — ponto,
> RH, PDV, the bot API — not merely the landing pages.
>
> The drainer therefore runs as a separate container (`revalidation-worker`), with its own
> connection and no eventlet. This is a hard constraint of the current runtime, not a preference.

**Outbox and NOTIFY are complementary, not alternatives.** This distinction matters:

| Mechanism | Role | Failure property |
|---|---|---|
| `sistur_revalidation_outbox` | **Durability.** Written inside the content transaction. | A commit can never exist without its pending invalidation. |
| `pg_notify` | **Latency.** A wake-up ping carrying only an `event_id`. | Dropped when no listener is connected — never the only record that work is due. |

Using NOTIFY alone would silently lose every invalidation fired while the worker restarts.
The worker's `POLL_INTERVAL` (15s) covers lost pings; NOTIFY makes the happy path sub-second.

**Trigger-level enqueueing partially answers F2 (§6.2).** Because the outbox row is written by a
database trigger rather than by the service layer, *any* write to `sistur_landing_pages`
enqueues an invalidation — including the admin UI, a CLI command, and raw `psql` bulk edits,
which are used routinely on this VPS. Service-layer discipline is no longer the control.

| Sistur event | Tags emitted |
|---|---|
| `ReservaItem` price/name/`is_active` change | `catalog`, `item:<id>` |
| `ResourceImage` add/remove/reorder | `gallery:<resource_id>`, `resource:<resource_id>` |
| `ReservaCategory` / `ReservaSource` change | `catalog` |
| `ResourceNotice` create/expire | `notices`, `resource:<resource_id>` |
| Restaurant menu update | `menu` |

**Why the outbox and not a webhook call inline:** a Postgres commit and an outbound HTTP call are not atomic. Without the outbox, a commit that succeeds followed by a webhook that fails leaves the cache stale until the TTL expires — the exact failure mode this whole section exists to prevent.

This was verified rather than assumed: with the receiver killed, a content change stayed pending in the outbox with a recorded `last_error` and exponential backoff, and **delivered itself on recovery with no new content change**. See §4.7.

### 4.5 The Multi-Replica Trap

Next.js's default ISR cache is **the container's filesystem**. Consequences:

- Two replicas → `revalidateTag` on replica A leaves replica B stale. Users see prices flapping between old and new depending on which container answers.
- A container rebuild (every deploy) wipes the cache → cold-start stampede against Flask.

**Decision:** ship the Redis `cacheHandler` from day one against `redis_sistur` (separate DB index from n8n's conversation memory). It costs a day of work now and prevents a class of bug that is nearly undebuggable in production. It also survives deploys, which turns every deploy from a stampede into a warm start.

### 4.6 Tier 3 — Client Area Fetching

- The RSC shell fetches the first page of data with `cache: "no-store"` and passes it to TanStack Query as `initialData` → no loading spinner on first paint, no double fetch.
- Subsequent interactions go through `/api/proxy/[...path]` so the access token stays server-side.
- Payment status uses `refetchInterval` with backoff, stopping on a terminal status. Mercado Pago's webhook already updates Sistur; polling is only for the tab that is open.
- Mutations invalidate `["reservations"]`; optimistic updates are used only for reversible UI (notes, preferences), never for money or status.

### 4.7 What was actually verified (2026-08-04)

Executed against a throwaway PostgreSQL 16 database on `sistur-teste-sistur-pg-1`, dropped
afterwards. The staging schema was never touched (confirmed: 0 landing tables in `sistur_db`).

| Behaviour | Result |
|---|---|
| Schema, indexes, trigger apply clean | ✅ |
| Bulk edit: 50 rows in one transaction | **1** coalesced webhook, not 50 — closes F6 |
| No-op `UPDATE` (unchanged columns) | **0** outbox rows — storm suppression |
| Slug rename | Emits **both** old and new tags/paths, so the old URL cannot serve forever |
| Constraint rejections | Path traversal, protocol-relative slug, bad status, non-array `blocks`, duplicate live slug |
| Soft-deleted slug reuse | Permitted |
| End-to-end: change → NOTIFY → worker → webhook | **HMAC verified** by the receiver |
| **Durability under outage** | Receiver killed → event stayed pending, `attempts=3`, backing off, `last_error` recorded → **self-delivered on recovery with no new content change** |
| Full backend suite | **1645 passed**, no regressions |

**Four real bugs were found by running this, not by review:**

1. `ck_landing_no_markup` used `\b` for a word boundary. In PostgreSQL ARE, `\b` means
   *backspace* — the pattern matched nothing and `<script>alert(1)</script>` inserted cleanly.
   The guard was dead code that read as correct. Now `\y`.
2. URL validation accepted `//evil.com`, because `^/` matched it — a `cta_href` would have
   rendered a link to an attacker-controlled host. Now `^(?:https?://|/(?!/))`.
3. Declaring the column as raw `JSONB`/`ARRAY` broke the **entire** test suite, not just the new
   tests: the suite runs on SQLite in-memory, whose compiler cannot render those types, so
   `db.create_all()` failed for every test using the `db` fixture. Fixed with
   `.with_variant(…, "postgresql")`.
4. **The Alembic autogenerate output would have broken every write.** Beyond dropping all CHECK
   constraints, partial indexes, the GIN index, the function and the trigger, it also dropped the
   **server defaults**. The trigger inserts into the outbox supplying only 5 columns, so
   `event_id`, `attempts`, `next_attempt_at` and `criado_em` need `DEFAULT` *in the database* —
   the model's defaults are Python-side and do not apply to an INSERT issued from inside Postgres.
   This did not surface in the tests above because those applied `schema.sql`, which had the
   defaults; the Alembic path was the untested one. The migration is now hand-written.

### 4.7b Migration verified against the real staging schema (2026-08-04)

`schema.sql` had been validated in a throwaway database. The **migration** had not. Applied to
`sistur_db` on `sistur-teste-sistur-pg-1`:

| Check | Result |
|---|---|
| `flask db upgrade` | Head `b937ac8c5a82` |
| Objects created | 2 tables · 5 CHECK constraints · 8 indexes (partial + GIN) · 1 function · 1 trigger · 6 server defaults |
| Trigger against real schema | `INSERT` enqueued with `event_id` populated — the bug in item 4 confirmed fixed |
| `GET /api/public/pages` | `200` |
| `GET /api/public/pages/<slug>` | `200` with correct payload |
| `GET /api/public/pages/nao-existe` | `404` |
| `If-None-Match: W/"lp-1-1"` | `304` |
| `downgrade` → `upgrade` round trip | Clean; 0 tables and 0 functions left behind, then fully restored |
| Contract tests | 9 passed |

Test data removed afterwards — staging holds 0 pages and 0 outbox rows.

**✅ Now verified (2026-08-04, later):** the Node side of the HMAC. `sistur-web-teste` was built and
run, and a payload signed with the **Python worker's exact construction** (`json.dumps` with
`separators=(",",":")`, `sort_keys=True`, HMAC-SHA256 hex over the raw bytes) was accepted with
`200 {"ok":true,...}`, while a forged signature was rejected with `401`. The last unverified link in
this section is closed. See §4.7c.

### 4.7c First real run of the frontend (2026-08-04)

`sistur-web-teste` was scaffolded, built and started on `sistur_shared_net`. Three findings, each of
which would otherwise have surfaced only in production:

**1. ⚠️ `trailingSlash: true` also applies to API routes.** `POST /api/revalidate` answers **308**
redirecting to `/api/revalidate/`. The worker's `REVALIDATE_URL` must therefore carry the trailing
slash (§2.3, corrected). Relying on the redirect is fragile: whether method and body survive a 308
depends on the client, and a webhook that silently stops delivering is exactly the failure mode the
outbox exists to prevent.

**2. The build must not require Sistur to be reachable.** `generateStaticParams` called
`getPublishedSlugs()` unconditionally, and the Docker builder — which runs on an isolated network —
failed with `ENOTFOUND sistur-teste-sistur-flask-1`. Beyond Docker, a backend outage must never
block deploying the frontend. It now degrades: on failure it pre-renders nothing, logs a warning,
and lets `dynamicParams` render each page on first request. Little is lost, because this content is
invalidated by webhook rather than by rebuild.

**3. The root layout's title template double-counted the CMS title.** A page whose `seo_title` is
"Cachoeira do Girassol" rendered as `Cachoeira do Girassol · Cachoeira do Girassol`. The CMS title
is authoritative and complete, so `generateMetadata` now returns `title: { absolute: … }`.

**Verified working end to end:** network isolation (the staging frontend reaches
`sistur-teste-sistur-flask-1` and **cannot resolve** `sistur-python-sistur-flask-1`), all three block
types rendering from JSONB, SEO title/description/canonical, Tailwind v4 compiling, `404` on an
unknown slug, the container reporting `healthy`, and a stale ISR entry cleared by a signed webhook —
a `/` that was serving `404` from cache returned `200` immediately after revalidation.

*Note: the `[--c-*]` Tailwind shorthand in the block components was rewritten to the explicit
`[var(--c-*)]` form, which is stable across Tailwind 3 and 4; the bare shorthand changed syntax
between majors.*

---

## 5. Authentication Flow

### 5.1 Prerequisite — Sistur has no customer identity

This must be stated plainly because it is the largest hidden cost in this plan:

**There is no customer account model in Sistur today.** `app/models/` contains `Funcionario` (employees, CPF login, server-side session with `funcionario_id`) and nothing else that represents a person. `Reserva` carries only `customer_name` and `customer_document` as loose strings. There is no password hash, no email verification, no customer table, no JWT anywhere in the codebase (`flask_login` and any JWT library are both absent).

A "secure user dashboard for managing reservations" therefore requires **new backend work in Sistur before any of the client-area frontend is buildable**:

| Required in Sistur | Detail |
|---|---|
| `Cliente` model | `id`, `email` (unique), `password_hash` (argon2), `cpf`, `phone`, `email_verified_at`, `deleted_at` |
| Reservation linkage | `Reserva.cliente_id` FK, nullable (walk-in/bot reservations have no account), plus a backfill/claim flow matching on `customer_document` |
| `/api/v1/portal/auth/*` | `register`, `login`, `refresh`, `logout`, `verify-email`, `password-reset` |
| `/api/v1/portal/me/*` | `reservations`, `reservation/<group_id>`, `profile` — **scoped to `cliente_id`, always** |
| Rate limiting | Login and password-reset endpoints. Currently no rate limiting exists anywhere. |

**Recommendation:** the client area ships in Phase 3, after the public pages. Attempting it in parallel with Phase 1 will stall on backend dependencies.

### 5.2 Chosen Pattern — BFF with a sealed cookie

Three options were considered:

| Option | Verdict |
|---|---|
| Reuse the Flask session cookie cross-origin | **Rejected.** `SESSION_COOKIE_SAMESITE = "Lax"` and the cookie is scoped to `administrativo.cachoeiradogirassol.com.br`. Making it work cross-site means `SameSite=None`, which weakens the *ERP's* session — an unacceptable blast radius for a marketing site. |
| JWT in `localStorage`, called directly from the browser | **Rejected.** Any XSS in a marketing page with third-party pixels exfiltrates a token that reads reservations and personal documents. Also forces permissive CORS on Sistur. |
| **BFF: Next.js holds the token, browser holds an opaque cookie** | **Chosen.** The browser never sees a Sistur credential. Sistur's CORS allowlist does not need to grow. Works identically for RSC and client components. |

### 5.3 Flow

```
Browser                    Next.js (BFF)                  Sistur
   │                            │                            │
   ├─ POST /api/auth/login ────▶│                            │
   │   {email, password}        ├─ POST /api/v1/portal/ ────▶│
   │                            │        auth/login          ├─ argon2 verify
   │                            │                            ├─ issue access JWT (15 min)
   │                            │◀── {access, refresh, user}─┤   + refresh token (30d, opaque, DB-stored)
   │                            │
   │                            ├─ seal({access, refresh}) with SESSION_COOKIE_SECRET
   │◀── Set-Cookie: sistur_session ──┤
   │    HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=30d
   │
   ├─ GET /minha-conta/reservas ──▶│
   │                            ├─ unseal cookie
   │                            ├─ GET /api/v1/portal/me/reservations
   │                            │   Authorization: Bearer <access> ─────▶│
   │                            │◀───────────────────────────────────────┤
   │◀── rendered RSC HTML ──────┤
```

### 5.4 Rules

1. **The access token never crosses the network to the browser.** Not in a prop, not in a `__NEXT_DATA__` payload, not in a client component. Enforced by a lint rule banning session imports outside `lib/auth` and `app/api`.
2. **Cookie:** `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, sealed (AEAD-encrypted, not merely signed) so it is opaque and tamper-evident.
3. **Refresh:** transparent, inside the BFF. On `401` from Sistur, the proxy attempts one refresh, retries once, and on second failure clears the cookie and returns `401` → middleware redirects to `/entrar`.
4. **Refresh token rotation:** each refresh issues a new token and revokes the old one. Reuse of a revoked token invalidates the whole family (theft detection).
5. **Authorization is Sistur's job.** `/api/v1/portal/me/*` must filter by the `cliente_id` in the JWT server-side. Next.js passing a `group_id` in the path is a *hint*, not an authorization claim. **An IDOR here exposes other guests' documents and payment data** — this is the single highest-severity risk in the plan.
6. **Middleware does routing, not security.** `middleware.ts` redirects unauthenticated users away from `/minha-conta` for UX. It checks cookie *presence*, not validity. Real enforcement is Sistur rejecting the token.
7. **CSRF:** state-changing calls go through same-origin `/api/proxy` with `SameSite=Lax` + an `Origin` header check. No cross-site form posts exist.

---

## 6. Architectural Evaluation (Critique)

*Written as a technical auditor reviewing the plan above. The plan is sound in shape and optimistic in cost.*

### 6.1 The premise deserves scrutiny before the architecture does

*Resolved 2026-08-04. This section originally argued for scoping the project down. That argument
does not survive contact with the facts, but neither does the justification it was attacking.*

**The original argument, and why it collapsed.** This section claimed the defensible reason for
Next.js was that *"the booking funnel is split across two codebases with duplicated price-display
logic — a real correctness problem."* **That is false.** The plugin's `Sistur_Api_Client` delegates
pricing to `simulate_price()` and booking to `create_booking()` / `/api/internal/reservas/ingest`.
The PHP pricing code that appears to duplicate it (`rcg_recalcular_camping_from_post()`,
`class-reservas-admin-rental-adjustment.php`) is documented *"Used in admin metabox to show correct
breakdown"* — it re-renders **frozen archive records**, not the live funnel. That de-duplication
already happened, before this project began.

**The counter-proposal also collapsed.** "Leave marketing on WordPress" assumed there was a
WordPress worth keeping. There is not: 12 published pages (≈5 of them junk), no SEO plugin, no
editorial workflow. Option B would mean maintaining four containers and a heavyweight PHP plugin
stack to serve **one page**.

**What actually justifies the migration** is neither of the reasons this document was built on:

| Original justification | Verdict |
|---|---|
| ISR/SEO is faster than WordPress | Weak. Origin is in São Paulo serving a Brazilian audience (§6.5). |
| Fixes duplicated pricing logic | **False.** Already fixed. |
| **Deletes an entire redundant runtime** (G8) | **This is the real one.** ~2.0 GiB and 4 containers removed; `cachoeira-db-prod` alone (1.55 GiB) is the heaviest process on the box, serving 12 pages. |
| One frontend stack for the team | Legitimate, and unchanged. |

**Consequence for urgency, stated plainly:** this is **infrastructure debt repayment, not a bug
fix**. There is no fire. That materially lowers how much risk and disruption the project should be
allowed to incur, and it means the migration competes for priority against everything else in the
backlog rather than pre-empting it. It should be scheduled as a cleanup, not run as a rescue.

Phase 1a (the Landing CMS) remains the right first step under this framing — it replaces the one
thing WordPress still genuinely does.

### 6.2 The ISR-over-Flask invalidation risk (the specific ask)

This is where the plan is most likely to fail in production.

**The chain has four links, and Sistur owns the three weakest.** For a price change to reach a user, Sistur must: commit the row → write the outbox → deliver the webhook → have Next.js invalidate the right tag. Links 2–4 are new code with no existing precedent in the codebase.

Concrete failure modes:

*Status column updated 2026-08-04 against the implemented Phase 1.*

| # | Failure | Consequence | Status |
|---|---|---|---|
| F1 | Outbox never gets built; someone ships a `requests.post` in the route handler | Commit succeeds, webhook fails, cache stale with no signal | ✅ **Closed.** Built, and enqueueing is a **database trigger** — not a code-review rule that erodes over a quarter. |
| F2 | A write path bypasses the service layer | No outbox row, no invalidation, silent staleness | 🟡 **Closed for landing pages** — the trigger fires on any write, including admin UI, CLI and raw `psql`. **Still open for the reservas catalog tags** (`item:`, `gallery:`, `menu`), which have no trigger yet. Phase 1 should add equivalent triggers there. |
| F3 | Tag name drift between Python and TypeScript | Webhook delivers `200 OK`, invalidates nothing | ✅ **Closed.** `tests/test_landing_block_contract.py` asserts Python ≡ Zod ≡ React registry, plus tag prefixes vs. the trigger SQL. Unknown tags now return `422`, not `200`. |
| F4 | Filesystem cache + >1 replica | Prices flap between old and new per-request | 🔲 **Open by choice.** Solved by §4.5 *provided the Redis handler ships in Phase 1, not "later."* Not yet built. |
| F5 | `redis_sistur` restarts | Full cache loss → stampede on Flask | 🟡 **Partially mitigated.** The API now sends `stale-while-revalidate=86400`, so a cold cache serves stale rather than stampeding. A concurrency limiter on the Sistur client is still missing. |
| F6 | Webhook storm on bulk edits | 200 items edited → 200 POSTs, 200 rebuilds | ✅ **Closed and measured.** The drainer coalesces per batch: 50 changes → 1 POST (§4.7). A no-op `UPDATE` emits nothing at all. |
| F7 | *(new)* Worker implemented inside Gunicorn | Blocking libpq call under eventlet freezes the **whole ERP** | ✅ **Closed by design** — separate container, documented as a hard constraint in §4.4. |

**Honest assessment of the 10-second freshness goal (G5):** achievable on the happy path, not achievable as a *guarantee*. The plan commits to "p95 < 10s, worst case bounded by the TTL", and the TTL is now **300s** for content-bearing tags (implemented) rather than the 3600s originally drafted. An hour of stale pricing is a customer-facing commercial problem; five minutes is an annoyance. The cost is more Flask traffic, which on a single VPS is real but manageable — and the Redis cache absorbs most of it, once F4 is actually built.

### 6.3 The client area is a backend project wearing a frontend hat

§5.1 states this but the plan's structure still under-weights it. Of the client-area work, roughly: new `Cliente` model + migration, password hashing, email verification, password reset, refresh-token storage with rotation and reuse detection, rate limiting, reservation-claim/backfill flow, and six new authorization-scoped endpoints. **None of that is Next.js work.** The frontend for `/minha-conta` is perhaps a week; the backend behind it is considerably more.

Additional unaddressed questions:

- **How does a guest who booked via WhatsApp claim their reservation?** Bot-created reservations have `customer_document` at best and possibly only a phone number. Matching on CPF alone is an enumeration vector (Brazilian CPFs are widely leaked and check-digit-verifiable). This needs a deliberate design — most likely OTP to the phone on record — and it is currently absent.
- **LGPD.** The client area exposes personal documents and payment records. Data-subject access/deletion, retention policy, and audit logging of customer-data reads are legal requirements, not backlog items. `AuditLog` exists for employees; nothing covers customer self-service access.

### 6.4 Trade-offs accepted, stated plainly

| Trade-off | Cost |
|---|---|
| Two frontend stacks during and after migration | Jinja2 ERP + Next.js public site. Design tokens shared by copy, so they will drift. Two build pipelines, two dependency-update streams. |
| Zod schemas mirror Sistur's contract | A duplicated contract with no compiler enforcing agreement. Flask changes a field → Next.js `parse()` throws in production. **Mitigation not in the plan: Sistur should emit an OpenAPI spec and Next.js should generate types from it in CI.** Without that, every Sistur refactor is a potential frontend outage. |
| BFF proxy adds a network hop | Every authenticated call is browser → Next → Flask. Adds latency and makes Next.js a hard availability dependency for the client area. Correct security-wise; not free. |
| No CDN in the design | **Downgraded.** Origin is in São Paulo; an assets-only Cloudflare policy is retrofittable at any time — see §6.5. |

### 6.5 CDN and host capacity — both downgraded by measurement

*Rewritten 2026-08-04. This section previously called the CDN a blocking decision and host capacity
an unverified risk. Measurement contradicts both.*

#### The CDN is retrofittable, not blocking

The original argument was that for users far from the datacentre, TTFB dominates. **The origin is
in Campinas / São Paulo** (`76.13.161.220`, Hostinger AS47583). A Brazilian tourism audience served
from São Paulo already sees ~5–15 ms to origin. The latency case for a CDN is weak here.

The *real* reason this was marked blocking was cache-invalidation ordering:

```
content changes → revalidateTag → Next marks stale (LAZY — regenerates on next request)
                → but Cloudflare still holds the old HTML
                → purge Cloudflare too… and if you purge BEFORE Next regenerates,
                  Cloudflare re-fetches the STALE page and re-caches it
```

That ordering bug is intermittent and cache-dependent — genuinely nasty. **But it only exists if you
cache HTML at the edge.**

| Strategy | Cached at Cloudflare | Double-invalidation problem? |
|---|---|---|
| "Cache Everything" | HTML + assets | ✅ yes — the trap above |
| **Assets only** (recommended) | `/_next/static/*`, images, fonts | ❌ **none** |

Next's assets are content-hashed and immutable (`max-age=31536000, immutable`) — they never need
purging. HTML stays `no-store` at the edge and continues to be served by the ISR already built and
tested. You still get DDoS protection, WAF, a hidden origin IP, asset offload, and absorption of
seasonal spikes (the site has a `faq-carnaval-2026` page — seasonality is real).

**Conclusion: with an assets-only policy, adding Cloudflare changes nothing about the invalidation
design, so it can be added at any time.** Downgraded from blocking to optional.

**One operational caveat if it is ever enabled:** with the Cloudflare proxy on, Let's Encrypt's
**HTTP-01** challenge in Nginx Proxy Manager breaks, because Cloudflare intercepts
`/.well-known/acme-challenge/`. The fixes are DNS-01 in NPM, or a Cloudflare Origin Certificate with
Full (strict). This affects **every** domain behind NPM — `admin.`, `n8n.`, Chatwoot — not just the
new site. That, not ISR, is the reason to think about it carefully.

#### Host capacity is a non-issue

```
Mem   15 GiB total · 7.0 GiB used · 8.6 GiB available · no swap
Load  0.17 / 0.11 / 0.33  on 4 vCPU
Disk  80 GB free of 193 GB
```

Node wants 512 MB–1 GB against 8.6 GiB free, at load 0.17. The original warning that this "needs to
be verified before Phase 1, not discovered during it" was right as *process* — and the answer is
that there is ample room.

The measurement surfaced something more useful. **The migration is net-negative on memory:**

| | |
|---|---|
| Removed: `cachoeira-db-prod` (1.55 GiB) + `wordpress-prod` (233 MiB) + test pair (217 MiB) | **≈ 2.0 GiB** |
| Added: `sistur-web` + `revalidation-worker` | ≈ 0.6–1.1 GiB |
| **Net** | **frees ≈ 1 GiB, −2 containers** |

Minor hardening, unrelated to this project: **there is no swap**. At current utilisation that is
fine, but it means a memory spike kills a process instead of degrading. 2 GiB of swap is cheap
insurance.

#### Restart policy — ✅ fixed 2026-08-04

This was the one real finding in the original paragraph, and it was worse than described: the
**production ERP, the production Postgres, and Chatwoot Rails** all ran with `restart: no` and would
not have survived a host reboot. Applied via `docker update --restart unless-stopped` (zero
downtime — no container recreated, `RestartCount: 0`, both services verified HTTP 200), and
persisted in `sistur-python/docker-compose.yml` and `chatwoot/docker-compose.yaml`.

Staging (`sistur-teste-*`) was deliberately left as-is.

> **Known limitation:** restart policy does not restore *ordering*. On host boot Docker ignores
> `depends_on`, so `sistur-flask` may start before `sistur-pg` accepts connections. It will crash
> and be restarted until the database is ready — expect a few restarts in the first seconds after a
> reboot. That is the policy working, not failing.

### 6.6 Security notes

- **§5.4 rule 5 (IDOR) is correctly identified as the top risk and correctly assigned to the backend.** It deserves an explicit CI test: authenticate as customer A, request customer B's `group_id`, assert `403`/`404`. This should be a merge blocker.
- **Secrets audit — done 2026-08-04, and it found something.** `SECRET_KEY` is *not* on the
  `"change-me-in-production"` default (good). But **production and staging share the same
  `SECRET_KEY` and the same `QR_SERVICE_TOKEN`**:

  | Secret | Prod | Staging | |
  |---|---|---|---|
  | `SECRET_KEY` | `sha256:1ddf38b7` | `sha256:1ddf38b7` | 🔴 identical |
  | `QR_SERVICE_TOKEN` | `sha256:2d63b44e` | `sha256:2d63b44e` | 🔴 identical |
  | `QR_SECRET_KEY` | unset → falls back to `SECRET_KEY` | same | 🔴 inherits it |
  | `BOT_API_KEY` | `aea69425` | `cb9e0c28` | ✅ correctly separated |

  Consequences: a Flask session cookie minted on `test-admin.` is **valid on `admin.`** — same
  signing key — and staging's `QR_SERVICE_TOKEN` opens **production's** `/api/internal/` endpoints,
  including `/api/internal/reservas/ingest`. Staging is on a public domain, so any weakness there
  becomes a pivot into production. `BOT_API_KEY` shows the separation was done once and not
  repeated. **Fix: rotate staging's values only** (production keeps its own, so nothing that talks
  to production is affected). Still open. `REVALIDATE_SECRET` and `SESSION_COOKIE_SECRET` must be
  generated per environment from the start rather than inheriting this pattern.
- `/api/public/reservas/catalogo` currently has **no authentication**. The original draft proposed adding `X-Api-Key` — **wrong header**. The WordPress plugin already sends `Authorization: Bearer <token>` (`class-sistur-api-client.php::request()`). Enforcing `X-Api-Key` would break it; enforcing `Bearer` will not. Use the scheme that already exists (§2.3).
- The current CORS allowlist (`supports_credentials=True`) and Socket.IO's `cors_allowed_origins="*"` should both be reviewed while touching this area. The wildcard on Socket.IO is unrelated to this project but is a real finding.

### 6.7 Migration and SEO risk — **substantially overstated**

*Rewritten 2026-08-04 against the live `wp_database`. The original text warned that a botched
migration "can cost months of organic traffic." That is calibrated for a mature content site with
years of accumulated authority. This is not one.*

| Evidence | Value |
|---|---|
| Published pages | **12** |
| Published posts | **2** (one is `hello-world`, the WordPress default) |
| Junk among the pages | ~5 — `hello-world`, `elementor-1696`, `elementor-2440`, `pagina-teste`, `2457-2` |
| **Real URLs worth preserving** | **≈ 8** |
| Site age | First content **2025-09-05** — ~11 months |
| SEO plugin | **None.** No Yoast, RankMath, SEOPress or AIOSEO |
| Indexable | Yes (`blog_public = 1`) |

Two of the "real" pages even compete with each other (`inicial` **and** `homepage`). With no SEO
plugin there are no curated meta descriptions or managed canonicals to migrate — there is no
metadata investment at risk, because none was ever made.

**Revised assessment: this is a checklist, not a project.** Three concrete items, all cheap:

1. **Apex, not `www`** — `home` and `siteurl` are `https://cachoeiradogirassol.com.br`, so that is
   the indexed host. Fixed in §2.2. *(Downgraded: NPM already serves both, so `www` is an alias,
   not a break. Choosing the apex is canonicalisation hygiene, not risk avoidance.)*
2. **`trailingSlash: true`** — every WP URL ends in `/`; Next defaults otherwise. Miss this and all
   ~8 URLs 404 at once. Cheap to do, catastrophic to forget.
3. **301 map for ~8 URLs** plus `<link rel="canonical">` (already emitted by `generateMetadata`,
   §4.2b) and a sitemap submission.

A staged cutover with Search Console monitoring is still worth doing — but as ordinary diligence,
not as the load-bearing risk of the programme. **§6.7 is no longer "the most under-specified section
relative to its risk"; that title now belongs to Phase 2** (Appendix D).

### 6.8 Verdict

**Proceed — but reschedule.** *(All four original conditions resolved 2026-08-04.)*

| # | Original condition | Outcome |
|---|---|---|
| 1 | 🔴 Validate the premise first (§6.1) | ✅ **Resolved.** The premise it defended was false (pricing was never duplicated) and so was the alternative it proposed (there is no WordPress worth keeping). Real justification: **delete a redundant runtime** (G8). |
| 2 | 🔴 Build the outbox + contract tests before the first ISR page | ✅ **Done**, and proven under a simulated outage rather than asserted (§4.7). |
| 3 | 🔲 Treat the client area as a backend project | Unchanged. Phase 3, budgeted honestly. |
| 4 | 🔴 Decide the CDN now; settle capacity + restart policy | ✅ **Resolved.** CDN is retrofittable (assets-only). Capacity is a non-issue and the migration *frees* ~1 GiB. Restart policy **fixed in production today**. |

The architecture is well-shaped: the tiering is right, the BFF choice is correct, and the plan is
unusually honest about pricing not being static.

**What measurement changed.** The invalidation chain — which §6.2 called the most likely place to
fail in production — is now the best-evidenced part of the system: it survived a receiver outage and
self-healed with no human intervention. Every other risk this document raised shrank on contact with
data: SEO (~8 URLs, no plugin), capacity (8.6 GiB free), CDN (origin in São Paulo).

**And the justification shrank with them.** This document was written as if it were fixing something
broken. It is not. The headless split already works; Sistur is already the single source of truth.
What remains is a genuine but unglamorous win: deleting four containers and ~2 GiB of runtime that
exist to serve one landing page and two forms.

**Therefore the honest verdict is no longer "proceed with conditions" but "proceed when convenient."**
There is no fire. The one thing that *was* urgent — production containers that would not survive a
reboot — had nothing to do with this migration and is already fixed. The remaining risk concentrates
in Phase 2 — recreating the revenue-generating forms. **Sections 7–9 now specify it**: the form
architecture (§7), the regression net that makes the rewrite safe (§8), and the funnel analytics
the new frontend must carry (§9). Appendix D records what the current WordPress actually does.

---

---

## 7. Booking Forms — the recreation

*Added 2026-08-04. §6.8 named Phase 2 as the least-specified part of this plan. Sections 7–9
close that gap.*

### 7.1 This is a recreation, not a port

The WordPress forms accumulated in layers: a standalone system that did everything itself, then
internal rewrites, then dismantling when the headless split arrived. What survives is ~4,000 lines
of real code (the 9,400 figure quoted earlier counts blanks, comments and 273 stray `console.log`
lines in the event form alone) carrying dead paths from every era.

**The specification is not in that jQuery. It is Sistur's API contract.** Sistur already owns
catalog, pricing, availability and persistence, so the old form is one encrusted client of a
contract that is documented, versioned and tested. Recreating means writing a new client.

The fear raised earlier — that undocumented business rules hide in the jQuery — was largely
unfounded. The concepts that looked client-only are modelled server-side:

| Concept | Where it lives in Sistur |
|---|---|
| churrasqueira, zona, mesa | 4 / 2 / 1 model & service files, served by `/api/recursos/disponibilidade` |
| `PhysicalAsset`, `SecurityDeposit` | modelled |
| `ResourceNotice` (`blocks_source`, `blocks_items`) | 4 files |
| `ReservaTemplate` (predefinições) | modelled |

**Use the old form as a UX reference — the order of steps, the wording, what a user expects to
see — and never as a specification of rules.**

### 7.2 Two forms, not three

Comparing the wizard panes in the existing templates:

| Form | Panes | Shape |
|---|---|---|
| day-use | 6 | Dados Pessoais → Dados da Reserva → Pagamento → Confirmação → resultado |
| orcamento | 6 | *identical to day-use — a legacy duplicate, candidate for deletion* |
| camping | 9 | same skeleton, one extra confirmation step, four result screens |
| evento | 9 | Dados do responsável → **Pessoas da reserva** → **Camping - Opções de Estadia** → Confirmação → **Montar refeição** |

day-use and camping are the **same form parameterised**. Single date vs range is already modelled
by `billing_type` (`FIXED` vs `PER_DAY`).

The event form is genuinely different, and for domain reasons rather than styling: it collects data
**per person** rather than per quantity, composes a meal from selectable items, and nests a camping
stay inside the event. That is a **configurator**, not a booking form with extra fields — which is
precisely why the seasonal campaigns became parallel implementations. They did not fit.

```
Reservation form  →  day-use, camping        (parameterised by category)
Event form        →  evento + réveillon + namorados + vinhedo   (seasonal ones become configuration)
```

**Decided 2026-08-04:** the seasonal variants will be absorbed by a generic event form. The ~1,624
lines of `evento-reveillon-2026.js`, plus `namorados` and `vinhedo`, therefore leave the porting
scope entirely.

### 7.3 The step model, derived from the contract

| # | Step | Endpoint | Auth |
|---|---|---|---|
| 1 | Category / what | `GET /reservas/api/public/catalogo` | 🟢 public |
| 2 | Dates | `GET /reservas/api/disponibilidade` + notices | 🔴 proxy |
| 3 | Items & quantities | `POST /reservas/api/public/simular` (live) | 🟢 public |
| 4 | **Resource** (churrasqueira, mesa) | `GET /reservas/api/recursos/disponibilidade` | 🔴 proxy — **conditional** |
| 5 | Customer data | local | — |
| 6 | Review + notice acceptance | → `agreed_notices_json` | — |
| 7 | Creation | `POST /api/internal/reservas/ingest` | 🔴 internal token |
| 8 | Payment | MP Brick (client) + `/api/v1/payments/*` | 🔴 proxy |
| 9 | Result | webhook confirms; poll `/payments/status/<id>` | — |

Step 4 being conditional is what lets one form serve both categories.

Availability endpoints are **authenticated**, so a public form cannot call them directly. Either
add `/api/public/` variants or proxy server-side — WordPress proxies today, and Next.js would do
the same through a Route Handler.

### 7.4 Two rules that are structural, not stylistic

**Rule 1 — the form never computes money.** Every displayed number comes from `simular`. No
derivation, no client-side arithmetic, not even for a subtotal preview. This is already true today
and is what made the "duplicated pricing logic" fear false; it must survive the rewrite.

**Rule 2 — a quote is bound to a fingerprint of the inputs that produced it.**

`ingest` recalculates server-side and rejects when the submitted `price_override` diverges by more
than 0.01. So stale form state does not produce a wrong charge — it produces a **rejected booking**,
which is exactly the `lastCalculatedTotal` bug class from the current wizard.

> Carry a hash of (category, dates, items, quantities, resource) alongside the quote. If any input
> changes, the quote is invalidated and submission is blocked until re-quoted.

This makes staleness **structurally impossible** rather than a bug to avoid by discipline — the
same principle as enqueueing invalidations from a database trigger instead of the service layer.

### 7.5 Where state lives

| State | Location | Why |
|---|---|---|
| Category, dates, items, quantities | **URL** (`searchParams`) | Shareable cart, survives refresh, back button works, server-renderable |
| Name, CPF, phone, e-mail | **Memory only** | **PII must never enter a URL** — it leaks into browser history, `Referer` headers and proxy logs |
| Returned quote | Memory, bound to the fingerprint above | Rule 2 |

### 7.6 Open decision

**Which customer fields does the form collect?** `Reserva` has `customer_name`,
`customer_document` and `metadata_info` (JSON). E-mail and phone presumably live in the JSON, but
that is convention rather than contract. This is the one genuine specification gap found — it must
be decided, not discovered.

---

### 7.7 Form configurability — decided 2026-08-04

**Decision: level 3.5 — a closed catalogue defined in code, freely assembled from the admin.**
Developers declare which steps and which fields exist; an administrator chooses which appear on
which category, in what order, and whether they are required. A genuinely new field still requires
a developer.

#### Why not level 4 (admin-defined arbitrary fields)

Measured against the 2,370 reservations in staging, `metadata_info` holds 29 distinct keys. Classified:

| Category | Keys | Volume |
|---|---|---|
| PII that should be a column | `telefone` (1,983), `email` (1,862), `observacoes` (1,685), `booking_name` (13) | high |
| Plumbing that should be a column | `origem`, `forma_pagamento`, `hora`, `plugin_version`, `editado_por_admin`, `is_balcao_mode`, `pdv_*`, `provider` | high |
| **Genuine business fields** | `trazer_pet` (1,685) · `evento`, `tipo_experiencia`, `pedido_prato`, `pedido_casal`, `pedido_vinho` — **4 rows each** | negligible |

Two conclusions follow, and both cut against level 4:

- **`metadata_info` was never used as a custom-field mechanism.** Six business fields appeared in the
  system's entire history, five of them in a single campaign that never repeated. The one with real
  volume, `trazer_pet`, is a permanent field that should simply have been a column. The bulk of the
  blob is `telefone` and `email` on ~80% of rows — a **schema gap**, not flexibility.
- **Level 4 aims at the wrong problem.** The strongest argument for it was that it would have
  prevented the seasonal forks. It would not: the fields from that campaign appear four times, while
  `evento-reveillon-2026.js` is 1,624 lines. That fork was about **flow** — per-person data, meal
  composition, a camping stay nested inside the event — not about fields.

What level 4 would additionally have cost: the golden-payload net of §8 depends on *same inputs →
same request*; with admin-defined fields the payload shape becomes **data rather than code**, and a
fixture cannot be written for a form that does not yet exist. Renames orphan historical values with
no Alembic to help. `AnalyticsService` aggregates over known columns, and EAV storage does not
aggregate well. And field catalogues accumulate: nobody deletes, and each dead definition may hold
personal data.

#### The design

Two registries in code, mirroring `LandingPageService.BLOCK_SCHEMAS`:

```python
class FormConfigService(BaseService):
    STEP_SCHEMAS  = {"datas", "itens", "recurso", "cliente", "revisao"}   # + declared props
    FIELD_CATALOG = {
        "customer_name":     {"tipo": "text",     "pii": True,  "core": True},
        "customer_document": {"tipo": "cpf",      "pii": True,  "core": True},
        "telefone":          {"tipo": "phone",    "pii": True},
        "email":             {"tipo": "email",    "pii": True},
        "observacoes":       {"tipo": "textarea", "pii": True},   # free text ⇒ always PII
        "trazer_pet":        {"tipo": "bool",     "pii": False},
        "hora":              {"tipo": "time",     "pii": False},
    }
```

Two flags carry the weight:

- **`core: True`** — the administrator may reorder or relabel it but never remove it. This is the
  `ReservaStatusConfig.is_system_reserved` pattern, which already protects the statuses the system
  depends on.
- **`pii: True`** — declared by whoever adds the field, in a pull request, and reviewable there.
  **Free text is always `pii: True` by rule**, because nothing can be assumed about its contents.

Storage, per `(source_id, category_id)` — the axis the form actually varies on, which is why
`ReservaConfig` (keyed by source alone, and currently holding **zero rows**) is not the right home:

```
sistur_reserva_form_config
  source_id, category_id        -- unique together
  steps_jsonb                   -- ordered, validated against STEP_SCHEMAS
  campos_jsonb                  -- [{chave, obrigatorio, ordem}], validated against FIELD_CATALOG
```

Validation follows `LandingPageService.validar_conteudo()`: unknown step or field → **rejected, not
ignored**, because a silently dropped field renders a form that collects less than the operator
believes it does.

#### What this buys for LGPD

Values continue to live in `metadata_info` — **no EAV table is needed**, because the catalogue makes
the blob legible. `anonimizar()` stops guessing and iterates `FIELD_CATALOG` where `pii is True`.

This is the direct answer to E.3.1, where clearing `customer_document` alone would have left a name
on 100% of rows and a phone on 84%. The catalogue also doubles as the inventory of personal data the
system collects, which is most of what Art. 37 asks for.

**One migration is required first:** the legacy keys already in `metadata_info` predate the
catalogue and must be classified — `plugin_version` and `is_balcao_mode` are not personal data,
`telefone` and `observacoes` plainly are. Until they are classified, anonymisation cannot be
complete no matter how good the catalogue is.

#### Held open

The **event form stays structurally fixed** in the first round. It is a configurator — per-person
data, meal composition, a nested stay — and configuring a configurator is where this class of
system usually collapses.

#### Related but separate

Promoting `telefone`, `email`, `observacoes`, `trazer_pet`, `hora` and `forma_pagamento` to real
columns is a **schema-gap fix**, not part of this design. It stands on its own merits and would
reduce the surface this catalogue has to describe.

---

## 8. Regression Testing Architecture

### 8.1 The reframe: the backend is already covered

Sistur has ~121 tests over the money logic, inside a suite of 1,645:

| Suite | Tests |
|---|---|
| `tests/services/test_reserva_service.py` | 47 |
| `tests/services/test_reserva_pricing_service.py` | 35 |
| `tests/services/test_pricing_discounts_calculate.py` | 13 |
| `tests/services/test_reserva_config_service.py` | 14 |
| `tests/services/test_desconto_percentual_reserva.py` | 12 |
| `tests/services/test_payment_service.py`, `tests/blueprints/test_payment_failure_logging.py` | — |

**The pricing engine is not the risk.** Combined with Rule 1 of §7.4 — the form never computes
money — the form reduces to a pure function of *inputs → request*. That is testable without a
browser, a database or Mercado Pago.

The question is not "will the price be right?" (Sistur guarantees that, and proves it). It is
**"will the form send the right request?"**

### 8.2 The layers

| Layer | Covers | Status |
|---|---|---|
| **L1 — Contract** | Python ≡ Zod ≡ React, for CMS blocks **and** `FIELD_CATALOG` / `STEP_SCHEMAS` (§7.7) | 🟡 exists for blocks; **broken in CI** — see 8.4 |
| **L2 — Golden payloads** | inputs → expected `simular` and `ingest` requests | 🔲 **where the value is** |
| **L3 — Pricing engine** | discounts, fees, holidays, tiers | ✅ ~121 tests. **Do not duplicate** |
| **L4 — End-to-end** | the funnel through a real browser | 🔲 Playwright against staging |
| **L5 — Payment** | Brick, PIX, webhook | 🔲 Mercado Pago sandbox; real money cannot be E2E'd |

### 8.3 L2 — golden payloads, captured rather than invented

The old and new forms hit **the same Sistur endpoints**. So the regression net can be built from
real traffic instead of imagined scenarios:

```
WordPress form (today)  ──┐
                          ├──▶  same simular / ingest payload?
React form (new)        ──┘
```

Capture requests the current forms produce, freeze them as fixtures, and assert the new form
reproduces them for the same inputs. Scenarios worth covering: holiday pricing, advance discount,
multiple items, a resource selection (churrasqueira), and a date range spanning a season boundary.

Two properties make this the right layer to invest in:

- It can be built **before a single line of React exists**, because it only needs the old form.
- It answers the objection that there is no test coverage on the current JS. There is none — but
  the comparison happens at the API boundary, so none is needed.

**Open decision:** capture against production (faithful, but touches real customer data) or
generate in staging with synthetic data (safer, less faithful). Production capture would require
stripping PII before anything is committed as a fixture.

### 8.4 ⚠️ L1 is currently decorative in CI

`tests/test_landing_block_contract.py` lives in this repository but reads `../sistur-web`, and
**skips silently when that directory is absent**. Since `sistur-web` is now a separate repository
(`github.com/Jordanpsx/Sistur-web`), a CI job that clones only this repo runs those tests green
while verifying nothing.

**A green run is not evidence the contract holds.** CI must clone both repositories side by side,
or the skip must be turned into a hard failure when an environment variable marks CI. Fix this
before relying on L1 for anything.

### 8.5 Order of work

1. **Capture L2 fixtures** from the current forms — day-use and camping.
2. **Fix L1 in CI** (8.4). A test that passes without checking is worse than no test, because it
   buys false confidence.
3. Only then write the React.

---

## 9. Funnel Analytics — visits, form opens, conversion

### 9.1 This extends an existing funnel upward

Sistur already measures the bottom of the funnel. `AnalyticsService.conversao_por_origem()`
deduplicates intents by CPF + check-in date and reports conversion per channel (WEB / BALCÃO /
BOT), alongside `resumo_periodo`, `por_origem`, `por_categoria`, `itens_mais_vendidos`,
`antecedencia_stats` and `serie_temporal`.

```
visitor on page  →  opens the form  →  reservation created  →  paid
     ❌ missing        ❌ missing            ✅ exists            ✅ exists
                                            └── AnalyticsService
```

This is **not a new analytics module**. It adds the two missing top-of-funnel stages and one query
method in the existing service, following the established log-table pattern (`integration_log`,
`ia_usage_log`, `bot_transcription_log`).

### 9.2 The constraint that dictates the design

§3.1 forbids the `(public)` route group from reading cookies. The same applies to `headers()`:
either one opts the route into dynamic rendering and destroys the ISR argument that justifies this
entire project (G1, G2).

**Therefore page-view counting cannot happen in a Server Component.**

| Where | Pros | Cons |
|---|---|---|
| **Client beacon** ✅ chosen | Does not touch ISR; naturally filters crawlers, which do not run JS | Misses visitors with JS disabled |
| Nginx Proxy Manager logs | No JS at all | Counts bots, no funnel events, no correlation possible |

### 9.3 Events

One endpoint, fired from a `'use client'` component:

| Event | Fires when | Scope |
|---|---|---|
| `page_view` | Any page mounts | **All pages** |
| `form_open` | **User interacts with the first field** | Funnel |
| `form_step` | Step advances (`{step: n}`) | Funnel |
| `quote_requested` | `simular` is called | Funnel |
| `submit_attempt` | Immediately before `ingest` | Funnel |

**Decided 2026-08-04 (b):** `form_open` fires on **first field interaction**, not on render. Someone
who scrolls past the form did not open it; this keeps the conversion denominator honest.

### 9.4 Correlation — how conversion is computed

```
sessionStorage: visit_id = uuid()      ← not a cookie; per-tab, dies when the tab closes
      │
      ├─ sent with every event
      └─ sent with ingest → Reserva.metadata_info.visit_id
```

`metadata_info` is an existing JSON column on `Reserva`, so **no change to the reservation schema**.

Conversion becomes a join: distinct `visit_id` with a `form_open` event as denominator, reservations
carrying a matching `visit_id` as numerator.

**Decided 2026-08-04 (c):** only `ReservaOrigin.WEB` counts toward the numerator. A booking taken at
the counter or by the bot must never appear as a conversion of someone who opened the website.

**Decided 2026-08-04 (a):** count **visits per page** only — X views on the hero page, Y on the
restaurant page. **Not unique visitors.** Uniqueness requires a persistent identity, which means a
cookie, which means a consent banner. The cost is not worth the metric.

### 9.5 LGPD

Three choices that keep this defensible under Brazilian data-protection law:

1. **No cookie.** `sessionStorage` is per-tab and cleared on close. It is not a cookie, so **no
   consent banner is required**. A cookie would demand one.
2. **Do not store the IP address.** An IP is personal data under the LGPD. Anonymous aggregate
   counting rests on legitimate interest; tracking an individual does not.
3. **`visit_id` identifies nobody.** It is a random per-tab value with no link to a person until it
   becomes a reservation — at which point the personal data exists for an independent, lawful reason.

### 9.6 Storage and request path

New table `sistur_web_events`, matching the existing log-table convention.

The beacon posts to a **Next.js Route Handler**, which forwards to Sistur with the Bearer token —
**not** to a public Sistur endpoint. Sistur has no rate limiting anywhere (§6.6), and an unauthenticated
public write endpoint is an invitation to inflate metrics or fill a table.

### 9.7 Scope, stated honestly

This is a **funnel, not an analytics product**. It answers exactly three questions: how many visits
per page, how many opened a form, and what fraction of those booked.

If richer web analytics is wanted later — referrers, geography, cohorts, time on page, session
replay — that is a different product, and the answer is **self-hosted Umami** (cookieless,
LGPD-friendly, runs on the Postgres already present) alongside this, not an extension of it.

The funnel must stay first-party for one specific reason: **no off-the-shelf tool can join against
the reservations table**, which is the only way to know whether someone who opened the form
actually booked.

---

## 10. Abandoned reservation retention — 7-day deletion without losing conversion

> **Decision, 2026-08-17:** agreed in principle, **not implemented now.** The
> immediate goal is a working booking form. This section exists so the design
> constraint is settled before the funnel starts producing the data it describes.

### 10.1 The rule

A reservation that has sat `PENDING` for **7 days** is abandoned. It must stop
holding personal data. It must **not** stop counting toward conversion rate.

Those two requirements pull in opposite directions, which is why this is a
design note and not a `DELETE` statement.

### 10.2 What exists today

Two mechanisms already work and must not be disturbed:

**Capacity is already released.** `verificar_disponibilidade` filters on

```python
or_(
    and_(Reserva.status == ReservaStatus.PENDING,
         Reserva.expires_at > datetime.now(timezone.utc)),
    Reserva.status == ReservaStatus.PAID,
)
```

so an expired `PENDING` stops blocking inventory 15 minutes after creation,
with no cleanup job. **Retention is not an availability problem** — nothing is
stuck. This is purely about holding personal data past its purpose.

**Nothing deletes anything.** No scheduled job reads `expires_at`. The rows
accumulate indefinitely.

Measured 2026-08-17:

| | |
|---|---|
| `PENDING` past `expires_at` | 530 |
| …carrying a CPF | 510 |
| Oldest | 2026-03-19 (5 months) |
| Accrual | ~100/month, before the new funnel exists |

### 10.3 Why deletion is the wrong primitive

Conversion rate is `PAID ÷ (PAID + abandoned)`. Hard-deleting abandoned rows
drives the denominator to the survivors, and the measured rate climbs toward
100% — the metric improves precisely because the failures were erased. Any
retention job that deletes rows silently corrupts §9's funnel.

So the operation is **anonymisation in place**, not deletion. LGPD Art. 12 §1:
anonymised data falls outside the law entirely, provided re-identification would
require unreasonable effort.

What is cleared: `customer_name`, `customer_document`, and the contact keys
inside `metadata_info` (`telefone`, `customer_phone`, `whatsapp_contato`,
`booking_name`, `observacoes`, `conversation_id` — see E.2).

What survives: `status`, `origin`, `check_in_date`, `criado_em`, the item links
and the price snapshots. Every field §9 counts on.

### 10.4 The part that makes this harder than it looks

**Anonymising the reservation does not anonymise the audit trail.**

`ReservaService._SNAPSHOT_FIELDS` includes `customer_name` and
`customer_document`, and `AuditService.log()` writes them into
`previous_state`/`new_state` on every create and every edit.

Measured 2026-08-17: **2,476 audit rows carry `customer_document`.**

Clearing the `Reserva` row leaves every CPF sitting in the audit log. Three ways
out, none free:

| Approach | Cost |
|---|---|
| Anonymise the matching audit rows too | The audit trail stops being immutable, which is the property it exists for |
| Stop snapshotting the two PII fields | Loses the ability to prove what a customer's name was changed *from* — the reason the snapshot exists |
| Redact PII from snapshots at write time, keeping a one-way hash | Preserves "did this field change" without keeping the value; loses "changed from what" |

**The third is the recommended direction**, and it is worth noting that it only
helps rows written *after* the change. The existing 2,476 need a one-off pass
regardless of which option is chosen.

This choice must be made before the job is written. Building the anonymiser
first and discovering the audit log afterwards would mean a second migration
over the same rows.

### 10.5 A second-order effect worth stating

Anonymising at 7 days means **a customer who abandons cannot be contacted after
day 7** — no recovery e-mail, no "you left something behind" WhatsApp. That is a
real commercial cost, and it is the direct consequence of the rule, not an
oversight.

If recovery outreach is wanted, the retention window is the lever: 7 days is a
choice, and a longer one needs a stated purpose under Art. 6, I to justify it.

### 10.6 Re-identification, honestly

Clearing the name and CPF leaves date, items and total. At ~100 abandonments a
month, an operator with the till records could plausibly re-identify a specific
booking by matching a date and an amount.

Art. 12 §1 sets the bar at *reasonable effort*, so this may not qualify as
anonymised in the strict sense. If it must, the surviving fields need
coarsening — `criado_em` to a date rather than a timestamp is the usual first
step. **Flagged, not decided.**

### 10.7 Scope when this is picked up

1. Decide the audit-snapshot question (§10.4) — blocking, do this first
2. `ReservaService.anonimizar_abandonadas(dias=7)` — service layer, audited, tested
3. Scheduled job, daily, alongside the existing `finalizar_ausencias` cron
4. One-off pass over the 530 existing rows and the 2,476 audit rows
5. Verify §9's conversion query still returns the same numbers before and after

---

## 11. Immersive media layer — video, POV cards and mixed galleries

The catalogue reads like a price list. A place people choose with their eyes
should sell the drop and the quiet before it asks for a CPF. Three components
exist for that, in `src/components/imersivo/`:

| Component | Job |
|---|---|
| `HeroVideoBanner` | First fold: drone footage, gradient, headline, Day Use / Camping |
| `ExperienceCard` | One activity — zipline, tree climbing — with POV video in place of a still |
| `ImmersiveGallery` | A space (restaurant, barbecue area) as photos, video and 360° |

`VideoDeFundo` underpins the first two.

> **Status: idea, not commitment.** These components exist so the shape is
> thinkable, not because the feature is due. Nothing renders them, nothing is
> tested, and that is deliberate — the system grows first. Treat everything
> below as a sketch to argue with, and revisit it when the media and the
> decisions behind it actually exist.

### 11.1 Media has a home — `sistur_media_assets` and `/midia`

**There is not one video file in the media library.** Zero `.mp4`, zero `.webm`.
Every component here therefore treats the poster image as the real content and
the video as an enhancement that may never arrive — not as graceful degradation,
but as today's state. Shipping a hero that needs footage to look finished means
shipping a broken hero.

What to film, in order of return: a drone pass over the falls (hero), a zipline
POV (the card that has the least to show as a still), the barbecue areas A and B
(gallery), the restaurant at service.

**The library now exists.** `MediaAsset` records the files; the bytes live in a
bind mount at `/root/apps/sistur-midia-teste` (staging), mounted into the
container at `/app/midia`. Bind mount rather than named volume for two reasons:
the operator can back it up with `cp`, and the day Nginx serves these files
directly it points at that path. The image has no code mount, so without it a
rebuild would take the library with it.

| Surface | Auth | Job |
|---|---|---|
| `GET /midia/<nome>` | none | Serves the bytes. Public by necessity — `next/image` and `<video>` call it |
| `GET /admin/midia/` | `configuracoes.view` | The library, with the address ready to copy |
| `POST /admin/midia/upload` | `configuracoes.edit` | Adds a file |
| `POST /admin/midia/<id>/deletar` | `configuracoes.edit` | Removes it from the library |
| `GET /api/public/midia/` | none | JSON listing, so the site asks instead of storing addresses |

Upload decisions worth knowing, because this is the surface that gets a web
system opened:

* **The stored name is generated, never received.** `../../etc/cron.d/x` is a
  valid filename. A UUID plus an extension we chose goes to disk; what the
  browser sent becomes a label in the database.
* **The extension comes from the content.** A `.jpg` starting with `<?php` is a
  `.jpg` to anything trusting the suffix, so the first bytes decide.
* **The format list is closed.** SVG is deliberately out: it is XML, it executes
  script, and nothing here needs it.
* **Deleting is soft, and the bytes stay.** A published page may point at the
  file; trading "gone from the library" for "broken image on the site" is worse.
  Reclaiming disk is a separate sweep that cross-references what pages use.

`sistur-web` reads it through `lib/sistur/midia.ts`. The API returns a relative
path — the host differs between staging and production, and `SISTUR_MIDIA_URL`
is what the browser can actually reach (`SISTUR_API_URL` is internal Docker DNS
and resolves nowhere outside the network).

That also settles §11.4's second gap: with media in a known place, validating a
video's host is checking one prefix rather than trusting a pasted address.

Still missing: **video posters**. Pulling a frame needs ffmpeg server-side,
which is its own decision. Until then a video enters without one and the
browser shows the first frame via `preload="metadata"`.

Until footage exists the same components render from stills, and the library
holds three usable photographs — the falls in full flow, the falls from below, and the pool.
Everything else under `uploads/` is a graphic, a receipt, or the theme's demo
content. A hero photograph of somewhere else is worse than no video.

### 11.2 Autoplay is an accessibility decision

Background video plays only when **all** of these hold:

- `prefers-reduced-motion` is not `reduce` — looping motion behind text causes
  nausea and disorientation for vestibular sensitivity; this is not a taste
  setting
- the browser does not report `saveData` or a 2G/3G connection — visitors reach
  this site from the road
- the element is within 200px of the viewport

The element is `aria-hidden` and `tabIndex={-1}`: it is decoration behind text,
and everything that must be read lives in the content above it. `muted` and
`playsInline` are what allow autoplay on iOS at all; without both, the video
either opens fullscreen or never starts.

In the gallery's viewer the rule inverts — `controls`, no autoplay. There the
visitor asked to watch.

### 11.3 Price stays where price lives

`ExperienceCard` has two modes, chosen by whether `onQtd` is passed. With it the
card sells; without it the card **announces** — availability and nothing else.

That second mode is the near-term one. Zipline and tree climbing run on Sundays
and are **not sold through the site**; announcing them is the intent, and a
disabled "Adicionar" would promise a booking the funnel cannot make. The
`visible_to_web = false` flag on those items stays as it is.

In selling mode, `preco` is a number **the Sistur resolved**, never a
literal. Without a chosen date it renders "Escolha a data para ver o valor"
rather than a figure. The WordPress home kept prices in ACF fields and they
drifted — it advertised R$ 35,00 for a weekend the engine charged R$ 40,00 for.
Under CDC Art. 30 the advertisement binds the supplier.

### 11.4 What has to exist for these to reach the site

The components are foundations, not a feature: nothing renders them yet. A
component nobody mounts is dead code — `CardAdicional` sat orphaned through the
resource refactor until camping needed it back.

To go live each needs a CMS block, following `LandingPageService.BLOCK_SCHEMAS`:

| Block | `req` | `opt` | `url` fields |
|---|---|---|---|
| `hero_video` | `title`, `poster` | `subtitle`, `video_url`, `video_type` | `poster`, `video_url` |
| `experience_cards` | `items[]` (each `item_id`, `poster`) | `title`, per-item `video_url` | posters, videos |
| `immersive_gallery` | `items[]` (each `type`, `poster`) | `title`, per-item `src`, `alt`, `legenda` | posters, srcs |

`experience_cards` carries `item_id`, never a name or a price: the title,
description and figure are resolved from the catalogue at request time, so
renaming a tariff in the admin cannot leave stale copy on the home page.

Two backend gaps to close alongside:

1. **Video hosting is unconstrained.** `next.config` restricts image hosts
   through `remotePatterns`, but `<video src>` answers to nothing. Either
   validate the host in the block schema the way `HrefSchema` already does, or
   accept that an operator can embed a video from anywhere.
2. **Announcing is not selling.** Tirolesa, Arvorismo and the Combo stay at
   `visible_to_web = false`. A block that announces them needs no catalogue
   visibility and no `item_id` — copy and a poster are enough. Selling them
   later is a separate business decision, not a deploy.

### 11.5 The 360° viewer is deliberately a shell

A sphere viewer costs hundreds of kilobytes of JavaScript and needs WebGL.
Loading it in every gallery against the chance a panorama exists penalises
everyone who came to look at photographs. The `360` item renders its flat
preview — which is honest, it is a picture of the place — carries the
"360° View Enabled" affordance, and exposes the panorama URL on
`data-panorama`. `react-photo-sphere-viewer` mounts through `dynamic()` on the
day there is a panorama worth mounting it for.

### 11.6 Testing gap, stated plainly

The suite tests pure functions and the rendered HTML of live pages. There is no
component-level testing — no jsdom, no Testing Library. These three are the
first components with real behaviour of their own (autoplay gating, hover versus
in-view, keyboard navigation in the viewer), and none of it is covered.

**Deferred on purpose.** Tests come after the feature is real, not before it
leaves the drawing board — a suite written against a sketch pins down decisions
nobody has made yet. Until then, treat §11.2 as unverified by machine and worth
checking by hand on a real phone.

---

## Appendix A — Phasing

| Phase | Scope | Status | Blocks on |
|---|---|---|---|
| **0** | Host capacity ✅ · restart policy ✅ · URL inventory ✅ · CDN decision ✅ · secrets audit ✅ *(found shared prod↔staging secrets — rotation still pending, §6.6)* | 🟡 **effectively closed.** OpenAPI spec moved to Phase 2 — see note | — |
| **1a** | Landing CMS schema + trigger, `LandingPageService`, `/api/public/pages`, revalidation worker, block registry, `[[...slug]]`, contract tests | ✅ **committed** (`8d34ff8`) and **applied to staging** (`b937ac8c5a82`). Not pushed. | — |
| **1b** | `sistur-web` container + Dockerfile + compose, design tokens, `trailingSlash`, apex domain, sitemap, 301 map (~8 URLs), Redis cacheHandler (F4), admin UI + `PUT` endpoint for JSONB | 🔲 not started | — |
| **2** | **Recreate** the reservation form (§7) + funnel analytics (§9), guarded by the golden-payload net (§8); then the event form absorbing the seasonal variants; then **WordPress runtime deletion** | 🔲 **highest-risk phase** — specified in §7–9, current state in Appendix D | Phase 1b |
| **3** | `Cliente` model + portal auth API in Sistur; then `(client-area)` | 🔲 | Phase 2, and backend capacity |

> **OpenAPI moved out of Phase 0.** It was listed there because §6.4 flags that the Zod schemas
> mirror Sistur's contract with nothing enforcing agreement. For Phase 1a the contract is small and
> already guarded by `tests/test_landing_block_contract.py`. The real need arrives in Phase 2, where
> the endpoints are larger and money-bearing. It blocks nothing today.

**Done for 1a:**

1. ✅ Alembic migration generated, then **rewritten by hand** — autogenerate emits no CHECK
   constraints, partial indexes, functions, triggers **or server defaults** (§4.7 item 4).
2. ✅ Ghost-revision protocol followed: rebuild → migrate → `docker cp` → upgrade → commit,
   with no rebuild between `flask db migrate` and the commit.
3. ✅ Applied and round-tripped on staging (§4.7b).

**Still open:**

4. Rotate staging's `SECRET_KEY` and `QR_SERVICE_TOKEN` (§6.6). ⚠️ Confirm first whether any
   physical kiosk points at staging — rotating the token would break it.
5. `git push origin develop` when ready. Safe now: staging already runs this code and the database
   is already at head, so the CI rebuild is idempotent.
6. Add the `revalidation-worker` service with `restart: unless-stopped` — **deliberately deferred**
   until `sistur-web` exists. With no destination it would only accumulate failed deliveries.
7. Cross-check the Node-side HMAC once `sistur-web` runs (§4.7 — the one unverified link).
8. Add triggers for the reservas catalog tables to close the remaining half of F2.

## Appendix B — Referenced Sistur Surface

| Endpoint | Use |
|---|---|
| `GET /api/public/pages` | Published slugs — `generateStaticParams` + sitemap ✅ built |
| `GET /api/public/pages/<path:slug>` | Landing CMS payload; `ETag` + `304`; `<path:>` is required for nested permalinks ✅ built |
| `GET /api/public/reservas/catalogo` | Tier 1 — sources, categories, items, base prices |
| `GET /api/public/reservas/api/public/notices` | Tier 2 — date-range notices *(note the duplicated path segment; worth normalising during this work)* |
| `POST /api/v1/payments/process` | Checkout |
| `POST /api/v1/payments/generate-manual-pix` | PIX flow |
| `GET  /api/v1/payments/status/<payment_id>` | Payment polling |
| `GET  /api/v1/payments/config` | MP public config |
| `POST /reservas/api/public/simular` | Live quote — **already used by the WP plugin** via `simulate_price()` |
| `POST /api/internal/reservas/ingest` | Bearer `QR_SERVICE_TOKEN` — **the live booking path today**; 528 reservations went through it |
| *(to be built)* `/api/v1/pages/<slug>` (`PUT`) | Landing CMS write endpoint for AI agents — the use case that motivated §4.2b, still unexposed |
| *(to be built)* `/api/v1/portal/auth/*`, `/api/v1/portal/me/*` | Client area |

Next.js should call the **same endpoints the plugin already calls**. They are not new integration
surface — they are proven in production.

## Appendix C — Phase 1a Implementation Map

### Backend — ✅ committed in `8d34ff8` (this repository)

| File | Role |
|---|---|
| `docs/landing_cms/schema.sql` | Reference DDL — tables, constraints, indexes, trigger, `pg_notify` |
| `docs/landing_cms/README.md` | Module docs, deploy order, verification log |
| `app/models/landing.py` | `LandingPage`, `RevalidationOutbox` (dialect-variant types) |
| `app/services/landing_page_service.py` | Block validation — the trust boundary |
| `app/blueprints/api_public/routes.py` | `GET /api/public/pages[/<path:slug>]` *(modified)* |
| `app/workers/revalidation_worker.py` | Outbox drainer — **separate container**, not yet deployed (§4.4) |
| `tests/test_landing_block_contract.py` | Python ≡ Zod ≡ React registry, + tag prefixes |
| `migrations/versions/b937ac8c5a82_*.py` | **Hand-written** — autogenerate output was unusable (§4.7 item 4) |
| `Landing_plan.md` | This document |

### Frontend — ✅ published to `github.com/Jordanpsx/Sistur-web` (separate repository)

Version-controlled as of 2026-08-04 (`6860e21`, branch `main`). Still **source only**: no
`package.json`, no `tsconfig.json`, no `Dockerfile`, no CI, and **the TypeScript has never been
compiled or run**. Not deployed.

| File | Role |
|---|---|
| `src/lib/sistur/tags.ts` | Cache tag registry |
| `src/lib/sistur/pages.ts` | Typed fetchers + Zod contract |
| `src/app/(public)/[[...slug]]/page.tsx` | Catch-all ISR renderer |
| `src/components/blocks/index.tsx` | Block → component registry |
| `src/app/api/revalidate/route.ts` | HMAC-verified webhook receiver |

> ⚠️ **The contract now spans two repositories.** `tests/test_landing_block_contract.py` lives here
> but reads `../sistur-web`, and **skips silently when that directory is absent**. A green test run
> is therefore not proof the Python ≡ Zod ≡ React contract holds — it may mean the checkout is
> simply missing. CI must clone both repositories side by side, or the guard is decorative.

### Known gaps in 1a

- No admin UI yet for editing `content_jsonb` — writes go through the service layer only.
- No `PUT /api/v1/pages/<slug>` endpoint for AI agents yet; `LandingPageService.salvar_conteudo()`
  exists and is audited, but nothing exposes it over HTTP.
- `gallery` block renders a placeholder; it still needs the child RSC that fetches `ResourceImage`.
- `sistur-web` has no `package.json`, `Dockerfile` or compose service — it is source only.

---

## Appendix D — What WordPress Actually Does (audited 2026-08-04)

*This appendix exists because most of this document's original risk assessment was built on
assumptions about WordPress that turned out to be wrong. Everything below was read from the live
`wp_database` and the plugin source in `cachoeira-wordpress-prod`.*

### D.1 The live path — already fully headless

`reservas-cachoeira-girassol-main` is **presentation only**. Its `Sistur_Api_Client`
(`includes/api/class-sistur-api-client.php`) delegates everything:

| Method | Purpose |
|---|---|
| `get_catalog()` / `get_catalog_for_dayuse()` | Inventory |
| `simulate_price()` | **Pricing — Sistur computes, WP displays** |
| `get_advance_discount()` | Discount rules |
| `create_booking()` | Persistence |
| `get_mp_config()` | Mercado Pago config |

The day-use form states it outright: *"O formulário é enviado diretamente para
`/api/internal/reservas/ingest` via AJAX."* Auth is `Authorization: Bearer <token>`.

### D.2 The legacy path — frozen, not active

These exist in the repo and mislead a code-only reading. They serve the WP admin rendering **old
records**, not the funnel:

| Artefact | Reality |
|---|---|
| `rcg_recalcular_camping_from_post()` | Docblock: *"Used in admin metabox to show correct breakdown."* Recalculates saved post meta. |
| `class-reservas-admin-rental-adjustment.php` | Same lineage |
| `class-c6bank-pix.php` | C6 Bank PIX — superseded by Mercado Pago via Sistur. Worth confirming before deletion. |
| CPT `orcamento` — **528 records** | `public => false`, `publicly_queryable => false`. **Not indexable, no data exposure** (checked, because 528 customer quote records would have been an LGPD problem). |

**The cutover is visible in the data:** 189 (Jan) → 267 (Feb) → 75 (Mar) → **0**. Last record
**2026-03-22**. WordPress has not written a reservation in ~4.5 months.

### D.3 Consequences for Phase 2

The good news: **there is no business logic to port.** Phase 2 rebuilds two forms in React against
APIs that already exist, are already the source of truth, and have already processed 528 bookings.

The three questions it must still answer:

1. **The 528 `orcamento` records.** Migrate to Sistur, export as a dead archive, or discard? They are
   the only customer data that exists solely in WordPress. Deleting the runtime deletes them.
2. **The Mercado Pago `notification_url`** — see D.4. This replaces `class-c6bank-pix.php` as the
   top deletion risk; an earlier revision of this appendix named the wrong artefact.
3. **Payment parity.** Sistur's Mercado Pago flow must cover everything the forms do today
   (PIX generation, status polling) before WordPress goes away.
4. **Scope.** The forms are **three** wizards (day-use, camping, **evento**) plus seasonal variants
   (`reveillon-2026`, `namorados`, `vinhedo`) — ~9,400 lines of jQuery over a shared 917-line wizard
   base, backed by **33 public (`nopriv`) AJAX handlers**. Appendix A's one-line "port camping +
   day-use forms" is the largest under-estimate in this document. Several handlers are visibly
   duplicated (`enviar_orcamento` / `rcg_enviar_orcamento`, two PIX-preview variants, three price
   calculators), so the live surface is smaller — but it needs triage before anyone estimates.

> ⚠️ `rcg_buscar_cpf` is a **`nopriv`** handler that looks up by CPF. If it returns customer data,
> that is an enumeration vector — Brazilian CPFs are check-digit-verifiable and widely leaked.
> Review before reproducing it in any new frontend.

**This is now the highest-risk phase in the plan** — it touches the revenue path — and it is the
least specified. The scrutiny §6.7 was absorbing belongs here.

### D.4 Payment and status synchronisation — WordPress is **not** in the loop

*Audited 2026-08-04. This is the part of the system most likely to be broken by accident during
Phase 2, and the part least visible from reading the repository.*

The reservation status changes **by itself** while the customer pays. The mechanism is a
server-to-server webhook that does not involve WordPress at all:

```
CHANNEL 1 — AUTHORITATIVE (changes the status)
  Mercado Pago ──POST──▶ administrativo.cachoeiradogirassol.com.br
                          /api/v1/payments/webhook            ← WordPress absent

CHANNEL 2 — COSMETIC (only so the open tab notices)
  Browser ──poll──▶ WP admin-ajax ──▶ Sistur /api/v1/payments/status/<id>
```

**Creation.** The Brick submits to WP `admin-ajax?action=rcg_process_mercadopago`, which relays to
Sistur `/api/v1/payments/process` with the Bearer token — **the token never reaches the browser**.
Sistur creates a `PaymentTransaction`, flushes to obtain `txn.id`, and sends it to Mercado Pago as
**`external_reference`**. PIX gets a 12-minute expiry. The returned `qr_code_base64` / `ticket_url`
are persisted to `Reserva.pix_data` and passed back up to the browser.

**Confirmation.** Mercado Pago calls Sistur's webhook. Sistur **re-queries the Mercado Pago API for
the real status rather than trusting the notification payload**, resolves the transaction by
`external_reference` (with a legacy fallback via `Reserva.payment_id`), and calls
`_recalcular_saldo_reserva()` — which is what moves the reservation `PENDING → PAID`. The customer
can close the tab mid-payment and the reservation still confirms.

Design points worth preserving in any rewrite:

- Never trusts the webhook payload — always re-queries. Guards against forged notifications.
- `external_reference` is the **transaction** UUID, not the reservation id, so redelivery and
  concurrent paths stay idempotent per transaction.
- Returns HTTP 200 even when nothing was done, because Mercado Pago retries otherwise.
- Missing `MP_ACCESS_TOKEN` writes an `IntegrationLog` (`SISTUR_SYNC` / `WEBHOOK_CONFIG_ERROR`)
  whose message states outright that the customer paid and the reservation will never leave
  `PENDING`. The silent-failure mode was anticipated.

#### ⚠️ The `notification_url` is configured outside the codebase

**Sistur never sets `notification_url`** — the string does not appear anywhere in `app/`. It relies
on the URL configured in the **Mercado Pago dashboard**. WordPress, by contrast, *does* set it per
payment, to `https://cachoeiradogirassol.com.br/wp-json/rcg/v1/mp-webhook` — a handler that operates
on the frozen `orcamento` post type and is therefore inert.

Per the system operator (2026-08-04, **recollection — confirm in the dashboard before Phase 2**):
Mercado Pago notifies Sistur directly at `administrativo.cachoeiradogirassol.com.br`, and a second
URL is configured for the test environment. Verified independently: that endpoint is publicly
reachable and returns `400` to an empty payload — the expected branch.

If that recollection is wrong and the dashboard points at anything WordPress serves, deleting the
runtime produces the worst available failure: **the customer pays, Mercado Pago cannot deliver the
notification, and the reservation stays `PENDING` for ever.** Silent on both sides.

**Implication for Next.js:** none. WordPress is not in the authoritative path, so replacing it swaps
only the polling relay. The webhook remains Mercado Pago → Sistur, provided the dashboard URL is
left alone.

### D.5 Deletion checklist (Phase 2 exit)

- [ ] **Confirm the Mercado Pago dashboard `notification_url` points at Sistur, not WordPress** (D.4)
- [ ] Confirm C6 PIX is dormant
- [ ] Decide and execute the `orcamento` archive — **472 CPFs, 472 e-mails, 520 phones**, with no
      active purpose since 2026-03-22. Retaining them is already an Art. 15/16 matter (Appendix E)
- [ ] Close the unauthenticated `buscar-cpf` REST route (Appendix E.4) — one line, breaks nothing
- [ ] Verify payment parity in staging
- [ ] Repoint DNS: apex → `sistur-web`, with `trailingSlash: true` and the ~8 301s live
- [ ] Watch Search Console for one full crawl cycle
- [ ] **Then** stop and remove `cachoeira-wordpress-prod`, `cachoeira-db-prod`,
      `cachoeira-wordpress-test`, `cachoeira-db-test` → **frees ≈ 2.0 GiB**

---

## Appendix E — LGPD findings (audited 2026-08-04, **deferred by decision**)

> **Decision, 2026-08-04:** this is deferred. Most of it will be resolved by the WordPress →
> Next.js transition, and how the data is handled afterwards will be decided post-transition.
> Recorded here so the findings are not lost, not as a work item for now.
>
> **One exception is called out below** because it differs in kind rather than degree.

### E.1 Why storage alone is already an infraction

LGPD is not a breach-notification law. Art. 5, X defines *tratamento* to include "coleta, …
**armazenamento**, … eliminação" — holding data **is** processing. So two independent families of
infraction exist:

| Exists from storage alone | Triggered by exposure |
|---|---|
| Art. 7 / Art. 11 — a legal basis is required for every operation | Art. 46 — security measures |
| Art. 6, I and III — purpose and necessity | Art. 48 — duty to notify ANPD and subjects |
| **Art. 15/16 — elimination once the purpose ends** | |
| Art. 9 — the subject must have been informed | |

Two consequences that are easy to get wrong:

- **Harm is not required** for an administrative infraction (Art. 52). Harm belongs to civil
  liability (Art. 42), a separate track. "Nothing leaked, so nothing happened" does not hold.
- **Exposure does not create the infraction — it multiplies the sanction.** Art. 52 §1 weighs
  gravity, repetition, cooperation and *whether mitigating measures were adopted*.

### E.2 Personal data held

| Location | Fields |
|---|---|
| `Reserva` | `customer_name`, `customer_document` (CPF) |
| `Reserva.metadata_info` (JSON) | `telefone`, `customer_phone`, `whatsapp_contato`, `booking_name`, `observacoes`, `conversation_id` |
| `BlacklistEntry` | name, CPF, phone, e-mail |
| `IntegrationLog` | `customer_name`, `ip_address` |
| `Funcionario` | name, CPF, e-mail, phone, `foto` |
| `TransacaoEstoque`, `PerdaEstoque` | `ip_address` |
| Ponto | employee GPS at punch time |
| WordPress `orcamento` | **472 CPFs · 472 e-mails · 520 phones** |

**Sensitive data (Art. 5, II):** `TipoAusencia.ATESTADO` is health-related — it records that an
employee had a medical event. It needs an Art. 11 basis rather than Art. 7; labour-law obligation
(Art. 11, II, "a") supplies one, but sensitive data also implies stricter security and likely a
DPIA (Art. 38).

**Not sensitive:** `Funcionario.foto` is commented in the source as a profile photo URL. It is not
biometric. It would become so the day it is used to identify someone.

### E.3 Findings

| # | Finding | Evidence | Article |
|---|---|---|---|
| 1 | ⚠️ **WordPress `/wp-json/rcg/v1/buscar-cpf` is unauthenticated** and returns name, e-mail, phone, birth date, address and booking history for any CPF | `'permission_callback' => '__return_true'`; endpoint tested live, responds; 472 CPFs reachable | Art. 46, Art. 6 VII/VIII |
| 2 | Nothing is ever eliminated | No purge/anonymisation routine anywhere; `deleted_at` is soft-delete; 5 scheduled jobs, none for retention | Art. 15/16, Art. 6 III |
| 3 | No read auditing | `AuditAction.view` exists in the enum, emitted **0 times**; `export` emitted once | Art. 37, Art. 6 X |
| 4 | `SECRET_KEY` and `QR_SERVICE_TOKEN` identical prod↔staging | Same hash on both; staging is on a public domain | Art. 46 |
| 5 | PII accumulating inside `metadata_info` JSON | See E.3.1 — measured, not asserted | Art. 6 III |

#### E.3.1 Clearing the CPF alone would anonymise nothing

LGPD protects *information relating to an identifiable person* (Art. 5, I), not a list of field
types. Name and phone sit in the same tier as CPF — and **none of the three is sensitive data**;
Art. 5, II is exhaustive and lists health, biometric, racial, religious, political, union, sexual
life and genetic. CPF is a direct identifier, not sensitive data. The only sensitive data held is
`TipoAusencia.ATESTADO`.

Measured against the 2,370 reservations in staging, if anonymisation cleared only
`customer_document`:

| Would survive | Rows | % |
|---|---|---|
| `customer_name` | **2,370** | **100%** |
| `metadata_info.telefone` | **1,983** | **84%** |
| `metadata_info.observacoes` (free text) | 1,685 | 71% |
| `metadata_info.conversation_id` | 52 | — |
| `booking_name` | 13 | — |
| `whatsapp_contato` / `customer_phone` | 7 | — |

Three traps this exposes:

- **`conversation_id` is a pointer back to the identity.** It resolves to a Chatwoot conversation
  keyed by phone number. Art. 5, I covers the *identifiable*, not only the identified — clearing
  the phone from the reservation while leaving the pointer does not break the link.
- **`observacoes` is free text in 1,685 rows.** Nobody knows what is in there: a companion's name,
  a plate number, a health remark. Free text cannot be anonymised by rule — either the field goes
  entirely, or the risk is accepted knowingly.
- **Art. 12 §1** treats data as anonymised only when reversal is impossible by reasonable means. A
  row with the CPF cleared and the phone intact is trivially reversible, so it remains personal
  data and stays under the whole of the law.

Practical harm differs even though the legal tier does not: CPF enables fraud and credit in
someone's name, phone enables phishing and SIM swap, name plus address enables physical targeting
— and the **combination** is what carries resale value. This is why finding 1 is worse than "472
CPFs": it returns a complete profile in a single response.

**Verified as correct**, and worth stating because these are usually the severe ones: no card data
is stored (`PaymentTransaction` holds `mp_payment_id`, `qr_code`, `status`, `amount` — no PAN, no
CVV); the Sistur token never reaches the browser; and Sistur has **no** exposure route equivalent to
the WordPress one — all 23 routes without an auth decorator were checked individually and are either
public by design with no PII, or guarded in-body.

### E.4 The one item that is different in kind

Findings 2–5 are governance debt: the risk accrues slowly and predictably, and deferring them to the
transition is a defensible call.

**Finding 1 is not accruing risk — it is an open door.** Brazilian CPFs circulate in bulk leaks, so
it is practically exploitable without guessing. The fix is one line and **breaks nothing**: no
JavaScript in the plugin references `wp-json`, `rcg/v1` or `buscar-cpf`, so the REST route is orphaned
— the form uses the `admin-ajax` path, which at least checks a nonce.

```php
// includes/class-rcg-rest-api.php
'permission_callback' => '__return_true',   →   '__return_false',
```

Deferring this one is a different bet from deferring the others, because the downside is
discontinuous rather than gradual, and Art. 52 §1 weighs whether mitigating measures were adopted.

### E.5 Not assessable from the code

Organisational obligations, unknown: published privacy policy (Art. 9), designated and publicly
identified DPO (Art. 41), a channel for data-subject rights (Art. 18), the formal register of
processing operations (Art. 37), and a DPIA (Art. 38) — likely required given the health data.

*None of the above is legal advice. It records what the code does and which article it touches.*
