# Migration — Database Protocol

## When is a migration needed?

| Change type | Needs migration? |
|---|---|
| Add/modify SQLAlchemy model | ✅ YES |
| Add column, FK, constraint, index | ✅ YES |
| Add service method (read-only) | ❌ NO |
| Add route / blueprint | ❌ NO |
| Add template / CSS / JS | ❌ NO |

---

## Development Context

Development happens **directly on the VPS via SSH**. The staging container
(`sistur-teste-sistur-flask-1`) has a bind mount of the project directory — code edits
are immediate, no rebuild or push needed.

This means `flask db migrate` runs directly against the staging database
without waiting for GitHub Actions.

---

## Standard Workflow

```bash
# 1. Edit the model on the VPS (SSH editor)
#    The container already sees the change.

# 2. Generate the migration inside the container
docker exec sistur-teste-sistur-flask-1 flask db migrate -m "short description of change"
#    The file appears directly in sistur-teste/migrations/versions/
#    (bind mount — no docker cp needed)

# 3. Apply to the staging database
docker exec sistur-teste-sistur-flask-1 flask db upgrade

# 4. Verify
docker exec sistur-teste-sistur-flask-1 flask db current

# 5. Commit and push (records history + eventually promotes to production)
git add migrations/versions/
git add app/models/
git commit -m "feat: <description>"
git push origin develop
```

---

## Promoting to Production

Once staging is validated and the PR is approved:

```bash
# After merging develop → main and sistur-python deploy:
docker exec sistur-python-sistur-flask-1 flask db upgrade
docker exec sistur-python-sistur-flask-1 flask db current
```

Production **never runs `flask db migrate`** — it only applies the file staging generated.

---

## Critical Rule: Commit Before the Next Rebuild

The migration file must be committed **before** any `docker compose up --build`.
If the container is rebuilt without the file in Git, the database records the migration as applied
but the file disappears — creating a **ghost revision** that breaks every future deploy.

**Required order:** generate → apply → commit. Never commit after a rebuild.

---

## Checking the Chain

```bash
# Full history
docker exec sistur-teste-sistur-flask-1 flask db history

# Current revision
docker exec sistur-teste-sistur-flask-1 flask db current
```

---

## Ghost Revision — Cleanup

If a ghost ID appears in the `alembic_version` table:

```bash
# 1. Identify the last good revision
docker exec sistur-teste-sistur-flask-1 flask db history

# 2. Remove the ghost ID from the database
docker exec sistur-teste-sistur-mysql mysql -u sistur_user -p sistur_staging \
    -e "DELETE FROM alembic_version WHERE version_num = 'GHOST_ID_HERE';"

# 3. Stamp the database at the last good revision
docker exec sistur-teste-sistur-flask-1 flask db stamp <LAST_GOOD_REVISION>

# 4. Verify
docker exec sistur-teste-sistur-flask-1 flask db current
```
