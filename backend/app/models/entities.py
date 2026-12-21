from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import REWORK_TAG_LABELS_ZH, ReworkTagCode, ReworkTagEntry
from app.core.time_utils import business_today, utcnow
from app.models.base import Base


class UserIdentity(Base):
    """Unified developer identity table (SortingHat style: Shenbing + employee ID + Git emails)."""

    __tablename__ = "users_identity_map"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="developer", nullable=False)
    shenbing_account: Mapped[str] = mapped_column(
        String(100), unique=True, index=True, nullable=False
    )
    git_emails: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    identity_confidence: Mapped[str] = mapped_column(String(24), default="verified", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Version(Base):
    """Release version table (business rule: <= 3 unreleased monthly versions)."""

    __tablename__ = "versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", index=True, nullable=False)
    version_kind: Mapped[str] = mapped_column(
        String(32), default="monthly", server_default="monthly", index=True
    )
    product_prefix: Mapped[str | None] = mapped_column(String(64), index=True)
    planned_freeze_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    requirements: Mapped[list[Requirement]] = relationship(
        back_populates="version", cascade="save-update, merge"
    )
    defects: Mapped[list[Defect]] = relationship(back_populates="version")
    deployments: Mapped[list[Deployment]] = relationship(back_populates="version")
    uat_support_items: Mapped[list[UatSupportItem]] = relationship(back_populates="version")


class ShenbingMirrorItem(Base):
    """Latest observed source fields, independent from the workbench."""

    __tablename__ = "shenbing_mirror_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), index=True)
    source_internal_id: Mapped[str | None] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(255))
    summary: Mapped[str] = mapped_column(Text, default="")
    version_code: Mapped[str | None] = mapped_column(String(64))
    version_name: Mapped[str | None] = mapped_column(String(128))
    version_status: Mapped[str | None] = mapped_column(String(32))
    raw_stage: Mapped[str] = mapped_column(String(128), default="")
    mapped_stage: Mapped[str | None] = mapped_column(String(32))
    owner_account: Mapped[str | None] = mapped_column(String(100))
    owner_name: Mapped[str | None] = mapped_column(String(100))
    code_reviewer_account: Mapped[str | None] = mapped_column(String(100))
    code_reviewer_name: Mapped[str | None] = mapped_column(String(100))
    cross_tester_account: Mapped[str | None] = mapped_column(String(100))
    cross_tester_name: Mapped[str | None] = mapped_column(String(100))
    priority: Mapped[str | None] = mapped_column(String(64))
    estimation: Mapped[str | None] = mapped_column(String(64))
    planned_start_date: Mapped[date | None] = mapped_column(Date)
    planned_test_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    is_completed_or_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    source_url: Mapped[str | None] = mapped_column(String(512))
    raw_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    raw_activity_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    activity_synced_stage: Mapped[str | None] = mapped_column(String(128))
    activity_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activity_sync_error: Mapped[str | None] = mapped_column(Text)
    source_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_source: Mapped[str | None] = mapped_column(String(32))
    developer_count: Mapped[int | None] = mapped_column(Integer)
    activity_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activity_checked_stage: Mapped[str | None] = mapped_column(String(128))
    stage_observation: Mapped[str | None] = mapped_column(String(32))
    sync_state: Mapped[str] = mapped_column(String(32), default="active", index=True)
    is_ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("sync_runs.id", ondelete="SET NULL")
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SyncMergeCandidate(Base):
    __tablename__ = "sync_merge_candidates"
    __table_args__ = (
        UniqueConstraint("mirror_item_id", "candidate_type", name="uq_merge_mirror_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mirror_item_id: Mapped[int] = mapped_column(
        ForeignKey("shenbing_mirror_items.id", ondelete="CASCADE"), index=True
    )
    requirement_id: Mapped[int | None] = mapped_column(
        ForeignKey("requirements.id", ondelete="SET NULL"), index=True
    )
    candidate_type: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    diff_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    mirror_signature: Mapped[str] = mapped_column(String(64))
    suppressed_signature: Mapped[str | None] = mapped_column(String(64))
    resolved_note: Mapped[str] = mapped_column(Text, default="")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    mirror: Mapped[ShenbingMirrorItem] = relationship()
    requirement: Mapped[Requirement | None] = relationship()


class Requirement(Base):
    """Core requirement synced from Shenbing and enriched locally with difficulty & schedule."""

    __tablename__ = "requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    source_kind: Mapped[str] = mapped_column(
        String(32), default="linked_shenbing", server_default="linked_shenbing", index=True
    )
    shenbing_mirror_id: Mapped[int | None] = mapped_column(
        ForeignKey("shenbing_mirror_items.id", ondelete="SET NULL",
                   name="fk_requirements_shenbing_mirror_id"), unique=True, index=True
    )
    local_code: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("versions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    current_stage: Mapped[str] = mapped_column(
        String(32), default="new", index=True, nullable=False
    )
    stage_entered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    owner_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users_identity_map.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    code_reviewer_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users_identity_map.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    cross_tester_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users_identity_map.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    planned_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    planned_test_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Day-1 immutable plan baseline (first planned dates recorded, never overwritten)
    initial_planned_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    initial_planned_test_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    local_schedule_override: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Difficulty is nullable (None = unassessed; never fabricate 'S')
    difficulty: Mapped[str | None] = mapped_column(String(8), nullable=True, default=None)
    difficulty_weight: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    xl_split_warning: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # External blocker tracking (pauses stall alert noise until next check date)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    blocker_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocker_next_action: Mapped[str | None] = mapped_column(String(255), nullable=True)
    blocker_next_check_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    rework_tags_json: Mapped[list[ReworkTagEntry]] = mapped_column(
        JSON, default=list, server_default="[]", nullable=False,
    )
    reopen_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    @property
    def version_planned_release_date(self) -> date | None:
        return self.version.planned_release_date if self.version else None

    @property
    def rework_tag_counts(self) -> dict[ReworkTagCode, int]:
        counts = dict.fromkeys(REWORK_TAG_LABELS_ZH, 0)
        for record in self.rework_tags_json or []:
            counts[record["tag"]] += 1
        return counts

    shenbing_mirror: Mapped[ShenbingMirrorItem | None] = relationship()
    version: Mapped[Version | None] = relationship(back_populates="requirements")
    owner: Mapped[UserIdentity | None] = relationship(foreign_keys=[owner_id])
    code_reviewer: Mapped[UserIdentity | None] = relationship(foreign_keys=[code_reviewer_id])
    cross_tester: Mapped[UserIdentity | None] = relationship(foreign_keys=[cross_tester_id])
    uat_support_items: Mapped[list[UatSupportItem]] = relationship(
        back_populates="requirement",
        order_by="UatSupportItem.created_at.desc()",
    )
    # Strictly append-only: NEVER cascade deletes to stage_events!
    stage_events: Mapped[list[RequirementStageEvent]] = relationship(
        back_populates="requirement",
        cascade="save-update, merge",
        order_by="RequirementStageEvent.occurred_at.asc(), RequirementStageEvent.id.asc()",
    )
    defects: Mapped[list[Defect]] = relationship(
        back_populates="requirement",
        cascade="save-update, merge",
        order_by="Defect.created_at.desc()",
    )


class RequirementStageEvent(Base):
    """Strictly append-only stage transition fact table (NEVER update or delete historical rows)."""

    __tablename__ = "requirement_stage_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    requirement_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("requirements.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    from_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_stage: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="mcp_diff", nullable=False)
    data_confidence: Mapped[str] = mapped_column(
        String(24), default="observed_diff", nullable=False
    )
    actor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users_identity_map.id", ondelete="RESTRICT"), nullable=True
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    source_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_observation: Mapped[str | None] = mapped_column(String(32))
    source_evidence: Mapped[str | None] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    requirement: Mapped[Requirement] = relationship(back_populates="stage_events")
    actor: Mapped[UserIdentity | None] = relationship(foreign_keys=[actor_id])


@event.listens_for(RequirementStageEvent, "before_update")
def _forbid_stage_event_update(_mapper: Any, _connection: Any, _target: Any) -> None:
    raise RuntimeError(
        "requirement_stage_events is strictly append-only; updating historical rows is forbidden."
    )


@event.listens_for(RequirementStageEvent, "before_delete")
def _forbid_stage_event_delete(_mapper: Any, _connection: Any, _target: Any) -> None:
    raise RuntimeError(
        "requirement_stage_events is strictly append-only; deleting historical rows is forbidden."
    )


class Defect(Base):
    """Defects observed during validation and after release."""

    __tablename__ = "defects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    requirement_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("requirements.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("versions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    stage_found: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="P2", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reporter_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users_identity_map.id", ondelete="SET NULL"), nullable=True
    )
    assignee_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users_identity_map.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="open", index=True, nullable=False)
    is_hotfix: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requirement: Mapped[Requirement] = relationship(back_populates="defects")
    version: Mapped[Version | None] = relationship(back_populates="defects")
    reporter: Mapped[UserIdentity | None] = relationship(foreign_keys=[reporter_id])
    assignee: Mapped[UserIdentity | None] = relationship(foreign_keys=[assignee_id])


class Deployment(Base):
    """Release deployment ledger for Phase 2 DORA Deployment Rework Rate (R = U / D)."""

    __tablename__ = "deployments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("versions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    environment: Mapped[str] = mapped_column(String(32), default="prod", nullable=False)
    is_unplanned_rework: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deployed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    version: Mapped[Version] = relationship(back_populates="deployments")


class CollaborationCredit(Base):
    """Traceable non-coding contribution ledger (cross-test, code review, UAT support, defects)."""

    __tablename__ = "collaboration_credits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users_identity_map.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    requirement_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("requirements.id", ondelete="SET NULL"), nullable=True
    )
    credit_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    source_ref_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )


class SyncRun(Base):
    """Audit log for Shenbing sync runs, including historical records."""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mode: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # Retain historical audit fields from the retired ACP import route.
    batch_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    payload_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_fetched: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reopen_detected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unmapped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    snapshots: Mapped[list[ShenbingRawSnapshot]] = relationship(
        back_populates="sync_run", cascade="all, delete-orphan"
    )


class ShenbingRawSnapshot(Base):
    """Sanitized captured XHR JSON or accessibility snapshot for offline replay and tuning."""

    __tablename__ = "shenbing_raw_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sync_runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    capture_method: Mapped[str] = mapped_column(String(32), nullable=False)
    source_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    payload_json: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSON, nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    sync_run: Mapped[SyncRun] = relationship(back_populates="snapshots")


class DevExPulseResponse(Base):
    """Strictly anonymous quarterly DevEx pulse table (NO user/employee ID or exact timestamp)."""

    __tablename__ = "devex_pulse_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quarter: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    dimension: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_date: Mapped[date] = mapped_column(Date, default=business_today, nullable=False)


class UatSupportItem(Base):
    """Dedicated UAT test support work items (env prep, QA consult, triage, release prep)."""

    __tablename__ = "uat_support_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("versions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    requirement_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("requirements.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="qa_consult", index=True)
    status: Mapped[str] = mapped_column(String(32), default="open", index=True, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="P2", nullable=False)
    assignee_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users_identity_map.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    requester_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    estimated_hours: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    planned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    version: Mapped[Version | None] = relationship(back_populates="uat_support_items")
    requirement: Mapped[Requirement | None] = relationship(back_populates="uat_support_items")
    assignee: Mapped[UserIdentity | None] = relationship(foreign_keys=[assignee_id])


class AiReport(Base):
    """Persisted Daily / Weekly / Monthly summaries generated via deterministic templates + ACP."""

    __tablename__ = "ai_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("versions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    provider: Mapped[str] = mapped_column(String(32), default="opencode_acp", nullable=False)
    acp_session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    context_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    content_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )

    version: Mapped[Version | None] = relationship()
