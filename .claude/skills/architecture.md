# Architecture Rules — SISTUR

These rules apply to every feature implemented in SISTUR. They are non-negotiable.

---

## 1. Layered Architecture

Three strict layers. No layer may import from a layer above it.

```
┌─────────────────────────────────────────────────────────┐
│  Blueprints  (app/blueprints/)                          │
│  • HTTP only: parse request, call service,              │
│    return response or render template                   │
│  • No business logic, no math, no DB queries            │
├─────────────────────────────────────────────────────────┤
│  Services  (app/services/)                              │
│  • All business logic and calculations live here        │
│  • Pure Python — zero Flask imports                     │
│  • Receives explicit parameters; raises Python errors   │
│  • Calls AuditService on every mutation                 │
│  • Cython-compatible (commercial distribution)          │
├─────────────────────────────────────────────────────────┤
│  Models  (app/models/, app/core/models.py)              │
│  • SQLAlchemy definitions only                          │
│  • No business logic; only simple computed properties   │
└─────────────────────────────────────────────────────────┘
```

Blueprint → Service call pattern:

```python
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

---

## 2. Mandatory Audit Logging

Every **mutation** (create, update, delete, state change) requires an audit record.
Always use `AuditService` from `app/core/audit.py`. Never write `AuditLog` rows directly.

```python
# Inside a service method:
AuditService.log(
    AuditAction.update,
    "funcionarios",
    entity_id=funcionario.id,
    previous_state=snapshot_before,
    new_state=snapshot_after,
    actor_id=ator_id,
)
```

Required fields per record:

| Field | Requirement |
|---|---|
| `action` | `AuditAction` enum: create, update, delete, login… |
| `previous_state` | JSON snapshot of the state **before** the change |
| `new_state` | JSON snapshot of the state **after** the change |
| `actor_id` | ID of the employee who performed the action |
| `module` | Module name (e.g. `'funcionarios'`, `'reservas'`) |
| `entity_id` | Primary key of the affected row |

Use `BaseService._snapshot(obj, fields)` to build state dicts.

---

## 3. Mandatory Tests

Every service method with a mutation needs a test before pushing.

Minimum coverage per method:

| Scenario | Required assertion |
|---|---|
| Happy path | Correct return value |
| AuditLog created | `db.session.query(AuditLog).filter_by(...).count() == 1` |
| Invalid input | `pytest.raises(ValueError)` |
| Not found | `pytest.raises(ValueError, match="não encontrado")` |

Isolation contract:
- Tests use `TestingConfig` → SQLite in-memory, never the real database
- The `db` fixture in `conftest.py` creates and drops schema per test automatically
- Hardware (printer, QR scanner) must be mocked via `tests/hardware/mocks.py`

Run before every push:
```bash
cd /root/apps/sistur-teste && pytest --tb=short
```

---

## 4. Mobile-First UI (non-negotiable)

The primary users of the Portal do Colaborador access from their phones.
Every Jinja2 template must work on a 375px screen before any other resolution.

Required checklist:

| Rule | Requirement |
|---|---|
| Default layout | Single column; expands at `sm:` (640px) and `lg:` (1024px) |
| Touch targets | ≥ 44×44px for buttons and links |
| No horizontal scroll | No element causes overflow at 375px |
| Hero sections | Collapse vertically on mobile |
| Tables | Stacked cards or `overflow-x: auto` |
| Font sizes | Body ≥ 14px; labels ≥ 12px; monospace ≥ 13px |
| Forms | Full-width inputs; never two side-by-side below `sm:` |

**CSS Variables (mandatory for white-labeling):**
All brand colors use `var(--primary)`, `var(--primary-dark)`, etc.
Hardcoded hex values for brand colors are forbidden.

```css
/* Correct */
background: var(--primary);

/* Forbidden */
background: #0d9488;
```

---

## 5. Docstrings

Required on public service methods and blueprint routes.
Optional on trivial private helpers — if the name already explains it, a docstring is noise.

Google-style format, written in Portuguese (pt-BR) — the language of the business domain:

```python
def calcular_saldo_dia(cls, funcionario_id: int, data: date) -> int:
    """Calcula o saldo de horas trabalhadas em um dia, em minutos.

    Aplica a tolerância de 10 minutos conforme regras do Banco de Horas.

    Args:
        funcionario_id: ID do funcionário no banco de dados.
        data: Data a ser calculada.

    Returns:
        Saldo em minutos. Positivo = horas extras. Negativo = débito.

    Raises:
        ValueError: Se o funcionário não for encontrado.
    """
```

Required sections when applicable: `Args:`, `Returns:`, `Raises:`.
Document business rules and constraints — not the obvious implementation.

---

## 6. API Contract Documentation

Every HTTP endpoint is a contract with its consumers (portal, bot, WordPress, POS).

When adding or changing a route:
1. Add a summary entry to `docs/api_catalog.md`
2. Add full schema to `docs/<module>/README.md` (request, response, status codes, errors)

For the Reservas module (headless API consumed by multiple frontends), any payload change is **blocking** until documentation is updated.

---

## 7. Deploy and Branches

- All development happens in `sistur-teste/` via SSH directly on the VPS
- Push to `develop` → GitHub Actions deploys staging automatically
- `sistur-python/` is production — never modify directly
- Never commit secrets, `.env` files, or credentials to the repository
