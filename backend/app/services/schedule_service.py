from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import (
    DEV_CAPACITY_RELEASED_STAGES,
    UNRELEASED_VERSION_STATUSES,
    DifficultyTier,
    StageName,
    VersionStatus,
)
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.models import Requirement, UserIdentity, Version
from app.schemas import (
    DeveloperBrief,
    DeveloperScheduleRow,
    ScheduleBarItem,
    ScheduleFirstTestItem,
    ScheduleVersionMeta,
    UnscheduledRequirementItem,
    WorkbenchScheduleResponse,
)
from app.services.quality_service import (
    has_recent_repeat_reopen,
    is_requirement_stalled,
    recent_reopen_event_filter,
)
from app.services.stage_diff_service import read_uat_returns
from app.services.test_schedule_service import evaluate_test_schedule


def build_workbench_schedule(
    db: Session,
    *,
    start_date: date | None = None,
    weeks: int = 4,
    version_id: int | None = None,
    now: datetime | None = None,
) -> WorkbenchScheduleResponse:
    ref_now = ensure_utc(now or utcnow())
    clamped_weeks = max(2, min(4, weeks))
    today = business_today(ref_now)
    # Default window begins on Monday of current business week (Asia/Shanghai)
    window_start = start_date or (today - timedelta(days=today.weekday()))
    window_end = window_start + timedelta(days=clamped_weeks * 7 - 1)

    versions = list(
        db.scalars(
            select(Version)
            .where(
                Version.status.in_(UNRELEASED_VERSION_STATUSES),
                Version.version_kind != "closed_backlog",
            )
            .order_by(Version.planned_release_date.asc(), Version.code.asc())
        )
    )
    version_metas: list[ScheduleVersionMeta] = []
    for ver in versions:
        version_metas.append(
            ScheduleVersionMeta(
                id=ver.id,
                code=ver.code,
                name=ver.name,
                status=cast(VersionStatus, ver.status),
                planned_freeze_date=ver.planned_freeze_date,
                planned_release_date=ver.planned_release_date,
            )
        )

    developers = list(
        db.scalars(
            select(UserIdentity)
            .where(UserIdentity.is_active.is_(True))
            .order_by(UserIdentity.employee_id.asc())
        )
    )
    req_query = (
        select(Requirement)
        .outerjoin(Version, Requirement.version_id == Version.id)
        .where(
            Requirement.is_archived.is_(False),
            (Requirement.version_id.is_(None))
            | (
                Version.status.in_(UNRELEASED_VERSION_STATUSES)
                & (Version.version_kind != "closed_backlog")
            ),
        )
    )
    if version_id is not None:
        req_query = req_query.where(Requirement.version_id == version_id)
    requirements = list(db.scalars(
        req_query.options(
            selectinload(Requirement.version),
            selectinload(Requirement.stage_events.and_(recent_reopen_event_filter(ref_now))),
        ).order_by(Requirement.planned_start_date.asc(), Requirement.external_id.asc())
    ))
    returned_ids = read_uat_returns(db, [
        req.id for req in requirements if req.current_stage not in DEV_CAPACITY_RELEASED_STAGES
    ])
    reqs_by_owner: dict[int | None, list[Requirement]] = {dev.id: [] for dev in developers}
    reqs_by_owner[None] = []
    for req in requirements:
        if req.owner_id in reqs_by_owner:
            reqs_by_owner[req.owner_id].append(req)

    rows: list[DeveloperScheduleRow] = []
    for dev in [*developers, None]:
        dev_reqs = reqs_by_owner[dev.id if dev else None]
        raw_bars: list[ScheduleBarItem] = []
        planned_bars: list[ScheduleBarItem] = []
        unscheduled: list[UnscheduledRequirementItem] = []
        first_tests: list[ScheduleFirstTestItem] = []
        released_to_uat_count = 0
        spanning_version_ids: set[int] = set()

        for req in dev_reqs:
            status = evaluate_test_schedule(
                req, today=today, returned_from_uat=req.id in returned_ids,
            )
            bar_start = req.planned_start_date
            inherited_end = req.version.planned_freeze_date if req.version else None
            bar_end = req.planned_test_date or inherited_end
            is_inherited = req.planned_test_date is None and inherited_end is not None
            version_code = req.version.code if req.version else None
            segment_visible = (
                status.segment_start is not None and status.segment_end is not None
                and status.segment_start <= window_end and status.segment_end >= window_start
            )
            actual = status.actual_date
            planned = status.planned_date
            if actual and (window_start <= actual <= window_end or segment_visible):
                first_end = min(planned, actual) if planned else None
                first_tests.append(ScheduleFirstTestItem(
                    requirement_id=req.id, external_id=req.external_id, title=req.title,
                    version_code=version_code, current_stage=cast(StageName, req.current_stage),
                    test_schedule=status, first_plan_start=bar_start, first_plan_end=first_end,
                ))

            if req.current_stage in DEV_CAPACITY_RELEASED_STAGES:
                if dev and req.version_id is not None and req.current_stage != "completed":
                    released_to_uat_count += 1
                continue

            if dev and req.version_id is not None:
                spanning_version_ids.add(req.version_id)
            if dev is None and status.status == "pending" and planned is None:
                continue
            if bar_start is None or bar_end is None or bar_end < bar_start:
                if bar_start is None:
                    reason = "缺少计划开始日期"
                elif bar_end is None:
                    reason = "缺少计划提测日期"
                else:
                    reason = "排期异常（计划提测早于开始日期）"
                unscheduled.append(UnscheduledRequirementItem(
                    requirement_id=req.id, external_id=req.external_id, title=req.title,
                    version_id=req.version_id, version_code=version_code,
                    current_stage=cast(StageName, req.current_stage),
                    difficulty=cast(DifficultyTier | None, req.difficulty),
                    reason=reason, test_schedule=status,
                ))
                continue

            plan_visible = bar_start <= window_end and bar_end >= window_start
            if not plan_visible and not (status.is_alert and segment_visible):
                continue
            bar = ScheduleBarItem(
                requirement_id=req.id, external_id=req.external_id, title=req.title,
                version_id=req.version_id, version_code=version_code,
                current_stage=cast(StageName, req.current_stage),
                difficulty=cast(DifficultyTier | None, req.difficulty),
                xl_split_warning=req.xl_split_warning,
                is_stalled=is_requirement_stalled(req, now=ref_now),
                is_blocked=req.is_blocked,
                reopen_count=req.reopen_count,
                repeat_reopen_review=has_recent_repeat_reopen(req.stage_events, as_of=ref_now),
                start_date=bar_start,
                test_date=req.planned_test_date,
                end_date=bar_end,
                release_date=req.version_planned_release_date,
                is_date_inherited=is_inherited,
                has_overlap_conflict=False,
                test_schedule=status,
            )
            raw_bars.append(bar)
            if plan_visible:
                planned_bars.append(bar)

        conflict_pairs_set: set[str] = set()
        if dev:
            for i, first in enumerate(planned_bars):
                for second in planned_bars[i + 1:]:
                    if (
                        first.version_id is not None
                        and second.version_id is not None
                        and first.version_id != second.version_id
                        and first.start_date <= second.end_date
                        and second.start_date <= first.end_date
                    ):
                        first.has_overlap_conflict = True
                        second.has_overlap_conflict = True
                        conflict_pairs_set.add(" × ".join(sorted(
                            [first.version_code or "", second.version_code or ""],
                        )))

        if (version_id is not None or dev is None) and not (
            raw_bars or unscheduled or first_tests or released_to_uat_count
        ):
            continue

        rows.append(
            DeveloperScheduleRow(
                developer=DeveloperBrief.model_validate(dev) if dev else None,
                spanning_version_count=len(spanning_version_ids),
                released_to_uat_count=released_to_uat_count,
                has_parallel_version_conflict=bool(conflict_pairs_set),
                conflict_pairs=sorted(conflict_pairs_set),
                bars=raw_bars,
                scheduled_count=len(planned_bars),
                unscheduled_items=unscheduled,
                first_tests=first_tests,
            )
        )

    return WorkbenchScheduleResponse(
        window_start=window_start,
        window_end=window_end,
        today_date=today,
        weeks=clamped_weeks,
        versions=version_metas,
        rows=rows,
    )
