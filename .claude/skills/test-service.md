# Test Service — Test Generation and Verification

Use when: writing tests for a new service, auditing coverage of an existing service, or verifying tests pass before a push.

---

## Running Tests

```bash
cd /root/apps/sistur-teste && pytest --tb=short
# Or a specific module:
pytest tests/services/test_<module>_service.py -v --tb=short
```

Tests run against SQLite in-memory — never against the real database.

---

## Test File Structure

```python
# tests/services/test_<module>_service.py

import pytest
from app.models.<module> import <Model>
from app.core.models import AuditLog, AuditAction
from app.services.<module>_service import <Module>Service


class TestCriar:
    def test_happy_path(self, app, db):
        with app.app_context():
            result = <Module>Service.criar(campo="valor", ator_id=1)
            assert result.id is not None
            assert result.campo == "valor"

    def test_audit_log_created(self, app, db):
        with app.app_context():
            result = <Module>Service.criar(campo="valor", ator_id=1)
            count = db.session.query(AuditLog).filter_by(
                action=AuditAction.create,
                entity_id=result.id,
            ).count()
            assert count == 1

    def test_required_field_empty(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError):
                <Module>Service.criar(campo="", ator_id=1)

    def test_entity_not_found(self, app, db):
        with app.app_context():
            with pytest.raises(ValueError, match="não encontrado"):
                <Module>Service.buscar(id=99999)
```

---

## Minimum Coverage per Mutation Method

| Scenario | What to test |
|---|---|
| **Happy path** | Correct return value, data persisted in the database |
| **AuditLog created** | `count == 1` with correct `action` and `entity_id` |
| **Invalid input** | `pytest.raises(ValueError)` for empty/invalid fields |
| **Not found** | `pytest.raises(ValueError, match="não encontrado")` |

---

## Available Fixtures (conftest.py)

| Fixture | What it does |
|---|---|
| `app` | Flask app with `TestingConfig` (SQLite in-memory) |
| `db` | SQLAlchemy session; creates and drops schema per test |
| `client` | Flask test client for blueprint tests |

---

## Common Patterns

**Create a supporting entity in the test:**
```python
def test_atualizar(self, app, db):
    with app.app_context():
        # Setup
        f = FuncionarioService.criar(nome="Teste", cpf="52998224725", ator_id=None)
        db.session.flush()

        # Act
        FuncionarioService.atualizar(id=f.id, nome="Atualizado", ator_id=1)

        # Assert
        updated = db.session.get(Funcionario, f.id)
        assert updated.nome == "Atualizado"
```

**Verify AuditLog has correct state snapshots:**
```python
log = db.session.query(AuditLog).filter_by(entity_id=f.id).first()
assert log.previous_state["nome"] == "Teste"
assert log.new_state["nome"] == "Atualizado"
```

**Mocking hardware:**
```python
from tests.hardware.mocks import MockPrinter
# Use MockPrinter instead of win32print in tests
```
