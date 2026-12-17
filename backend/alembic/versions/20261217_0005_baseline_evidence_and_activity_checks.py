"""Retain source timestamps, owner provenance, and completed activity checks.

Revision ID: 20261217_0005
Revises: 20261217_0004
"""
from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
import yaml

from alembic import op
from app.core.config import get_settings

revision = "20261217_0005"
down_revision = "20261217_0004"
branch_labels = None
depends_on = None

_TABLE = "shenbing_mirror_items"
_COLUMNS = (
    ("source_done_at", sa.DateTime(timezone=True)),
    ("source_updated_at", sa.DateTime(timezone=True)),
    ("owner_source", sa.String(32)),
    ("developer_count", sa.Integer()),
    ("activity_checked_at", sa.DateTime(timezone=True)),
    ("activity_checked_stage", sa.String(128)),
)


def _source_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    return parsed.astimezone(UTC)


def _read_path(row: object, path: str | list[str]) -> object:
    if isinstance(path, list):
        return next((value for p in path if (value := _read_path(row, p)) is not None), None)
    for key in path.split("."):
        if not isinstance(row, dict):
            return None
        row = row.get(key)
    return row


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        for name, column_type in _COLUMNS:
            batch.add_column(sa.Column(name, column_type, nullable=True))
    # Correct previously derived four-segment codes without overwriting explicit classifications.
    versions = sa.table(
        "versions", sa.column("id"), sa.column("code"), sa.column("version_kind"),
        sa.column("product_prefix"),
    )
    connection = op.get_bind()
    mirror = sa.table(
        _TABLE, sa.column("id", sa.Integer()), sa.column("raw_json", sa.JSON()),
        sa.column("source_done_at", sa.DateTime(timezone=True)),
        sa.column("source_updated_at", sa.DateTime(timezone=True)),
    )
    selectors = get_settings().resolved_selectors_path
    config = yaml.safe_load(selectors.read_bytes()) if selectors.is_file() else {}
    extraction = (config or {}).get("extraction") or {}
    fields = (extraction.get("api_fetch") or {}).get("field_mapping") or {}
    done_key = fields.get("source_done_at", "completed_at")
    updated_key = fields.get("source_updated_at", "modified_at")
    for row_id, raw in connection.execute(
        sa.select(mirror.c.id, mirror.c.raw_json).where(mirror.c.raw_json.is_not(None))
    ).all():
        if isinstance(raw, dict):
            done = _source_time(raw.get("completed_at")) or _source_time(_read_path(raw, done_key))
            updated = _source_time(raw.get("modified_at")) or _source_time(
                _read_path(raw, updated_key),
            )
            if done is not None or updated is not None:
                connection.execute(mirror.update().where(mirror.c.id == row_id).values(
                    source_done_at=done, source_updated_at=updated,
                ))
    for version_id, code, kind, prefix in connection.execute(sa.select(versions)).all():
        if not prefix or not prefix.endswith("."):
            continue
        match = re.fullmatch(r"(.*?)(\d+)\.(\d+)\.(\d+)", code.strip())
        if match is None or not match[1].endswith(".") or match[1].rstrip("-_ ") != prefix:
            continue
        minor, patch = int(match[3]), int(match[4])
        historical_kind = (
            "temp_emergency" if patch else {88: "closed_backlog", 99: "maintenance"}.get(
                minor, "monthly",
            )
        )
        if kind == historical_kind:
            connection.execute(versions.update().where(versions.c.id == version_id).values(
                version_kind="other", product_prefix=None,
            ))


def downgrade() -> None:
    if os.getenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        conn = op.get_bind()
        mirror = sa.table(_TABLE, *(sa.column(name) for name, _ in _COLUMNS))
        events = sa.table("requirement_stage_events", sa.column("event_type"))
        if (
            conn.execute(sa.select(sa.literal(1)).select_from(mirror).where(
                sa.or_(*(column.is_not(None) for column in mirror.c))
            ).limit(1)).first()
            or conn.execute(sa.select(sa.literal(1)).select_from(events).where(
                events.c.event_type.in_(("baseline_import", "evidence_backfill", "correction"))
            ).limit(1)).first()
        ):
            raise RuntimeError(
                "降级涉及已记录的神兵证据。请备份并显式设置 DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE=1。"
            )
    with op.batch_alter_table(_TABLE) as batch:
        for name, _ in reversed(_COLUMNS):
            batch.drop_column(name)
