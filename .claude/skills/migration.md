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

## Development Context (no bind mount)

The staging container `sistur-teste-sistur-flask-1` is built from the image
(`build: .` + `COPY . .` in the Dockerfile) and has **no bind mount of the source code**
(only the database volumes are persisted). Implication:

- **Code edited on the host does NOT reach the container until a rebuild.** The container
  runs whatever code was baked at the last `docker compose up --build`.
- A migration file generated **inside** the container lives in the container's ephemeral
  `/app/migrations/versions/` — it is **not** on the host and is **lost on the next rebuild**
  unless copied out. This is the main source of ghost revisions — handle with care.

**Active database:** PostgreSQL (`sistur-teste-sistur-pg-1`, db `sistur_db`, user `sistur_user`).
MariaDB (`sistur-teste-sistur-db-1`) is kept only as rollback.

---

## Standard Workflow

```bash
# 1. Edit the model on the host (VPS via SSH).

# 2. Rebuild staging so the container has the new model code.
#    (No mount → the container only sees code that was baked at build time.)
cd /root/apps/sistur-teste && docker compose up -d --build

# 3. Generate the migration INSIDE the container.
docker exec sistur-teste-sistur-flask-1 flask db migrate -m "short description of change"

# ⚠️ `flask db migrate` prints a `RuntimeError: Working outside of
# application/request context` traceback during app startup, on every run —
# this is noise from something touched at init time, not a failure. It is
# swallowed and does not abort the command. Judge success by the LAST lines
# of output ("Generating .../<rev>_....py ..." vs "No changes in schema
# detected."), not by the presence of a traceback partway through. Don't
# assume the command is broken from that alone.

# 4. Copy the generated file OUT to the host (REQUIRED — no mount).
#    Find the new file name first:
docker exec sistur-teste-sistur-flask-1 ls -t migrations/versions/ | head -1
#    Then copy it (replace <file>.py):
docker cp sistur-teste-sistur-flask-1:/app/migrations/versions/<file>.py ./migrations/versions/

# 5. Apply to the staging database.
docker exec sistur-teste-sistur-flask-1 flask db upgrade

# 6. Verify.
docker exec sistur-teste-sistur-flask-1 flask db current

# 7. Commit + push the model AND the migration file together.
git add app/models/ migrations/versions/
git commit -m "feat: <description>"
git push origin develop
```

> **Why rebuild before migrate (step 2)?** Without a mount, `flask db migrate` diffs the
> models **baked in the image**, not the files you just edited on the host. Skipping the
> rebuild produces an empty or stale migration.

---

## Critical Rule: `docker cp` + Commit Before the Next Rebuild

Because there is no mount, the generated migration only exists inside the container until
you `docker cp` it out (step 4) **and** commit it (step 7). If a rebuild happens before both,
the file vanishes while the database's `alembic_version` still points to it → **ghost
revision** that breaks every future `flask db upgrade`.

**Required order:** rebuild → migrate → **docker cp** → upgrade → commit+push.
Never let a `docker compose up --build` run between `flask db migrate` and the commit.

---

## Promoting to Production

```bash
# After merging develop → main and the sistur-python deploy rebuilds the image:
docker exec sistur-python-sistur-flask-1 flask db upgrade
docker exec sistur-python-sistur-flask-1 flask db current
```

Production **never runs `flask db migrate`** — it only applies the file that staging generated
and committed. The migration file arrives via the normal `develop → main` merge + deploy.

---

## Checking the Chain

```bash
docker exec sistur-teste-sistur-flask-1 flask db history   # full revision chain
docker exec sistur-teste-sistur-flask-1 flask db current   # current head
```

---

## Ghost Revision — Cleanup (PostgreSQL)

If a ghost ID appears in `alembic_version` (revision recorded in the DB but the `.py` file
is missing from `migrations/versions/`):

```bash
# 1. Identify the last good revision present as a file.
docker exec sistur-teste-sistur-flask-1 flask db history

# 2. Remove the ghost ID from the database (Postgres).
docker exec sistur-teste-sistur-pg-1 psql -U sistur_user -d sistur_db \
    -c "DELETE FROM alembic_version WHERE version_num = 'GHOST_ID_HERE';"

# 3. Stamp the database at the last good revision.
docker exec sistur-teste-sistur-flask-1 flask db stamp <LAST_GOOD_REVISION>

# 4. Verify.
docker exec sistur-teste-sistur-flask-1 flask db current
```

> Same procedure in production targets the production Postgres container and `sistur-python`
> Flask container. Never run `flask db migrate` there.
