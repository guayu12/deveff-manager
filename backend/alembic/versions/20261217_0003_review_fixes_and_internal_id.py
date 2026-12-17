"""Preserve source event evidence and add the internal issue ID.

Revision ID: 20261217_0003
Revises: 20261217_0002
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261217_0003"
down_revision: str | Sequence[str] | None = "20261217_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("shenbing_mirror_items") as batch:
        batch.add_column(sa.Column("source_internal_id", sa.String(64), nullable=True))
        batch.create_index(
            batch.f("ix_shenbing_mirror_items_source_internal_id"), ["source_internal_id"]
        )
    with op.batch_alter_table("requirements") as batch:
        batch.drop_index(batch.f("ix_requirements_local_code"))
        batch.create_index(batch.f("ix_requirements_local_code"), ["local_code"], unique=True)
    with op.batch_alter_table("requirement_stage_events") as batch:
        batch.add_column(sa.Column("source_occurred_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE sync_runs SET status = 'empty' WHERE status = 'needs_rescue'")


def downgrade() -> None:
    if os.getenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        connection = op.get_bind()
        for statement in (
            "SELECT 1 FROM shenbing_mirror_items LIMIT 1",
            "SELECT 1 FROM sync_merge_candidates LIMIT 1",
            "SELECT 1 FROM requirements WHERE source_kind = 'local_only' "
            "OR local_code IS NOT NULL LIMIT 1",
            "SELECT 1 FROM requirement_stage_events WHERE source_occurred_at IS NOT NULL LIMIT 1",
        ):
            if connection.execute(sa.text(statement)).first() is not None:
                raise RuntimeError(
                    "降级会丢失镜像标识或动态证据。请先备份，再显式设置 "
                    "DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE=1。"
                )
    with op.batch_alter_table("requirement_stage_events") as batch:
        batch.drop_column("source_occurred_at")
    with op.batch_alter_table("requirements") as batch:
        batch.drop_index(batch.f("ix_requirements_local_code"))
        batch.create_index(batch.f("ix_requirements_local_code"), ["local_code"], unique=False)
    with op.batch_alter_table("shenbing_mirror_items") as batch:
        batch.drop_index(batch.f("ix_shenbing_mirror_items_source_internal_id"))
        batch.drop_column("source_internal_id")
    op.execute("UPDATE sync_runs SET status = 'needs_rescue' WHERE status = 'empty'")
