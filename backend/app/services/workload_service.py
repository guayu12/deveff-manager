from __future__ import annotations

from datetime import datetime
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import (
    ACTIVE_EXECUTION_STAGES,
    CROSS_VERSION_WARNING_THRESHOLD,
    DEV_CAPACITY_RELEASED_STAGES,
    HIGH_SEVERITY_DEFECTS,
    MAX_PARALLEL_UNRELEASED_VERSIONS,
    OPEN_DEFECT_STATUSES,
    OPEN_UAT_SUPPORT_STATUSES,
    STAGE_ORDER,
    UAT_SUPPORT_HEAVY_HOURS,
    UNRELEASED_VERSION_STATUSES,
    VERSION_DEFECT_PER_DEV_REDLINE,
    WIP_OVERLOAD_MAX_ITEMS,
    DifficultyTier,
    StageName,
    VersionStatus,
)
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.core.version_utils import VersionKind
from app.models import Defect, Deployment, Requirement, UatSupportItem, UserIdentity, Version
from app.schemas import (
    DeveloperBrief,
    DeveloperWorkloadCard,
    ReworkTagRecord,
    TestScheduleStatus,
    VersionBrief,
    VersionHealthSummary,
    WorkbenchSummaryResponse,
    WorkbenchWorkloadResponse,
    WorkloadRequirementItem,
)
from app.services.quality_service import (
    child_in_closed_backlog,
    compute_dora_rework_rate,
    compute_stage_dwell_hours,
    count_open_defects,
    evaluate_stall_status,
    has_recent_repeat_reopen,
    recent_reopen_event_filter,
)
from app.services.stage_diff_service import read_uat_returns
from app.services.test_schedule_service import evaluate_test_schedule
from app.services.uat_support_service import to_uat_support_brief


def evaluate_overload(
    active_wip_count: int,
    spanning_unreleased_versions: int,
    *,
    collab_load_count: int = 0,
    open_uat_support_hours: float = 0.0,
) -> tuple[bool, str | None, bool]:
    """Evaluate non-redundant hands-on WIP, cross-version context-switch, and collab load.

    Returns `(is_overloaded, overload_reason, context_switch_warning)`:
    - Hands-on WIP counts ONLY active execution stages (development).
    - Cross-version warning fires independently whenever spanning >= 3 unreleased versions.
    - Heavy collaboration/UAT support (>= 8h UAT support, or WIP >= 2 with >= 3 collab tasks)
      is surfaced explicitly so senior reviewers/UAT supporters aren't misread as "idle".
    """
    context_switch = spanning_unreleased_versions >= CROSS_VERSION_WARNING_THRESHOLD
    reasons: list[str] = []

    if active_wip_count > WIP_OVERLOAD_MAX_ITEMS:
        reasons.append(
            f"动手 WIP={active_wip_count} > {WIP_OVERLOAD_MAX_ITEMS}（超出并发开发上限）"
        )
    if context_switch:
        reasons.append(f"同时跨 {spanning_unreleased_versions} 个未发布版本（上下文切换风险）")
    if open_uat_support_hours >= UAT_SUPPORT_HEAVY_HOURS:
        reasons.append(f"待处理 UAT 支持预估 {open_uat_support_hours:.1f}h（高支持负荷）")
    elif active_wip_count >= WIP_OVERLOAD_MAX_ITEMS and collab_load_count >= 3:
        reasons.append(f"动手 WIP={active_wip_count} 且并行协同任务 {collab_load_count} 项")

    if reasons:
        return True, "；".join(reasons), context_switch
    return False, None, context_switch


def build_workbench_summary(
    db: Session,
    now: datetime | None = None,
) -> WorkbenchSummaryResponse:
    ref_now = ensure_utc(now or utcnow())
    unreleased_versions = list(
        db.scalars(
            select(Version)
            .where(Version.status.in_(UNRELEASED_VERSION_STATUSES))
            .options(
                selectinload(Version.requirements).selectinload(Requirement.stage_events),
                selectinload(Version.requirements).selectinload(Requirement.defects),
                selectinload(Version.defects)
                .selectinload(Defect.requirement).selectinload(Requirement.version),
                selectinload(Version.deployments),
                selectinload(Version.uat_support_items)
                .selectinload(UatSupportItem.requirement).selectinload(Requirement.version),
            )
            .order_by(Version.planned_release_date.asc(), Version.code.asc())
        )
    )

    version_cards: list[VersionHealthSummary] = []
    overall_reqs = 0
    overall_reopens = 0
    overall_stalled = 0
    overall_blocked = 0
    overall_open_defects = 0
    overall_open_p0_p1 = 0

    for ver in unreleased_versions:
        backlog = ver.version_kind == "closed_backlog"
        active_ver_reqs = [r for r in ver.requirements if not r.is_archived]
        stage_counts: dict[str, int] = {stage: 0 for stage in STAGE_ORDER}
        dev_ids: set[int] = set()
        reopen_total = 0
        repeat_reopen_count = 0
        stalled_count = 0
        blocked_count = 0
        xl_warning_count = 0

        for req in active_ver_reqs:
            if req.current_stage in stage_counts:
                stage_counts[req.current_stage] += 1
            if req.owner_id is not None:
                dev_ids.add(req.owner_id)
            reopen_total += req.reopen_count
            if has_recent_repeat_reopen(req.stage_events, as_of=ref_now):
                repeat_reopen_count += 1
            is_stalled, _reason, _wd = evaluate_stall_status(req, now=ref_now)
            if is_stalled and not backlog:
                stalled_count += 1
            if req.is_blocked:
                blocked_count += 1
            if req.xl_split_warning:
                xl_warning_count += 1

        total_reqs = len(active_ver_reqs)
        uat_passed_count = stage_counts["completed"]
        stage_progress = {
            "new": 0.05,
            "tech_review": 0.18,
            "development": 0.42,
            "uat_test": 0.72,
            "uat_acceptance": 0.88,
            "completed": 1.0,
        }
        completion_pct = (
            round(
                100.0
                * sum(stage_progress.get(r.current_stage, 0.0) for r in active_ver_reqs)
                / total_reqs,
                1,
            )
            if total_reqs > 0
            else 0.0
        )

        open_defects_list = [
            d for d in ver.defects if d.status in OPEN_DEFECT_STATUSES
            and (backlog or not child_in_closed_backlog(d))
        ]
        open_defects = len(open_defects_list)
        p0_p1_open = sum(1 for d in open_defects_list if d.severity in HIGH_SEVERITY_DEFECTS)
        open_uat_support = sum(
            1 for u in ver.uat_support_items if u.status in OPEN_UAT_SUPPORT_STATUSES
            and (backlog or not child_in_closed_backlog(u))
        )
        participating = len(dev_ids)
        defects_per_dev = round(open_defects / max(1, participating), 2) if open_defects else 0.0

        # Prioritize P0/P1 blockers alongside per-dev defect inventory redline
        redline_reasons: list[str] = []
        if p0_p1_open > 0 and ver.status == "frozen":
            redline_reasons.append(f"封板版本仍有 {p0_p1_open} 个未闭环 P0/P1 高优缺陷")
        if defects_per_dev > VERSION_DEFECT_PER_DEV_REDLINE:
            redline_reasons.append(f"人均未闭环 Bug {defects_per_dev} > 3.0")
        if backlog:
            redline_reasons.clear()
        defect_redline = bool(redline_reasons)

        prod_deps = [d for d in ver.deployments if d.environment == "prod"]
        unplanned_deps = sum(1 for d in prod_deps if d.is_unplanned_rework)

        version_cards.append(
            VersionHealthSummary(
                id=ver.id,
                code=ver.code,
                name=ver.name,
                status=cast(VersionStatus, ver.status),
                updated_at=ver.updated_at,
                version_kind=cast(VersionKind, ver.version_kind),
                product_prefix=ver.product_prefix,
                planned_freeze_date=ver.planned_freeze_date,
                planned_release_date=ver.planned_release_date,
                total_requirements=total_reqs,
                in_flight_requirements=0 if backlog else total_reqs - uat_passed_count,
                uat_passed_count=uat_passed_count,
                stage_counts=stage_counts,
                completion_pct=completion_pct,
                participating_developers=participating,
                open_defects=open_defects,
                p0_p1_open_defects=p0_p1_open,
                defects_per_developer=defects_per_dev,
                defect_redline_triggered=defect_redline,
                defect_redline_reason="；".join(redline_reasons) if redline_reasons else None,
                reopen_total=reopen_total,
                repeat_reopen_count=repeat_reopen_count,
                stalled_count=stalled_count,
                blocked_count=blocked_count,
                xl_warning_count=xl_warning_count,
                open_uat_support_count=open_uat_support,
                deployments_total=len(prod_deps),
                unplanned_rework_deployments=unplanned_deps,
                dora_rework_rate=compute_dora_rework_rate(ver.deployments),
            )
        )

        if backlog:
            continue
        overall_reqs += total_reqs - uat_passed_count
        overall_reopens += reopen_total
        overall_stalled += stalled_count
        overall_blocked += blocked_count
        overall_open_defects += open_defects
        overall_open_p0_p1 += p0_p1_open

    overall_open_uat_support = sum(
        not child_in_closed_backlog(item)
        for item in db.scalars(select(UatSupportItem).where(
            UatSupportItem.status.in_(OPEN_UAT_SUPPORT_STATUSES),
        ).options(
            selectinload(UatSupportItem.version),
            selectinload(UatSupportItem.requirement).selectinload(Requirement.version),
        ))
    )

    all_deployments = list(db.scalars(select(Deployment)))
    developers = list(
        db.scalars(
            select(UserIdentity)
            .where(UserIdentity.is_active.is_(True))
            .order_by(UserIdentity.employee_id.asc())
        )
    )

    kind_counts = {
        kind: count for kind, count in db.execute(
            select(Version.version_kind, func.count()).group_by(Version.version_kind)
        )
    }
    monthly_unreleased = sum(card.version_kind == "monthly" for card in version_cards)
    cap_exceeded = monthly_unreleased > MAX_PARALLEL_UNRELEASED_VERSIONS

    return WorkbenchSummaryResponse(
        unreleased_versions=version_cards,
        released_versions=[
            VersionBrief.model_validate(version)
            for version in db.scalars(select(Version).where(Version.status == "released").order_by(
                Version.planned_release_date.desc(), Version.code.desc(),
            ))
        ],
        parallel_version_count=len(version_cards),
        parallel_version_limit=MAX_PARALLEL_UNRELEASED_VERSIONS,
        parallel_version_limit_exceeded=cap_exceeded,
        active_unreleased_monthly_versions=monthly_unreleased,
        monthly_versions_count=kind_counts.get("monthly", 0),
        temp_emergency_versions_count=kind_counts.get("temp_emergency", 0),
        maintenance_versions_count=kind_counts.get("maintenance", 0),
        closed_backlog_versions_count=kind_counts.get("closed_backlog", 0),
        overall_requirements_active=overall_reqs,
        overall_reopen_total=overall_reopens,
        overall_stalled_count=overall_stalled,
        overall_blocked_count=overall_blocked,
        overall_open_defects=overall_open_defects,
        overall_open_p0_p1_defects=overall_open_p0_p1,
        overall_open_uat_support=overall_open_uat_support,
        overall_dora_rework_rate=compute_dora_rework_rate(all_deployments),
        developers=[DeveloperBrief.model_validate(dev) for dev in developers],
    )


def build_workbench_workload(
    db: Session,
    *,
    version_id: int | None = None,
    stage: str | None = None,
    alerts_only: bool = False,
    now: datetime | None = None,
) -> WorkbenchWorkloadResponse:
    ref_now = ensure_utc(now or utcnow())

    # Neutral deterministic ordering by employee_id (NEVER rank developers by efficiency)
    developers = list(
        db.scalars(
            select(UserIdentity)
            .where(UserIdentity.is_active.is_(True))
            .order_by(UserIdentity.employee_id.asc())
        )
    )
    active_requirements = list(
        db.scalars(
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
            .options(
                selectinload(Requirement.version),
                selectinload(Requirement.code_reviewer),
                selectinload(Requirement.cross_tester),
                selectinload(Requirement.stage_events.and_(recent_reopen_event_filter(ref_now))),
                selectinload(Requirement.defects),
            )
            .order_by(Requirement.external_id.asc())
        )
    )

    today = business_today(ref_now)
    scoped_requirements = [
        req for req in active_requirements
        if (version_id is None or req.version_id == version_id)
        and (stage is None or req.current_stage == stage)
    ]
    returned_ids = read_uat_returns(db, [
        req.id for req in scoped_requirements
        if req.current_stage not in DEV_CAPACITY_RELEASED_STAGES
    ])
    unassigned = []
    for req in scoped_requirements:
        if req.owner_id is None:
            test_schedule = evaluate_test_schedule(
                req, today=today, returned_from_uat=req.id in returned_ids,
            )
            if test_schedule.is_alert or (
                not alerts_only
                and (test_schedule.status != "pending" or test_schedule.planned_date is not None)
            ):
                unassigned.append(_workload_item(req, ref_now, test_schedule))

    open_uat_items = list(
        db.scalars(
            select(UatSupportItem)
            .where(UatSupportItem.status.in_(OPEN_UAT_SUPPORT_STATUSES))
            .options(
                selectinload(UatSupportItem.version),
                selectinload(UatSupportItem.requirement).selectinload(Requirement.version),
            )
            .order_by(UatSupportItem.planned_date.asc(), UatSupportItem.id.asc())
        )
    )

    reqs_by_owner: dict[int, list[Requirement]] = {dev.id: [] for dev in developers}
    # Assigned reviews and cross-tests consume collaboration capacity during development.
    code_review_counts: dict[int, int] = {dev.id: 0 for dev in developers}
    cross_test_counts: dict[int, int] = {dev.id: 0 for dev in developers}
    visible_reviews = code_review_counts.copy()
    visible_cross_tests = cross_test_counts.copy()
    uat_by_assignee_all: dict[int, list[UatSupportItem]] = {dev.id: [] for dev in developers}
    uat_by_assignee_filtered: dict[int, list[UatSupportItem]] = {dev.id: [] for dev in developers}

    for req in active_requirements:
        if req.owner_id in reqs_by_owner:
            reqs_by_owner[req.owner_id].append(req)
        if req.current_stage != "development":
            continue
        in_scope = (version_id is None or req.version_id == version_id) and (
            stage is None or req.current_stage == stage
        )
        if req.code_reviewer_id in code_review_counts:
            code_review_counts[req.code_reviewer_id] += 1
            visible_reviews[req.code_reviewer_id] += int(in_scope)
        if req.cross_tester_id in cross_test_counts:
            cross_test_counts[req.cross_tester_id] += 1
            visible_cross_tests[req.cross_tester_id] += int(in_scope)

    for uat in open_uat_items:
        if child_in_closed_backlog(uat):
            continue
        if uat.assignee_id in uat_by_assignee_all:
            uat_by_assignee_all[uat.assignee_id].append(uat)
            # Standalone UAT work belongs to UAT; linked support follows its requirement.
            stage_matches = stage is None or (
                stage == uat.requirement.current_stage if uat.requirement is not None
                else stage in {"uat_test", "uat_acceptance"}
            )
            if (version_id is None or uat.version_id == version_id) and stage_matches:
                uat_by_assignee_filtered[uat.assignee_id].append(uat)

    cards: list[DeveloperWorkloadCard] = []
    overloaded_count = 0
    total_stalled = 0
    total_blocked = 0

    for dev in developers:
        all_dev_reqs = reqs_by_owner.get(dev.id, [])
        unreleased_in_flight = [r for r in all_dev_reqs if r.current_stage != "completed"]
        hands_on_reqs = [
            r for r in unreleased_in_flight if r.current_stage in ACTIVE_EXECUTION_STAGES
        ]
        unreleased_ver_codes = sorted(
            {
                r.version.code for r in unreleased_in_flight
                if r.version is not None and r.current_stage not in DEV_CAPACITY_RELEASED_STAGES
            }
        )
        active_wip_count = len(hands_on_reqs)
        total_owned_count = len(unreleased_in_flight)
        spanning_versions = len(unreleased_ver_codes)

        dev_uat_all = uat_by_assignee_all.get(dev.id, [])
        dev_uat_display = uat_by_assignee_filtered.get(dev.id, [])
        open_uat_hours_all = round(sum(u.estimated_hours for u in dev_uat_all), 1)
        cr_cnt = code_review_counts.get(dev.id, 0)
        ct_cnt = cross_test_counts.get(dev.id, 0)
        collab_load = cr_cnt + ct_cnt + len(dev_uat_all)

        is_overloaded, overload_reason, ctx_warning = evaluate_overload(
            active_wip_count,
            spanning_versions,
            collab_load_count=collab_load,
            open_uat_support_hours=open_uat_hours_all,
        )

        # Apply optional display filters
        filtered_reqs = [
            r
            for r in all_dev_reqs
            if (version_id is None or r.version_id == version_id)
            and (stage is None or r.current_stage == stage)
        ]

        stage_dist: dict[str, int] = {s: 0 for s in STAGE_ORDER}
        req_items: list[WorkloadRequirementItem] = []
        dev_stalled = 0
        dev_blocked = 0

        for req in filtered_reqs:
            if req.current_stage in stage_dist:
                stage_dist[req.current_stage] += 1
            test_schedule = evaluate_test_schedule(
                req, today=today, returned_from_uat=req.id in returned_ids,
            )
            item = _workload_item(req, ref_now, test_schedule)
            dev_stalled += int(item.is_stalled)
            dev_blocked += int(item.is_blocked)
            req_items.append(item)

        alert_items = [
            item for item in req_items
            if item.is_stalled or item.is_blocked
            or (item.test_schedule and item.test_schedule.is_alert)
        ]
        if alerts_only and not (is_overloaded or alert_items):
            continue
        displayed_reviews = visible_reviews[dev.id]
        displayed_cross_tests = visible_cross_tests[dev.id]
        displayed_collab = displayed_reviews + displayed_cross_tests + len(dev_uat_display)
        if (version_id is not None or stage is not None) and not (req_items or displayed_collab):
            continue

        if is_overloaded:
            overloaded_count += 1
        total_stalled += dev_stalled
        total_blocked += dev_blocked

        cards.append(
            DeveloperWorkloadCard(
                developer=DeveloperBrief.model_validate(dev),
                active_wip_count=active_wip_count,
                total_owned_count=total_owned_count,
                spanning_unreleased_versions=spanning_versions,
                spanning_version_codes=unreleased_ver_codes,
                is_overloaded=is_overloaded,
                overload_reason=overload_reason,
                context_switch_warning=ctx_warning,
                stage_distribution=stage_dist,
                stalled_count=dev_stalled,
                blocked_count=dev_blocked,
                code_reviewing_count=displayed_reviews,
                cross_testing_count=displayed_cross_tests,
                open_uat_support_count=len(dev_uat_display),
                open_uat_support_hours=round(
                    sum(u.estimated_hours for u in dev_uat_display), 1
                ),
                collab_load_count=displayed_collab,
                active_uat_support_items=[to_uat_support_brief(u) for u in dev_uat_display],
                active_requirements=alert_items if alerts_only and not is_overloaded else req_items,
            )
        )

    return WorkbenchWorkloadResponse(
        developers=cards,
        total_developers=len(cards),
        overloaded_developer_count=overloaded_count,
        stalled_requirement_count=total_stalled,
        blocked_requirement_count=total_blocked,
        unassigned_requirements=unassigned,
    )


def _workload_item(
    req: Requirement, now: datetime, test_schedule: TestScheduleStatus | None,
) -> WorkloadRequirementItem:
    stalled, stall_reason, dwell_wd = evaluate_stall_status(req, now=now)
    return WorkloadRequirementItem(
        id=req.id,
        external_id=req.external_id,
        title=req.title,
        version_id=req.version_id,
        version_code=req.version.code if req.version else None,
        current_stage=cast(StageName, req.current_stage),
        stage_entered_at=ensure_utc(req.stage_entered_at),
        stage_dwell_hours=compute_stage_dwell_hours(req, now=now),
        stage_dwell_workdays=dwell_wd,
        is_stalled=stalled,
        stall_reason=stall_reason,
        is_blocked=req.is_blocked,
        blocker_reason=req.blocker_reason,
        blocker_next_action=req.blocker_next_action,
        blocker_next_check_date=req.blocker_next_check_date,
        difficulty=cast(DifficultyTier | None, req.difficulty),
        difficulty_weight=req.difficulty_weight,
        xl_split_warning=req.xl_split_warning,
        reopen_count=req.reopen_count,
        repeat_reopen_review=has_recent_repeat_reopen(req.stage_events, as_of=now),
        open_defect_count=count_open_defects(req.defects),
        code_reviewer_id=req.code_reviewer_id,
        code_reviewer_name=req.code_reviewer.name if req.code_reviewer else None,
        cross_tester_id=req.cross_tester_id,
        cross_tester_name=req.cross_tester.name if req.cross_tester else None,
        planned_start_date=req.planned_start_date,
        planned_test_date=req.planned_test_date,
        test_schedule=test_schedule,
        planned_release_date=req.version_planned_release_date,
        rework_tag_counts=req.rework_tag_counts,
        rework_tag_records=[
            ReworkTagRecord.model_validate(record) for record in req.rework_tags_json
        ],
        actual_release_date=req.actual_release_date,
    )
