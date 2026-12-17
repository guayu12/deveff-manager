from __future__ import annotations

from typing import Literal

StageName = Literal[
    "clarification",
    "development",
    "self_test",
    "cross_test",
    "code_review",
    "code_review_fix",
    "uat_test",
    "prd_release",
]
DifficultyTier = Literal["XS", "S", "M", "L", "XL"]
VersionStatus = Literal["planning", "active", "frozen", "released"]
UserRole = Literal["developer", "tech_lead", "manager"]
EventType = Literal[
    "enter", "active_start", "reopen", "regression", "correction", "exit",
    "baseline_import", "evidence_backfill",
]
EventSource = Literal["mcp_diff", "manual", "mock"]
DataConfidence = Literal["high", "confirmed", "observed_diff"]
DefectStageFound = Literal["self_test", "cross_test", "uat", "prod_7d", "prod_14d", "prod_30d"]
DefectSeverity = Literal["P0", "P1", "P2", "P3"]
DefectStatus = Literal["open", "in_progress", "resolved", "closed"]
SyncMode = Literal["mock", "playwright_mcp"]
TriggerableSyncMode = Literal["playwright_mcp", "mock"]
SyncStatus = Literal["running", "success", "partial", "empty", "auth_required", "failed"]

UatSupportCategory = Literal["env_setup", "qa_consult", "issue_triage", "release_prep"]
UatSupportStatus = Literal["open", "in_progress", "resolved"]
AiReportType = Literal["daily", "weekly", "monthly"]
ReportStatus = Literal["completed", "template_only", "rejected_ethics", "cancelled", "failed"]
AcpMode = Literal["mock_acp", "opencode_acp"]

STAGE_ORDER: tuple[StageName, ...] = (
    "clarification",
    "development",
    "self_test",
    "cross_test",
    "code_review",
    "code_review_fix",
    "uat_test",
    "prd_release",
)

STAGE_INDEX: dict[str, int] = {stage: idx for idx, stage in enumerate(STAGE_ORDER)}

# Hands-on execution stages count toward active personal coding WIP
ACTIVE_EXECUTION_STAGES: frozenset[str] = frozenset(
    {"development", "self_test", "code_review_fix"}
)
# Stages where work is queued/waiting on peer review or cross-testing
QUEUE_REVIEW_STAGES: frozenset[str] = frozenset({"cross_test", "code_review"})
# Stages waiting on product/business/external stakeholders
WAITING_EXTERNAL_STAGES: frozenset[str] = frozenset({"clarification", "uat_test"})

STAGE_LABELS_ZH: dict[str, str] = {
    "clarification": "需求澄清",
    "development": "开发",
    "self_test": "开发自测",
    "cross_test": "交叉测试",
    "code_review": "代码评审",
    "code_review_fix": "代码评审修改",
    "uat_test": "UAT测试",
    "prd_release": "生产上线",
}

UAT_SUPPORT_CATEGORY_LABELS_ZH: dict[str, str] = {
    "env_setup": "环境与造数准备",
    "qa_consult": "业务验收答疑",
    "issue_triage": "UAT 异常排查定位",
    "release_prep": "上线核对与演练",
}

DIFFICULTY_WEIGHTS: dict[DifficultyTier, float] = {
    "XS": 0.5,
    "S": 1.0,
    "M": 1.8,
    "L": 3.0,
    "XL": 5.0,
}

# Stage-specific stall thresholds in business workdays (Mon-Fri, Asia/Shanghai)
STAGE_STALL_WORKDAYS: dict[str, float] = {
    "clarification": 5.0,
    "self_test": 2.0,
    "cross_test": 2.0,
    "code_review": 2.0,
    "code_review_fix": 2.0,
    "uat_test": 5.0,
}

# Development stage stall thresholds scaled by assessed difficulty (in business workdays)
DEV_DIFFICULTY_STALL_WORKDAYS: dict[str | None, float] = {
    "XS": 1.0,
    "S": 2.0,
    "M": 5.0,
    "L": 10.0,
    "XL": 10.0,
    None: 3.0,  # Unassessed requirement default threshold
}

UNRELEASED_VERSION_STATUSES: tuple[str, ...] = ("planning", "active", "frozen")
VALID_VERSION_STATUSES: frozenset[str] = frozenset({"planning", "active", "frozen", "released"})
OPEN_DEFECT_STATUSES: tuple[str, ...] = ("open", "in_progress")
HIGH_SEVERITY_DEFECTS: frozenset[str] = frozenset({"P0", "P1"})
OPEN_UAT_SUPPORT_STATUSES: tuple[str, ...] = ("open", "in_progress")

MAX_PARALLEL_UNRELEASED_VERSIONS = 3
WIP_OVERLOAD_MAX_ITEMS = 2
CROSS_VERSION_WARNING_THRESHOLD = 3
UAT_SUPPORT_HEAVY_HOURS = 8.0
STALL_THRESHOLD_HOURS = 48.0  # Legacy reference (2 workdays for queue/review stages)
SELF_TEST_FAILURE_WINDOW_HOURS = 24.0
SELF_TEST_FAILURE_RECENCY_HOURS = 72.0
SELF_TEST_FAILURE_REOPEN_THRESHOLD = 2
VERSION_DEFECT_PER_DEV_REDLINE = 3.0
