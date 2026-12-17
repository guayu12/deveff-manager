from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.collector.base import ScrapedRequirement
from app.collector.identity import resolve_or_create_user
from app.core.constants import (
    DIFFICULTY_WEIGHTS,
    STAGE_INDEX,
    VALID_VERSION_STATUSES,
    DataConfidence,
)
from app.core.redaction import sanitize_url
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.core.version_utils import classify_version_code
from app.models import CollaborationCredit, Requirement, RequirementStageEvent, Version

TransitionKind = Literal["noop", "forward", "regression", "reopen"]


@dataclass(slots=True)
class SyncDiffSummary:
    total_fetched: int = 0
    created_count: int = 0
    updated_count: int = 0
    reopen_detected_count: int = 0


def classify_stage_transition(
    from_stage: str,
    to_stage: str,
    *,
    needs_regression: bool = False,
) -> TransitionKind:
    """Explicit 8-stage transition classifier.

    Canonical 8 stages (exact order):
      clarification (0) -> development (1) -> self_test (2) -> cross_test (3)
      -> code_review (4) -> code_review_fix (5) -> uat_test (6) -> prd_release (7)

    Rules:
    - Same stage -> `noop`.
    - Any forward progression (STAGE_INDEX[to] > STAGE_INDEX[from]) -> `forward`
      (e.g. `code_review -> code_review_fix`, `cross_test -> code_review_fix` across sync gap).
    - `code_review_fix -> cross_test` when `needs_regression=True` -> `regression`
      (normal post-CR regression verification, NOT penalized as self-test failure).
    - Any backward transition (STAGE_INDEX[to] < STAGE_INDEX[from]) -> `reopen`
      (covers cross_test -> development, code_review -> development, uat_test -> development/cr_fix,
       prd_release -> earlier rollback).
    """
    if from_stage == to_stage:
        return "noop"

    from_idx = STAGE_INDEX.get(from_stage)
    to_idx = STAGE_INDEX.get(to_stage)
    if from_idx is None or to_idx is None:
        raise ValueError(f"Invalid stage transition: {from_stage!r} -> {to_stage!r}")

    if to_idx > from_idx:
        return "forward"

    if from_stage == "code_review_fix" and to_stage == "cross_test" and needs_regression:
        return "regression"

    return "reopen"


def is_reopen_transition(
    from_stage: str,
    to_stage: str,
    *,
    needs_regression: bool = False,
) -> bool:
    """Convenience boolean wrapper around `classify_stage_transition`."""
    return (
        classify_stage_transition(from_stage, to_stage, needs_regression=needs_regression)
        == "reopen"
    )


def _record_stage_collaboration_credit(
    db: Session,
    req: Requirement,
    *,
    from_stage: str,
    to_stage: str,
    ts: datetime,
) -> None:
    """Auto-record traceable non-coding credit on clean forward exit from cross_test/code_review."""
    if from_stage == "cross_test" and STAGE_INDEX.get(to_stage, -1) > STAGE_INDEX["cross_test"]:
        if req.cross_tester_id is not None:
            exists = db.scalar(
                select(CollaborationCredit).where(
                    CollaborationCredit.requirement_id == req.id,
                    CollaborationCredit.user_id == req.cross_tester_id,
                    CollaborationCredit.credit_type == "cross_test",
                    CollaborationCredit.source_type == "stage_event",
                )
            )
            if exists is None:
                db.add(
                    CollaborationCredit(
                        user_id=req.cross_tester_id,
                        requirement_id=req.id,
                        credit_type="cross_test",
                        source_type="stage_event",
                        source_ref_id=req.id,
                        weight=1.0,
                        is_valid=True,
                        description=(
                            f"[{req.external_id}] 完成交叉测试流转推进（{from_stage} → {to_stage}）"
                        ),
                        recorded_at=ts,
                    )
                )
    elif (
        from_stage == "code_review"
        and STAGE_INDEX.get(to_stage, -1) > STAGE_INDEX["code_review"]
        and req.code_reviewer_id is not None
    ):
        exists = db.scalar(
            select(CollaborationCredit).where(
                CollaborationCredit.requirement_id == req.id,
                CollaborationCredit.user_id == req.code_reviewer_id,
                CollaborationCredit.credit_type == "code_review",
                CollaborationCredit.source_type == "stage_event",
            )
        )
        if exists is None:
            db.add(
                CollaborationCredit(
                    user_id=req.code_reviewer_id,
                    requirement_id=req.id,
                    credit_type="code_review",
                    source_type="stage_event",
                    source_ref_id=req.id,
                    weight=1.0,
                    is_valid=True,
                    description=(
                        f"[{req.external_id}] 完成代码评审流转推进（{from_stage} → {to_stage}）"
                    ),
                    recorded_at=ts,
                )
            )


class InvalidPlanDates(ValueError):
    pass


class InvalidStageTimeline(ValueError):
    pass


def validate_plan_dates(*dates: date | None) -> None:
    known = [value for value in dates if value is not None]
    if known != sorted(known):
        raise InvalidPlanDates("计划日期应按开始、提测、上线顺序填写。")


def effective_stage_time(
    observed_at: datetime,
    requested_at: datetime | None,
    *,
    latest_local_at: datetime | None = None,
) -> datetime:
    observed_at = ensure_utc(observed_at)
    if latest_local_at is not None and latest_local_at > observed_at:
        raise InvalidStageTimeline("本地已有未来阶段记录，请先核对时钟和历史事件。")
    if requested_at is not None:
        requested_at = ensure_utc(requested_at)
        if requested_at <= observed_at and (
            latest_local_at is None or latest_local_at <= requested_at
        ):
            return requested_at
    return observed_at


def latest_local_stage_time(db: Session, req: Requirement) -> datetime:
    latest_event = db.scalar(
        select(func.max(RequirementStageEvent.occurred_at))
        .where(
            RequirementStageEvent.requirement_id == req.id,
            RequirementStageEvent.event_type != "evidence_backfill",
        )
    )
    return max(
        ensure_utc(value)
        for value in (latest_event, req.stage_entered_at)
        if value is not None
    )


def apply_stage_transition(
    db: Session,
    req: Requirement,
    new_stage: str,
    *,
    source: str,
    occurred_at: datetime | None = None,
    observed_at: datetime | None = None,
    data_confidence: DataConfidence = "observed_diff",
    raw_stage: str | None = None,
    actor_id: int | None = None,
    source_occurred_at: datetime | None = None,
    note: str | None = None,
    baseline_import: bool = False,
    source_observation: str | None = None,
    source_evidence: str | None = None,
    treat_as_correction: bool = False,
) -> tuple[bool, bool]:
    """Append stage transition event(s) without ever updating or deleting historical rows.

    Returns `(stage_changed, was_reopen)`.
    """
    old_stage = req.current_stage
    kind = classify_stage_transition(
        old_stage, new_stage, needs_regression=bool(req.needs_regression)
    )
    if kind == "noop":
        return False, False

    obs_ts = ensure_utc(observed_at or utcnow())
    latest_local_at = latest_local_stage_time(db, req)
    occ_ts = effective_stage_time(obs_ts, occurred_at, latest_local_at=latest_local_at)
    if source_occurred_at is not None and occ_ts != ensure_utc(source_occurred_at):
        note = "神兵动态时间作为证据保留，本地阶段按确认时间生效。"

    was_reopen = kind == "reopen" and not (baseline_import or treat_as_correction)
    if baseline_import or treat_as_correction:
        db.add(RequirementStageEvent(
            requirement_id=req.id, from_stage=old_stage, to_stage=new_stage, raw_stage=raw_stage,
            event_type="baseline_import" if baseline_import else "correction",
            source=source, data_confidence=data_confidence, actor_id=actor_id,
            occurred_at=occ_ts, observed_at=obs_ts, source_occurred_at=source_occurred_at,
            source_observation=source_observation, source_evidence=source_evidence,
            note=note,
        ))
    elif kind == "reopen":
        db.add(
            RequirementStageEvent(
                requirement_id=req.id,
                from_stage=old_stage,
                to_stage=new_stage,
                raw_stage=raw_stage,
                event_type="reopen",
                source=source,
                data_confidence=data_confidence,
                actor_id=actor_id,
                occurred_at=occ_ts,
                observed_at=obs_ts,
                source_occurred_at=source_occurred_at,
                note=note or f"打回返工：{old_stage} -> {new_stage}",
            )
        )
        req.reopen_count += 1
    elif kind == "regression":
        db.add(
            RequirementStageEvent(
                requirement_id=req.id,
                from_stage=old_stage,
                to_stage=new_stage,
                raw_stage=raw_stage,
                event_type="regression",
                source=source,
                data_confidence=data_confidence,
                actor_id=actor_id,
                occurred_at=occ_ts,
                observed_at=obs_ts,
                source_occurred_at=source_occurred_at,
                note=note or f"评审修改后回归验证：{old_stage} -> {new_stage}",
            )
        )
    else:
        db.add(
            RequirementStageEvent(
                requirement_id=req.id,
                from_stage=old_stage,
                to_stage=new_stage,
                raw_stage=raw_stage,
                event_type="exit",
                source=source,
                data_confidence=data_confidence,
                actor_id=actor_id,
                occurred_at=occ_ts,
                observed_at=obs_ts,
                source_occurred_at=source_occurred_at,
                note=note,
            )
        )
        db.add(
            RequirementStageEvent(
                requirement_id=req.id,
                from_stage=old_stage,
                to_stage=new_stage,
                raw_stage=raw_stage,
                event_type="enter",
                source=source,
                data_confidence=data_confidence,
                actor_id=actor_id,
                occurred_at=occ_ts,
                observed_at=obs_ts,
                source_occurred_at=source_occurred_at,
                note=note,
            )
        )
        _record_stage_collaboration_credit(
            db, req, from_stage=old_stage, to_stage=new_stage, ts=occ_ts
        )

    req.current_stage = new_stage
    req.stage_entered_at = occ_ts
    if new_stage == "prd_release" and req.actual_release_date is None and not (
        baseline_import or treat_as_correction
    ):
        req.actual_release_date = business_today(occ_ts)
    req.row_version += 1
    req.updated_at = obs_ts
    return True, was_reopen


def _resolve_or_create_version(
    db: Session,
    item: ScrapedRequirement,
    now: datetime,
) -> Version | None:
    if not item.version_code:
        return None
    safe_status = (
        item.version_status if item.version_status in VALID_VERSION_STATUSES else None
    )
    version = db.scalar(select(Version).where(Version.code == item.version_code))
    if version is not None:
        if item.version_planned_freeze_date and version.planned_freeze_date is None:
            version.planned_freeze_date = item.version_planned_freeze_date
        if item.version_planned_release_date and version.planned_release_date is None:
            version.planned_release_date = item.version_planned_release_date
        return version

    kind, prefix = classify_version_code(item.version_code)
    version = Version(
        code=item.version_code,
        version_kind=kind,
        product_prefix=prefix,
        name=item.version_name or f"版本 {item.version_code}",
        status=safe_status or "active",
        planned_freeze_date=item.version_planned_freeze_date,
        planned_release_date=item.version_planned_release_date,
        created_at=now,
        updated_at=now,
    )
    db.add(version)
    db.flush()
    return version


def sync_scraped_requirements(
    db: Session,
    items: Sequence[ScrapedRequirement],
    *,
    synced_at: datetime | None = None,
    event_source: str = "mcp_diff",
    data_confidence: DataConfidence = "observed_diff",
    initial_histories_by_ext_id: dict[
        str, list[tuple[str | None, str, str, datetime, str]]
    ]
    | None = None,
    baseline_import: bool = False,
    baseline_dynamic: bool = False,
    baseline_observation: str | None = None,
) -> SyncDiffSummary:
    """Upsert scraped Shenbing requirements and append stage diff events cleanly.

    Preserves local schedule/reviewer overrides (`local_schedule_override=True`) and captures
    immutable Day-1 plan baseline dates (`initial_planned_*_date`).
    """
    ts = ensure_utc(synced_at or utcnow())
    summary = SyncDiffSummary(total_fetched=len(items))

    for item in items:
        if item.stage is None:
            continue
        version = _resolve_or_create_version(db, item, ts)
        owner = resolve_or_create_user(
            db,
            shenbing_account=item.owner_account,
            name=item.owner_name,
            employee_id=item.owner_employee_id,
        )
        code_reviewer = resolve_or_create_user(
            db,
            shenbing_account=item.code_reviewer_account,
            name=item.code_reviewer_name,
            employee_id=item.code_reviewer_employee_id,
        )
        cross_tester = resolve_or_create_user(
            db,
            shenbing_account=item.cross_tester_account,
            name=item.cross_tester_name,
            employee_id=item.cross_tester_employee_id,
        )

        existing = db.scalar(
            select(Requirement).where(Requirement.external_id == item.external_id)
        )

        if existing is None:
            difficulty = item.difficulty if item.difficulty in DIFFICULTY_WEIGHTS else None
            weight = DIFFICULTY_WEIGHTS[difficulty] if difficulty is not None else None
            seed_steps = (
                initial_histories_by_ext_id.get(item.external_id)
                if initial_histories_by_ext_id
                else None
            )
            entered_at = (
                ensure_utc(seed_steps[-1][3])
                if seed_steps
                else effective_stage_time(ts, item.stage_entered_at)
            )
            reopen_init = (
                sum(1 for step in seed_steps if step[2] == "reopen") if seed_steps else 0
            )
            req = Requirement(
                external_id=item.external_id,
                title=item.title,
                summary=item.summary,
                version_id=version.id if version else None,
                current_stage=item.stage,
                stage_entered_at=entered_at,
                owner_id=owner.id if owner else None,
                code_reviewer_id=code_reviewer.id if code_reviewer else None,
                cross_tester_id=cross_tester.id if cross_tester else None,
                planned_start_date=item.planned_start_date,
                planned_test_date=item.planned_test_date,
                planned_release_date=item.planned_release_date,
                initial_planned_start_date=item.planned_start_date,
                initial_planned_test_date=item.planned_test_date,
                initial_planned_release_date=item.planned_release_date,
                actual_release_date=item.actual_release_date,
                local_schedule_override=False,
                is_archived=baseline_import and item.stage != "prd_release",
                difficulty=difficulty,
                difficulty_weight=weight,
                xl_split_warning=(difficulty == "XL"),
                is_blocked=item.is_blocked,
                blocker_reason=item.blocker_reason,
                blocker_next_action=item.blocker_next_action,
                blocker_next_check_date=item.blocker_next_check_date,
                reopen_count=reopen_init,
                row_version=1,
                source_url=sanitize_url(item.source_url or "") or None,
                last_synced_at=ts,
                created_at=ensure_utc(seed_steps[0][3]) if seed_steps else entered_at,
                updated_at=ts,
            )
            db.add(req)
            db.flush()

            if seed_steps:
                for from_s, to_s, ev_type, step_ts, step_note in seed_steps:
                    db.add(
                        RequirementStageEvent(
                            requirement_id=req.id,
                            from_stage=from_s,
                            to_stage=to_s,
                            raw_stage=to_s,
                            event_type=ev_type,
                            source=event_source,
                            data_confidence=data_confidence,
                            actor_id=(
                                req.cross_tester_id if ev_type == "reopen" else req.owner_id
                            ),
                            occurred_at=ensure_utc(step_ts),
                            observed_at=ts,
                            note=step_note,
                        )
                    )
            else:
                db.add(
                    RequirementStageEvent(
                        requirement_id=req.id,
                        from_stage=None,
                        to_stage=item.stage,
                        raw_stage=item.stage_raw or item.stage,
                        event_type="baseline_import" if baseline_import else "enter",
                        source=event_source,
                        data_confidence=data_confidence,
                        actor_id=owner.id if owner else None,
                        occurred_at=entered_at,
                        observed_at=ts,
                        source_occurred_at=item.source_occurred_at,
                        source_observation=baseline_observation if baseline_import else None,
                        source_evidence=(
                            "activity" if baseline_dynamic else "completion_date"
                        ) if baseline_import and item.source_occurred_at else None,
                        note="首次从神兵采集入库",
                    )
                )
            summary.created_count += 1
        else:
            changed = False
            if existing.title != item.title:
                existing.title = item.title
                changed = True
            if item.summary and existing.summary != item.summary:
                existing.summary = item.summary
                changed = True
            if version is not None and existing.version_id != version.id:
                existing.version_id = version.id
                changed = True
            if owner is not None and existing.owner_id != owner.id:
                existing.owner_id = owner.id
                changed = True

            # Respect local governance overrides: only fill empty fields once locally overridden
            if not existing.local_schedule_override:
                if code_reviewer is not None and existing.code_reviewer_id != code_reviewer.id:
                    existing.code_reviewer_id = code_reviewer.id
                    changed = True
                if cross_tester is not None and existing.cross_tester_id != cross_tester.id:
                    existing.cross_tester_id = cross_tester.id
                    changed = True
                if (
                    item.planned_start_date
                    and existing.planned_start_date != item.planned_start_date
                ):
                    existing.planned_start_date = item.planned_start_date
                    if existing.initial_planned_start_date is None:
                        existing.initial_planned_start_date = item.planned_start_date
                    changed = True
                if item.planned_test_date and existing.planned_test_date != item.planned_test_date:
                    existing.planned_test_date = item.planned_test_date
                    if existing.initial_planned_test_date is None:
                        existing.initial_planned_test_date = item.planned_test_date
                    changed = True
                if (
                    item.planned_release_date
                    and existing.planned_release_date != item.planned_release_date
                ):
                    existing.planned_release_date = item.planned_release_date
                    if existing.initial_planned_release_date is None:
                        existing.initial_planned_release_date = item.planned_release_date
                    changed = True
            else:
                if code_reviewer is not None and existing.code_reviewer_id is None:
                    existing.code_reviewer_id = code_reviewer.id
                    changed = True
                if cross_tester is not None and existing.cross_tester_id is None:
                    existing.cross_tester_id = cross_tester.id
                    changed = True

            safe_src = sanitize_url(item.source_url or "") or None
            if safe_src and existing.source_url != safe_src:
                existing.source_url = safe_src
                changed = True

            stage_changed, was_reopen = apply_stage_transition(
                db,
                existing,
                item.stage,
                source=event_source,
                occurred_at=ts,
                observed_at=ts,
                data_confidence=data_confidence,
                raw_stage=item.stage_raw or item.stage,
                actor_id=owner.id if owner else None,
            )
            if was_reopen:
                summary.reopen_detected_count += 1
            if stage_changed:
                changed = True
            elif changed:
                existing.row_version += 1

            existing.last_synced_at = ts
            if changed:
                existing.updated_at = ts
                summary.updated_count += 1

    db.flush()
    return summary
