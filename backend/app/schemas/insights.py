from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.constants import (
    DefectSeverity,
    DefectStageFound,
    DevExDimension,
    ReworkTagCode,
    StageName,
)
from app.schemas import UtcDateTime

InsightsPeriod = Literal["7d", "30d", "90d", "custom"]
StageCategory = Literal["active", "waiting", "terminal"]
DifficultyBucket = Literal["XS", "S", "M", "L", "XL", "unassessed"]
BadCaseReason = Literal["multi_reopen", "multi_rework_tags", "prod_escape", "hotfix"]
DeploymentEnvironment = Literal["prod", "staging"]


class InsightsFilters(BaseModel):
    period: InsightsPeriod
    start_date: date
    end_date: date
    timezone: str = "Asia/Shanghai"
    utc_start: UtcDateTime
    utc_end_excl: UtcDateTime
    version_id: int | None
    version_code: str | None
    include_closed_backlog: bool
    excluded_event_types: list[str]
    generated_at: UtcDateTime


class DurationStats(BaseModel):
    mean: float
    p50: float
    p85: float
    total: float


class StageDwellRow(BaseModel):
    stage: StageName
    label: str
    category: StageCategory
    sample_count: int
    workdays: DurationStats | None
    hours: DurationStats | None
    share_of_total: float | None
    is_bottleneck: bool


class FlowEfficiency(BaseModel):
    active_workdays: float
    waiting_workdays: float
    efficiency: float | None
    bottleneck_stage: StageName | None


class DifficultyRow(BaseModel):
    tier: DifficultyBucket
    entered_count: int
    completed_count: int


class Throughput(BaseModel):
    entered_count: int
    completed_count: int
    difficulty: list[DifficultyRow]


class PredictabilityStat(BaseModel):
    population_count: int
    sample_count: int
    missing_date_count: int
    on_time_count: int
    late_count: int
    on_time_rate: float | None


class Predictability(BaseModel):
    test_vs_baseline: PredictabilityStat
    test_vs_current_plan: PredictabilityStat
    release_vs_version_plan: PredictabilityStat
    plan_changed_count: int


class InsightsFlow(BaseModel):
    stages: list[StageDwellRow]
    efficiency: FlowEfficiency
    throughput: Throughput
    predictability: Predictability


class ReworkTagBucket(BaseModel):
    bucket_start: date
    bucket_end: date
    counts: dict[ReworkTagCode, int]
    total: int


class ReworkTagVersionRow(BaseModel):
    version_id: int | None
    version_code: str | None
    counts: dict[ReworkTagCode, int]
    total: int


class ReworkTagSummary(BaseModel):
    total: int
    counts: dict[ReworkTagCode, int]
    bucket_granularity: Literal["day", "week"]
    trend: list[ReworkTagBucket]
    by_version: list[ReworkTagVersionRow]


class ReopenTransitionRow(BaseModel):
    from_stage: str
    to_stage: str
    count: int


class ReopenSummary(BaseModel):
    total: int
    transitions: list[ReopenTransitionRow]


class DefectStageRow(BaseModel):
    stage_found: DefectStageFound
    label: str
    created_count: int
    closed_count: int
    open_count: int
    created_by_severity: dict[DefectSeverity, int]


class DefectSeverityRow(BaseModel):
    severity: DefectSeverity
    created_count: int
    closed_count: int
    open_count: int


class AgedDefectItem(BaseModel):
    defect_id: int
    requirement_external_id: str
    title: str
    severity: DefectSeverity
    stage_found: DefectStageFound
    age_workdays: float


class DefectFunnel(BaseModel):
    created_total: int
    closed_total: int
    open_total: int
    escaped_count: int
    escape_rate: float | None
    hotfix_count: int
    aging_threshold_workdays: float
    aged_high_priority_open_count: int
    aged_high_priority_defects: list[AgedDefectItem]
    stages: list[DefectStageRow]
    severities: list[DefectSeverityRow]


class BadCaseDefectSummary(BaseModel):
    total: int
    open_count: int
    prod_escaped_count: int
    hotfix_count: int
    by_severity: dict[DefectSeverity, int]
    highlights: list[str]


class BadCaseItem(BaseModel):
    requirement_id: int
    external_id: str
    title: str
    version_code: str | None
    current_stage: StageName
    reasons: list[BadCaseReason]
    reopen_count: int
    rework_tag_counts: dict[ReworkTagCode, int]
    defects: BadCaseDefectSummary


class InsightsQuality(BaseModel):
    rework_tags: ReworkTagSummary
    reopens: ReopenSummary
    defects: DefectFunnel
    bad_cases: list[BadCaseItem]
    bad_case_total: int


class DoraVersionRow(BaseModel):
    version_id: int
    version_code: str
    deployments_total: int
    unplanned_rework: int
    rework_rate: float | None


class InsightsDelivery(BaseModel):
    deployments_total: int
    unplanned_rework: int
    rework_rate: float | None
    by_version: list[DoraVersionRow]


class UatSupportCategoryRow(BaseModel):
    category: str
    label: str
    created_count: int
    resolved_count: int
    resolved_hours: float
    open_count: int
    open_estimated_hours: float


class UatSupportVersionRow(BaseModel):
    version_id: int | None
    version_code: str | None
    category: str
    created_count: int
    resolved_count: int
    resolved_hours: float
    open_count: int
    open_estimated_hours: float


class UatSupportInsights(BaseModel):
    created_count: int
    resolved_count: int
    resolved_hours: float
    open_count: int
    open_estimated_hours: float
    by_category: list[UatSupportCategoryRow]
    rows: list[UatSupportVersionRow]


class CreditTypeRow(BaseModel):
    credit_type: str
    count: int
    weight_total: float


class CreditInsights(BaseModel):
    count: int
    weight_total: float
    by_type: list[CreditTypeRow]


class InsightsCollaboration(BaseModel):
    uat_support: UatSupportInsights
    credits: CreditInsights


class InsightsOverviewResponse(BaseModel):
    filters: InsightsFilters
    flow: InsightsFlow
    quality: InsightsQuality
    delivery: InsightsDelivery
    collaboration: InsightsCollaboration


class InsightsMarkdownResponse(BaseModel):
    filename: str
    markdown: str


class DeploymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: int
    environment: DeploymentEnvironment = "prod"
    is_unplanned_rework: bool = False
    deployed_at: UtcDateTime | None = None
    note: str | None = Field(default=None, max_length=500)


class DeploymentResponse(BaseModel):
    id: int
    version_id: int
    version_code: str
    environment: DeploymentEnvironment
    is_unplanned_rework: bool
    deployed_at: UtcDateTime
    note: str | None


class DifficultyCountRow(BaseModel):
    tier: DifficultyBucket
    count: int


class CalibrationItemBrief(BaseModel):
    requirement_id: int
    external_id: str
    title: str
    version_code: str | None
    difficulty: Literal["L", "XL"]


class ComplexityDelivery(BaseModel):
    completed_count: int
    active_count: int
    assessed_completed_count: int
    unassessed_completed_count: int
    weighted_delivery: float | None
    difficulty_breakdown: list[DifficultyCountRow]
    high_complexity_items: list[CalibrationItemBrief]


class CalibrationQualityContext(BaseModel):
    external_id: str
    title: str
    version_code: str | None
    reopen_count: int
    rework_tags_total: int
    prod_escaped_count: int
    hotfix_count: int


class QualityRework(BaseModel):
    completed_count: int
    first_pass_count: int
    first_pass_rate: float | None
    reopen_events_count: int
    rework_tag_counts: dict[ReworkTagCode, int]
    prod_escaped_defects_count: int
    hotfix_defects_count: int
    context_items: list[CalibrationQualityContext]


class CalibrationCreditTypeRow(CreditTypeRow):
    label: str


class CalibrationCollaboration(BaseModel):
    credits_count: int
    credits_weight_total: float
    credits_by_type: list[CalibrationCreditTypeRow]
    uat_support_resolved_count: int
    uat_support_resolved_hours: float
    reviewed_completed_count: int
    cross_tested_completed_count: int


class DeveloperCalibrationProfile(BaseModel):
    user_id: int
    employee_id: str
    name: str
    role: str
    complexity_delivery: ComplexityDelivery
    quality_rework: QualityRework
    predictability: Predictability
    collaboration: CalibrationCollaboration


class CalibrationOverviewResponse(BaseModel):
    filters: InsightsFilters
    profiles: list[DeveloperCalibrationProfile]


DevExQuarter = Annotated[str, Field(pattern=r"^[0-9]{4}-Q[1-4]$")]


class DevExSubmitItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: DevExDimension
    score: int = Field(strict=True, ge=1, le=5)
    comment: str | None = Field(default=None, max_length=500)


class DevExSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quarter: DevExQuarter | None = None
    items: list[DevExSubmitItem] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct_dimensions(self) -> Self:
        if len({item.dimension for item in self.items}) != len(self.items):
            raise ValueError("每个维度只能提交一次。")
        return self


class DevExSubmitResponse(BaseModel):
    quarter: str
    submitted_count: int
    submitted_date: date


class DevExDimensionSummary(BaseModel):
    dimension: DevExDimension
    label: str
    response_count: int
    meets_threshold: bool
    avg_score: float | None
    score_distribution: dict[int, int] | None
    comments: list[str]


class DevExSummaryResponse(BaseModel):
    quarter: str
    available_quarters: list[str]
    min_anonymous_responses: int
    dimensions: list[DevExDimensionSummary]
