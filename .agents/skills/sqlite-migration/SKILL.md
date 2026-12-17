---
name: sqlite-migration
description: >-
  Create, apply, backup, and verify portable SQLAlchemy 2.0 models and Alembic batch migrations
  for SQLite WAL while preserving Phase 2 PostgreSQL compatibility. Use when adding or modifying database tables or columns.
---

# SQLite WAL & Portable Alembic Migration Workflow

Use this workflow whenever modifying `backend/app/models/` or `backend/alembic/versions/`.

## 1. Check Portability & Append-Only Rules Before Editing Models
- Use only portable SQLAlchemy types: `Integer`, `String`, `Text`, `Float`, `Boolean`, `Date`, `DateTime`, `JSON`.
- **Forbidden**: PostgreSQL-only types (`JSONB`, `ARRAY`, `INET`, dialect `UUID`), database-specific triggers, or raw SQL incompatible with both SQLite and PostgreSQL.
- Keep `requirement_stage_events` strictly append-only (`ondelete="RESTRICT"` + ORM `before_update`/`before_delete` guards) and `devex_pulse_responses` strictly free of user-identifying columns (`submitted_date` day granularity only).

## 2. Generate or Author Migration
1. Confirm `backend/alembic/env.py` configures `render_as_batch=True` in both offline and online migration contexts, uses `apply_sqlite_migration_pragmas` (disabling `foreign_keys` during SQLite batch DDL so table rebuilds cannot cascade-delete child rows), and runs `PRAGMA foreign_key_check` after upgrade.
2. Create a new revision from `backend/`:
   ```bash
   cd backend && uv run alembic revision --autogenerate -m "<short_snake_case_description>"
   ```
3. Inspect the generated script in `backend/alembic/versions/`:
   - Ensure table alterations use `with op.batch_alter_table(...) as batch_op:`.
   - Ensure `downgrade()` cleanly reverses `upgrade()`.
   - Confirm explicit constraint names and unique indexes match ORM definitions cleanly (zero duplicate `UniqueConstraint` + non-unique `Index`).

## 3. Apply, Backup & Verify on Fresh & Existing SQLite DBs
1. Before migrating a live SQLite DB, take an online backup:
   ```bash
   make backup-db
   ```
2. Apply migration and assert zero schema drift:
   ```bash
   cd backend && uv run alembic upgrade head && uv run alembic check
   ```
3. Run migration round-trip, WAL pragma, append-only guard, and backup tests:
   ```bash
   cd backend && uv run pytest tests/test_database_and_migrations.py -v
   ```
4. Verify `PRAGMA journal_mode` returns `wal` and `PRAGMA foreign_keys` returns `1`.
