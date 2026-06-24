# Reservas Refactoring — Implementation Checklist

**Revision:** b7c8d9e0f1a2 (2026-03-09)

Use this checklist to track implementation of the 3-tier inventory architecture in Reservas services and routes.

---

## Phase 1: Schema & Models ✅ COMPLETE

- [x] Create `ReservaResource` model
- [x] Create `ReservaConfig` model
- [x] Refactor `ReservaItem` — add category_id, resource_id; remove stock_quantity
- [x] Update `ReservaCategory` — add items relationship
- [x] Update `ReservaSource` — add resources, config relationships
- [x] Create migration file `b7c8d9e0f1a2_*.py`
- [x] Update `CLAUDE.md` with architecture details
- [x] Create `docs/reservas/REFACTORING_3TIER_INVENTORY.md`

---

## Phase 2: Database & Migrations ⬜ IN PROGRESS

- [ ] **Local Development:**
  - [ ] Verify MySQL/MariaDB connection available
  - [ ] Run `flask db upgrade` to apply migration
  - [ ] Verify tables created: sistur_reserva_resources, sistur_reserva_config
  - [ ] Verify columns added to sistur_reserva_items: category_id, resource_id
  - [ ] Verify stock_quantity column removed from sistur_reserva_items
  - [ ] Test reverse: `flask db downgrade` and verify rollback

- [ ] **Data Mapping (if upgrading existing data):**
  - [ ] Identify existing items with duplicate stock_quantity
  - [ ] Create ReservaResource entries for each stock pool
  - [ ] Assign items to resources via category mapping
  - [ ] Run validation queries to verify data integrity
  - [ ] Document mapping strategy in `docs/reservas/MIGRATION_GUIDE.md`

- [ ] **Staging/VPS:**
  - [ ] Deploy to staging first
  - [ ] Run `docker exec -it sistur-flask-app flask db upgrade`
  - [ ] Verify schema with `SHOW TABLES` and `DESC sistur_reserva_*`
  - [ ] Run smoke tests (verify app starts without errors)

---

## Phase 3: Service Layer ⬜ PLANNED

- [ ] **ReservaService Methods:**
  - [ ] `criar_resource()` — create new physical inventory
  - [ ] `atualizar_resource()` — update resource stock
  - [ ] `deletar_resource()` — soft-delete resource
  - [ ] `listar_recursos()` — query resources for venue
  - [ ] `obter_resource()` — get single resource with items
  - [ ] **NOTE:** Must call `AuditService.log_create/update/delete()` for all mutations (auditoria obrigatória)

- [ ] **ReservaConfigService (NEW):**
  - [ ] `obter(source_id, config_key, default=None)` — fetch config value
  - [ ] `obter_todos(source_id)` — fetch all config for venue
  - [ ] `definir(source_id, config_key, config_value, ator_id)` — set/update config
  - [ ] `deletar(source_id, config_key, ator_id)` — delete config
  - [ ] Handle global config (source_id=NULL) and per-venue config
  - [ ] **All methods must call `AuditService.log_update()` for mutations**

- [ ] **Update ReservaItem Methods:**
  - [ ] `criar_item()` — ensure category_id and resource_id are set
  - [ ] `atualizar_item()` — allow changing resource_id
  - [ ] `validar_categoria_nome()` — check unique constraint (category_id, name)

---

## Phase 4: API Routes ⬜ PLANNED

- [ ] **Resource Management Routes:**
  - [ ] `POST /reservas/<source_id>/resources` — create resource
  - [ ] `GET /reservas/<source_id>/resources` — list resources
  - [ ] `GET /reservas/resources/<resource_id>` — get resource + items
  - [ ] `PUT /reservas/resources/<resource_id>` — update resource
  - [ ] `DELETE /reservas/resources/<resource_id>` — soft-delete resource

- [ ] **Configuration Routes:**
  - [ ] `GET /reservas/<source_id>/config` — list all config for venue
  - [ ] `GET /reservas/config/<config_key>` — get global config
  - [ ] `POST /reservas/<source_id>/config` — set venue config
  - [ ] `POST /reservas/config` — set global config (super_admin only)
  - [ ] `DELETE /reservas/<source_id>/config/<config_key>` — delete config

- [ ] **Update Item Routes:**
  - [ ] `POST /reservas/items` — ensure category_id set
  - [ ] `PUT /reservas/items/<item_id>` — allow changing resource_id
  - [ ] Update response schemas to include category_id, resource_id

---

## Phase 5: Templates & UI ⬜ PLANNED

- [ ] **Resource Management UI:**
  - [ ] Create form: New Resource (name, stock_quantity, source_id)
  - [ ] Create form: Edit Resource (update stock)
  - [ ] Create table: List Resources (venue, name, stock, items count)
  - [ ] Add "Manage Resources" button to venues page

- [ ] **Configuration Management UI:**
  - [ ] Create form: Global Config (key-value editor, JSON validation)
  - [ ] Create form: Venue Config (dropdown for venue, key-value editor)
  - [ ] Add "Settings" tab to venue detail page
  - [ ] Display standard keys with input helpers (slider for %, checkbox for bool, etc.)

- [ ] **Item Assignment UI:**
  - [ ] Update New Item form: add category_id, resource_id dropdowns
  - [ ] Update Edit Item form: allow changing resource
  - [ ] Show resource info (current stock) when assigning item
  - [ ] Validate unique constraint: (category_id, name) on form submit

---

## Phase 6: Tests ⬜ PLANNED

- [ ] **Model Tests (`tests/models/test_reservas.py`):**
  - [ ] Test ReservaResource creation, soft-delete
  - [ ] Test ReservaConfig JSON storage
  - [ ] Test ReservaItem relationships (category, resource)
  - [ ] Test unique constraints: (source_id, name) on Resource; (category_id, name) on Item; (source_id, config_key) on Config
  - [ ] Test cascade/SET NULL behavior on deletes

- [ ] **Service Tests (`tests/services/test_reserva_service.py`):**
  - [ ] Test criar_resource() + audit log assertion
  - [ ] Test atualizar_resource() + audit log
  - [ ] Test deletar_resource() soft-delete behavior
  - [ ] Test ReservaConfigService methods + audit logs

- [ ] **API Tests (`tests/blueprints/test_reservas.py`):**
  - [ ] Test resource CRUD endpoints (201, 200, 404, 403 permissions)
  - [ ] Test config CRUD endpoints
  - [ ] Test validation errors (duplicate name, invalid JSON)
  - [ ] Test permission checks (super_admin only for global config)

- [ ] **Integration Tests:**
  - [ ] Create venue → create resource → create items → verify relationships
  - [ ] Multiple items share one resource → verify no stock duplication
  - [ ] Update config → verify all endpoints respect new settings

---

## Phase 7: Documentation ⬜ PLANNED

- [ ] **API Documentation (`docs/api_catalog.md`):**
  - [ ] Add all resource management endpoints
  - [ ] Add all configuration endpoints
  - [ ] Include request/response schemas
  - [ ] Document permission requirements
  - [ ] Include curl/Python examples

- [ ] **Migration Guide (`docs/reservas/MIGRATION_GUIDE.md`):**
  - [ ] Document data transformation scripts (SQL)
  - [ ] Include before/after examples
  - [ ] Provide rollback instructions
  - [ ] Include validation queries

- [ ] **API Schemas (`docs/reservas/API_SCHEMAS_3TIER.md`):**
  - [ ] Document ReservaResource response schema
  - [ ] Document ReservaConfig response schema
  - [ ] Document updated ReservaItem schema (with category_id, resource_id)
  - [ ] Show examples of resource + item relationships

- [ ] **User Guide (`docs/reservas/USER_GUIDE.md`):**
  - [ ] How to create physical resources (inventory pools)
  - [ ] How to create multiple pricing tiers that share one resource
  - [ ] How to configure venue settings (taxes, pricing rules)
  - [ ] How to manage global vs. venue-specific config

---

## Phase 8: Deployment & Validation ⬜ PLANNED

- [ ] **Pre-Production Validation:**
  - [ ] Run full test suite: `pytest tests/` ✅ All pass
  - [ ] Run migration suite on staging database
  - [ ] Verify no broken relationships (lazy loading, FK constraints)
  - [ ] Load test: Create 100+ items/resources, verify query performance
  - [ ] Verify audit logs created for all mutations

- [ ] **Staging Deployment:**
  - [ ] Deploy to staging VPS
  - [ ] Run `docker compose up -d --build`
  - [ ] Verify app health: `curl http://staging-url/health`
  - [ ] Test resource creation via UI
  - [ ] Test config management via API

- [ ] **Production Deployment:**
  - [ ] Create backup of production database
  - [ ] Deploy to VPS via GitHub Actions (merge PR to develop)
  - [ ] Monitor logs: `docker logs sistur-flask-app`
  - [ ] Verify no 500 errors in audit logs
  - [ ] Spot-check resources/config tables have data

---

## Architectural Notes

### Relationships & Cascades

```
ReservaSource (CASCADE deletes)
  ├── ReservaCategory (CASCADE)
  │   └── ReservaItem (CASCADE)
  │       └── references ReservaResource (SET NULL — item orphans if resource deleted)
  ├── ReservaResource (CASCADE)
  │   └── referenced by multiple ReservaItem (no cascade — items survive)
  └── ReservaConfig (CASCADE)
```

**Key:** If a Source is deleted, everything under it is deleted. But an Item can exist without a Resource (resource_id=NULL).

### Unique Constraints

| Table | Constraint | Purpose |
|-------|-----------|---------|
| `sistur_reserva_resources` | `(source_id, name)` | One pool per venue with unique name |
| `sistur_reserva_items` | `(category_id, name)` | One tariff per category with unique name |
| `sistur_reserva_config` | `(source_id, config_key)` | One config value per key per venue (NULL=global) |

### Indexes

All FKs and frequently-queried columns are indexed:
- `sistur_reserva_resources.source_id`
- `sistur_reserva_items.category_id`, `.resource_id`
- `sistur_reserva_config.source_id`

---

## Known Issues & Gotchas

1. **Migration on existing data:** If upgrading from old schema, you MUST:
   - Create ReservaResource entries manually (or via SQL script)
   - Assign items to resources (populate resource_id)
   - Ensure all items have category_id set
   - See `docs/reservas/MIGRATION_GUIDE.md` for detailed steps

2. **JSON storage:** `config_value` is JSON. Ensure:
   - Serializable values (no datetime objects, custom classes)
   - Validate JSON structure before save
   - Provide schema documentation for each config_key

3. **Soft-delete:** Deleted resources still exist in DB (deleted_at != NULL). Queries must filter:
   ```python
   ReservaResource.query.filter(ReservaResource.deleted_at.is_(None)).all()
   ```

4. **Multiple items → one resource:** When calculating total reservations against a resource:
   - Sum across ALL items pointing to that resource
   - Not just one item's reserved quantity
   - See ReservaService pseudo-code in next section

---

## Code Example: Service Implementation (Template)

```python
# app/services/reserva_service.py (skeleton)

class ReservaService:
    @staticmethod
    def criar_resource(source_id: int, name: str, stock_quantity: int | None, ator_id: int | None = None) -> ReservaResource:
        """Cria novo recurso físico para uma fonte.

        Args:
            source_id: ID da ReservaSource (venue).
            name: Nome único do recurso (ex: "Capacidade Day Use").
            stock_quantity: Quantidade em estoque (NULL = infinito).
            ator_id: ID do usuário que está criando.

        Returns:
            ReservaResource persistida.

        Raises:
            ValueError: Se source_id não existir ou name já existe nesta source.
        """
        source = db.session.query(ReservaSource).get(source_id)
        if not source:
            raise ValueError(f"ReservaSource {source_id} not found")

        # Check duplicate
        existing = db.session.query(ReservaResource).filter_by(
            source_id=source_id, name=name, deleted_at=None
        ).first()
        if existing:
            raise ValueError(f"Resource '{name}' already exists in source {source_id}")

        resource = ReservaResource(
            source_id=source_id,
            name=name,
            stock_quantity=stock_quantity
        )
        db.session.add(resource)
        db.session.flush()  # Get ID before audit log

        # Audit logging
        AuditService.log_create(
            modulo="reservas",
            entidade="ReservaResource",
            entity_id=resource.id,
            dados_novos={"source_id": source_id, "name": name, "stock": stock_quantity},
            ator_id=ator_id
        )

        db.session.commit()
        return resource

    @staticmethod
    def obter_config(source_id: int | None, config_key: str, default=None):
        """Obtém valor de configuração.

        Args:
            source_id: ID da venue (None = config global).
            config_key: Chave da config (ex: "taxa_servico").
            default: Valor padrão se não encontrado.

        Returns:
            config_value (Python object) ou default.
        """
        config = db.session.query(ReservaConfig).filter_by(
            source_id=source_id,
            config_key=config_key
        ).first()

        if config:
            return config.config_value
        return default

    @staticmethod
    def calcular_estoque_disponivel(resource_id: int, check_in: date, check_out: date) -> int:
        """Calcula estoque disponível de um recurso para um período.

        Lógica: total_stock - sum(reservations de todos items que referenciam este resource).

        Args:
            resource_id: ID da ReservaResource.
            check_in: Data início.
            check_out: Data fim.

        Returns:
            Quantidade disponível (ou float('inf') se stock_quantity=None).
        """
        resource = db.session.query(ReservaResource).get(resource_id)
        if not resource:
            return 0

        if resource.stock_quantity is None:
            return float('inf')  # Infinite stock

        # Find all items pointing to this resource
        items = db.session.query(ReservaItem).filter_by(resource_id=resource_id, deleted_at=None).all()
        item_ids = [i.id for i in items]

        # Sum reservations for those items in the date range
        reserved = db.session.query(func.sum(ReservaItemLink.quantity)).join(
            Reserva, ReservaItemLink.reserva_id == Reserva.id
        ).filter(
            ReservaItemLink.item_id.in_(item_ids),
            Reserva.check_in_date < check_out,
            Reserva.check_out_date > check_in,
            Reserva.status != ReservaStatus.CANCELED,
            Reserva.deleted_at.is_(None)
        ).scalar() or 0

        available = resource.stock_quantity - reserved
        return max(0, available)
```

---

## Questions & Clarifications

**Q: Can I delete a ReservaResource?**
A: Yes, via soft-delete (set deleted_at). Items that reference it will have resource_id=NULL (SET NULL FK behavior). Queries should filter deleted_at IS NULL.

**Q: What if two items share a resource but I need different stock limits?**
A: Create separate ReservaResource entries. E.g., "Capacidade Day Use Inteira" (50) and "Capacidade Day Use Meia" (60). Then assign items accordingly.

**Q: How do I set a global config that applies to all venues?**
A: Set source_id=NULL in ReservaConfig. Service queries should check both NULL (global) and venue-specific (source_id=X).

**Q: What's the audit trail for config changes?**
A: All AuditService.log_update() calls in ReservaConfigService.definir() record before/after JSON snapshots.

---

## Sign-Off

- **Reviewed by:** [Architect Name]
- **Approved by:** [Project Lead]
- **Status:** Ready for Phase 2 (Local Database Testing)
