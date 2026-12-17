"""Classify versions and track verified source activity.

Revision ID: 20261217_0004
Revises: 20261217_0003
"""

from __future__ import annotations

import os
import re

import sqlalchemy as sa

from alembic import op

revision = "20261217_0004"
down_revision = "20261217_0003"
branch_labels = None
depends_on = None

_versions = sa.table(
    "versions",
    sa.column("id", sa.Integer),
    sa.column("code", sa.String),
    sa.column("version_kind", sa.String),
    sa.column("product_prefix", sa.String),
)
_mirror = sa.table(
    "shenbing_mirror_items",
    sa.column("activity_synced_stage", sa.String),
    sa.column("activity_synced_at", sa.DateTime(timezone=True)),
    sa.column("activity_sync_error", sa.Text),
)


# Frozen migration behavior, including the original numeric-suffix boundary.
_VERSION_SUFFIX = re.compile(r"(?P<prefix>.*?)(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)")


def _classify_0004(code: str | None) -> tuple[str, str | None]:
    match = _VERSION_SUFFIX.fullmatch((code or "").strip())
    if match is None:
        return "other", None
    prefix = match["prefix"].rstrip("-_ ") or None
    minor, patch = int(match["minor"]), int(match["patch"])
    if patch > 0:
        return "temp_emergency", prefix
    if minor == 88:
        return "closed_backlog", prefix
    if minor == 99:
        return "maintenance", prefix
    return "monthly", prefix

def upgrade() -> None:
    with op.batch_alter_table("versions") as batch:
        batch.add_column(
            sa.Column("version_kind", sa.String(32), nullable=False, server_default="monthly")
        )
        batch.add_column(sa.Column("product_prefix", sa.String(64), nullable=True))
        batch.create_index(batch.f("ix_versions_version_kind"), ["version_kind"])
        batch.create_index(batch.f("ix_versions_product_prefix"), ["product_prefix"])
    with op.batch_alter_table("shenbing_mirror_items") as batch:
        batch.add_column(sa.Column("activity_synced_stage", sa.String(128), nullable=True))
        batch.add_column(sa.Column("activity_synced_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("activity_sync_error", sa.Text, nullable=True))

    connection = op.get_bind()
    for version_id, code in connection.execute(sa.select(_versions.c.id, _versions.c.code)).all():
        kind, prefix = _classify_0004(code)
        connection.execute(
            _versions.update().where(_versions.c.id == version_id)
            .values(version_kind=kind, product_prefix=prefix)
        )


def downgrade() -> None:
    if os.getenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        connection = op.get_bind()
        has_activity = connection.execute(
            sa.select(sa.literal(1)).select_from(_mirror).where(sa.or_(
                _mirror.c.activity_synced_at.is_not(None),
                _mirror.c.activity_synced_stage.is_not(None),
                _mirror.c.activity_sync_error.is_not(None),
            )).limit(1)
        ).first() is not None
        has_custom_kind = any(
            kind != _classify_0004(code)[0]
            for code, kind in connection.execute(sa.select(
                _versions.c.code, _versions.c.version_kind,
            ))
        )
        if has_activity or has_custom_kind:
            raise RuntimeError(
                "降级会丢失动态水位或自定义版本分类。请先备份，再显式设置 "
                "DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE=1。"
            )
    with op.batch_alter_table("shenbing_mirror_items") as batch:
        batch.drop_column("activity_sync_error")
        batch.drop_column("activity_synced_at")
        batch.drop_column("activity_synced_stage")
    with op.batch_alter_table("versions") as batch:
        batch.drop_index(batch.f("ix_versions_product_prefix"))
        batch.drop_index(batch.f("ix_versions_version_kind"))
        batch.drop_column("product_prefix")
        batch.drop_column("version_kind")
