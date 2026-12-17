from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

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
    )
    if is_sqlite:
        event.listen(engine, "connect", apply_sqlite_pragmas)
    return engine


def backup_sqlite_database(source_path: Path, dest_path: Path) -> Path:
    """Create a WAL-consistent SQLite backup using Python's SQLite Online Backup API."""
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite database not found at {source_path}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        dest_path.unlink()

    src_conn = sqlite3.connect(str(source_path), timeout=10.0)
    dst_conn = sqlite3.connect(str(dest_path), timeout=10.0)
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
        check = dst_conn.execute("PRAGMA integrity_check;").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise RuntimeError(f"SQLite backup integrity check failed: {check}")
    finally:
        dst_conn.close()
        src_conn.close()
    return dest_path


@contextmanager
def begin_immediate_if_sqlite(db: Session) -> Generator[None, None, None]:
    """Acquire an upfront SQLite write lock to prevent read-then-write SQLITE_BUSY races."""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite" and not db.in_transaction():
        db.execute(text("BEGIN IMMEDIATE"))
    yield


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
