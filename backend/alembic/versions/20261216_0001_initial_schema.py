"""Clean squashed initial schema for DevEff Manager Phase 1 MVP (12 portable tables, 8 stages).

Revision ID: 20261216_0001
Revises:
Create Date: 2026-12-16 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261216_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users_identity_map",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("employee_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("shenbing_account", sa.String(length=100), nullable=False),
        sa.Column("git_emails", sa.JSON(), nullable=False),
        sa.Column("identity_confidence", sa.String(length=24), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_users_identity_map_employee_id", "users_identity_map", ["employee_id"], unique=True
    )
    op.create_index("ix_users_identity_map_name", "users_identity_map", ["name"], unique=False)
    op.create_index(
        "ix_users_identity_map_shenbing_account",
        "users_identity_map",
        ["shenbing_account"],
        unique=True,
    )

    op.create_table(
        "versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("planned_freeze_date", sa.Date(), nullable=True),
        sa.Column("planned_release_date", sa.Date(), nullable=True),
        sa.Column("actual_release_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_versions_code", "versions", ["code"], unique=True)
    op.create_index("ix_versions_status", "versions", ["status"], unique=False)

    op.create_table(
        "requirements",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("current_stage", sa.String(length=32), nullable=False),
        sa.Column("stage_entered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("code_reviewer_id", sa.Integer(), nullable=True),
        sa.Column("cross_tester_id", sa.Integer(), nullable=True),
        sa.Column("planned_start_date", sa.Date(), nullable=True),
        sa.Column("planned_test_date", sa.Date(), nullable=True),
        sa.Column("planned_release_date", sa.Date(), nullable=True),
        sa.Column("initial_planned_start_date", sa.Date(), nullable=True),
        sa.Column("initial_planned_test_date", sa.Date(), nullable=True),
        sa.Column("initial_planned_release_date", sa.Date(), nullable=True),
        sa.Column("actual_release_date", sa.Date(), nullable=True),
        sa.Column("local_schedule_override", sa.Boolean(), nullable=False),
        sa.Column("difficulty", sa.String(length=8), nullable=True),
        sa.Column("difficulty_weight", sa.Float(), nullable=True),
        sa.Column("xl_split_warning", sa.Boolean(), nullable=False),
        sa.Column("is_blocked", sa.Boolean(), nullable=False),
        sa.Column("blocker_reason", sa.Text(), nullable=True),
        sa.Column("blocker_next_action", sa.String(length=255), nullable=True),
        sa.Column("blocker_next_check_date", sa.Date(), nullable=True),
        sa.Column("needs_regression", sa.Boolean(), nullable=False),
        sa.Column("regression_done", sa.Boolean(), nullable=False),
        sa.Column("reopen_count", sa.Integer(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users_identity_map.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["code_reviewer_id"], ["users_identity_map.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["cross_tester_id"], ["users_identity_map.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_requirements_external_id", "requirements", ["external_id"], unique=True)
    op.create_index("ix_requirements_version_id", "requirements", ["version_id"], unique=False)
    op.create_index(
        "ix_requirements_current_stage", "requirements", ["current_stage"], unique=False
    )
    op.create_index(
        "ix_requirements_stage_entered_at", "requirements", ["stage_entered_at"], unique=False
    )
    op.create_index("ix_requirements_owner_id", "requirements", ["owner_id"], unique=False)
    op.create_index(
        "ix_requirements_code_reviewer_id", "requirements", ["code_reviewer_id"], unique=False
    )
    op.create_index(
        "ix_requirements_cross_tester_id", "requirements", ["cross_tester_id"], unique=False
    )
    op.create_index("ix_requirements_is_archived", "requirements", ["is_archived"], unique=False)

    op.create_table(
        "requirement_stage_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("requirement_id", sa.Integer(), nullable=False),
        sa.Column("from_stage", sa.String(length=32), nullable=True),
        sa.Column("to_stage", sa.String(length=32), nullable=False),
        sa.Column("raw_stage", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("data_confidence", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["requirement_id"], ["requirements.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users_identity_map.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_requirement_stage_events_requirement_id",
        "requirement_stage_events",
        ["requirement_id"],
        unique=False,
    )
    op.create_index(
        "ix_requirement_stage_events_event_type",
        "requirement_stage_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        "ix_requirement_stage_events_occurred_at",
        "requirement_stage_events",
        ["occurred_at"],
        unique=False,
    )

    op.create_table(
        "defects",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("requirement_id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("stage_found", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=True),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_hotfix", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["requirement_id"], ["requirements.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["version_id"], ["versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reporter_id"], ["users_identity_map.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assignee_id"], ["users_identity_map.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_defects_requirement_id", "defects", ["requirement_id"], unique=False)
    op.create_index("ix_defects_version_id", "defects", ["version_id"], unique=False)
    op.create_index("ix_defects_stage_found", "defects", ["stage_found"], unique=False)
    op.create_index("ix_defects_status", "defects", ["status"], unique=False)
    op.create_index("ix_defects_created_at", "defects", ["created_at"], unique=False)

    op.create_table(
        "deployments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("is_unplanned_rework", sa.Boolean(), nullable=False),
        sa.Column("deployed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["version_id"], ["versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_deployments_version_id", "deployments", ["version_id"], unique=False)
    op.create_index("ix_deployments_deployed_at", "deployments", ["deployed_at"], unique=False)

    op.create_table(
        "collaboration_credits",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("requirement_id", sa.Integer(), nullable=True),
        sa.Column("credit_type", sa.String(length=32), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_ref_id", sa.Integer(), nullable=True),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users_identity_map.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["requirement_id"], ["requirements.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_collaboration_credits_user_id", "collaboration_credits", ["user_id"], unique=False
    )
    op.create_index(
        "ix_collaboration_credits_credit_type",
        "collaboration_credits",
        ["credit_type"],
        unique=False,
    )
    op.create_index(
        "ix_collaboration_credits_source_ref_id",
        "collaboration_credits",
        ["source_ref_id"],
        unique=False,
    )
    op.create_index(
        "ix_collaboration_credits_recorded_at",
        "collaboration_credits",
        ["recorded_at"],
        unique=False,
    )

    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("batch_id", sa.String(length=64), nullable=True),
        sa.Column("payload_hash", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_fetched", sa.Integer(), nullable=False),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("updated_count", sa.Integer(), nullable=False),
        sa.Column("reopen_detected_count", sa.Integer(), nullable=False),
        sa.Column("unmapped_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_runs_mode", "sync_runs", ["mode"], unique=False)
    op.create_index("ix_sync_runs_status", "sync_runs", ["status"], unique=False)
    op.create_index("ix_sync_runs_batch_id", "sync_runs", ["batch_id"], unique=False)
    op.create_index("ix_sync_runs_payload_hash", "sync_runs", ["payload_hash"], unique=False)
    op.create_index("ix_sync_runs_started_at", "sync_runs", ["started_at"], unique=False)

    op.create_table(
        "shenbing_raw_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_run_id", sa.Integer(), nullable=False),
        sa.Column("capture_method", sa.String(length=32), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["sync_run_id"], ["sync_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_shenbing_raw_snapshots_sync_run_id",
        "shenbing_raw_snapshots",
        ["sync_run_id"],
        unique=False,
    )

    op.create_table(
        "devex_pulse_responses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("quarter", sa.String(length=16), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("submitted_date", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_devex_pulse_responses_quarter", "devex_pulse_responses", ["quarter"], unique=False
    )
    op.create_index(
        "ix_devex_pulse_responses_dimension", "devex_pulse_responses", ["dimension"], unique=False
    )

    op.create_table(
        "uat_support_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("requirement_id", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("requester_name", sa.String(length=100), nullable=False),
        sa.Column("estimated_hours", sa.Float(), nullable=False),
        sa.Column("planned_date", sa.Date(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["version_id"], ["versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requirement_id"], ["requirements.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assignee_id"], ["users_identity_map.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_uat_support_items_version_id", "uat_support_items", ["version_id"], unique=False
    )
    op.create_index(
        "ix_uat_support_items_requirement_id",
        "uat_support_items",
        ["requirement_id"],
        unique=False,
    )
    op.create_index(
        "ix_uat_support_items_category", "uat_support_items", ["category"], unique=False
    )
    op.create_index("ix_uat_support_items_status", "uat_support_items", ["status"], unique=False)
    op.create_index(
        "ix_uat_support_items_assignee_id", "uat_support_items", ["assignee_id"], unique=False
    )
    op.create_index(
        "ix_uat_support_items_created_at", "uat_support_items", ["created_at"], unique=False
    )

    op.create_table(
        "ai_reports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("report_type", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("acp_session_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("context_snapshot_json", sa.JSON(), nullable=True),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["version_id"], ["versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_reports_report_type", "ai_reports", ["report_type"], unique=False)
    op.create_index("ix_ai_reports_version_id", "ai_reports", ["version_id"], unique=False)
    op.create_index("ix_ai_reports_created_at", "ai_reports", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_table("ai_reports")
    op.drop_table("uat_support_items")
    op.drop_table("devex_pulse_responses")
    op.drop_table("shenbing_raw_snapshots")
    op.drop_table("sync_runs")
    op.drop_table("collaboration_credits")
    op.drop_table("deployments")
    op.drop_table("defects")
    op.drop_table("requirement_stage_events")
    op.drop_table("requirements")
    op.drop_table("versions")
    op.drop_table("users_identity_map")
