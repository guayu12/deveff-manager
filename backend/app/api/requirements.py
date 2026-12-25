from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.constants import (
    DEV_CAPACITY_RELEASED_STAGES,
    DIFFICULTY_WEIGHTS,
    DefectSeverity,
    DefectStageFound,
    DefectStatus,
    DifficultyTier,
    ReworkTagEntry,
    StageName,
    map_estimation_to_difficulty,
)
from app.core.database import get_db
from app.core.security import get_current_account, get_manager_write_db
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.models import (
    Account,
    Defect,
    Requirement,
    RequirementStageEvent,
    ShenbingMirrorItem,
    SyncMergeCandidate,
    UatSupportItem,
    UserIdentity,
    Version,
)
from app.schemas import (
    DefectCreateRequest,
    DefectResponse,
    LocalRequirementChoice,
    LocalRequirementCreate,
    MirrorLinkRequest,
    MirrorSummary,
    RequirementDetailResponse,
    RequirementPatchRequest,
    RequirementTimelineResponse,
    ReworkTagCreate,
    ReworkTagRecord,
    StageEventResponse,
)
from app.services.mirror_merge_service import (
    LocalRequirement,
    MergeConflict,
    change_requirement_version,
    create_local_requirement,
    link_shenbing,
    mirror_revision,
    reconcile_mirror_with_workbench,
    resolve_candidate,
)
from app.services.quality_service import (
    compute_stage_durations_hours,
    compute_stage_dwell_hours,
    count_open_defects,
    create_defect_for_requirement,
    evaluate_stall_status,
    has_recent_repeat_reopen,
)
from app.services.stage_diff_service import (
    InvalidPlanDates,
    InvalidStageTimeline,
    apply_stage_transition,
    describe_plan_date_order_issue,
    read_uat_returns,
    validate_plan_dates,
)
from app.services.test_schedule_service import effective_test_date, evaluate_test_schedule
from app.services.uat_support_service import to_uat_support_response

router = APIRouter(prefix="/requirements", tags=["requirements"])

XL_SPLIT_ADVICE = "当前难度为 XL（系数 5.0），建议拆分为多个 S/M 子需求后再进入开发。"


def _load_requirement_or_404(
    db: Session,
    requirement_id: int,
    *,
    populate_existing: bool = False,
) -> Requirement:
    stmt = (
        select(Requirement)
        .where(Requirement.id == requirement_id)
        .options(
            selectinload(Requirement.version),
            selectinload(Requirement.owner),
            selectinload(Requirement.code_reviewer),
            selectinload(Requirement.cross_tester),
            selectinload(Requirement.stage_events).selectinload(RequirementStageEvent.actor),
            selectinload(Requirement.defects).selectinload(Defect.reporter),
            selectinload(Requirement.defects).selectinload(Defect.assignee),
            selectinload(Requirement.uat_support_items).selectinload(UatSupportItem.assignee),
            selectinload(Requirement.uat_support_items).selectinload(UatSupportItem.version),
            selectinload(Requirement.uat_support_items).selectinload(UatSupportItem.requirement),
        )
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    req = db.scalar(stmt)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Requirement {requirement_id} not found",
        )
    return req


def _to_requirement_detail(
    req: Requirement, db: Session, *, manager: bool = True,
) -> RequirementDetailResponse:
    now = utcnow()
    returned_from_uat = (
        req.current_stage not in DEV_CAPACITY_RELEASED_STAGES
        and req.id in read_uat_returns(db, [req.id])
    )
    timing = evaluate_test_schedule(
        req, today=business_today(now), returned_from_uat=returned_from_uat,
    )
    initial_test = effective_test_date(
        req.initial_planned_start_date, req.initial_planned_test_date,
    )
    stalled, stall_reason, dwell_wd = evaluate_stall_status(req, now=now)
    mirror = req.shenbing_mirror if manager else None
    summary = None
    if mirror is not None:
        has_conflict = db.scalar(select(SyncMergeCandidate.id).where(
            SyncMergeCandidate.mirror_item_id == mirror.id,
            SyncMergeCandidate.status == "pending",
            SyncMergeCandidate.candidate_type == "field_conflict",
        )) is not None
        summary = MirrorSummary(
            raw_stage=mirror.raw_stage, mapped_stage=cast(StageName | None, mirror.mapped_stage),
            owner_name=mirror.owner_name, version_code=mirror.version_code,
            estimation=mirror.estimation,
            mapped_difficulty=map_estimation_to_difficulty(mirror.estimation),
            last_synced_at=mirror.last_synced_at, has_pending_conflict=has_conflict,
            plan_date_warning=describe_plan_date_order_issue(
                mirror.planned_start_date, mirror.planned_test_date,
            ),
        )
    return RequirementDetailResponse(
        source_kind=cast(Literal["linked_shenbing", "local_only"], req.source_kind),
        local_code=req.local_code, shenbing_mirror_id=mirror.id if mirror else None,
        mirror_summary=summary,
        id=req.id,
        external_id=req.external_id,
        title=req.title,
        summary=req.summary,
        version_id=req.version_id,
        version_code=req.version.code if req.version else None,
        current_stage=cast(StageName, req.current_stage),
        stage_entered_at=ensure_utc(req.stage_entered_at),
        stage_dwell_hours=compute_stage_dwell_hours(req, now=now),
        stage_dwell_workdays=dwell_wd,
        is_stalled=stalled,
        stall_reason=stall_reason,
        owner_id=req.owner_id,
        owner_name=req.owner.name if req.owner else None,
        code_reviewer_id=req.code_reviewer_id,
        code_reviewer_name=req.code_reviewer.name if req.code_reviewer else None,
        cross_tester_id=req.cross_tester_id,
        cross_tester_name=req.cross_tester.name if req.cross_tester else None,
        planned_start_date=req.planned_start_date,
        planned_test_date=req.planned_test_date,
        test_schedule=timing,
        actual_test_at=req.actual_test_at,
        initial_test_delta_days=(timing.actual_date - initial_test).days
        if timing.actual_date and initial_test and initial_test != timing.planned_date else None,
        planned_release_date=req.version_planned_release_date,
        rework_tag_counts=req.rework_tag_counts,
        rework_tag_records=[ReworkTagRecord.model_validate(row) for row in req.rework_tags_json],
        initial_planned_start_date=req.initial_planned_start_date,
        initial_planned_test_date=req.initial_planned_test_date,
        actual_release_date=req.actual_release_date,
        local_schedule_override=req.local_schedule_override if manager else None,
        difficulty=cast(DifficultyTier, req.difficulty) if req.difficulty is not None else None,
        difficulty_weight=req.difficulty_weight,
        xl_split_warning=req.xl_split_warning,
        xl_split_advice=XL_SPLIT_ADVICE if req.xl_split_warning else None,
        is_blocked=req.is_blocked,
        blocker_reason=req.blocker_reason,
        blocker_next_action=req.blocker_next_action,
        blocker_next_check_date=req.blocker_next_check_date,
        reopen_count=req.reopen_count,
        repeat_reopen_review=has_recent_repeat_reopen(req.stage_events, as_of=now),
        row_version=req.row_version if manager else None,
        source_url=req.source_url,
        last_synced_at=ensure_utc(req.last_synced_at) if manager and req.last_synced_at else None,
        open_defect_count=count_open_defects(req.defects),
    )


def _to_defect_response(defect: Defect) -> DefectResponse:
    return DefectResponse(
        id=defect.id,
        requirement_id=defect.requirement_id,
        version_id=defect.version_id,
        stage_found=cast(DefectStageFound, defect.stage_found),
        severity=cast(DefectSeverity, defect.severity),
        title=defect.title,
        description=defect.description,
        reporter_id=defect.reporter_id,
        reporter_name=defect.reporter.name if defect.reporter else None,
        assignee_id=defect.assignee_id,
        assignee_name=defect.assignee.name if defect.assignee else None,
        status=cast(DefectStatus, defect.status),
        is_hotfix=defect.is_hotfix,
        created_at=ensure_utc(defect.created_at),
        resolved_at=ensure_utc(defect.resolved_at) if defect.resolved_at else None,
    )


@router.get("", response_model=list[LocalRequirementChoice])
def list_requirements(
    q: str = "",
    unassigned_only: bool = False,
    source_kind: Literal["local_only", "linked_shenbing"] | None = None,
    include_archived: bool = False,
    db: Session = Depends(get_db),
    account: Account = Depends(get_current_account),
) -> list[LocalRequirementChoice]:
    stmt = select(Requirement)
    if not include_archived:
        stmt = stmt.where(Requirement.is_archived.is_(False))
    if unassigned_only:
        stmt = stmt.where(Requirement.owner_id.is_(None))
    if source_kind is not None:
        stmt = stmt.where(Requirement.source_kind == source_kind)
    if term := q.strip():
        stmt = stmt.where(or_(
            Requirement.external_id.icontains(term, autoescape=True),
            Requirement.local_code.icontains(term, autoescape=True),
            Requirement.title.icontains(term, autoescape=True),
        ))
    items = [LocalRequirementChoice.model_validate(req) for req in db.scalars(
        stmt.order_by(Requirement.id.desc())
    )]
    if account.role == "member":
        for item in items:
            item.row_version = None
    return items


@router.post("", status_code=201)
def post_local_requirement(
    payload: LocalRequirementCreate, db: Session = Depends(get_manager_write_db),
) -> RequirementDetailResponse:
    try:
        if payload.owner_id is not None and db.get(UserIdentity, payload.owner_id) is None:
            raise HTTPException(404, "主开发不存在。")
        if payload.version_id is not None and db.get(Version, payload.version_id) is None:
            raise HTTPException(404, "版本不存在。")
        req = create_local_requirement(db, LocalRequirement(**payload.model_dump()))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "本地任务编号已变化，请重试。") from exc
    return _to_requirement_detail(req, db)


@router.post("/{requirement_id}/link-shenbing")
def post_link_shenbing(
    requirement_id: int, payload: MirrorLinkRequest, db: Session = Depends(get_manager_write_db),
    account: Account = Depends(get_current_account),
) -> RequirementDetailResponse:
    try:
        reconcile_mirror_with_workbench(db)
        req = _load_requirement_or_404(db, requirement_id)
        if (
            payload.expected_row_version is not None
            and req.row_version != payload.expected_row_version
        ):
            raise MergeConflict("本地需求已变化，请刷新后重试。")
        mirror = db.get(ShenbingMirrorItem, payload.mirror_item_id)
        if mirror is None:
            raise HTTPException(404, "镜像需求不存在。")
        expected = payload.expected_mirror_signature
        if expected is not None and mirror_revision(mirror) != expected:
            raise MergeConflict("神兵镜像已变化，请刷新后重新选择。")
        candidate = db.scalar(select(SyncMergeCandidate).where(
            SyncMergeCandidate.mirror_item_id == mirror.id,
            SyncMergeCandidate.candidate_type == "new_item",
            SyncMergeCandidate.status == "pending",
        ))
        if candidate is not None:
            resolve_candidate(
                db, candidate, "link_existing", account_id=account.id, target_requirement_id=req.id,
                fields=payload.apply_mirror_fields,
                migrate_open_children=payload.migrate_open_children,
                treat_as_correction=payload.treat_as_correction,
            )
        else:
            link_shenbing(
                db, req, mirror, payload.apply_mirror_fields,
                migrate_open_children=payload.migrate_open_children,
                treat_as_correction=payload.treat_as_correction,
            )
        reconcile_mirror_with_workbench(db)
        db.commit()
    except InvalidPlanDates as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    except (MergeConflict, IntegrityError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, MergeConflict) else "关联已变化，请刷新后重试。"
        raise HTTPException(409, detail) from exc
    return _to_requirement_detail(_load_requirement_or_404(
        db, requirement_id, populate_existing=True,
    ), db)


@router.get("/{requirement_id}", response_model=RequirementDetailResponse)
def get_requirement(
    requirement_id: int,
    db: Session = Depends(get_db),
    account: Account = Depends(get_current_account),
) -> RequirementDetailResponse:
    req = _load_requirement_or_404(db, requirement_id)
    return _to_requirement_detail(req, db, manager=account.role == "manager")


@router.patch("/{requirement_id}", response_model=RequirementDetailResponse)
def patch_requirement(
    requirement_id: int,
    payload: RequirementPatchRequest,
    db: Session = Depends(get_manager_write_db),
) -> RequirementDetailResponse:
    req = _load_requirement_or_404(db, requirement_id)
    fields_set = payload.model_fields_set

    # Optimistic concurrency guards (P1-04 / P1-7)
    if (
        payload.expected_row_version is not None
        and req.row_version != payload.expected_row_version
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"数据版本冲突（当前版本 v{req.row_version}，"
                f"提交基于 v{payload.expected_row_version}），"
                "请刷新需求详情后重试。"
            ),
        )
    if payload.expected_stage is not None and req.current_stage != payload.expected_stage:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"阶段状态已变更（当前为 {req.current_stage}，"
                f"提交基于 {payload.expected_stage}），"
                "请刷新后确认再修改。"
            ),
        )

    if payload.actual_test_at is not None and payload.actual_test_at > utcnow():
        raise HTTPException(422, "实际提测时间不能晚于当前时间。")

    if payload.actor_id is not None and db.get(UserIdentity, payload.actor_id) is None:
        raise HTTPException(status_code=400, detail=f"Actor {payload.actor_id} not found")

    if "difficulty" in fields_set:
        if payload.difficulty is None:
            req.difficulty = None
            req.difficulty_weight = None
            req.xl_split_warning = False
        else:
            req.difficulty = payload.difficulty
            req.difficulty_weight = DIFFICULTY_WEIGHTS[payload.difficulty]
            req.xl_split_warning = payload.difficulty == "XL"

    if "version_id" in fields_set:
        version = (
            db.get(Version, payload.version_id) if payload.version_id is not None else None
        )
        if payload.version_id is not None and version is None:
            raise HTTPException(404, "版本不存在。")
        change_requirement_version(
            db, req, version, migrate_open_children=payload.migrate_open_children,
        )

    if "owner_id" in fields_set:
        if payload.owner_id is not None and db.get(UserIdentity, payload.owner_id) is None:
            raise HTTPException(status_code=400, detail=f"Owner {payload.owner_id} not found")
        req.owner_id = payload.owner_id

    if "code_reviewer_id" in fields_set:
        if (
            payload.code_reviewer_id is not None
            and db.get(UserIdentity, payload.code_reviewer_id) is None
        ):
            raise HTTPException(
                status_code=400,
                detail=f"Code reviewer {payload.code_reviewer_id} not found",
            )
        req.code_reviewer_id = payload.code_reviewer_id
        req.local_schedule_override = True

    if "cross_tester_id" in fields_set:
        if (
            payload.cross_tester_id is not None
            and db.get(UserIdentity, payload.cross_tester_id) is None
        ):
            raise HTTPException(
                status_code=400, detail=f"Cross tester {payload.cross_tester_id} not found"
            )
        req.cross_tester_id = payload.cross_tester_id
        req.local_schedule_override = True

    eff_start = (
        payload.planned_start_date
        if "planned_start_date" in fields_set
        else req.planned_start_date
    )
    eff_test = (
        payload.planned_test_date
        if "planned_test_date" in fields_set
        else req.planned_test_date
    )
    if fields_set.intersection({"planned_start_date", "planned_test_date"}):
        try:
            validate_plan_dates(eff_start, eff_test)
        except InvalidPlanDates as exc:
            raise HTTPException(422, str(exc)) from exc

    if "planned_start_date" in fields_set:
        req.planned_start_date = payload.planned_start_date
        if req.initial_planned_start_date is None and payload.planned_start_date is not None:
            req.initial_planned_start_date = payload.planned_start_date
        req.local_schedule_override = True
    if "planned_test_date" in fields_set:
        req.planned_test_date = payload.planned_test_date
        if req.initial_planned_test_date is None and payload.planned_test_date is not None:
            req.initial_planned_test_date = payload.planned_test_date
        req.local_schedule_override = True
    if "actual_release_date" in fields_set:
        req.actual_release_date = payload.actual_release_date
    if "actual_test_at" in fields_set:
        req.actual_test_at = payload.actual_test_at

    # External blocker governance
    if "is_blocked" in fields_set and payload.is_blocked is not None:
        req.is_blocked = payload.is_blocked
        if not payload.is_blocked:
            req.blocker_reason = None
            req.blocker_next_action = None
            req.blocker_next_check_date = None
    if "blocker_reason" in fields_set:
        req.blocker_reason = payload.blocker_reason.strip() if payload.blocker_reason else None
    if "blocker_next_action" in fields_set:
        req.blocker_next_action = (
            payload.blocker_next_action.strip() if payload.blocker_next_action else None
        )
    if "blocker_next_check_date" in fields_set:
        req.blocker_next_check_date = payload.blocker_next_check_date

    stage_changed = False
    if payload.current_stage is not None and payload.current_stage != req.current_stage:
        now = utcnow()
        try:
            stage_changed, _ = apply_stage_transition(
                db,
                req,
                payload.current_stage,
                source="manual",
                occurred_at=now,
                observed_at=now,
                data_confidence="confirmed",
                actor_id=payload.actor_id,
                note=payload.note or "工作台人工状态修订",
                record_actual_test="actual_test_at" not in fields_set,
            )
        except InvalidStageTimeline as exc:
            raise HTTPException(409, str(exc)) from exc

    if not stage_changed:
        req.row_version += 1
    req.updated_at = utcnow()
    if req.shenbing_mirror_id is not None:
        db.flush()
        db.expire(req, ["owner", "version"])
        reconcile_mirror_with_workbench(db)
    db.commit()

    # populate_existing=True prevents stale owner_name/code_reviewer_name after commit (P1-17)
    refreshed = _load_requirement_or_404(db, requirement_id, populate_existing=True)
    return _to_requirement_detail(refreshed, db)


def _lock_rework_requirement(
    db: Session, requirement_id: int, expected_row_version: int | None,
) -> Requirement:
    req = db.scalar(
        select(Requirement).where(Requirement.id == requirement_id).with_for_update()
    )
    if req is None:
        raise HTTPException(404, "需求不存在。")
    if expected_row_version is not None and req.row_version != expected_row_version:
        raise HTTPException(409, "需求已变化，请刷新后再记录返工。")
    return req


def _save_rework_tags(
    db: Session, req: Requirement, records: list[ReworkTagEntry], now: datetime,
) -> RequirementDetailResponse:
    req.rework_tags_json = records
    req.row_version += 1
    req.updated_at = now
    db.commit()
    return _to_requirement_detail(req, db)


@router.post("/{requirement_id}/rework-tags", status_code=201)
def add_rework_tag(
    requirement_id: int, payload: ReworkTagCreate, db: Session = Depends(get_manager_write_db),
) -> RequirementDetailResponse:
    req = _lock_rework_requirement(db, requirement_id, payload.expected_row_version)
    now = utcnow()
    entry: ReworkTagEntry = {
        "id": uuid4().hex,
        "tag": payload.tag,
        "recorded_at": now.isoformat(),
        "note": payload.note.strip(),
    }
    return _save_rework_tags(db, req, [*req.rework_tags_json, entry], now)


@router.delete("/{requirement_id}/rework-tags/{tag_record_id}")
def undo_rework_tag(
    requirement_id: int, tag_record_id: str,
    expected_row_version: Annotated[int | None, Query(ge=1)] = None,
    db: Session = Depends(get_manager_write_db),
) -> RequirementDetailResponse:
    req = _lock_rework_requirement(db, requirement_id, expected_row_version)
    records = req.rework_tags_json
    selected = next((record for record in records if record["id"] == tag_record_id), None)
    if selected is None:
        raise HTTPException(404, "返工记录不存在。")
    latest = next(record for record in reversed(records) if record["tag"] == selected["tag"])
    if latest["id"] != tag_record_id:
        raise HTTPException(409, "只能撤销该类最新一次返工。")
    return _save_rework_tags(
        db, req, [record for record in records if record["id"] != tag_record_id], utcnow(),
    )


@router.get("/{requirement_id}/timeline", response_model=RequirementTimelineResponse)
def get_requirement_timeline(
    requirement_id: int,
    db: Session = Depends(get_db),
    account: Account = Depends(get_current_account),
) -> RequirementTimelineResponse:
    req = _load_requirement_or_404(db, requirement_id)
    durations = compute_stage_durations_hours(req, req.stage_events)
    events = [
        StageEventResponse(
            id=ev.id,
            requirement_id=ev.requirement_id,
            from_stage=ev.from_stage,
            to_stage=ev.to_stage,
            raw_stage=ev.raw_stage,
            event_type=ev.event_type,
            source=ev.source,
            data_confidence=ev.data_confidence,
            actor_id=ev.actor_id,
            actor_name=ev.actor.name if ev.actor else None,
            occurred_at=ensure_utc(ev.occurred_at),
            observed_at=ensure_utc(ev.observed_at),
            source_occurred_at=ev.source_occurred_at,
            note=ev.note,
        )
        for ev in req.stage_events
    ]
    defects = [_to_defect_response(d) for d in req.defects]
    uat_items = [to_uat_support_response(u) for u in req.uat_support_items]
    return RequirementTimelineResponse(
        requirement=_to_requirement_detail(req, db, manager=account.role == "manager"),
        stage_durations_hours=durations,
        events=events,
        defects=defects,
        uat_support_items=uat_items,
    )


@router.post(
    "/{requirement_id}/defects",
    response_model=DefectResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_requirement_defect(
    requirement_id: int,
    payload: DefectCreateRequest,
    db: Session = Depends(get_manager_write_db),
) -> DefectResponse:
    req = _load_requirement_or_404(db, requirement_id)
    try:
        defect = create_defect_for_requirement(db, req, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    loaded = db.scalar(
        select(Defect)
        .where(Defect.id == defect.id)
        .options(selectinload(Defect.reporter), selectinload(Defect.assignee))
        .execution_options(populate_existing=True)
    )
    assert loaded is not None
    return _to_defect_response(loaded)
