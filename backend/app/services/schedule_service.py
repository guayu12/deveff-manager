from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import cast

from sqlalchemy import func, select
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
    ScheduleVersionMeta,
    UnscheduledRequirementItem,
    WorkbenchScheduleResponse,
)
from app.services.quality_service import has_recent_repeat_reopen, is_requirement_stalled

VERSION_COLOR_KEYS: tuple[str, ...] = ("sky", "violet", "emerald", "amber", "rose")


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
    color_by_version_id: dict[int, str] = {}
    version_metas: list[ScheduleVersionMeta] = []
    for idx, ver in enumerate(versions):
        color = VERSION_COLOR_KEYS[idx % len(VERSION_COLOR_KEYS)]
        color_by_version_id[ver.id] = color
        version_metas.append(
            ScheduleVersionMeta(
                id=ver.id,
                code=ver.code,
                name=ver.name,
                status=cast(VersionStatus, ver.status),
                color_key=color,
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
            Requirement.current_stage != "completed",
            (Requirement.version_id.is_(None))
            | (
                Version.status.in_(UNRELEASED_VERSION_STATUSES)
                & (Version.version_kind != "closed_backlog")
            ),
        )
    )
    if version_id is not None:
        req_query = req_query.where(Requirement.version_id == version_id)
    requirements = db.scalars(
        req_query.where(Requirement.current_stage.not_in(DEV_CAPACITY_RELEASED_STAGES))
        .options(selectinload(Requirement.version), selectinload(Requirement.stage_events))
        .order_by(Requirement.planned_start_date.asc(), Requirement.external_id.asc())
    )
    released_query = (
        req_query.with_only_columns(Requirement.owner_id, func.count())
        .where(
            Requirement.current_stage.in_(DEV_CAPACITY_RELEASED_STAGES),
            Requirement.version_id.is_not(None),
        )
        .group_by(Requirement.owner_id)
    )
    released_by_owner = {owner_id: count for owner_id, count in db.execute(released_query)}

    reqs_by_owner: dict[int, list[Requirement]] = {dev.id: [] for dev in developers}
    for req in requirements:
        if req.owner_id in reqs_by_owner:
            reqs_by_owner[req.owner_id].append(req)

    rows: list[DeveloperScheduleRow] = []
    for dev in developers:
        dev_reqs = reqs_by_owner.get(dev.id, [])
        released_to_uat_count = released_by_owner.get(dev.id, 0)
        raw_bars: list[ScheduleBarItem] = []
        unscheduled: list[UnscheduledRequirementItem] = []

        for req in dev_reqs:
            # NEVER fabricate fake 7-day bars for undated requirements!
            bar_start = req.planned_start_date
            inherited_end = req.version.planned_freeze_date if req.version else None
            bar_end = req.planned_test_date or inherited_end
            is_inherited = req.planned_test_date is None and inherited_end is not None

            if bar_start is None or bar_end is None:
                unscheduled.append(
                    UnscheduledRequirementItem(
                        requirement_id=req.id,
                        external_id=req.external_id,
                        title=req.title,
                        version_id=req.version_id,
                        version_code=req.version.code if req.version else None,
                        current_stage=cast(StageName, req.current_stage),
                        difficulty=cast(DifficultyTier, req.difficulty)
                        if req.difficulty is not None
                        else None,
                        reason="缺少计划开始日期" if bar_start is None else "缺少计划提测日期",
                    )
                )
                continue

            if bar_end < bar_start:
                unscheduled.append(
                    UnscheduledRequirementItem(
                        requirement_id=req.id,
                        external_id=req.external_id,
                        title=req.title,
                        version_id=req.version_id,
                        version_code=req.version.code if req.version else None,
                        current_stage=cast(StageName, req.current_stage),
                        difficulty=cast(DifficultyTier, req.difficulty)
                        if req.difficulty is not None
                        else None,
                        reason="排期异常（计划提测早于开始日期）",
                    )
                )
                continue

            # Skip bars completely outside the requested schedule window
            if bar_end < window_start or bar_start > window_end:
                continue

            color_key = (
                color_by_version_id.get(req.version_id, "slate")
                if req.version_id is not None
                else "slate"
            )
            raw_bars.append(
                ScheduleBarItem(
                    requirement_id=req.id,
                    external_id=req.external_id,
                    title=req.title,
                    version_id=req.version_id,
                    version_code=req.version.code if req.version else None,
                    color_key=color_key,
                    current_stage=cast(StageName, req.current_stage),
                    difficulty=cast(DifficultyTier, req.difficulty)
                    if req.difficulty is not None
                    else None,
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
                )
            )

        # Detect overlapping real date spans belonging to different versions for the same developer
        conflict_pairs_set: set[str] = set()
        for i in range(len(raw_bars)):
            for j in range(i + 1, len(raw_bars)):
                a = raw_bars[i]
                b = raw_bars[j]
                if (
                    a.version_id is not None
                    and b.version_id is not None
                    and a.version_id != b.version_id
                    and a.start_date <= b.end_date
                    and b.start_date <= a.end_date
                ):
                    a.has_overlap_conflict = True
                    b.has_overlap_conflict = True
                    pair = " × ".join(sorted([a.version_code or "", b.version_code or ""]))
                    conflict_pairs_set.add(pair)

        if version_id is not None and not (raw_bars or unscheduled or released_to_uat_count):
            continue

        spanning_versions = len(
            {
                r.version_id
                for r in dev_reqs
                if r.version_id is not None
            }
        )
        rows.append(
            DeveloperScheduleRow(
                developer=DeveloperBrief.model_validate(dev),
                spanning_version_count=spanning_versions,
                released_to_uat_count=released_to_uat_count,
                has_parallel_version_conflict=bool(conflict_pairs_set),
                conflict_pairs=sorted(conflict_pairs_set),
                bars=raw_bars,
                unscheduled_items=unscheduled,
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
