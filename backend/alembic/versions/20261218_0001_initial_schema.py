"""Initial schema for the six-stage DevEff Manager workbench."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20261218_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "devex_pulse_responses",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("quarter", sa.String(length=16), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("submitted_date", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devex_pulse_responses")),
    )
    op.create_index(
        op.f("ix_devex_pulse_responses_dimension"),
        "devex_pulse_responses",
        ["dimension"],
        unique=False,
    )
    op.create_index(
        op.f("ix_devex_pulse_responses_quarter"), "devex_pulse_responses", ["quarter"], unique=False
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_runs")),
    )
    op.create_index(op.f("ix_sync_runs_batch_id"), "sync_runs", ["batch_id"], unique=False)
    op.create_index(op.f("ix_sync_runs_mode"), "sync_runs", ["mode"], unique=False)
    op.create_index(op.f("ix_sync_runs_payload_hash"), "sync_runs", ["payload_hash"], unique=False)
    op.create_index(op.f("ix_sync_runs_started_at"), "sync_runs", ["started_at"], unique=False)
    op.create_index(op.f("ix_sync_runs_status"), "sync_runs", ["status"], unique=False)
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users_identity_map")),
    )
    op.create_index(
        op.f("ix_users_identity_map_employee_id"),
        "users_identity_map",
        ["employee_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_users_identity_map_name"), "users_identity_map", ["name"], unique=False
    )
    op.create_index(
        op.f("ix_users_identity_map_shenbing_account"),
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
        sa.Column("version_kind", sa.String(length=32), server_default="monthly", nullable=False),
        sa.Column("product_prefix", sa.String(length=64), nullable=True),
        sa.Column("planned_freeze_date", sa.Date(), nullable=True),
        sa.Column("planned_release_date", sa.Date(), nullable=True),
        sa.Column("actual_release_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_versions")),
    )
    op.create_index(op.f("ix_versions_code"), "versions", ["code"], unique=True)
    op.create_index(
        op.f("ix_versions_product_prefix"), "versions", ["product_prefix"], unique=False
    )
    op.create_index(op.f("ix_versions_status"), "versions", ["status"], unique=False)
    op.create_index(op.f("ix_versions_version_kind"), "versions", ["version_kind"], unique=False)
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
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_ai_reports_version_id_versions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_reports")),
    )
    op.create_index(op.f("ix_ai_reports_created_at"), "ai_reports", ["created_at"], unique=False)
    op.create_index(op.f("ix_ai_reports_report_type"), "ai_reports", ["report_type"], unique=False)
    op.create_index(op.f("ix_ai_reports_version_id"), "ai_reports", ["version_id"], unique=False)
    op.create_table(
        "deployments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("environment", sa.String(length=32), nullable=False),
        sa.Column("is_unplanned_rework", sa.Boolean(), nullable=False),
        sa.Column("deployed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_deployments_version_id_versions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deployments")),
    )
    op.create_index(
        op.f("ix_deployments_deployed_at"), "deployments", ["deployed_at"], unique=False
    )
    op.create_index(op.f("ix_deployments_version_id"), "deployments", ["version_id"], unique=False)
    op.create_table(
        "shenbing_mirror_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=64), nullable=True),
        sa.Column("source_internal_id", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("version_code", sa.String(length=64), nullable=True),
        sa.Column("version_name", sa.String(length=128), nullable=True),
        sa.Column("version_status", sa.String(length=32), nullable=True),
        sa.Column("raw_stage", sa.String(length=128), nullable=False),
        sa.Column("mapped_stage", sa.String(length=32), nullable=True),
        sa.Column("owner_account", sa.String(length=100), nullable=True),
        sa.Column("owner_name", sa.String(length=100), nullable=True),
        sa.Column("code_reviewer_account", sa.String(length=100), nullable=True),
        sa.Column("code_reviewer_name", sa.String(length=100), nullable=True),
        sa.Column("cross_tester_account", sa.String(length=100), nullable=True),
        sa.Column("cross_tester_name", sa.String(length=100), nullable=True),
        sa.Column("priority", sa.String(length=64), nullable=True),
        sa.Column("estimation", sa.String(length=64), nullable=True),
        sa.Column("planned_start_date", sa.Date(), nullable=True),
        sa.Column("planned_test_date", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("is_completed_or_archived", sa.Boolean(), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=True),
        sa.Column("raw_json", sa.JSON(), nullable=True),
        sa.Column("raw_activity_json", sa.JSON(), nullable=True),
        sa.Column("activity_synced_stage", sa.String(length=128), nullable=True),
        sa.Column("activity_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activity_sync_error", sa.Text(), nullable=True),
        sa.Column("source_done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_source", sa.String(length=32), nullable=True),
        sa.Column("developer_count", sa.Integer(), nullable=True),
        sa.Column("activity_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("activity_checked_stage", sa.String(length=128), nullable=True),
        sa.Column("stage_observation", sa.String(length=32), nullable=True),
        sa.Column("sync_state", sa.String(length=32), nullable=False),
        sa.Column("is_ignored", sa.Boolean(), nullable=False),
        sa.Column("last_sync_run_id", sa.Integer(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["last_sync_run_id"],
            ["sync_runs.id"],
            name=op.f("fk_shenbing_mirror_items_last_sync_run_id_sync_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shenbing_mirror_items")),
    )
    op.create_index(
        op.f("ix_shenbing_mirror_items_external_id"),
        "shenbing_mirror_items",
        ["external_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_shenbing_mirror_items_project_id"),
        "shenbing_mirror_items",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_shenbing_mirror_items_source_internal_id"),
        "shenbing_mirror_items",
        ["source_internal_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_shenbing_mirror_items_sync_state"),
        "shenbing_mirror_items",
        ["sync_state"],
        unique=False,
    )
    op.create_table(
        "shenbing_raw_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_run_id", sa.Integer(), nullable=False),
        sa.Column("capture_method", sa.String(length=32), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["sync_run_id"],
            ["sync_runs.id"],
            name=op.f("fk_shenbing_raw_snapshots_sync_run_id_sync_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shenbing_raw_snapshots")),
    )
    op.create_index(
        op.f("ix_shenbing_raw_snapshots_sync_run_id"),
        "shenbing_raw_snapshots",
        ["sync_run_id"],
        unique=False,
    )
    op.create_table(
        "requirements",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column(
            "source_kind", sa.String(length=32), server_default="linked_shenbing", nullable=False
        ),
        sa.Column("shenbing_mirror_id", sa.Integer(), nullable=True),
        sa.Column("local_code", sa.String(length=64), nullable=True),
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
        sa.Column("initial_planned_start_date", sa.Date(), nullable=True),
        sa.Column("initial_planned_test_date", sa.Date(), nullable=True),
        sa.Column("actual_release_date", sa.Date(), nullable=True),
        sa.Column("local_schedule_override", sa.Boolean(), nullable=False),
        sa.Column("difficulty", sa.String(length=8), nullable=True),
        sa.Column("difficulty_weight", sa.Float(), nullable=True),
        sa.Column("xl_split_warning", sa.Boolean(), nullable=False),
        sa.Column("is_blocked", sa.Boolean(), nullable=False),
        sa.Column("blocker_reason", sa.Text(), nullable=True),
        sa.Column("blocker_next_action", sa.String(length=255), nullable=True),
        sa.Column("blocker_next_check_date", sa.Date(), nullable=True),
        sa.Column("rework_tags_json", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("reopen_count", sa.Integer(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["code_reviewer_id"],
            ["users_identity_map.id"],
            name=op.f("fk_requirements_code_reviewer_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cross_tester_id"],
            ["users_identity_map.id"],
            name=op.f("fk_requirements_cross_tester_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users_identity_map.id"],
            name=op.f("fk_requirements_owner_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shenbing_mirror_id"],
            ["shenbing_mirror_items.id"],
            name="fk_requirements_shenbing_mirror_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_requirements_version_id_versions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirements")),
    )
    op.create_index(
        op.f("ix_requirements_code_reviewer_id"), "requirements", ["code_reviewer_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_cross_tester_id"), "requirements", ["cross_tester_id"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_current_stage"), "requirements", ["current_stage"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_external_id"), "requirements", ["external_id"], unique=True
    )
    op.create_index(
        op.f("ix_requirements_is_archived"), "requirements", ["is_archived"], unique=False
    )
    op.create_index(op.f("ix_requirements_local_code"), "requirements", ["local_code"], unique=True)
    op.create_index(op.f("ix_requirements_owner_id"), "requirements", ["owner_id"], unique=False)
    op.create_index(
        op.f("ix_requirements_shenbing_mirror_id"),
        "requirements",
        ["shenbing_mirror_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_requirements_source_kind"), "requirements", ["source_kind"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_stage_entered_at"), "requirements", ["stage_entered_at"], unique=False
    )
    op.create_index(
        op.f("ix_requirements_version_id"), "requirements", ["version_id"], unique=False
    )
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
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_collaboration_credits_requirement_id_requirements"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users_identity_map.id"],
            name=op.f("fk_collaboration_credits_user_id_users_identity_map"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_collaboration_credits")),
    )
    op.create_index(
        op.f("ix_collaboration_credits_credit_type"),
        "collaboration_credits",
        ["credit_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_collaboration_credits_recorded_at"),
        "collaboration_credits",
        ["recorded_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_collaboration_credits_source_ref_id"),
        "collaboration_credits",
        ["source_ref_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_collaboration_credits_user_id"), "collaboration_credits", ["user_id"], unique=False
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
        sa.ForeignKeyConstraint(
            ["assignee_id"],
            ["users_identity_map.id"],
            name=op.f("fk_defects_assignee_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_id"],
            ["users_identity_map.id"],
            name=op.f("fk_defects_reporter_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_defects_requirement_id_requirements"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_defects_version_id_versions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_defects")),
    )
    op.create_index(op.f("ix_defects_created_at"), "defects", ["created_at"], unique=False)
    op.create_index(op.f("ix_defects_requirement_id"), "defects", ["requirement_id"], unique=False)
    op.create_index(op.f("ix_defects_stage_found"), "defects", ["stage_found"], unique=False)
    op.create_index(op.f("ix_defects_status"), "defects", ["status"], unique=False)
    op.create_index(op.f("ix_defects_version_id"), "defects", ["version_id"], unique=False)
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
        sa.Column("source_occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_observation", sa.String(length=32), nullable=True),
        sa.Column("source_evidence", sa.String(length=24), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users_identity_map.id"],
            name=op.f("fk_requirement_stage_events_actor_id_users_identity_map"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_requirement_stage_events_requirement_id_requirements"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_requirement_stage_events")),
    )
    op.create_index(
        op.f("ix_requirement_stage_events_event_type"),
        "requirement_stage_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_requirement_stage_events_occurred_at"),
        "requirement_stage_events",
        ["occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_requirement_stage_events_requirement_id"),
        "requirement_stage_events",
        ["requirement_id"],
        unique=False,
    )
    op.create_table(
        "sync_merge_candidates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mirror_item_id", sa.Integer(), nullable=False),
        sa.Column("requirement_id", sa.Integer(), nullable=True),
        sa.Column("candidate_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("diff_json", sa.JSON(), nullable=False),
        sa.Column("mirror_signature", sa.String(length=64), nullable=False),
        sa.Column("suppressed_signature", sa.String(length=64), nullable=True),
        sa.Column("resolved_note", sa.Text(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["mirror_item_id"],
            ["shenbing_mirror_items.id"],
            name=op.f("fk_sync_merge_candidates_mirror_item_id_shenbing_mirror_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_sync_merge_candidates_requirement_id_requirements"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_merge_candidates")),
        sa.UniqueConstraint("mirror_item_id", "candidate_type", name="uq_merge_mirror_type"),
    )
    op.create_index(
        op.f("ix_sync_merge_candidates_candidate_type"),
        "sync_merge_candidates",
        ["candidate_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sync_merge_candidates_mirror_item_id"),
        "sync_merge_candidates",
        ["mirror_item_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sync_merge_candidates_requirement_id"),
        "sync_merge_candidates",
        ["requirement_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sync_merge_candidates_status"), "sync_merge_candidates", ["status"], unique=False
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
        sa.ForeignKeyConstraint(
            ["assignee_id"],
            ["users_identity_map.id"],
            name=op.f("fk_uat_support_items_assignee_id_users_identity_map"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["requirements.id"],
            name=op.f("fk_uat_support_items_requirement_id_requirements"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["versions.id"],
            name=op.f("fk_uat_support_items_version_id_versions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_uat_support_items")),
    )
    op.create_index(
        op.f("ix_uat_support_items_assignee_id"), "uat_support_items", ["assignee_id"], unique=False
    )
    op.create_index(
        op.f("ix_uat_support_items_category"), "uat_support_items", ["category"], unique=False
    )
    op.create_index(
        op.f("ix_uat_support_items_created_at"), "uat_support_items", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_uat_support_items_requirement_id"),
        "uat_support_items",
        ["requirement_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_uat_support_items_status"), "uat_support_items", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_uat_support_items_version_id"), "uat_support_items", ["version_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("uat_support_items")
    op.drop_table("sync_merge_candidates")
    op.drop_table("requirement_stage_events")
    op.drop_table("defects")
    op.drop_table("collaboration_credits")
    op.drop_table("requirements")
    op.drop_table("shenbing_raw_snapshots")
    op.drop_table("shenbing_mirror_items")
    op.drop_table("deployments")
    op.drop_table("ai_reports")
    op.drop_table("versions")
    op.drop_table("users_identity_map")
    op.drop_table("sync_runs")
    op.drop_table("devex_pulse_responses")
