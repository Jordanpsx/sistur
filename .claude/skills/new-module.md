# New Module — Complete Scaffold Checklist

Use this checklist when creating any new module in SISTUR.
Follow the order — each step depends on the previous one.

---

## Creation Checklist

### 1. Model (`app/models/<module>.py`)

- [ ] Class inherits from `db.Model` (via `app/extensions`)
- [ ] Table name: `sistur_<module>` (snake_case)
- [ ] `id` column as primary key
- [ ] `criado_em` and `atualizado_em` with `default`/`onupdate`
- [ ] Soft delete: `ativo` (Boolean) or `deleted_at` (DateTime), consistent with module pattern
- [ ] No business logic — only simple computed properties
- [ ] Register the model in `app/models/__init__.py`

### 2. Migration

Follow the protocol in `.claude/skills/migration.md`.

### 3. Service (`app/services/<module>_service.py`)

- [ ] Class inherits from `BaseService` (`app/services/base.py`)
- [ ] Zero Flask imports (`request`, `session`, `current_app`, `g` are forbidden)
- [ ] `ator_id: int | None` parameter on every mutation method
- [ ] `AuditService.log()` called on every create/update/delete
- [ ] `BaseService._snapshot()` used to build `previous_state` / `new_state`
- [ ] Errors raised as `ValueError` with message in pt-BR
- [ ] Google-style docstring in pt-BR on every public method

### 4. Blueprint (`app/blueprints/<module>/`)

- [ ] Empty `__init__.py`
- [ ] `routes.py` with blueprint registered following project conventions
- [ ] Blueprint registered in `app/__init__.py`
- [ ] Routes only parse request → call service → return response
- [ ] `@login_required` and `@require_permission` applied
- [ ] Docstring in pt-BR on routes (form fields or URL parameters documented)

### 5. Templates (`app/templates/<module>/`)

- [ ] Mobile-first layout (375px as base)
- [ ] CSS Variables: `var(--primary)`, `var(--primary-dark)` — no hardcoded hex
- [ ] Touch targets ≥ 44px
- [ ] No unconstrained `overflow-x` at 375px
- [ ] Tables → stacked cards or `overflow-x: auto`
- [ ] Forms full-width on mobile

### 6. Tests (`tests/services/test_<module>_service.py`)

For each mutation method:
- [ ] Happy path with return value assertion
- [ ] `AuditLog` created (assert count == 1)
- [ ] `ValueError` on invalid input
- [ ] `ValueError` with match "não encontrado" for missing entity

### 7. Documentation

- [ ] Summary entry in `docs/api_catalog.md` for each route
- [ ] `docs/<module>/README.md` with:
  - Module overview
  - Full request/response schema for each endpoint
  - Status codes and error messages
  - Relevant business rules

---

## Resulting File Structure

```
app/
  models/<module>.py
  services/<module>_service.py
  blueprints/<module>/
    __init__.py
    routes.py
  templates/<module>/
    index.html  (or dashboard, list, form…)
docs/<module>/
  README.md
tests/services/
  test_<module>_service.py
migrations/versions/
  <revision>_add_<module>.py
```
