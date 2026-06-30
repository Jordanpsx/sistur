# Code Review — Reviewing Code Against Project Rules

Use when: reviewing a PR, auditing existing code, or verifying compliance before a merge.

---

## Review Checklist

### Architecture

- [ ] Services have no Flask imports (`request`, `session`, `current_app`, `g` absent)
- [ ] Blueprints do not query the database directly
- [ ] Blueprints contain no business logic or calculations
- [ ] Models contain no business logic (only simple computed properties)
- [ ] No layer imports from a layer above it

### Audit Trail

- [ ] Every mutation method (create, update, delete, state change) calls `AuditService.log()`
- [ ] `previous_state` and `new_state` captured via `BaseService._snapshot()`
- [ ] `actor_id` passed as a parameter (never fetched from request inside the service)

### Security

- [ ] No raw SQL queries with string interpolation
- [ ] Input validated at the boundary (blueprint or service entry point)
- [ ] Endpoints that modify third-party data have IDOR guards
- [ ] No committed secrets (`.env`, API keys, passwords)

### Tests

- [ ] Every new mutation method has a corresponding test
- [ ] Minimum coverage: happy path + AuditLog + invalid input + not found
- [ ] Tests pass: `pytest --tb=short`

### UI / Templates

- [ ] No hardcoded brand hex colors (use `var(--primary)` etc.)
- [ ] Touch targets ≥ 44px
- [ ] Mobile-first layout works at 375px
- [ ] Tables have `overflow-x: auto` on mobile

### Documentation

- [ ] New routes documented in `docs/api_catalog.md`
- [ ] Payload changes documented in `docs/<module>/README.md`
- [ ] Public service methods have Google-style docstrings in pt-BR
- [ ] Blueprint routes have docstrings describing fields and behavior

### Migrations

- [ ] If model changed: migration file present in `migrations/versions/`
- [ ] Migration has complete `upgrade()` and `downgrade()`
- [ ] `down_revision` points to the correct head

---

## Red Flags — Blockers

Any of these items blocks the merge:

1. **Service with Flask import** — breaks Cython compatibility
2. **Mutation without AuditService** — traceability lost
3. **Missing migration for a model change** — production database will break
4. **API endpoint without documentation** — invisible contract for consumers
5. **Committed secrets** — immediate security risk

---

## Running the Review

```bash
# See diff of current branch against main
git diff main...HEAD

# Run tests
cd /root/apps/sistur-teste && pytest --tb=short

# Check Flask imports in services
grep -rn "from flask\|import flask" app/services/

# Check hardcoded brand colors in templates
grep -rn "#0d9488\|#0f766e\|#134e4a" app/templates/

# Check mutations missing AuditService
grep -rn "def criar\|def atualizar\|def deletar" app/services/
```
