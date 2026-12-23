from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session

from app.core.config import get_settings


def apply_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce WAL mode, foreign keys, and busy timeout on every SQLite connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
    finally:
        cursor.close()


def apply_sqlite_migration_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Connection setup for Alembic migrations on SQLite.

    Disables foreign_keys outside DDL transactions so `batch_alter_table` parent rebuilds
    never trigger silent ON DELETE CASCADE data loss; `env.py` explicitly verifies
    `PRAGMA foreign_key_check` after migrations complete.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=OFF;")
        cursor.execute("PRAGMA busy_timeout=5000;")
    finally:
        cursor.close()


def build_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().resolved_database_url
    is_sqlite = url.startswith("sqlite")
    connect_args: dict[str, Any] = {"check_same_thread": False} if is_sqlite else {}
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=not is_sqlite,
        future=True,
        hide_parameters=True,
    )
    if is_sqlite:
        event.listen(engine, "connect", apply_sqlite_pragmas)
    return engine


def backup_sqlite_database(source_path: Path, dest_path: Path) -> Path:
    """Create a WAL-consistent SQLite backup using Python's SQLite Online Backup API."""
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite database not found at {source_path}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.resolve() == source_path.resolve() or dest_path.exists():
        raise FileExistsError("Backup destination must be a new path")

    # Publish a complete snapshot without overwriting another backup.
    with tempfile.TemporaryDirectory(dir=dest_path.parent, prefix=".backup-") as staging:
        temporary = Path(staging) / "snapshot.sqlite3"
        source_uri = source_path.resolve().as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(source_uri, uri=True, timeout=10.0)) as source,
            closing(sqlite3.connect(temporary, timeout=10.0)) as target,
        ):
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite backup integrity check failed")
            if target.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise RuntimeError("SQLite backup contains foreign key violations")
        os.link(temporary, dest_path)
    return dest_path


@contextmanager
def begin_immediate_if_sqlite(db: Session) -> Generator[None, None, None]:
    """Acquire an upfront SQLite write lock to prevent read-then-write SQLITE_BUSY races."""
    bind = db.get_bind()
    if bind.dialect.name == "sqlite":
        if db.in_transaction():
            raise RuntimeError("SQLite write session already has an active transaction")
        db.execute(text("BEGIN IMMEDIATE"))
    yield


def get_db(request: Request) -> Generator[Session, None, None]:
    with request.app.state.session_factory() as db:
        yield db
