# CLAUDE.md — SISTUR Project

## Project Overview

**SISTUR** is a web-based ERP for tourism operations (clubs and tourist attractions).
It manages HR, electronic time tracking (Ponto Eletrônico), inventory, leads, and more.

- **Language context:** Portuguese (pt-BR) — all business logic, variable names, and user-facing text are in Brazilian Portuguese
- **Active development stack:** Python 3 / Flask + SQLAlchemy + MySQL
- **Deployment:** Docker Compose on VPS via GitHub Actions (triggered on `develop` branch push)

> ### ⚠️ Read `docs/antigravity.md` First (if you haven't already)
>
> **`docs/antigravity.md` is a mandatory rules and best practices file.**
> It contains non-negotiable architecture constraints that apply to every feature
> implemented in the SISTUR Python rewrite, including audit logging, layered architecture,
> mobile-first UI, mandatory docstrings, and testing requirements.
>
> This file (`CLAUDE.md`) and `docs/antigravity.md` are **complementary rule files**:
> - `CLAUDE.md` — project-wide conventions, stack, module index, and guidelines
> - `docs/antigravity.md` — non-negotiable architecture constraints
>
> Both must be read before implementing any feature.
> If you have already read `docs/antigravity.md` in this session, you do not need to re-read it —
> but do not skip it on the first interaction of any new session.

## Current Goal: Python Rewrite

**We are rewriting SISTUR in Python/Flask from scratch**, using `legacy/` (the original PHP WordPress plugin) as the functional reference.

- `legacy/` is **read-only reference** — do not modify it, do not add features to it
- Once all legacy features are ported to Python, `legacy/` will be permanently deleted
- All new code goes into the Python project at the repository root
- The Python version is a standalone web application — **not** a WordPress plugin

---

## Repository Structure

```
sistur/
├── legacy/                  # READ-ONLY reference — original PHP/WordPress plugin (v2.13.1)
│   ├── sistur.php           # Plugin entry point
│   ├── includes/            # 29 core PHP classes — use as functional spec
│   ├── templates/           # Original HTML templates
│   ├── mu-plugins/externo/  # QR scanner Python app (ponto.py)
│   ├── sql/                 # DB schemas to replicate in Python
│   └── docs/                # 118 documentation files in pt-BR — important business rules
│
│   ⚠️  Do not modify legacy/. It will be deleted once the Python port is complete.
│
├── app/
│   ├── blueprints/          # HTTP controllers — one per business module
│   ├── core/                # Shared: models.py, audit.py, permissions.py
│   ├── models/              # Domain models (Funcionario, etc.)
│   ├── services/            # Business logic layer — Cython-ready
│   ├── templates/           # Jinja2 templates
│   ├── config.py            # Flask config (Dev / Prod)
│   ├── extensions.py        # SQLAlchemy singleton
│   └── __init__.py          # App factory
├── qr_service/              # Isolated QR scanner microservice (Docker container)
│   ├── qr_reader.py         # OpenCV + pyzbar camera daemon (headless)
│   ├── requirements.txt     # Deps: opencv-python-headless, pyzbar, requests
│   └── Dockerfile           # python:3.11-slim + libzbar0
├── docs/
│   └── antigravity.md       # Non-negotiable architecture rules
├── requirements.txt         # Python dependencies (Flask, SQLAlchemy, MySQL)
├── .github/workflows/       # CI/CD: deploy.yml triggers on develop branch
├── CLAUDE.md                # This file
└── README.md
```

### Monorepo: `qr_service/`

The `qr_service/` directory is an **isolated container** managed within the same repository.
It runs on **kiosk machines** (Linux + USB camera) as a long-running daemon that reads QR codes
and POSTs to `http://sistur-flask:5000/api/internal/ponto/qr-scan`.

- **Not deployed on the VPS** — uses `profiles: ["kiosk"]` in `docker-compose.yml`
- **VPS deploy:** `docker compose up -d --build` (starts only db + flask, unchanged)
- **Kiosk deploy:** `docker compose --profile kiosk up -d --build` (starts all three services)
- **Requires:** Linux host with USB camera at `/dev/video0` and `QR_SERVICE_TOKEN` env var

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Flask 3.0.0 |
| ORM | SQLAlchemy 2.0.23 |
| Database | MySQL 5.7+ / MariaDB 10.3+ |
| Database driver | mysql-connector-python 8.2.0 |
| Container | Docker + Docker Compose |
| CI/CD | GitHub Actions → SSH deploy |

### PDF Generation

`WeasyPrint>=64.0` is used for Folha de Ponto PDF export.

**Dependency policy:** Do **not** manually pin `pydyf` or other WeasyPrint sub-dependencies.
WeasyPrint declares its own compatible range; pinning `pydyf` separately causes
`ResolutionImpossible` conflicts in the pip resolver.
If WeasyPrint must be pinned to a specific version, verify the matching `pydyf` range in its
own `setup.cfg`/`pyproject.toml` and pin both together — or leave both unpinned within a
major-version range (`WeasyPrint>=64.0,<65`).

### Python Tooling (to be ported)
- `opencv-python` + `pyzbar` — QR code scanner via webcam (reference: `legacy/mu-plugins/externo/ponto.py`)
- `win32print` — Thermal printer integration (Windows)

---

## Key Business Modules

| Module (pt-BR) | Description |
|---|---|
| **RH (Funcionários)** | Employee data, departments — dashboard at `/rh/` with tabs |
| **Ponto Eletrônico** | Electronic punch clock via QR code |
| **Banco de Horas** | Hour banking — most complex module, see `legacy/docs/BANCO_DE_HORAS/` |
| **Estoque / CMV** | Inventory, stock movements, recipes |
| **Leads** | Customer prospect tracking |
| **Aprovações** | Multi-step approval workflow |
| **Permissões** | Role-based access control |
| **Auditoria** | Full audit trail for all actions — viewer at `/admin/audit-logs` |
| **Logs de Integração** | Error capture from external frontends (WP/MP Bricks) — `POST /api/logs/payment-error` (public) + viewer at `/admin/logs` |
| **Configurações** | Global settings & feature control — master switches, RBAC UI, branding |
| **Calendário Global** | Centralized holiday/event engine — single source of truth for all date queries |

---

## Module: Calendário Global — Single Source of Truth for Holidays

**Model:** `app/models/calendario.py` — `GlobalEvent` with `TipoEvento` enum
**Service:** `app/services/calendar_service.py` — `CalendarService`
**Admin UI:** Tab "Calendário Global" in `/admin/configuracoes/`

### Non-Negotiable Rule

**NO module should hardcode dates, holidays, or special dates.** All modules must query `CalendarService` methods:

| Method | Purpose |
|--------|---------|
| `CalendarService.eh_feriado(date)` | Check if a date is a holiday (national or local) |
| `CalendarService.obter_eventos_mes(year, month)` | Get all events for a given month |
| `CalendarService.eh_alta_temporada(start, end)` | Check if a date range overlaps high season |

### Event Types (`TipoEvento`)

| Type | Description | Affects |
|------|-------------|---------|
| `NATIONAL_HOLIDAY` | National holiday (e.g., Christmas, Independence Day) | Payroll, pricing |
| `LOCAL_HOLIDAY` | Municipal/state holiday | Payroll, pricing |
| `MAINTENANCE` | Scheduled maintenance window | Operations |
| `HIGH_SEASON` | Tourism high season period | Pricing |

### Recurring Events

Events with `recorrente_anual=True` match on month+day regardless of year (e.g., Christmas on Dec 25 matches every year).

---

## Module: Configurações — Global Settings & Feature Control

**Route:** `GET /admin/configuracoes/` (and sub-routes)
**Blueprint:** `app/blueprints/configuracoes/routes.py` — registered at `/admin/configuracoes`
**Templates:** `app/templates/admin/configuracoes/`

### Access Control

Exclusive to `Role.is_super_admin = True`. HTTP 403 for any other profile.

### Features

| Feature | Route | Description |
|---|---|---|
| Module toggles | `POST /modulos/<chave>/toggle` | AJAX toggle to enable/disable modules |
| Branding | `POST /branding` | Override COMPANY_NAME and COMPANY_LOGO via DB |
| Roles list | `GET /roles` | List all roles with permission counts |
| Create role | `POST /roles/criar` | Create new role (with optional super_admin flag) |
| Edit permissions | `GET+POST /roles/<id>/permissoes` | Bulk toggle permissions per role |
| Deactivate role | `POST /roles/<id>/desativar` | Soft-delete role (blocked for super_admin roles) |

### Model

`SystemSetting` — `app/models/configuracoes.py`, table `sistur_system_settings`
Key-value store: `chave` (unique), `valor` (text), `tipo` (bool/string/int)

### Known Setting Keys

| Key | Type | Default | Description |
|---|---|---|---|
| `modulo.ponto` | bool | True | Enables/disables Ponto Eletrônico module |
| `modulo.estoque` | bool | True | Enables/disables Estoque module |
| `modulo.restaurante` | bool | True | Enables/disables Restaurante module |
| `modulo.financeiro` | bool | True | Enables/disables Financeiro module (placeholder) |
| `branding.empresa_nome` | string | None | Overrides COMPANY_NAME env var |
| `branding.empresa_logo` | string | None | Overrides COMPANY_LOGO env var |

### Master Switch Behavior

- Module OFF → `before_request` hook on that blueprint calls `abort(403)`
- Module OFF → card hidden from dashboard for non-super-admin users
- Super admin always bypasses module checks (lockout prevention)
- Dashboard shows "Desativado" badge on module cards visible to super admin

### Service

`ConfiguracaoService` — `app/services/configuracao_service.py`
Methods: `get(chave, default)`, `set(chave, valor, ator_id)`, `is_module_enabled(modulo)`, `get_all()`

---

## Module: Avisos — Proactive Absence Monitoring & Internal Notifications

**Route:** `GET /avisos/` (and sub-routes)
**Blueprint:** `app/blueprints/avisos/routes.py` — registered at `/avisos`
**Templates:** `app/templates/avisos/`, `app/templates/_avisos_bell.html` (include)

### Overview

Centralized notification system for detecting tardiness, managing justified absences, and delivering multi-level alerts to employees and supervisors.

### Key Features

1. **Proactive Tardy Detection** — Background scheduler runs every 5 min; detects missed clock-ins and applies provisional hour-bank debits
2. **Absence Justification** — Employees/RH register justified absences (folgas, atestados, férias); approval reverses provisional debits automatically
3. **Centralized Notifications** — Single `Aviso` model for all alerts; global notification bell in topbar with unread count badge
4. **Supervisor Alerts** — Tardy/absence notifications auto-delivered to area supervisors via RBAC role permissions

### Routes

| Route | Method | Description |
|---|---|---|
| `GET /avisos/` | GET | List notifications with pagination |
| `POST /avisos/<id>/marcar-lido` | POST | Mark single notification as read (IDOR guard) |
| `POST /avisos/marcar-todos-lidos` | POST | Bulk mark all as read |
| `POST /avisos/<id>/deletar` | POST | Delete notification (IDOR guard) |

### Models

**`Aviso`** — `app/models/avisos.py`, table `sistur_avisos`
- `id`, `destinatario_id` (FK, indexed), `remetente_id` (FK, nullable)
- `titulo` (String 200), `mensagem` (Text)
- `tipo` (Enum: ATRASO, FALTA, SISTEMA), `is_lido` (Boolean, indexed)
- `criado_em` (DateTime, indexed)
- Relationships: destinatario, remetente → Funcionario

**`AusenciaJustificada`** — `app/models/avisos.py`, table `sistur_ausencias_justificadas`
- `id`, `funcionario_id` (FK, indexed), `data` (Date, indexed)
- `tipo` (Enum: FOLGA, ATESTADO, FERIAS), `aprovado` (Boolean)
- `criado_por_id` (FK, nullable), `observacao` (Text)
- `criado_em` (DateTime)
- Unique constraint: `(funcionario_id, data)` — one absence per employee per day

**Model Extension:** `Funcionario.horario_entrada_padrao` (Time, nullable)
- Expected start time for tardiness detection; NULL = employee excluded from monitoring

### Services

**`AvisoService`** — `app/services/aviso_service.py`
| Method | Purpose |
|---|---|
| `criar(destinatario_id, titulo, mensagem, tipo, remetente_id=None, ator_id=None)` | Create notification; validates recipient active; logs audit |
| `marcar_lido(aviso_id, ator_id)` | Mark as read (idempotent) |
| `marcar_todos_lidos(funcionario_id, ator_id)` | Bulk mark all unread as read; returns count |
| `deletar(aviso_id, ator_id)` | Delete notification; logs audit |
| `contar_nao_lidos(funcionario_id)` | Count unread (used by context processor); no audit |
| `listar(funcionario_id, page=1, per_page=20)` | Paginated list, newest first |
| `verificar_atrasos()` | **Background job (every 5 min)**: detect missed clock-ins, apply provisional debits, notify supervisors |
| `finalizar_ausencias()` | **Background job (daily 23:00)**: confirm unexcused absences, create FALTA avisos |

**`AusenciaService`** — `app/services/ausencia_service.py`
| Method | Purpose |
|---|---|
| `criar(funcionario_id, data, tipo, criado_por_id, observacao=None, aprovado=False, ator_id=None)` | Create absence record; enforces uniqueness; logs audit |
| `aprovar(ausencia_id, ator_id)` | Approve absence; reverses `auto_debit_aplicado` if TimeDay exists; adjusts banco_horas_acumulado |
| `deletar(ausencia_id, ator_id)` | Delete (raises error if already approved); logs audit |
| `listar(funcionario_id, page=1, per_page=20)` | Paginated list, newest first |

### Background Scheduler

**Framework:** Flask-APScheduler

**Configuration** (app/config.py):
```
SCHEDULER_API_ENABLED = False
SCHEDULER_EXECUTORS = {"default": {"type": "threadpool", "max_workers": 1}}
SCHEDULER_JOB_DEFAULTS = {"coalesce": True, "max_instances": 1}
```

**Jobs:**
- `verificar_atrasos` — interval, 5 minutes
- `finalizar_ausencias` — cron, daily 23:00

**Key Design:** `max_instances=1` + `coalesce=True` prevent duplicate execution in multi-worker Gunicorn. Code guard (`auto_debit_aplicado=True` check) as second layer.

### Context Processor

**`inject_avisos()`** — `app/__init__.py`
- Injects `avisos_nao_lidos` (int) into every template
- Called on every request
- Falls back gracefully to 0 on error
- Enables topbar bell badge without explicit passing

### Permissions (RBAC)

**New permission group:** `avisos: ["view", "receber_alertas"]`
- `avisos.view` — access `/avisos/` page
- `avisos.receber_alertas` — receive supervisor alerts for tardiness/absences in own area

### Provisional Debit Reversal Integration

**Key integration with PontoService:**
- `verificar_atrasos()` sets `TimeDay.auto_debit_aplicado=True` + applies debit
- `PontoService.processar_dia()` resets flag when real punches exist (no extra logic needed — delta mechanism handles it)
- `AusenciaService.aprovar()` also reverses debit if approved absence exists

**Model extension:** `TimeDay.auto_debit_aplicado` (Boolean) — tracks provisional debit state

### Templates

**`_avisos_bell.html`** — Reusable topbar include
- Bell icon (20×20 SVG) + red badge showing unread count (99+ max)
- 44px touch target; inline styles; links to `/avisos/`
- Included in: portal/dashboard, ponto/index, ponto/analise, rh/index

**`avisos/index.html`** — Notification list page
- Topbar with back link + title + bell icon
- Flash message area
- "Mark all as read" button (visible if unread > 0)
- Notification cards: color-coded by type, timestamps, action buttons
- Empty state + pagination
- Mobile-first responsive

### Testing

**File:** `tests/services/test_aviso_service.py`
- 8 tests covering: criar audit, marcar_todos_lidos, verificar_atrasos logic (detection, skip conditions), processar_dia reversal, aprovar reversal
- All passing ✅

### See Also

- Full documentation: `docs/avisos/README.md`
- API endpoints: `docs/api_catalog.md` — `/avisos/*` routes

---

## Module: Reservas (Core) — Generic Booking System

**Route:** `GET /reservas/` (and sub-routes)
**Blueprint:** `app/blueprints/reservas/routes.py` — registered at `/reservas`
**Models:** `app/models/reservas.py`

### Overview

Foundational API backend for a generic booking/reservation system. Designed as a **headless API** usable by multiple frontends (legacy WordPress, in-house portal, physical POS counter).

**Key architectural patterns:**
1. **3-Tier Inventory Model** — Tier 1 (Source) → Tier 2 (Category & Resource) → Tier 3 (Item/Tariff). Resources decouple physical stock from pricing.
2. **Soft Delete** — `deleted_at` DateTime column; active records have `deleted_at IS NULL`
3. **Versioning** — `Reserva` rows are never updated. Edits create new version (same `group_id`, incremented `version`)
4. **Dynamic Configuration** — `ReservaConfig` key-value JSON store for module settings

### 3-Tier Inventory Architecture

```
ReservaSource (Venue: "Cachoeira")
├── ReservaCategory (Type: "Day Use")
│   └── ReservaItem (Tariff: "Inteira", billing_type=FIXED)
│       └── references ReservaResource ("Capacidade Day Use")
│   └── ReservaItem (Tariff: "Meia", billing_type=FIXED)
│       └── references ReservaResource ("Capacidade Day Use") — same resource!
├── ReservaCategory (Type: "Camping")
│   └── ReservaItem (Tariff: "Site com Barraca")
│       └── references ReservaResource ("Sites Disponíveis")
└── ReservaResource (Physical: "Capacidade Day Use", stock=50)
    └── shared by multiple items (Inteira, Meia)
```

**Benefits:**
- Multiple tariffs (Inteira, Meia) can reserve from the same capacity pool
- Resource is separate from pricing — item can be deleted without losing inventory data
- Flexible stock model: per-item OR per-resource

### Models

**`ReservaSource`** — `app/models/reservas.py`, table `sistur_reserva_sources`
- `id`, `name` (String 100, unique), `is_active` (Boolean), `deleted_at` (DateTime, nullable)
- Represents a booking location/venue (e.g., "Cachoeira", "Vinhedo")
- Relationships: `categories` → ReservaCategory, `resources` → ReservaResource, `config` → ReservaConfig

**`ReservaCategory`** — table `sistur_reserva_categories`
- `id`, `source_id` (FK, CASCADE), `name` (String 100), `deleted_at`
- Category within a source (e.g., "Day Use", "Camping")
- Unique constraint: `(source_id, name)`
- Relationships: `items` → ReservaItem

**`ReservaResource`** — table `sistur_reserva_resources` — **NEW**
- `id`, `source_id` (FK, CASCADE), `name` (String 150), `stock_quantity` (Integer, null = infinite), `deleted_at`
- Physical inventory that multiple items can share (e.g., "Capacidade Day Use" = 50 spots)
- Unique constraint: `(source_id, name)`
- Relationships: `items` → ReservaItem (one-to-many; items that deduct from this resource)

**`ReservaItem`** — table `sistur_reserva_items` — **REFACTORED**
- `id`, `category_id` (FK, CASCADE), `resource_id` (FK, SET NULL), `name` (String 150)
- `billing_type` (Enum: FIXED, PER_DAY, PER_HOUR), `requires_deposit` (Boolean), `deleted_at`
- Represents a sellable tariff/pricepoint that decrements a resource (e.g., "Inteira", "Meia")
- **REMOVED:** `stock_quantity` — now managed by `ReservaResource`
- Unique constraint: `(category_id, name)`
- Relationships: `category` → ReservaCategory, `resource` → ReservaResource

**`Reserva`** — table `sistur_reservas` — **VERSIONED**
- `id`, `group_id` (String 36, UUID — links all versions), `version` (Integer)
- `source_id`, `category_id` (FKs, nullable)
- `customer_name`, `customer_document` (CPF/CNPJ), `origin` (Enum: WEB, BALCAO)
- `status` (Enum: PENDING, PAID, CANCELED, COMPLETED, ARCHIVED_VERSION)
- `check_in_date`, `check_out_date`, `expires_at` (15-min soft lock), `deleted_at`
- `criado_em`, `atualizado_em` (DateTime)
- Unique constraint: `(group_id, version)`

**Versioning flow:** When a user edits a `Reserva`, the system marks the old row `status=ARCHIVED_VERSION` and inserts a new row with `version=old_version+1`, same `group_id`.

**`ReservaItemLink`** — table `sistur_reserva_item_links` — **ASSOCIATION**
- `id`, `reserva_id` (FK, CASCADE), `item_id` (FK, SET NULL)
- `quantity` (Integer), `locked_price` (Numeric 10,2 — price snapshot)
- `deleted_at` (enables soft-delete of items from a booking)
- Unique constraint: `(reserva_id, item_id)`

**`ReservaConfig`** — table `sistur_reserva_config` — **NEW (Dynamic Configuration)**
- `id`, `source_id` (FK, CASCADE, nullable for global settings), `config_key` (String 100), `config_value` (JSON)
- `description` (String 255, optional), `criado_em`, `atualizado_em` (DateTime)
- Key-value store for module settings (e.g., service tax, dynamic pricing rules, deposit percentages)
- Unique constraint: `(source_id, config_key)` — prevents duplicate keys per source
- Can be global (source_id=NULL) or per-venue (source_id=integer)

**Example ReservaConfig keys:**
```json
{
  "taxa_servico": 10.0,
  "precificacao_dinamica": true,
  "margem_lucro_minima": 25.0,
  "limite_antecedencia_dias": 90,
  "email_confirmacao": true,
  "percentual_deposito": 30.0,
  "regras_grupo": {
    "minimo_pessoas": 10,
    "desconto_percentual": 15
  }
}
```

### Enums

| Enum | Values |
|---|---|
| `BillingType` | FIXED, PER_DAY, PER_HOUR |
| `ReservaOrigin` | WEB, BALCAO |
| `ReservaStatus` | PENDING, PAID, CANCELED, COMPLETED, ARCHIVED_VERSION |

### Dynamic RBAC Hook

**SQLAlchemy event listener** (`after_insert` on `ReservaSource`):
When a new `ReservaSource` is inserted, the system automatically creates two `RolePermission` entries for all `Role` objects with `is_super_admin=True`:
- `(role.id, f"reservas_{source.name.lower()}", "view")`
- `(role.id, f"reservas_{source.name.lower()}", "edit")`

This keeps the RBAC system in sync with new booking sources without manual intervention.

### Permissions (RBAC)

**Base permission group:** `reservas: ["view", "create", "edit", "delete"]`
- `reservas.view` — read access to bookings
- `reservas.create` — create new bookings
- `reservas.edit` — edit existing bookings (creates new version)
- `reservas.delete` — delete bookings (soft delete via `deleted_at`)

**Dynamic permissions** (auto-generated per source):
- `reservas_{source_name}.view` — view bookings for specific source
- `reservas_{source_name}.edit` — edit bookings for specific source

### Routes (Headless API)

#### Authenticated Routes (Require Login + Permission)

| Route | Method | Auth | Permission | Description |
|---|---|---|---|---|
| `GET /reservas/` | GET | ✅ | reservas.view | Dashboard overview |
| `GET /reservas/sources` | GET | ✅ | reservas.view | List all sources (venues) |
| `GET /reservas/<int:id>` | GET | ✅ | reservas.view | Get reservation details |
| `GET /reservas/api/` | GET | ✅ | reservas.view | List reservations (paginated JSON) |
| `GET /reservas/api/sources` | GET | ✅ | reservas.view | List sources with categories (JSON) |
| `GET /reservas/api/disponibilidade` | GET | ✅ | reservas.view | Check item availability for date range |
| `GET /reservas/api/<int:id>` | GET | ✅ | reservas.view | Get reservation with items (JSON) |
| `POST /reservas/api/` | POST | ✅ | reservas.create | Create new reservation with server-side price validation |
| `POST /reservas/api/internal/ingest` | POST | ✅ | reservas.create | Internal API for POS/legacy integration (same price validation) |

#### Public Routes (No Authentication Required)

| Route | Method | Auth | Description |
|---|---|---|---|
| `POST /reservas/api/public/simular` | POST | ❌ | **[NEW]** Simulate pricing calculation in real-time (for checkout carts) |

### Pricing Simulation Endpoint

**Route:** `POST /reservas/api/public/simular`

**Access:** Public (no authentication required)

**Purpose:** Frontend-facing endpoint to calculate reservation totals in real-time as customers build their cart. No data is saved to the database.

**Request body (JSON):**
```json
{
  "source_id": 1,
  "check_in_date": "2026-04-01",
  "check_out_date": "2026-04-05",
  "items": [
    {"item_id": 1, "quantity": 2},
    {"item_id": 2, "quantity": 1}
  ]
}
```

**Response (200 OK):**
```json
{
  "items_breakdown": [
    {
      "item_id": 1,
      "item_name": "Inteira",
      "quantity": 2,
      "unit_price": 100.0,
      "billing_type": "PER_DAY",
      "num_days": 4,
      "item_total": 800.0
    },
    {
      "item_id": 2,
      "item_name": "Meia",
      "quantity": 1,
      "unit_price": 50.0,
      "billing_type": "FIXED",
      "num_days": null,
      "item_total": 50.0
    }
  ],
  "subtotal": 850.0,
  "discount_amount": 85.0,
  "discount_details": {
    "early_bird": {
      "name": "Early Bird",
      "percent": 10,
      "days_in_advance": 45,
      "required_days": 30
    }
  },
  "service_fee": 61.65,
  "service_fee_details": {
    "percent": 8.1,
    "amount": 61.65
  },
  "total": 826.65
}
```

**Error response (400 Bad Request):**
```json
{
  "erro": "ReservaItem 999 not found or deleted"
}
```

**Validation rules:**
- All fields (source_id, check_in_date, check_out_date, items) are required
- Dates must be ISO format (YYYY-MM-DD)
- check_in_date must be before check_out_date
- items must be a non-empty list
- Each item must have item_id (quantity defaults to 1)
- item_id must reference a valid, active ReservaItem in the specified source
- Returns 400 if any validation fails
- Returns 500 if unexpected error occurs

### Pricing Calculation Logic

**Step 1: Base Price Calculation**
- Fetch `ReservaItem.price` for each item
- Multiply by quantity
- If `billing_type == PER_DAY`: multiply by number of days between check_in and check_out
- If `billing_type == PER_HOUR`: multiply by number of hours
- If `billing_type == FIXED`: use as-is (no date multiplication)

**Step 2: Apply Dynamic Pricing Rules**
- Fetch `ReservaConfig` for the source looking for key: `pricing_rules`
- If `early_bird_enabled: true`:
  - Calculate days until check_in
  - If >= `early_bird_days`: apply `early_bird_discount_percent`
- If `flat_discount_percent`: apply fixed discount percentage
- Discount cannot exceed subtotal (result ≥ 0)

**Step 3: Calculate Service Fee**
- Fetch `ReservaConfig` for key: `service_fee_percent`
- Apply percentage to (subtotal - discount)
- Return fee details for UI transparency

**Example ReservaConfig (pricing_rules):**
```json
{
  "early_bird_enabled": true,
  "early_bird_days": 30,
  "early_bird_discount_percent": 10,
  "flat_discount_percent": 0
}
```

**Example ReservaConfig (service_fee_percent):**
```json
8.1
```

### Server-Side Pricing Validation (Anti-Fraud Double-Check)

**Critical Security Pattern:** Before persisting a `Reserva`, the system performs a **server-side price recalculation** and compares it against the frontend-submitted total. This prevents price manipulation attacks.

#### How It Works

When `ReservaService.criar()` is called (either via `POST /reservas/api/` or `POST /reservas/api/internal/ingest`):

1. **Frontend Submission:** Client sends `items` list with `price_override` for each item (expected total price per item)
2. **Server Calculates:** System calls `ReservaPricingService.calculate()` using the same dates and items
3. **Price Comparison:** Sum of frontend `price_override` is compared against server-calculated `total`
4. **Validation:** If absolute difference > 0.01 (floating-point tolerance):
   - Raise `ValueError` with divergence message
   - Return `400 Bad Request` to client with error details
5. **Persistence:** If valid, save pricing snapshots to `Reserva` and `ReservaItemLink` for audit trail

#### Pricing Snapshot Columns

**`Reserva` model** stores:
- `subtotal_amount` (Numeric 10,2) — sum of all items before discounts
- `discount_amount` (Numeric 10,2) — total discount applied (early bird + flat discounts)
- `service_fee_amount` (Numeric 10,2) — service fee calculated
- `total_amount` (Numeric 10,2) — final total (subtotal - discount + fee)

**`ReservaItemLink` model** stores per item:
- `unit_price` (Numeric 10,2) — calculated unit price from service
- `item_total` (Numeric 10,2) — quantity × unit_price (× days if applicable)

These snapshots provide:
- **Audit trail:** Historical record of calculated prices at booking time
- **Dispute resolution:** Proof of what was charged vs. what customer claims
- **Regulatory compliance:** Documentation for financial audits

#### Example Validation Flow

**Frontend sends:**
```json
{
  "source_id": 1,
  "check_in_date": "2026-04-01",
  "check_out_date": "2026-04-05",
  "items": [
    {"item_id": 1, "quantity": 2, "price_override": 800.00},
    {"item_id": 2, "quantity": 1, "price_override": 50.00}
  ]
}
```

**Server calculates (ReservaPricingService):**
- Item 1: 100 × 2 × 4 days = 800.00 ✅
- Item 2: 50 × 1 = 50.00 ✅
- Subtotal: 850.00
- Early bird discount: -85.00 (10%)
- Service fee: 61.65 (8.1%)
- **Server total: 826.65**

**Frontend total:** 800.00 + 50.00 = 850.00

**Difference:** |850.00 - 826.65| = 23.35 > 0.01 **→ REJECTED!**

Error response:
```json
{
  "erro": "Divergência de preço: O valor calculado pelo servidor (826.65) difere do valor enviado (850.00). Diferença: 23.35."
}
```

**Frontend fixes** by calling pricing simulation endpoint to get correct total, then resubmits with correct `price_override`.

#### Internal Ingestion Endpoint

**Route:** `POST /reservas/api/internal/ingest`

**Access:** Requires `reservas.create` permission (admin/internal only)

**Purpose:** Internal API for systems integrating with SISTUR (POS, WordPress, legacy tools, etc.). Same pricing validation as authenticated API.

**Request body:** Same as `POST /reservas/api/`

**Response:**
```json
{
  "reserva": {
    "id": 123,
    "group_id": "550e8400-e29b-41d4-a716-446655440000",
    "version": 1,
    "customer_name": "João Silva",
    "status": "PENDING",
    "check_in_date": "2026-04-01",
    "check_out_date": "2026-04-05",
    "expires_at": "2026-03-09T15:15:00Z",
    "items": [...]
  },
  "pricing": {
    "subtotal": 850.00,
    "discount": 85.00,
    "service_fee": 61.65,
    "total": 826.65
  }
}
```

### Soft Delete Pattern

Unlike older models that use `ativo: Boolean`, Reservas uses `deleted_at: DateTime`:
- **Active record:** `deleted_at IS NULL`
- **Soft-deleted record:** `deleted_at` is set to deletion timestamp
- All service queries must filter `WHERE deleted_at IS NULL` by default
- This pattern provides audit trail (deletion timestamp + identity) without extra auditing

### Composite Key & Versioning Pattern

| Scenario | Old Behavior | Reservas Behavior |
|---|---|---|
| **Initial booking** | Insert 1 row, `status=PENDING` | Insert 1 row, `group_id=UUID`, `version=1` |
| **Edit (price change, items)** | UPDATE row in-place | INSERT new row: `version=2`, mark old `status=ARCHIVED_VERSION` |
| **Cancel** | UPDATE `status=CANCELED` | Can modify either old version OR insert new version with `status=CANCELED` |
| **Historical audit** | Lost after UPDATE | Full history in `sistur_reservas` with all versions |

### Testing

**File:** `tests/models/test_reservas.py` (to be created)
**Coverage:** Model creation, constraints (unique group_id/version), relationships, soft-delete queries

### Migration

After model changes, follow the VPS-Docker workflow (see **Database Management & Migrations** section):

```bash
# Flask runs on VPS inside Docker — NOT locally.
# All flask db commands must be run inside the container.

# 1. Push model code to VPS
git push origin develop

# 2. Generate migration inside container
docker exec -it sistur-flask-app flask db migrate -m "Refactor reservas: ..."

# 3. Copy generated file out, commit, and push
docker cp sistur-flask-app:/app/migrations/versions/XXXXX_*.py ./migrations/versions/
git add migrations/ && git commit -m "feat: migration — reservas refactor"
git push origin develop

# 4. Apply
docker exec -it sistur-flask-app flask db upgrade
```

**Migration strategy for existing data:**
- If upgrading from old schema (single items with stock), see `docs/reservas/MIGRATION.md` for data transformation scripts
- New installations: schema created cleanly from models

---

## Module: RH — Dashboard de Recursos Humanos

**Route:** `GET /rh/` (dashboard principal com abas)
**Blueprint:** `app/blueprints/rh/routes.py` — registered at `/rh`
**Templates:** `app/templates/rh/index.html` (dashboard), `app/templates/rh/funcionarios/` (CRUD forms)

### Routes

| Route | Description |
|---|---|
| `GET /rh/` | Dashboard com abas: Visão Geral + Colaboradores |
| `GET /rh/funcionarios` | Listagem com filtros (q, area_id, status) — backward compat |
| `GET+POST /rh/funcionarios/novo` | Cadastro de funcionário |
| `GET+POST /rh/funcionarios/<id>/editar` | Edição (auditada) |
| `POST /rh/funcionarios/<id>/desativar` | Soft-delete |
| `POST /rh/funcionarios/<id>/reprocessar_ponto` | Reprocessamento em lote de ponto |

### Dashboard Query Params

| Param | Values | Default | Description |
|---|---|---|---|
| `aba` | `visao-geral` \| `colaboradores` | `visao-geral` | Selects active tab |
| `q` | string | "" | Free text search on nome/CPF (Tab 2) |
| `area_id` | int | None | Filter by Area.id (Tab 2) |
| `status` | `ativo` \| `inativo` \| `todos` | `ativo` | Employee active status (Tab 2) |

### Service: RHService

`app/services/rh_service.py` — read-only aggregations, no mutations, no Flask imports.

| Method | Description |
|---|---|
| `resumo_mensal(ano, mes)` | `func.sum()` on TimeDay: total employees, minutes, balance, days to review |
| `alertas_revisao(janela_dias=7)` | JOIN TimeDay+Funcionario where `needs_review=True` in last N days |
| `listar_com_filtros(q, area_id, status)` | Filtered Funcionario list (enforces Antigravity Rule #2 — no DB queries in blueprints) |

### Alert Center Logic

- Queries `TimeDay.needs_review = True` for past 7 days (configurable)
- Joins to `Funcionario` for name; filters `ativo=True`
- Displayed as cards in Tab 1 with direct link to edit form
- Count appears on the "Para Revisar" summary card

---

## Module: Admin — Audit Log Viewer

**Route:** `GET /admin/audit-logs`  
**Blueprint:** `app/blueprints/admin/routes.py` — registered at `/admin`  
**Template:** `app/templates/admin/audit_logs.html`

### Access Control (3 levels)

| Level | Permission | Access |
|---|---|---|
| Super Admin | `Role.is_super_admin = True` | All logs, all modules |
| Gerente | `audit.view_all` RolePermission | All logs, all modules |
| Supervisor | `audit.view` RolePermission | Logs filtered by own `Funcionario.area_id` |
| No permission | — | HTTP 403 |

> The dropdown filter for "Ator" is only shown to users with `audit.view_all`/super_admin.
> Supervisors only see the "Módulo" dropdown (scoped to their area's logs).

### Query Parameters

| Param | Type | Description |
|---|---|---|
| `user_id` | int | Filter by actor Funcionario ID |
| `module` | str | Filter by system module name |
| `page` | int | Page number (default: 1, 50 per page) |

### Implementation notes
- `AuditLog.user_id` is polymorphic (points to `sistur_funcionarios.id`); names resolved via in-memory dict
- Logs without `area_id` are invisible to supervisors (only gerente/super_admin see them)
- `.paginate(per_page=50, error_out=False)` prevents loading all records at once

---

## Module: Ponto Eletrônico — Strict Business Rules

These rules are non-negotiable. Any implementation must satisfy all six.

| # | Rule | Detail |
|---|------|--------|
| 1 | **Dual input** | Portal touch/click AND QR code camera scan (`ponto.py`) are equally valid; both write to the same `time_entries` table |
| 2 | **GPS geofencing only** | Use Haversine formula over lat/lon from `sistur_authorized_locations`; IP blocking is **forbidden** (browser privacy causes false positives) |
| 3 | **Admin CRUD fully audited** | Every admin insert/update/delete requires a non-empty `admin_change_reason` and must call `AuditService` — no exceptions |
| 4 | **10-minute tolerance** | Applies to delays (negative balance) only: if `abs(saldo) ≤ 10` → forgive to 0; if `abs(saldo) > 10` → penalize only the excess (`saldo + 10`); overtime is never affected |
| 5 | **Even/Odd pairing** | A day with an odd number of punches gets `needs_review=True` and the balance is frozen at 0 until corrected |
| 6 | **Review → Approvals** | Days with `needs_review=True` or unjustified absences must generate a pending item in the Aprovações module |

### Key legacy references for this module
- `legacy/includes/class-sistur-time-tracking.php` — Even/Odd pairing, duplicate-punch prevention (5-second window)
- `legacy/includes/class-sistur-timebank-manager.php` — Tolerance calculation, daily balance, `expected_minutes_snapshot`
- `legacy/mu-plugins/externo/ponto.py` — QR scanner: OpenCV + pyzbar, SHA256 auth, thermal printer receipt

### DB tables (to be created as SQLAlchemy models)
- `sistur_time_entries` — `employee_id`, `punch_time` (datetime), `shift_date` (date), `punch_type` (clock_in/lunch_start/lunch_end/clock_out/extra), `source` (employee/admin/KIOSK/QR), `processing_status` (PENDENTE/PROCESSADO), `admin_change_reason`, `changed_by_user_id`
- `sistur_time_days` — `employee_id`, `shift_date`, `minutos_trabalhados`, `saldo_calculado_minutos`, `saldo_final_minutos`, `needs_review` (bool), `expected_minutes_snapshot`, `schedule_id_snapshot`
- `sistur_authorized_locations` — `latitude`, `longitude`, `radius_meters`, `name`

---

## Database Tables (WordPress prefix `wp_`)

- `wp_sistur_employees`, `wp_sistur_departments`
- `wp_sistur_time_entries`, `wp_sistur_time_days`
- `wp_sistur_timebank`, `wp_sistur_payment_records`
- `wp_sistur_leads`
- `wp_sistur_products`, `wp_sistur_product_categories`, `wp_sistur_inventory_movements`

Schema for hour banking: `legacy/sql/create-timebank-tables.sql`

---

## Authentication & Security

- Employees log in via **CPF** (no password) — Brazilian tax ID
- Session tokens expire after **8 hours** (HTTPOnly, SameSite cookies)
- Python API bridge uses **SHA256 hash + 60-second timestamp** for QR punch validation
- All AJAX endpoints use **WordPress nonces**
- Input is sanitized and output is escaped throughout — never skip this
- Prepared statements only — no raw SQL string interpolation

---

## Development Guidelines

### Services Layer & Future Protection

**All core business logic must reside in `app/services/`.**
Routes must only call these services and handle HTTP responses.
This structure is mandatory to facilitate future code obfuscation/compilation
for commercial distribution.

```
app/services/
├── base.py                  # BaseService: _snapshot(), _require()
├── funcionario_service.py   # FuncionarioService: criar, atualizar, desativar
└── banco_horas_service.py   # BancoDeHorasService: calcular_saldo_dia, formatar_minutos
```

**Rules for every service file:**
1. **No Flask imports** — no `request`, `session`, `current_app`, `g`
2. Receive explicit parameters; never reach into HTTP context
3. Call `AuditService` for every mutation (Antigravity Rule #1)
4. Use `BaseService._snapshot(obj, fields)` to build audit state dicts
5. Accept `actor_id: int | None` (not a User object) for Cython compatibility

**Blueprint → Service call pattern:**
```python
# In a route (blueprint):
from app.services.funcionario_service import FuncionarioService

@bp.route("/funcionarios", methods=["POST"])
@login_required
def criar_funcionario():
    ator_id = session["funcionario_id"]
    try:
        f = FuncionarioService.criar(
            nome=request.form["nome"],
            cpf=request.form["cpf"],
            ator_id=ator_id,
        )
    except ValueError as exc:
        flash(str(exc), "erro")
        return render_template("..."), 400
    return redirect(url_for("..."))
```

See `docs/antigravity.md` for the full layered architecture specification.

---

### Testing Protocol

Every new feature **must** include unit tests before merging to `develop`.

**Run tests:**
```bash
pytest                        # all tests
pytest tests/services/        # service layer only
pytest -v --tb=short          # verbose with short tracebacks
```

**Rules:**
1. Tests run against **SQLite in-memory** — never against dev/prod database
2. Every mutation test must assert that **exactly one `AuditLog` row** was created
3. Hardware integrations (printer, QR scanner) must use mocks from `tests/hardware/mocks.py`
4. The `db` fixture in `conftest.py` is `autouse=True` — no manual teardown needed
5. Use `app.app_context()` inside tests when calling services directly

**Audit assertion pattern:**
```python
def test_criar_dispara_audit(app, db):
    with app.app_context():
        f = FuncionarioService.criar(nome="Teste", cpf="52998224725")
        count = db.session.query(AuditLog).filter_by(
            action=AuditAction.create, entity_id=f.id
        ).count()
    assert count == 1
```

### Documentation Protocol

Every module has a dedicated directory under `docs/`:

```
docs/
├── antigravity.md            # Non-negotiable architecture rules
├── api_catalog.md            # All endpoints, schemas, error codes
├── auth/README.md
├── funcionarios/README.md
├── banco_horas/README.md
├── ponto/README.md
└── estoque/README.md
```

**Rules:**
- Document new endpoints in `docs/api_catalog.md` when adding routes
- Document business rules and edge cases in the module's `README.md`
- Reference the legacy PHP equivalent when porting a module

---

### When implementing a feature
1. Read the corresponding PHP class in `legacy/includes/` to understand the business logic
2. Check `legacy/docs/` for documentation and edge cases — especially for Banco de Horas
3. Replicate the behavior, not the code structure — Flask patterns, not WordPress patterns
4. Verify Brazilian-specific business rules (CLT labor law, CPF format, etc.) against `legacy/docs/`

### Code standards
- **Flask blueprints** for each module (one blueprint per business area)
- **SQLAlchemy models** for all DB access — no raw SQL unless absolutely necessary
- **Naming:** Use Portuguese names for business entities (`funcionario`, `banco_horas`, `ponto`, `estoque`)
- **Security:** Validate all input at the boundary, use parameterized queries, sanitize output
- **Docstrings:** Every function and method must have a Google-style docstring in **Portuguese (pt-BR)**
- **Templates:** Always mobile-first — see UI standards below

### Templates & UI — Mobile-First Standards

The primary users of the Portal do Colaborador are **employees on their phones** (Android, iOS).
Every Jinja2 template must be designed mobile-first before scaling up to desktop.

**Non-negotiable rules for every template:**

| Rule | Requirement |
|------|-------------|
| **Default layout is single-column** | Stack everything vertically on mobile; expand to 2-3 cols at `sm`/`lg` |
| **Touch targets ≥ 44px** | Buttons, links, and interactive elements must be at least 44×44 px |
| **Readable font sizes** | Body text ≥ 14px; labels ≥ 12px; never smaller |
| **No horizontal scroll** | Content must fit viewport at 375px width with no overflow |
| **Hero/banner sections** | Must collapse gracefully — side-by-side panels become stacked on mobile |
| **Tables on mobile** | Replace wide tables with cards or add horizontal scroll (`overflow-x: auto`) |
| **Forms** | Full-width inputs on mobile; never place two inputs side-by-side below `sm` |
| **Navbar/top bar** | Employee name and secondary labels can hide on mobile (`hidden sm:block`) |

**CSS breakpoint convention (Tailwind):**

```
Mobile first (default) → no prefix   → 0px+
Small tablet           → sm:          → 640px+
Tablet / small laptop  → md:          → 768px+
Desktop                → lg:          → 1024px+
```

**Checklist before any template commit:**
- [ ] Viewed at 375px width (iPhone SE) in browser DevTools
- [ ] Viewed at 768px width (iPad portrait)
- [ ] All buttons/links are easily tappable
- [ ] No content is cut off or requires horizontal scroll
- [ ] Forms are usable with an on-screen keyboard (inputs not hidden behind it)

### Docstring Standard (Google-style, pt-BR)

Every function and method — in services, blueprints, models, and utilities — **must** have a docstring.
Use Google-style format. Write in Portuguese. Document intent, not implementation.

**Template obrigatório para serviços:**
```python
def criar(cls, nome: str, cpf: str, ator_id: int | None = None) -> Funcionario:
    """Cria um novo funcionário e registra o evento no log de auditoria.

    Args:
        nome: Nome completo do funcionário.
        cpf: CPF no formato somente dígitos (11 caracteres).
        ator_id: ID do usuário que está realizando a ação. None em operações de sistema.

    Returns:
        Instância de Funcionario persistida no banco de dados.

    Raises:
        ValueError: Se o CPF for inválido ou já estiver cadastrado.
    """
```

**Template para rotas (blueprints):**
```python
@bp.route("/funcionarios", methods=["POST"])
@login_required
def criar_funcionario():
    """Recebe o formulário de cadastro e delega criação ao FuncionarioService.

    Form fields:
        nome (str): Nome completo.
        cpf (str): CPF somente dígitos.

    Returns:
        Redirect para a listagem em caso de sucesso, ou renderiza o
        formulário com mensagem de erro (HTTP 400) em caso de falha.
    """
```

**Regras:**
1. Docstrings em **português (pt-BR)** — idioma do domínio de negócio do projeto
2. A primeira linha é um resumo conciso da responsabilidade (imperativo, sem ponto final)
3. Seções `Args:`, `Returns:` e `Raises:` são **obrigatórias** quando aplicáveis
4. Não documente o óbvio — documente regras de negócio, restrições e comportamentos não triviais
5. Métodos privados (prefixo `_`) também precisam de docstring se a lógica não for autoexplicativa

### Port priority order (reference)
Follow the dependency order from the legacy system:
1. Core auth / session (CPF login)
2. Funcionários (employees)
3. Ponto Eletrônico (time tracking)
4. Banco de Horas (hour banking — most complex)
5. Estoque / CMV (inventory)
6. Leads
7. Aprovações, Auditoria, Permissões

### What NOT to do
- Do not modify anything in `legacy/` — it is read-only reference
- Do not port WordPress-specific patterns (hooks, shortcodes, nonces) — use Flask equivalents
- Do not assume Portuguese business logic — always verify against `legacy/docs/`
- Do not commit directly to `main`; use `develop` for deployed changes
- Do not add abstractions for one-time operations — keep it simple

---

## Deployment

- **CI/CD:** Push to `develop` → GitHub Actions → SSH into VPS → `docker-compose up -d --build`
- Secrets required: `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`
- See `.github/workflows/deploy.yml` for full pipeline

### Local Python setup
```bash
pip install -r requirements.txt
```

---

## Database Management & Migrations

**Flask-Migrate** is configured for automatic schema versioning. Use it whenever models change.

### ⚠️ CRITICAL: Migration File Integrity Rules (Added 2026-03-09)

These rules prevent database corruption from ghost migration IDs and chain breaks:

1. **Always check physical migration files first**
   ```bash
   ls -la migrations/versions/
   ```
   Before proposing any schema change, verify which migration files actually exist in the repository.

2. **Sequential integrity is mandatory**
   - Every migration must have the correct `down_revision` pointing to the previous migration
   - Never create migrations with arbitrary revision IDs
   - If the chain is broken, stop and investigate before proceeding

3. **Never write migration files manually** ⛔
   - ALWAYS use `flask db migrate` to auto-generate migration files
   - Alembic auto-generates unique revision IDs and maintains chain integrity
   - Manual migrations introduce "ghost" IDs that corrupt the migration history

4. **In-container migrations (VPS)**
   ```bash
   # Generate inside container (ensures correct Alembic environment)
   docker exec -it sistur-flask-app flask db migrate -m "Descriptive message"

   # Verify chain before upgrading
   docker exec -it sistur-flask-app flask db history

   # Check current head
   docker exec -it sistur-flask-app flask db current

   # Apply pending migrations
   docker exec -it sistur-flask-app flask db upgrade
   ```

5. **Verify schema after every migration**
   ```bash
   # On VPS: check table structure
   docker exec -it sistur-mysql mysql -u sistur_user -p sistur_prod -e "DESC sistur_reserva_items;"
   ```

6. **Never reference phantom migration IDs**
   - IDs like `12793ae5bbb3` are "ghosts" if the `.py` file doesn't exist in `migrations/versions/`
   - Always use `flask db history` to see actual chain
   - **Ghost revision cleanup:**
     ```bash
     # On VPS — remove the ghost ID from alembic_version table
     docker exec -it sistur-mysql mysql -u sistur_user -p sistur_prod \
       -e "DELETE FROM alembic_version WHERE version_num = 'GHOST_ID_HERE';"
     # Then stamp the DB to the actual last good migration
     docker exec -it sistur-flask-app flask db stamp d9e0f1a2b3c4
     # Verify
     docker exec -it sistur-flask-app flask db current
     ```

**Current Production Head:** `d9e0f1a2b3c4` (add_pricing_snapshots_to_reservas)

### Initial Setup (VPS after first deployment)

```bash
# Create migrations folder (one-time, after flask deploy)
flask db init

# Run pending migrations to initialize production schema
flask db upgrade
```

### ⚠️ IMPORTANT: Flask runs on VPS inside Docker — NOT locally

The Flask application **cannot be run on the developer's local machine**.
It only runs inside a Docker container on the VPS.
This means `flask db migrate` **cannot be run locally** — it must always be executed inside the container.

**Do not follow any instructions that say "run `flask db migrate` locally" — they are wrong for this project.**

### Development Workflow

When you **modify or add SQLAlchemy models**, follow these steps **in order**:

```bash
# 1. Commit the model code changes to Git and push to VPS
git add app/models/
git commit -m "feat: add new model fields"
git push origin develop
# Wait for GitHub Actions to deploy (docker compose up -d --build)

# 2. Generate migration INSIDE the running container on the VPS
docker exec -it sistur-flask-app flask db migrate -m "Descriptive message of what changed"

# 3. Copy the generated migration file from container to local machine
#    First, find the filename:
docker exec -it sistur-flask-app ls migrations/versions/ | tail -3
#    Then copy it out (replace XXXXX with the actual filename):
docker cp sistur-flask-app:/app/migrations/versions/XXXXX_descriptive.py ./migrations/versions/

# 4. Commit the migration file to Git and push
git add migrations/versions/
git commit -m "feat: alembic migration — descriptive message"
git push origin develop

# 5. Apply the migration on VPS
docker exec -it sistur-flask-app flask db upgrade

# 6. Verify
docker exec -it sistur-flask-app flask db current
```

> **Why this order?**
> If you generate the migration inside Docker but forget to `docker cp` + commit it,
> the next `docker compose up --build` will rebuild the container from Git (which lacks the file)
> while the DB's `alembic_version` table still references the now-missing revision ID.
> This creates a **ghost revision** that makes `flask db upgrade` fail on every future deploy.

### Common Commands

| Command | Purpose |
|---------|---------|
| `flask db init` | Create migrations folder (one-time) |
| `flask db migrate -m "message"` | Auto-generate migration from model changes |
| `flask db upgrade` | Apply pending migrations to database |
| `flask db downgrade` | Rollback to previous schema version |
| `flask db current` | Show current schema revision |
| `flask db history` | View migration history (shows revision chain) |

**Important:** Never edit migration files manually — they are version-controlled source of truth.

---

## Rule #12 — API Contract Documentation

Every HTTP endpoint in the `app/blueprints/` layer **must** be documented in `docs/api_catalog.md` and module-specific documentation files.

**When is documentation required?**

- **Adding a new endpoint:** Document in `docs/api_catalog.md` immediately
- **Changing request/response payload:** Update the endpoint documentation with new schema
- **Changing authentication or permission requirements:** Update the documentation
- **Adding query parameters or path parameters:** Document in the parameter table
- **Changes to error codes or status codes:** Update error responses section

**What must be documented?**

For each endpoint, document:

| Item | Details |
|---|---|
| **Method & path** | `GET /reservas/`, `POST /reservas/`, etc. |
| **Auth required** | Yes/No and where it redirects if missing |
| **Permission required** | The `@require_permission(modulo, acao)` decorator requirement |
| **Query/path parameters** | Table with type, default, description |
| **Request body** | For POST/PUT/PATCH: JSON/form schema with required fields |
| **Success response** | HTTP status code and full JSON/HTML response schema |
| **Error responses** | All possible error codes with status codes and error messages |
| **Audit trail** | Whether and how the endpoint is logged in `AuditLog` |

**Examples:**

- `docs/api_catalog.md` — centralized catalog of ALL endpoints (module, method, path, description)
- `docs/reservas/README.md` — detailed schemas for each reservas endpoint (request/response payloads)
- `docs/ponto/README.md` — detailed schemas for time tracking endpoints

**Enforcement:**

1. **Before committing:** Verify that the endpoint documentation in `docs/` matches the actual route decorator and logic in `app/blueprints/`
2. **Before merging to develop:** PR reviewer checks that documentation is complete and accurate
3. **Failing to document:** Blocks the PR merge

**Special rule for Reservas module:**

The Reservas module (`app/models/reservas.py`, `app/blueprints/reservas/routes.py`, `app/services/reserva_service.py`) enforces strict API contract documentation:

- The headless API design (used by multiple frontends) means the request/response payload is a **binding contract**
- Any change to how an endpoint receives or returns data **must** be reflected in `docs/reservas/README.md`
- Request body schema, response schema, and all fields **must match** the actual code
- Schema changes without documentation updates are **blocking issues**

---

## Commit Guidelines

1. Write commit messages in **English**, clear and descriptive
2. Make atomic commits — one logical change per commit
3. Examples:
   - `Fix duplicate punch prevention in time tracking`
   - `Add inventory movement endpoint to Flask API`
   - `Refactor hour banking calculation for DST edge case`

---

## Legacy Reference Index

Use these when porting a module to understand the original business logic:

| Topic | Legacy reference |
|---|---|
| Hour banking rules | `legacy/TROUBLESHOOTING-BANCO-HORAS.md`, `legacy/docs/REFATORACAO-BANCO-HORAS.md`, `legacy/docs/BANCO_DE_HORAS/` |
| Hour reprocessing | `legacy/REPROCESSAR_HORAS.md` |
| DB schema | `legacy/sql/create-timebank-tables.sql` |
| Approval workflow | `legacy/includes/class-sistur-approvals.php` |
| Time tracking logic | `legacy/includes/class-sistur-time-tracking.php`, `legacy/includes/class-sistur-timebank-manager.php` |
| QR scanner app | `legacy/mu-plugins/externo/ponto.py` |
| Permissions system | `legacy/PERMISSIONS_SYSTEM.md`, `legacy/includes/class-sistur-permissions.php` |
| WiFi time clock | `legacy/WIFI_TIME_CLOCK.md` |
