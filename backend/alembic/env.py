from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, event, pool, text

from alembic import context
from app.core.config import get_settings
from app.core.database import apply_sqlite_migration_pragmas
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return get_settings().resolved_database_url


def run_migrations_offline() -> None:
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = get_database_url()
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = url

    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    is_sqlite = url.startswith("sqlite")
    if is_sqlite:
        # Disable foreign_keys during SQLite batch_alter_table migrations to prevent silent
        # ON DELETE CASCADE data loss on parent table rebuilds; verify integrity right after.
        event.listen(connectable, "connect", apply_sqlite_migration_pragmas)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()

        if is_sqlite:
            fk_violations = connection.execute(text("PRAGMA foreign_key_check;")).fetchall()
            if fk_violations:
                raise RuntimeError(
                    f"SQLite foreign_key_check failed after migration: {fk_violations[:5]}"
                )
            connection.execute(text("PRAGMA foreign_keys=ON;"))


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
