---
trigger: glob
globs: "backend/**"
description: "Python FastAPI, SQLAlchemy 2.0, Alembic batch migration, SQLite WAL/backup, and security standards for backend development."
---

# Python Backend Rules

1. **SQLAlchemy 2.0 & Portability**: Use `DeclarativeBase`, `Mapped[...]`, and `mapped_column(...)`. Keep ORM models strictly free of PostgreSQL-specific column types (`JSONB`, `ARRAY`, `UUID` dialect types); use generic `JSON`, `String`, `Text`, `Integer`, `Float`, `Boolean`, `Date`, `DateTime`. Use `UtcDateTime` in Pydantic v2 schemas for timezone-aware UTC output.
2. **SQLite WAL & Online Backup**: Every runtime SQLite DBAPI connection must execute `PRAGMA journal_mode=WAL;`, `PRAGMA foreign_keys=ON;`, and `PRAGMA busy_timeout=5000;`. Provide online consistent backups via `backup_sqlite_database()`.
3. **Alembic Batch Mode & Zero-Diff Parity**: Always keep `render_as_batch=True` enabled in `backend/alembic/env.py`, disable SQLite FKs safely during batch DDL (`apply_sqlite_migration_pragmas`), and run `PRAGMA foreign_key_check` after upgrade. Always verify `uv run alembic check` reports zero diffs.
4. **Append-Only Event Sourcing**: Never mutate or delete rows in `requirement_stage_events` (enforced via `ondelete="RESTRICT"` + ORM `before_update`/`before_delete` listeners). Every stage change appends a new event row with explicit `event_type` (`enter`, `active_start`, `reopen`, `regression`, `exit`, `correction`, `baseline_import`, `evidence_backfill`) and `source` (`mcp_diff`, `manual`, `mock`).
5. **Consistency & Concurrency**: Enforce optimistic locking (`expected_row_version` -> `409 Conflict`) on requirement updates, preserve `initial_planned_*_date` baselines and `local_schedule_override`, serialize sync runs via async lock + stale `running` recovery on startup, and pass `.execution_options(populate_existing=True)` when reloading ORM relations after `db.commit()`.
6. **Pydantic v2, Typing & Security**: Use Pydantic v2 `BaseModel` with `ConfigDict(from_attributes=True)`. Pass `ruff` and strict `mypy`. Enforce `member` vs `manager` via server config / `DEVEFF_MANAGER_TOKEN` (never trust client-forged role headers), and enforce local Origin CSRF checks on mutations.
