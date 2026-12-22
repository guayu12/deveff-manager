from __future__ import annotations

from math import isfinite
from typing import Literal, TypedDict

StageName = Literal["new", "tech_review", "development", "uat_test", "uat_acceptance", "completed"]
DifficultyTier = Literal["XS", "S", "M", "L", "XL"]
VersionStatus = Literal["planning", "active", "frozen", "released"]
UserRole = Literal["developer", "tech_lead", "manager"]
EventType = Literal[
    "enter", "active_start", "reopen", "correction", "exit",
    "baseline_import", "evidence_backfill",
]
EventSource = Literal["mcp_diff", "manual", "mock"]
DataConfidence = Literal["high", "confirmed", "observed_diff"]
ReworkTagCode = Literal["cross_test", "code_review", "uat_test", "uat_acceptance"]
REWORK_TAG_LABELS_ZH: dict[ReworkTagCode, str] = {
    "cross_test": "交叉测试",
    "code_review": "代码评审",
    "uat_test": "UAT测试",
    "uat_acceptance": "UAT验收",
}


class ReworkTagEntry(TypedDict):
    id: str
    tag: ReworkTagCode
    recorded_at: str
    note: str


DefectStageFound = Literal[
    "cross_test", "code_review", "uat_test", "uat_acceptance",
    "prod_7d", "prod_14d", "prod_30d",
]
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
    "new", "tech_review", "development", "uat_test", "uat_acceptance", "completed",
)
STAGE_INDEX: dict[str, int] = {stage: idx for idx, stage in enumerate(STAGE_ORDER)}

ACTIVE_EXECUTION_STAGES = frozenset({"development"})
WAITING_EXTERNAL_STAGES = frozenset({"new", "tech_review", "uat_test", "uat_acceptance"})
DEV_CAPACITY_RELEASED_STAGES = frozenset({"uat_test", "uat_acceptance", "completed"})

STAGE_LABELS_ZH: dict[str, str] = {
    "new": "新建",
    "tech_review": "技术方案评审中",
    "development": "研发中",
    "uat_test": "UAT测试中",
    "uat_acceptance": "UAT验收中",
    "completed": "完成",
}

UAT_SUPPORT_CATEGORY_LABELS_ZH: dict[str, str] = {
    "env_setup": "环境与造数准备",
    "qa_consult": "UAT 验收答疑",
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


def map_estimation_to_difficulty(estimation: str | int | float | None) -> DifficultyTier | None:
    """Map the Shenbing estimate in person-days to an assessed tier."""
    if estimation is None or isinstance(estimation, bool):
        return None
    if isinstance(estimation, str):
        estimation = estimation.strip().lower()
        for unit in ("人日", "天", "d"):
            if estimation.endswith(unit):
                estimation = estimation.removesuffix(unit).strip()
                break
        if "_" in estimation:
            return None
    try:
        days = float(estimation)
    except (ValueError, OverflowError):
        return None
    if not isfinite(days) or days <= 0:
        return None
    if days <= 0.5:
        return "XS"
    if days <= 2:
        return "S"
    if days <= 5:
        return "M"
    if days <= 10:
        return "L"
    return "XL"


# Stage-specific stall thresholds in business workdays (Mon-Fri, Asia/Shanghai)
STAGE_STALL_WORKDAYS: dict[str, float] = {
    "new": 5.0,
    "tech_review": 3.0,
    "uat_test": 5.0,
    "uat_acceptance": 5.0,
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
REPEAT_REOPEN_WINDOW_HOURS = 24.0
REPEAT_REOPEN_RECENCY_HOURS = 72.0
REPEAT_REOPEN_THRESHOLD = 2
VERSION_DEFECT_PER_DEV_REDLINE = 3.0

NON_FLOW_EVENT_TYPES: tuple[str, ...] = ("baseline_import", "evidence_backfill", "correction")
HIGH_SEVERITY_DEFECT_AGING_WORKDAYS = 3.0
DEFECT_STAGE_LABELS_ZH: dict[str, str] = {
    "cross_test": "交叉测试",
    "code_review": "代码评审",
    "uat_test": "UAT测试",
    "uat_acceptance": "UAT验收",
    "prod_7d": "线上7天",
    "prod_14d": "线上14天",
    "prod_30d": "线上30天",
}
BAD_CASE_REASON_LABELS_ZH: dict[str, str] = {
    "multi_reopen": "多次打回",
    "multi_rework_tags": "返工标签≥2",
    "prod_escape": "线上逃逸缺陷",
    "hotfix": "热修关联",
}
CREDIT_TYPE_LABELS_ZH: dict[str, str] = {
    "defect_detection": "缺陷检出",
    "uat_support": "UAT 支持",
    "code_review": "代码评审",
    "cross_test": "交叉测试",
}


DevExDimension = Literal[
    "toolchain_friction", "test_env_stability", "review_wait", "workload_sustainability"
]
DEVEX_DIMENSION_LABELS_ZH: dict[DevExDimension, str] = {
    "toolchain_friction": "工具链与流程顺畅度",
    "test_env_stability": "测试与联调环境稳定性",
    "review_wait": "评审与交叉测试协作效率",
    "workload_sustainability": "当前工作负荷可持续性",
}
DEVEX_MIN_ANONYMOUS_RESPONSES = 5
