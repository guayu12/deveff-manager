from __future__ import annotations

from collections import Counter
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer, selectinload

from app.core.constants import map_estimation_to_difficulty
from app.core.database import get_db
from app.core.security import get_current_account, get_manager_write_db
from app.core.version_utils import classify_version_code
from app.models import Account, Requirement, ShenbingMirrorItem, SyncMergeCandidate, Version
from app.schemas import (
    LocalRequirementChoice,
    MergeBatchResolve,
    MergeBatchResponse,
    MergeCandidateResponse,
    MergeDecisionVersion,
    MergeLocalSummary,
    MergeQueueResponse,
    MergeResolve,
    MirrorItemResponse,
    SkippedPlanDates,
)
from app.services.mirror_merge_service import (
    MergeConflict,
    candidate_stage_review_reason,
    decision_token,
    mirror_revision,
    reconcile_mirror_with_workbench,
    resolve_candidate,
)
from app.services.stage_diff_service import (
    InvalidPlanDates,
    InvalidStageTimeline,
    describe_plan_date_order_issue,
)

router = APIRouter(tags=["mirror-ledger"])


@router.get("/merge-queue/summary")
def get_queue_summary(db: Session = Depends(get_db)) -> dict[str, int]:
    counts = {
        kind: count for kind, count in db.execute(
            select(SyncMergeCandidate.candidate_type, func.count())
            .where(SyncMergeCandidate.status == "pending")
            .group_by(SyncMergeCandidate.candidate_type)
        )
    }
    return {
        "pending_total": sum(counts.values()),
        "pending_new": counts.get("new_item", 0),
        "pending_conflict": counts.get("field_conflict", 0),
        "pending_missing": counts.get("missing_from_source", 0),
    }


@router.get("/merge-queue", response_model_exclude_unset=True)
def get_queue(
    status: Literal["pending", "all"] = "pending",
    include_raw: bool = False,
    db: Session = Depends(get_db),
) -> MergeQueueResponse:
    mirror_load = selectinload(SyncMergeCandidate.mirror)
    if not include_raw:
        mirror_load = mirror_load.defer(ShenbingMirrorItem.raw_json)
    stmt = select(SyncMergeCandidate).options(
        mirror_load, selectinload(SyncMergeCandidate.requirement),
    )
    if status == "pending":
        stmt = stmt.where(SyncMergeCandidate.status == "pending")
    rows = list(db.scalars(stmt.order_by(SyncMergeCandidate.id.desc())))
    kinds = {
        code: kind for code, kind in db.execute(select(Version.code, Version.version_kind))
    }
    local = db.scalars(
        select(Requirement)
        .where(
            Requirement.source_kind == "local_only",
            Requirement.is_archived.is_(False),
            Requirement.shenbing_mirror_id.is_(None),
        )
        .order_by(Requirement.id)
    )
    return MergeQueueResponse(
        **get_queue_summary(db),
        items=[
            _candidate_response(row, include_raw=include_raw, version_kinds=kinds)
            for row in rows
            if status == "all" or row.status == "pending"
        ],
        local_requirements=[LocalRequirementChoice.model_validate(req) for req in local],
    )


def _locked_candidates(db: Session, ids: set[int]) -> dict[int, SyncMergeCandidate]:
    # Acquire ledger/local locks in sync order, then re-evaluate the candidate under that lock.
    reconcile_mirror_with_workbench(db)
    return {
        row.id: row
        for row in db.scalars(
            select(SyncMergeCandidate)
            .where(SyncMergeCandidate.id.in_(ids))
            .order_by(SyncMergeCandidate.id)
            .with_for_update()
        )
    }


def _merge_error(
    db: Session,
    status_code: int,
    ids: set[int],
    message: str = "待确认项已变化，请刷新并重新确认。",
) -> HTTPException:
    items = {
        candidate_id: (external_id, title)
        for candidate_id, external_id, title in db.execute(
            select(SyncMergeCandidate.id, ShenbingMirrorItem.external_id, ShenbingMirrorItem.title)
            .join(SyncMergeCandidate.mirror)
            .where(SyncMergeCandidate.id.in_(ids))
        )
    }
    detail: dict[str, Any] = {
        "message": message,
        "candidate_ids": sorted(ids),
        "offending_items": [
            {
                "candidate_id": candidate_id,
                "external_id": items[candidate_id][0] if candidate_id in items else None,
                "title": items[candidate_id][1] if candidate_id in items else None,
                "reason": message,
            }
            for candidate_id in sorted(ids)
        ],
    }
    if len(ids) == 1:
        detail["candidate_id"] = next(iter(ids))
    return HTTPException(status_code, detail)


def _matches(row: SyncMergeCandidate | None, version: MergeDecisionVersion | None) -> bool:
    return (
        row is not None and row.status == "pending" and version is not None
        and (row.requirement.row_version if row.requirement else None)
        == version.expected_local_row_version
        and version.decision_token == decision_token(row)
    )


@router.post("/merge-queue/batch-resolve")
def batch_resolve(
    payload: MergeBatchResolve,
    db: Session = Depends(get_manager_write_db),
    account: Account = Depends(get_current_account),
) -> MergeBatchResponse:
    ids = set(payload.candidate_ids)
    row_id: int | None = None
    skipped: list[SkippedPlanDates] = []
    try:
        counts = Counter(payload.candidate_ids)
        duplicates = {key for key, count in counts.items() if count > 1}
        if duplicates:
            raise _merge_error(db, 409, duplicates, "批量请求包含重复待确认项。")
        rows = _locked_candidates(db, ids)
        invalid = {key for key in ids if not _matches(
            rows.get(key), payload.expected_decisions.get(key),
        )}
        if invalid:
            raise _merge_error(db, 409, invalid)
        pending_review = {row.id for row in rows.values() if candidate_stage_review_reason(row)}
        if pending_review:
            raise _merge_error(db, 409, pending_review, "来源状态待人工核对，请逐条处理。")
        for row in rows.values():
            row_id = row.id
            if warning := resolve_candidate(db, row, payload.action, account_id=account.id):
                skipped.append(SkippedPlanDates(
                    candidate_id=row.id, external_id=row.mirror.external_id,
                    title=row.mirror.title, warning=warning,
                ))
        reconcile_mirror_with_workbench(db)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except InvalidPlanDates as exc:
        db.rollback()
        raise _merge_error(db, 422, {row_id} if row_id is not None else ids, str(exc)) from exc
    except (MergeConflict, IntegrityError, InvalidStageTimeline) as exc:
        db.rollback()
        raise _merge_error(
            db, 409, {row_id} if row_id is not None else ids, _conflict_detail(exc),
        ) from exc
    return MergeBatchResponse(resolved_count=len(ids), plan_dates_skipped_items=skipped)


def _conflict_detail(exc: Exception) -> str:
    if isinstance(exc, (MergeConflict, InvalidStageTimeline)):
        return str(exc)
    return "数据已变化，请刷新并重新确认。"


@router.post(
    "/merge-queue/{candidate_id}/resolve",
    response_model_exclude_unset=True,
)
def resolve(
    candidate_id: Annotated[int, Path(ge=1)],
    payload: MergeResolve,
    db: Session = Depends(get_manager_write_db),
    account: Account = Depends(get_current_account),
) -> MergeCandidateResponse:
    if candidate_id >= 2**63:
        raise HTTPException(404, "待确认项不存在。")
    try:
        row = _locked_candidates(db, {candidate_id}).get(candidate_id)
        if row is None or not _matches(row, payload):
            raise _merge_error(db, 409, {candidate_id})
        if payload.action == "link_existing":
            target = (db.get(Requirement, payload.target_requirement_id)
                      if payload.target_requirement_id is not None else None)
            if target is None or target.row_version != payload.expected_target_row_version:
                raise _merge_error(
                    db, 409, {candidate_id}, "关联目标已变化，请重新选择本地任务。",
                )
        warning = resolve_candidate(
            db,
            row,
            payload.action,
            account_id=account.id,
            target_requirement_id=payload.target_requirement_id,
            fields=payload.apply_fields
            if payload.action == "link_existing"
            else payload.selected_fields,
            note=payload.resolved_note,
            migrate_open_children=payload.migrate_open_children,
            treat_as_correction=payload.treat_as_correction,
        )
        reconcile_mirror_with_workbench(db)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except InvalidPlanDates as exc:
        db.rollback()
        raise _merge_error(db, 422, {candidate_id}, str(exc)) from exc
    except (MergeConflict, IntegrityError, InvalidStageTimeline) as exc:
        db.rollback()
        raise _merge_error(db, 409, {candidate_id}, _conflict_detail(exc)) from exc
    response = _candidate_response(row)
    if warning:
        response.plan_date_skipped_warning = warning
    return response


def _mirror_response(
    row: ShenbingMirrorItem, *, include_raw: bool, local: Requirement | None = None,
) -> MirrorItemResponse:
    excluded = {"revision", "plan_date_warning", "mapped_difficulty"}
    if not include_raw:
        excluded.update(("raw_json", "raw_activity_json"))
    return MirrorItemResponse.model_validate({
        **{field: getattr(row, field) for field in MirrorItemResponse.model_fields
           if field not in excluded},
        "revision": mirror_revision(row, local=local),
        "mapped_difficulty": map_estimation_to_difficulty(row.estimation),
        "plan_date_warning": describe_plan_date_order_issue(
            row.planned_start_date, row.planned_test_date,
        ),
    })


def _candidate_response(
    row: SyncMergeCandidate, *, include_raw: bool = False,
    version_kinds: dict[str, str] | None = None,
) -> MergeCandidateResponse:
    local = MergeLocalSummary.model_validate(row.requirement) if row.requirement else None
    code = row.mirror.version_code
    kind = (version_kinds or {}).get(code or "") or classify_version_code(code)[0]
    stage_review_reason = candidate_stage_review_reason(row)
    return MergeCandidateResponse.model_validate({
        **{field: getattr(row, field) for field in MergeCandidateResponse.model_fields
           if field not in {
               "mirror", "local", "decision_token", "expected_local_row_version",
               "needs_manual_stage", "stage_review_reason", "is_historical",
               "plan_date_skipped_warning",
           }},
        "needs_manual_stage": stage_review_reason is not None,
        "stage_review_reason": stage_review_reason,
        "is_historical": (
            row.mirror.is_completed_or_archived or row.mirror.mapped_stage == "completed"
            or kind == "closed_backlog" or row.mirror.version_status == "released"
        ),
        "mirror": _mirror_response(row.mirror, include_raw=include_raw, local=row.requirement),
        "local": local,
        "decision_token": decision_token(row),
        "expected_local_row_version": local.row_version if local else None,
    })


@router.get("/mirror-items", response_model_exclude_unset=True)
def list_mirror_items(
    linked_status: Literal["all", "unlinked", "linked", "ignored"] = "all",
    q: str = "",
    db: Session = Depends(get_db),
) -> list[MirrorItemResponse]:
    linked = (
        select(Requirement.id)
        .where(Requirement.shenbing_mirror_id == ShenbingMirrorItem.id)
        .exists()
    )
    stmt = select(ShenbingMirrorItem).options(defer(ShenbingMirrorItem.raw_json))
    if linked_status == "ignored":
        stmt = stmt.where(ShenbingMirrorItem.is_ignored.is_(True))
    elif linked_status == "linked":
        stmt = stmt.where(linked)
    elif linked_status == "unlinked":
        stmt = stmt.where(
            ~linked,
            ShenbingMirrorItem.is_ignored.is_(False),
            ShenbingMirrorItem.sync_state == "active",
        )
    if q.strip():
        term = q.strip()
        stmt = stmt.where(
            or_(
                ShenbingMirrorItem.external_id.icontains(term, autoescape=True),
                ShenbingMirrorItem.title.icontains(term, autoescape=True),
            )
        )
    return [
        _mirror_response(row, include_raw=False)
        for row in db.scalars(stmt.order_by(ShenbingMirrorItem.external_id))
    ]
