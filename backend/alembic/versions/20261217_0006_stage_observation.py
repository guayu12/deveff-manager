"""Identify linked baseline observations and the provenance of release evidence."""

import os

import sqlalchemy as sa

from alembic import op

revision = "20261217_0006"
down_revision = "20261217_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("shenbing_mirror_items", sa.Column("stage_observation", sa.String(32)))
    op.add_column("requirement_stage_events", sa.Column("source_observation", sa.String(32)))
    op.add_column("requirement_stage_events", sa.Column("source_evidence", sa.String(24)))

    # Before this revision, a pure link wrote a same-stage baseline event. Reuse
    # its identity for a matching current mirror without rewriting that event.
    mirror = sa.table("shenbing_mirror_items", *(sa.column(key) for key in (
        "id", "stage_observation", "raw_stage", "mapped_stage", "is_completed_or_archived",
    )))
    req = sa.table("requirements", sa.column("id"), sa.column("shenbing_mirror_id"))
    event = sa.table("requirement_stage_events", *(sa.column(key) for key in (
        "id", "requirement_id", "event_type", "from_stage", "to_stage", "raw_stage",
    )))
    paired = (
        sa.select(mirror.c.id, sa.func.max(event.c.id))
        .select_from(mirror.join(req, req.c.shenbing_mirror_id == mirror.c.id)
                     .join(event, event.c.requirement_id == req.c.id))
        .where(
            event.c.event_type == "baseline_import",
            event.c.from_stage == event.c.to_stage,
            event.c.raw_stage == mirror.c.raw_stage,
            sa.or_(mirror.c.mapped_stage == "prd_release", mirror.c.is_completed_or_archived),
        )
        .group_by(mirror.c.id)
    )
    conn = op.get_bind()
    for mirror_id, event_id in conn.execute(paired).all():
        conn.execute(mirror.update().where(mirror.c.id == mirror_id).values(
            stage_observation=f"legacy-{event_id}",
        ))


def downgrade() -> None:
    if os.getenv("DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        events = sa.table(
            "requirement_stage_events",
            sa.column("source_observation"), sa.column("source_evidence"),
        )
        recorded = op.get_bind().execute(
            sa.select(sa.literal(1)).select_from(events).where(
                events.c.source_observation.is_not(None) | events.c.source_evidence.is_not(None),
            ).limit(1)
        ).first()
        if recorded:
            raise RuntimeError(
                "降级会丢失关联观测和来源证据。请先备份并设置 "
                "DEVEFF_ALLOW_DESTRUCTIVE_DOWNGRADE=1。"
            )
    with op.batch_alter_table("requirement_stage_events") as batch:
        batch.drop_column("source_evidence")
        batch.drop_column("source_observation")
    with op.batch_alter_table("shenbing_mirror_items") as batch:
        batch.drop_column("stage_observation")
