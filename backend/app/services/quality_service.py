from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.constants import (
    DEV_DIFFICULTY_STALL_WORKDAYS,
    OPEN_DEFECT_STATUSES,
    SELF_TEST_FAILURE_RECENCY_HOURS,
    SELF_TEST_FAILURE_REOPEN_THRESHOLD,
    SELF_TEST_FAILURE_WINDOW_HOURS,
    STAGE_ORDER,
    STAGE_STALL_WORKDAYS,
)
from app.core.time_utils import business_today, compute_workdays_elapsed, ensure_utc, utcnow
from app.models import (
    CollaborationCredit,
    Defect,
    Deployment,
    Requirement,
    RequirementStageEvent,
    UatSupportItem,
    UserIdentity,
)
from app.schemas import DefectCreateRequest

DEFECT_CREDIT_WEIGHTS: dict[str, float] = {
    "P0": 2.0,
    "P1": 1.5,
    "P2": 1.0,
    "P3": 0.5,
}


def compute_stage_dwell_timedelta(req: Requirement, now: datetime | None = None) -> timedelta:
    """Return exact unrounded stage dwell timedelta (compare raw values, never rounded)."""
    ref_now = ensure_utc(now or utcnow())
    entered = ensure_utc(req.stage_entered_at)
    delta = ref_now - entered
    return delta if delta > timedelta(0) else timedelta(0)


def compute_stage_dwell_hours(req: Requirement, now: datetime | None = None) -> float:
    hours = compute_stage_dwell_timedelta(req, now=now).total_seconds() / 3600.0
    return round(hours, 1)


def compute_stage_dwell_workdays(req: Requirement, now: datetime | None = None) -> float:
    ref_now = ensure_utc(now or utcnow())
    entered = ensure_utc(req.stage_entered_at)
    return round(compute_workdays_elapsed(entered, ref_now), 2)


def get_stage_stall_threshold_workdays(req: Requirement) -> float | None:
    """Return stage-specific stall threshold in business workdays (Mon-Fri)."""
    if req.current_stage == "prd_release":
        return None
    if req.current_stage == "development":
        return DEV_DIFFICULTY_STALL_WORKDAYS.get(req.difficulty, 3.0)
    return STAGE_STALL_WORKDAYS.get(req.current_stage, 2.0)


def evaluate_stall_status(
    req: Requirement, now: datetime | None = None
) -> tuple[bool, str | None, float]:
    """Evaluate stage-specific workday stall status with external-blocker pause support.

    Returns `(is_stalled, reason_text, elapsed_workdays_rounded)`.
    """
    ref_now = ensure_utc(now or utcnow())
    entered = ensure_utc(req.stage_entered_at)
    raw_workdays = compute_workdays_elapsed(entered, ref_now)
    display_workdays = round(raw_workdays, 1)

    if req.current_stage == "prd_release":
        return False, None, display_workdays
    if req.version is not None and (
        req.version.status == "released" or req.version.version_kind == "closed_backlog"
    ):
        return False, None, display_workdays

    today = business_today(ref_now)
    # External blocker pauses stall noise until next check date arrives
    if req.is_blocked:
        if req.blocker_next_check_date is None or today <= req.blocker_next_check_date:
            return False, None, display_workdays
        return (
            True,
            f"外部阻塞已过复查日（{req.blocker_next_check_date.isoformat()}）需跟进",
            display_workdays,
        )

    # Development overdue against planned_test_date
    if (
        req.current_stage == "development"
        and req.planned_test_date is not None
        and today > req.planned_test_date
    ):
        return (
            True,
            f"开发已超过计划提测日 {req.planned_test_date.isoformat()}",
            display_workdays,
        )

    threshold = get_stage_stall_threshold_workdays(req)
    if threshold is not None and raw_workdays > threshold:
        return (
            True,
            f"当前阶段停留 {display_workdays} 工作日 > 阈值 {threshold:g} 工作日",
            display_workdays,
        )

    return False, None, display_workdays


def is_requirement_stalled(req: Requirement, now: datetime | None = None) -> bool:
    stalled, _reason, _wd = evaluate_stall_status(req, now=now)
    return stalled


def has_ever_repeat_reopen(events: Sequence[RequirementStageEvent]) -> bool:
    """Return True if >= 2 cross_test -> development reopens ever happened within 24h."""
    reopen_times = sorted(
        ensure_utc(ev.occurred_at)
        for ev in events
        if ev.event_type == "reopen"
        and ev.from_stage == "cross_test"
        and ev.to_stage == "development"
    )
    if len(reopen_times) < SELF_TEST_FAILURE_REOPEN_THRESHOLD:
        return False
    window = timedelta(hours=SELF_TEST_FAILURE_WINDOW_HOURS)
    threshold = SELF_TEST_FAILURE_REOPEN_THRESHOLD
    for idx in range(len(reopen_times) - threshold + 1):
        if reopen_times[idx + threshold - 1] - reopen_times[idx] <= window:
            return True
    return False


def has_recent_repeat_reopen(
    events: Sequence[RequirementStageEvent],
    *,
    as_of: datetime | None = None,
) -> bool:
    """Return True if a >=2-in-24h repeat reopen burst occurred recently (decays after 72h)."""
    ref_now = ensure_utc(as_of or utcnow())
    recency_cutoff = ref_now - timedelta(hours=SELF_TEST_FAILURE_RECENCY_HOURS)

    reopen_times = sorted(
        ensure_utc(ev.occurred_at)
        for ev in events
        if ev.event_type == "reopen"
        and ev.from_stage == "cross_test"
        and ev.to_stage == "development"
    )
    if len(reopen_times) < SELF_TEST_FAILURE_REOPEN_THRESHOLD:
        return False

    window = timedelta(hours=SELF_TEST_FAILURE_WINDOW_HOURS)
    threshold = SELF_TEST_FAILURE_REOPEN_THRESHOLD
    for idx in range(len(reopen_times) - threshold + 1):
        latest_in_burst = reopen_times[idx + threshold - 1]
        earliest_in_burst = reopen_times[idx]
        if latest_in_burst - earliest_in_burst <= window and latest_in_burst >= recency_cutoff:
            return True
    return False


# Backward-compatible alias using active recency semantics
def has_self_test_failure(
    events: Sequence[RequirementStageEvent],
    *,
    as_of: datetime | None = None,
) -> bool:
    return has_recent_repeat_reopen(events, as_of=as_of)


def compute_stage_durations_hours(
    req: Requirement,
    events: Sequence[RequirementStageEvent],
    now: datetime | None = None,
) -> dict[str, float]:
    """Accumulate hours spent in each of the 8 stages from append-only stage events."""
    ref_now = ensure_utc(now or utcnow())
    totals: dict[str, float] = {stage: 0.0 for stage in STAGE_ORDER}

    ordered = sorted(events, key=lambda ev: (ensure_utc(ev.occurred_at), ev.id))
    active_stage: str | None = None
    active_since: datetime | None = None

    for ev in ordered:
        ts = ensure_utc(ev.occurred_at)
        if ev.event_type == "baseline_import" and ev.from_stage == ev.to_stage:
            continue
        if ev.event_type in ("enter", "reopen", "regression", "correction", "baseline_import"):
            if active_stage is not None and active_since is not None and active_stage in totals:
                totals[active_stage] += max(0.0, (ts - active_since).total_seconds() / 3600.0)
            active_stage = ev.to_stage
            active_since = ts
        elif ev.event_type == "exit":
            stage_key = ev.from_stage or active_stage
            if stage_key is not None and active_since is not None and stage_key in totals:
                totals[stage_key] += max(0.0, (ts - active_since).total_seconds() / 3600.0)
            active_stage = None
            active_since = None

    is_released = req.current_stage == "prd_release" or (
        req.version is not None and req.version.status == "released"
    )
    if not is_released:
        if active_stage is not None and active_since is not None and active_stage in totals:
            totals[active_stage] += max(0.0, (ref_now - active_since).total_seconds() / 3600.0)
        elif req.current_stage in totals:
            totals[req.current_stage] += (
                compute_stage_dwell_timedelta(req, now=ref_now).total_seconds() / 3600.0
            )

    return {stage: round(hours, 1) for stage, hours in totals.items()}


UAT_SUPPORT_RESOLVED_STATUSES = frozenset({"resolved", "completed"})


def child_in_closed_backlog(item: Defect | UatSupportItem) -> bool:
    """Exclude active risk while preserving historical facts on the child version."""
    if (isinstance(item, Defect) and item.status == "closed") or (
        isinstance(item, UatSupportItem) and item.status in UAT_SUPPORT_RESOLVED_STATUSES
    ):
        return False
    parent_version = item.requirement.version if item.requirement is not None else None
    return any(
        version is not None and version.version_kind == "closed_backlog"
        for version in (item.version, parent_version)
    )


def count_open_defects(defects: Sequence[Defect]) -> int:
    return sum(1 for d in defects if d.status in OPEN_DEFECT_STATUSES)


def compute_dora_rework_rate(deployments: Sequence[Deployment]) -> float | None:
    """Compute Phase 2 DORA Deployment Rework Rate R = U / D for production deployments."""
    prod_deployments = [d for d in deployments if d.environment == "prod"]
    total = len(prod_deployments)
    if total == 0:
        return None
    unplanned = sum(1 for d in prod_deployments if d.is_unplanned_rework)
    return round(unplanned / total, 4)


def create_defect_for_requirement(
    db: Session,
    req: Requirement,
    payload: DefectCreateRequest,
) -> Defect:
    if payload.reporter_id is not None and db.get(UserIdentity, payload.reporter_id) is None:
        raise ValueError(f"Reporter {payload.reporter_id} not found")
    assignee_id = payload.assignee_id if payload.assignee_id is not None else req.owner_id
    if assignee_id is not None and db.get(UserIdentity, assignee_id) is None:
        raise ValueError(f"Assignee {assignee_id} not found")

    now = utcnow()
    defect = Defect(
        requirement_id=req.id,
        version_id=req.version_id,
        stage_found=payload.stage_found,
        severity=payload.severity,
        title=payload.title.strip(),
        description=payload.description.strip(),
        reporter_id=payload.reporter_id,
        assignee_id=assignee_id,
        status="open",
        is_hotfix=payload.is_hotfix,
        created_at=now,
    )
    db.add(defect)
    db.flush()

    # Traceable non-coding collaboration record when cross-testing uncovers a defect
    if payload.stage_found == "cross_test" and payload.reporter_id is not None:
        credit = CollaborationCredit(
            user_id=payload.reporter_id,
            requirement_id=req.id,
            credit_type="defect_detection",
            source_type="defect",
            source_ref_id=defect.id,
            weight=DEFECT_CREDIT_WEIGHTS.get(payload.severity, 1.0),
            is_valid=True,
            description=f"[{req.external_id}] 交叉测试检出 {payload.severity} 缺陷：{defect.title}",
            recorded_at=now,
        )
        db.add(credit)
        db.flush()

    return defect
