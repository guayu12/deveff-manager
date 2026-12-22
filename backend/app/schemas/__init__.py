from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.core.constants import (
    AcpMode,
    AiReportType,
    DefectSeverity,
    DefectStageFound,
    DefectStatus,
    DifficultyTier,
    ReportStatus,
    ReworkTagCode,
    StageName,
    SyncStatus,
    TriggerableSyncMode,
    UatSupportCategory,
    UatSupportStatus,
    VersionStatus,
)
from app.core.time_utils import ensure_utc
from app.core.version_utils import VersionKind
from app.services.stage_diff_service import validate_plan_dates

UtcDateTime = Annotated[datetime, AfterValidator(ensure_utc)]


class HealthResponse(BaseModel):
    status: str
    database_dialect: str
    sqlite_journal_mode: str | None = None
    sqlite_foreign_keys: int | None = None
    viewer_role: str
    unreleased_version_count: int
    requirement_count: int
    open_uat_support_count: int = 0
    acp_mode: str = "mock_acp"
    allow_mock_write: bool = False
    platform: dict[str, Any] = Field(default_factory=dict)


class DeveloperBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    employee_id: str
    name: str
    role: str
    shenbing_account: str
    identity_confidence: str = "verified"


class VersionBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    status: VersionStatus
    updated_at: UtcDateTime
    version_kind: VersionKind
    product_prefix: str | None
    planned_freeze_date: date | None = None
    planned_release_date: date | None = None
    actual_release_date: date | None = None


class VersionHealthSummary(BaseModel):
    id: int
    code: str
    name: str
    status: VersionStatus
    updated_at: UtcDateTime
    version_kind: VersionKind
    product_prefix: str | None
    planned_freeze_date: date | None = None
    planned_release_date: date | None = None
    total_requirements: int
    in_flight_requirements: int
    uat_passed_count: int = 0
    stage_counts: dict[str, int]
    completion_pct: float  # Explicitly labeled "阶段进展估算" in UI
    participating_developers: int
    open_defects: int
    p0_p1_open_defects: int = 0
    defects_per_developer: float
    defect_redline_triggered: bool
    defect_redline_reason: str | None = None
    reopen_total: int
    repeat_reopen_count: int = 0
    stalled_count: int
    blocked_count: int = 0
    xl_warning_count: int
    open_uat_support_count: int = 0
    deployments_total: int
    unplanned_rework_deployments: int
    dora_rework_rate: float | None = None


class WorkbenchSummaryResponse(BaseModel):
    unreleased_versions: list[VersionHealthSummary]
    released_versions: list[VersionBrief]
    parallel_version_count: int
    parallel_version_limit: int
    parallel_version_limit_exceeded: bool
    active_unreleased_monthly_versions: int
    monthly_versions_count: int
    temp_emergency_versions_count: int
    maintenance_versions_count: int
    closed_backlog_versions_count: int
    overall_requirements_active: int
    overall_reopen_total: int
    overall_stalled_count: int
    overall_blocked_count: int = 0
    overall_open_defects: int
    overall_open_p0_p1_defects: int = 0
    overall_open_uat_support: int = 0
    overall_dora_rework_rate: float | None = None
    developers: list[DeveloperBrief]


class UatSupportBrief(BaseModel):
    id: int
    title: str
    category: UatSupportCategory
    status: UatSupportStatus
    priority: DefectSeverity
    version_id: int | None = None
    version_code: str | None = None
    requirement_id: int | None = None
    requirement_code: str | None = None
    estimated_hours: float
    planned_date: date | None = None


class UatSupportResponse(UatSupportBrief):
    assignee_id: int | None = None
    assignee_name: str | None = None
    requester_name: str
    description: str
    created_at: UtcDateTime
    updated_at: UtcDateTime
    resolved_at: UtcDateTime | None = None


class UatSupportCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    category: UatSupportCategory = "qa_consult"
    priority: DefectSeverity = "P2"
    version_id: int | None = None
    requirement_id: int | None = None
    assignee_id: int | None = None
    requester_name: str = Field(default="", max_length=100)
    estimated_hours: float = Field(default=2.0, ge=0.5, le=200.0)
    planned_date: date | None = None
    description: str = Field(default="", max_length=4000)


class UatSupportPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=255)
    category: UatSupportCategory | None = None
    status: UatSupportStatus | None = None
    priority: DefectSeverity | None = None
    assignee_id: int | None = None
    estimated_hours: float | None = Field(default=None, ge=0.5, le=200.0)
    planned_date: date | None = None
    description: str | None = Field(default=None, max_length=4000)


class UatSupportListResponse(BaseModel):
    items: list[UatSupportResponse]
    open_count: int
    in_progress_count: int
    resolved_count: int
    total_estimated_hours: float


class ReworkTagRecord(BaseModel):
    id: str
    tag: ReworkTagCode
    recorded_at: UtcDateTime
    note: str


class ReworkTagCreate(BaseModel):
    tag: ReworkTagCode
    note: str = Field(default="", max_length=280)
    expected_row_version: int | None = Field(default=None, ge=1)


class RequirementReworkTags(BaseModel):
    rework_tag_records: list[ReworkTagRecord] = Field(default_factory=list)
    rework_tag_counts: dict[ReworkTagCode, int] = Field(default_factory=dict)


class WorkloadRequirementItem(RequirementReworkTags):
    id: int
    external_id: str
    title: str
    version_id: int | None = None
    version_code: str | None = None
    current_stage: StageName
    stage_entered_at: UtcDateTime
    stage_dwell_hours: float
    stage_dwell_workdays: float = 0.0
    is_stalled: bool
    stall_reason: str | None = None
    is_blocked: bool = False
    blocker_reason: str | None = None
    blocker_next_action: str | None = None
    blocker_next_check_date: date | None = None
    difficulty: DifficultyTier | None = None
    difficulty_weight: float | None = None
    xl_split_warning: bool
    reopen_count: int
    repeat_reopen_review: bool = False
    open_defect_count: int
    code_reviewer_id: int | None = None
    code_reviewer_name: str | None = None
    cross_tester_id: int | None = None
    cross_tester_name: str | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None
    planned_release_date: date | None = None
    actual_release_date: date | None = None


class DeveloperWorkloadCard(BaseModel):
    """View A personal workload card — strictly load-focused (NO personal quality/reopen totals)."""

    developer: DeveloperBrief
    # Hands-on execution WIP (development only)
    active_wip_count: int
    # Total unreleased owned items that have not reached completion
    total_owned_count: int = 0
    spanning_unreleased_versions: int
    spanning_version_codes: list[str]
    is_overloaded: bool
    overload_reason: str | None = None
    context_switch_warning: bool = False
    stage_distribution: dict[str, int]
    stalled_count: int
    blocked_count: int = 0
    # Active collaboration load (ONLY items currently in code_review / cross_test + open UAT)
    code_reviewing_count: int = 0
    cross_testing_count: int = 0
    open_uat_support_count: int = 0
    open_uat_support_hours: float = 0.0
    collab_load_count: int = 0
    active_uat_support_items: list[UatSupportBrief] = Field(default_factory=list)
    active_requirements: list[WorkloadRequirementItem]


class WorkbenchWorkloadResponse(BaseModel):
    developers: list[DeveloperWorkloadCard]
    total_developers: int
    overloaded_developer_count: int
    stalled_requirement_count: int
    blocked_requirement_count: int = 0


class ScheduleVersionMeta(BaseModel):
    id: int
    code: str
    name: str
    status: VersionStatus
    color_key: str
    planned_freeze_date: date | None = None
    planned_release_date: date | None = None


class ScheduleBarItem(BaseModel):
    requirement_id: int
    external_id: str
    title: str
    version_id: int | None = None
    version_code: str | None = None
    color_key: str
    current_stage: StageName
    difficulty: DifficultyTier | None = None
    xl_split_warning: bool
    is_stalled: bool
    is_blocked: bool = False
    reopen_count: int
    repeat_reopen_review: bool = False
    start_date: date
    test_date: date | None = None
    end_date: date
    release_date: date | None = None
    is_date_inherited: bool = False
    has_overlap_conflict: bool


class UnscheduledRequirementItem(BaseModel):
    requirement_id: int
    external_id: str
    title: str
    version_id: int | None = None
    version_code: str | None = None
    current_stage: StageName
    difficulty: DifficultyTier | None = None
    reason: str = "缺少计划开始/提测日期"


class DeveloperScheduleRow(BaseModel):
    developer: DeveloperBrief
    spanning_version_count: int
    released_to_uat_count: int = 0
    has_parallel_version_conflict: bool
    conflict_pairs: list[str]
    bars: list[ScheduleBarItem]
    unscheduled_items: list[UnscheduledRequirementItem] = Field(default_factory=list)


class WorkbenchScheduleResponse(BaseModel):
    window_start: date
    window_end: date
    today_date: date
    weeks: int
    versions: list[ScheduleVersionMeta]
    rows: list[DeveloperScheduleRow]


class DefectCreateRequest(BaseModel):
    stage_found: DefectStageFound
    severity: DefectSeverity = "P2"
    title: str = Field(..., min_length=2, max_length=255)
    description: str = Field(default="", max_length=4000)
    reporter_id: int | None = None
    assignee_id: int | None = None
    is_hotfix: bool = False


class DefectStatusPatchRequest(BaseModel):
    status: DefectStatus


class DefectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    requirement_id: int
    version_id: int | None = None
    stage_found: DefectStageFound
    severity: DefectSeverity
    title: str
    description: str
    reporter_id: int | None = None
    reporter_name: str | None = None
    assignee_id: int | None = None
    assignee_name: str | None = None
    status: DefectStatus
    is_hotfix: bool
    created_at: UtcDateTime
    resolved_at: UtcDateTime | None = None


class StageEventResponse(BaseModel):
    id: int
    requirement_id: int
    from_stage: str | None = None
    to_stage: str
    raw_stage: str | None = None
    event_type: str
    source: str
    data_confidence: str = "observed_diff"
    actor_id: int | None = None
    actor_name: str | None = None
    occurred_at: UtcDateTime
    observed_at: UtcDateTime
    source_occurred_at: UtcDateTime | None = None
    note: str | None = None


class MirrorSummary(BaseModel):
    raw_stage: str
    mapped_stage: StageName | None
    plan_date_warning: str | None = None
    owner_name: str | None
    version_code: str | None
    estimation: str | None
    mapped_difficulty: DifficultyTier | None
    last_synced_at: UtcDateTime
    has_pending_conflict: bool


class RequirementDetailResponse(RequirementReworkTags):
    source_kind: Literal["linked_shenbing", "local_only"] = "linked_shenbing"
    local_code: str | None = None
    shenbing_mirror_id: int | None = None
    mirror_summary: MirrorSummary | None = None

    id: int
    external_id: str
    title: str
    summary: str
    version_id: int | None = None
    version_code: str | None = None
    current_stage: StageName
    stage_entered_at: UtcDateTime
    stage_dwell_hours: float
    stage_dwell_workdays: float = 0.0
    is_stalled: bool
    stall_reason: str | None = None
    owner_id: int | None = None
    owner_name: str | None = None
    code_reviewer_id: int | None = None
    code_reviewer_name: str | None = None
    cross_tester_id: int | None = None
    cross_tester_name: str | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None
    planned_release_date: date | None = None
    initial_planned_start_date: date | None = None
    initial_planned_test_date: date | None = None
    actual_release_date: date | None = None
    local_schedule_override: bool = False
    difficulty: DifficultyTier | None = None
    difficulty_weight: float | None = None
    xl_split_warning: bool
    xl_split_advice: str | None = None
    is_blocked: bool = False
    blocker_reason: str | None = None
    blocker_next_action: str | None = None
    blocker_next_check_date: date | None = None
    reopen_count: int
    repeat_reopen_review: bool = False
    row_version: int = 1
    source_url: str | None = None
    last_synced_at: UtcDateTime | None = None
    open_defect_count: int


class RequirementPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    migrate_open_children: bool = True
    version_id: int | None = None
    difficulty: DifficultyTier | None = None
    owner_id: int | None = None
    code_reviewer_id: int | None = None
    cross_tester_id: int | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None
    actual_release_date: date | None = None
    current_stage: StageName | None = None
    is_blocked: bool | None = None
    blocker_reason: str | None = Field(default=None, max_length=2000)
    blocker_next_action: str | None = Field(default=None, max_length=255)
    blocker_next_check_date: date | None = None
    expected_row_version: int | None = None
    expected_stage: StageName | None = None
    actor_id: int | None = None
    note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_date_ordering(self) -> RequirementPatchRequest:
        validate_plan_dates(
            self.planned_start_date, self.planned_test_date,
        )
        return self


class RequirementTimelineResponse(BaseModel):
    requirement: RequirementDetailResponse
    stage_durations_hours: dict[str, float]
    events: list[StageEventResponse]
    defects: list[DefectResponse]
    uat_support_items: list[UatSupportResponse] = Field(default_factory=list)


class SyncTriggerRequest(BaseModel):
    mode: TriggerableSyncMode = "playwright_mcp"
    include_completed: bool | None = None


class SelectorInfo(BaseModel):
    file: str | None = None
    strategy: str | None = None
    project_id: str | None = None
    include_completed: bool | None = None


class SyncRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    selector: SelectorInfo | None = None

    id: int
    mode: str
    status: SyncStatus
    started_at: UtcDateTime
    finished_at: UtcDateTime | None = None
    total_fetched: int
    created_count: int
    updated_count: int
    reopen_detected_count: int
    unmapped_count: int = 0
    error_code: str | None = None
    error_message: str | None = None


class SyncStatusResponse(BaseModel):
    selector: SelectorInfo | None = None
    latest_run: SyncRunResponse | None = None
    recent_runs: list[SyncRunResponse]
    auth_required: bool
    auth_message: str | None = None
    mcp_mode: str
    mcp_browser_provider: str = "playwright"
    mcp_launch_strategy: str = "auto"
    shenbing_list_url: str
    allow_mock_write: bool = False


# --- OpenCode ACP AI Schemas ---
class AcpStatusResponse(BaseModel):
    mode: AcpMode
    reachable: bool
    protocol_version: int | None = None
    agent_name: str
    agent_version: str
    command_resolved: str
    message: str
    direct_llm_enabled: bool = False
    platform: dict[str, Any] = Field(default_factory=dict)


class AiReportGenerateRequest(BaseModel):
    report_type: AiReportType = "weekly"
    version_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    include_uat_support: bool = True
    use_ai_polish: bool = True
    focus_notes: str = Field(default="", max_length=400)
    mode_override: AcpMode | None = None


class AiReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_type: AiReportType
    title: str
    period_start: date
    period_end: date
    version_id: int | None = None
    provider: str
    acp_session_id: str | None = None
    status: ReportStatus
    content_markdown: str
    error_message: str | None = None
    created_at: UtcDateTime


class LocalRequirementCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    summary: str = ""
    current_stage: StageName = "new"
    owner_id: int | None = None
    version_id: int | None = None
    difficulty: DifficultyTier | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> Self:
        validate_plan_dates(
            self.planned_start_date, self.planned_test_date,
        )
        return self


class VersionCreate(BaseModel):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    status: VersionStatus = "planning"
    version_kind: VersionKind | None = None
    planned_freeze_date: date | None = None
    planned_release_date: date | None = None


class VersionPatch(BaseModel):
    planned_freeze_date: date | None = None
    status: VersionStatus | None = None
    version_kind: VersionKind | None = None
    planned_release_date: date | None = None
    expected_updated_at: UtcDateTime | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        for field in ("status", "version_kind"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不能设为空。")
        return self


MirrorField = Literal[
    "current_stage", "version_code", "owner", "difficulty",
    "planned_start_date", "planned_test_date",
]
MergeAction = Literal[
    "import_as_new", "link_existing", "apply_mirror", "keep_local", "ignore",
    "mark_released", "archive_local",
]


class MirrorLinkRequest(BaseModel):
    mirror_item_id: int
    expected_mirror_signature: str | None = None
    migrate_open_children: bool = True
    treat_as_correction: bool = False
    apply_mirror_fields: list[MirrorField] = Field(default_factory=list)
    expected_row_version: int | None = None

    @model_validator(mode="after")
    def require_both_revisions(self) -> Self:
        if self.apply_mirror_fields and (
            self.expected_row_version is None or not self.expected_mirror_signature
        ):
            raise ValueError("采纳字段需要本地版本与神兵镜像签名。")
        return self


class MergeDecisionVersion(BaseModel):
    decision_token: str = Field(min_length=64, max_length=64)
    expected_local_row_version: int | None


class MergeResolve(MergeDecisionVersion):
    migrate_open_children: bool = True
    treat_as_correction: bool = False
    action: MergeAction
    target_requirement_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    expected_target_row_version: int | None = None
    selected_fields: list[MirrorField] | None = None
    apply_fields: list[MirrorField] | None = None
    resolved_note: str = Field(default="", max_length=2000)


class MergeBatchResolve(BaseModel):
    action: Literal["import_as_new", "apply_mirror", "keep_local"]
    candidate_ids: list[Annotated[int, Field(ge=1, le=2**63 - 1)]] = Field(
        min_length=1, max_length=500,
    )
    expected_decisions: dict[int, MergeDecisionVersion]


class SkippedPlanDates(BaseModel):
    candidate_id: int
    external_id: str
    title: str
    warning: str


class MergeBatchResponse(BaseModel):
    resolved_count: int
    plan_dates_skipped_items: list[SkippedPlanDates] = Field(default_factory=list)


class MirrorItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    owner_source: str | None
    developer_count: int | None
    source_done_at: UtcDateTime | None
    activity_checked_at: UtcDateTime | None
    activity_synced_at: UtcDateTime | None
    activity_sync_error: str | None

    id: int
    external_id: str
    project_id: str | None
    title: str
    summary: str
    version_code: str | None
    version_name: str | None
    version_status: str | None
    raw_stage: str
    mapped_stage: StageName | None
    owner_account: str | None
    owner_name: str | None
    code_reviewer_account: str | None
    code_reviewer_name: str | None
    cross_tester_account: str | None
    cross_tester_name: str | None
    priority: str | None
    estimation: str | None
    mapped_difficulty: DifficultyTier | None
    due_date: date | None
    planned_start_date: date | None
    planned_test_date: date | None
    plan_date_warning: str | None = None
    is_completed_or_archived: bool
    source_url: str | None
    sync_state: str
    is_ignored: bool
    last_synced_at: UtcDateTime
    first_seen_at: UtcDateTime
    updated_at: UtcDateTime
    last_sync_run_id: int | None
    raw_json: dict[str, Any] | None = None
    raw_activity_json: list[dict[str, Any]] | None = None
    revision: str


class MergeLocalSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    local_code: str | None
    title: str
    current_stage: StageName
    row_version: int
    owner_id: int | None
    version_id: int | None
    planned_start_date: date | None
    planned_test_date: date | None
    planned_release_date: date | None = Field(validation_alias="version_planned_release_date")
    local_schedule_override: bool
    is_archived: bool


class MergeCandidateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    candidate_type: Literal["new_item", "field_conflict", "missing_from_source"]
    status: str
    requirement_id: int | None
    mirror: MirrorItemResponse
    needs_manual_stage: bool = False
    is_historical: bool = False
    local: MergeLocalSummary | None = None
    diff_json: list[dict[str, Any]]
    decision_token: str
    expected_local_row_version: int | None
    resolved_at: UtcDateTime | None
    resolved_note: str
    plan_date_skipped_warning: str | None = None


class LocalRequirementChoice(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    local_code: str | None
    external_id: str
    title: str
    row_version: int


class MergeQueueResponse(BaseModel):
    pending_total: int
    pending_new: int
    pending_conflict: int
    pending_missing: int
    items: list[MergeCandidateResponse]
    local_requirements: list[LocalRequirementChoice]
