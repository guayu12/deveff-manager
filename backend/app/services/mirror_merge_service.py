from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.constants import (
    DIFFICULTY_WEIGHTS,
    DifficultyTier,
    StageName,
    map_estimation_to_difficulty,
)
from app.core.redaction import sanitize_log_text, sanitize_payload, sanitize_url
from app.core.time_utils import business_today, ensure_utc, utcnow
from app.models import (
    Defect,
    Requirement,
    RequirementStageEvent,
    ShenbingMirrorItem,
    SyncMergeCandidate,
    UatSupportItem,
    Version,
)
from app.services.stage_diff_service import (
    InvalidStageTimeline,
    SyncDiffSummary,
    _resolve_or_create_version,
    apply_stage_transition,
    describe_plan_date_order_issue,
    latest_local_stage_time,
    sync_scraped_requirements,
    validate_plan_dates,
)
from app.shenbing.identity import resolve_or_create_user
from app.shenbing.records import ScrapedRequirement

PLAN_FIELDS = ("planned_start_date", "planned_test_date")
FIELD_LABELS = {
    "current_stage": "阶段",
    "version_code": "版本",
    "owner": "主开发",
    "difficulty": "开发难度",
    "planned_start_date": "计划开始",
    "planned_test_date": "计划提测",
}
_SOURCE_FIELDS = (
    "project_id",
    "source_internal_id",
    "title",
    "summary",
    "version_code",
    "version_name",
    "version_status",
    "owner_account",
    "owner_name",
    "owner_source",
    "developer_count",
    "source_done_at",
    "source_updated_at",
    "code_reviewer_account",
    "code_reviewer_name",
    "cross_tester_account",
    "cross_tester_name",
    "priority",
    "estimation",
    *PLAN_FIELDS,
    "due_date",
    "is_completed_or_archived",
)


_SPARSE_FIELDS = {
    "project_id", "source_internal_id", "version_code", "version_name", "version_status",
    "code_reviewer_account", "code_reviewer_name",
    "cross_tester_account", "cross_tester_name", *PLAN_FIELDS,
}


_OWNER_FIELDS = ("owner_account", "owner_name", "owner_source", "developer_count")
logger = logging.getLogger(__name__)


class MergeConflict(ValueError):
    """The requested decision no longer applies to the current ledger."""


@dataclass(slots=True)
class LocalRequirement:
    title: str
    summary: str = ""
    current_stage: StageName = "new"
    owner_id: int | None = None
    version_id: int | None = None
    difficulty: DifficultyTier | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None


def upsert_mirror_ledger(
    db: Session,
    scraped_items: Sequence[ScrapedRequirement],
    *,
    sync_run_id: int | None,
    synced_at: datetime,
    can_mark_missing: bool = False,
    project_scope: str | None = None,
) -> SyncDiffSummary:
    """Refresh observed source rows; mark omissions only inside complete source scopes."""
    result = SyncDiffSummary(total_fetched=len(scraped_items))
    if not scraped_items:
        return result
    by_id = {item.external_id: item for item in scraped_items}
    if len(by_id) != len(scraped_items):
        raise MergeConflict("同一批次返回重复神兵单号，已中止镜像更新。")
    if any(external_id.upper().startswith("LOC-") for external_id in by_id):
        raise MergeConflict("神兵单号占用了本地任务编号前缀。")
    mirror_query = select(ShenbingMirrorItem).order_by(ShenbingMirrorItem.id).with_for_update()
    mirrors = {row.external_id: row for row in db.scalars(mirror_query)}
    for item in by_id.values():
        row = mirrors.get(item.external_id)
        if (
            row is not None and row.project_id and item.project_id
            and row.project_id != item.project_id
        ):
            raise MergeConflict(f"同一神兵单号 {item.external_id} 来自不同项目，已中止镜像更新。")
        if row is None:
            row = ShenbingMirrorItem(external_id=item.external_id, first_seen_at=synced_at)
            db.add(row)
            result.created_count += 1
        else:
            result.updated_count += 1
        prior_completed = row.is_completed_or_archived
        prior_internal_id = row.source_internal_id
        prior_updated = ensure_utc(row.source_updated_at) if row.source_updated_at else None
        for field in _SOURCE_FIELDS:
            if field in _OWNER_FIELDS:
                continue
            value = getattr(item, field)
            if field not in _SPARSE_FIELDS or value not in (None, ""):
                setattr(row, field, value)
        if any(getattr(item, field) is not None for field in _OWNER_FIELDS):
            if row.owner_account and not item.owner_account:
                if item.owner_name and item.owner_name != row.owner_name:
                    logger.info("镜像 %s 返回无账号的新姓名，保留可信账号绑定。", row.external_id)
            else:
                for field in _OWNER_FIELDS:
                    setattr(row, field, getattr(item, field))
        new_raw_stage = item.stage_raw or item.stage or ""
        stage_changed = (
            row.raw_stage != new_raw_stage or row.mapped_stage != item.stage
            or (prior_internal_id is not None and row.source_internal_id != prior_internal_id)
            or prior_completed != row.is_completed_or_archived
        )
        if stage_changed or row.stage_observation is None:
            row.stage_observation = uuid4().hex
        if (
            stage_changed or row.source_internal_id != prior_internal_id
            or prior_updated != item.source_updated_at
            or row.sync_state == "missing_from_latest"
        ):
            row.raw_activity_json = None
            row.activity_synced_stage = None
            row.activity_synced_at = None
            row.activity_sync_error = None
            row.activity_checked_stage = None
            row.activity_checked_at = None
        row.raw_stage = new_raw_stage
        row.mapped_stage = item.stage
        if item.source_url and (safe_url := sanitize_url(item.source_url)):
            row.source_url = safe_url
        if item.raw_json is not None:
            row.raw_json = sanitize_payload(item.raw_json, preserve_text=True)
        if item.activity_checked or item.activity_logs is not None:
            row.raw_activity_json = sanitize_payload(item.activity_logs, preserve_text=True)
        if item.activity_sync_error is not None:
            row.activity_checked_stage = None
            row.activity_checked_at = None
            row.activity_synced_stage = None
            row.activity_synced_at = None
            error = sanitize_log_text(item.activity_sync_error)
            row.activity_sync_error = f"{ensure_utc(synced_at).isoformat()} {error}"
        elif item.activity_checked or item.activity_logs:
            row.activity_checked_stage = new_raw_stage
            row.activity_checked_at = synced_at
            row.activity_synced_stage = new_raw_stage if item.activity_logs else None
            row.activity_synced_at = synced_at if item.activity_logs else None
            row.activity_sync_error = None
        row.sync_state = "active"
        row.last_sync_run_id = sync_run_id
        row.last_synced_at = row.updated_at = synced_at
    if can_mark_missing and project_scope and all(
        item.project_id == project_scope for item in by_id.values()
    ):
        for row in mirrors.values():
            if (
                row.project_id == project_scope
                and row.external_id not in by_id
                and row.sync_state == "active"
            ):
                row.sync_state = "missing_from_latest"
                row.updated_at = synced_at
    db.flush()
    return result


def _source_values(mirror: ShenbingMirrorItem) -> dict[str, Any]:
    return {
        "current_stage": mirror.mapped_stage,
        "version_code": mirror.version_code,
        "owner": {"account": mirror.owner_account, "name": mirror.owner_name},
        "difficulty": map_estimation_to_difficulty(mirror.estimation),
        **{field: getattr(mirror, field) for field in PLAN_FIELDS},
    }


def _stage_evidence(
    mirror: ShenbingMirrorItem, latest_local_at: datetime | None = None,
) -> tuple[datetime | None, datetime | None, str | None]:
    events = [
        (timestamp, row)
        for row in mirror.raw_activity_json or []
        if (timestamp := _parse_activity_time(row.get("occurred_at"))) is not None
        and (row.get("to_stage") or row.get("raw_to_stage"))
    ]
    matches = [
        timestamp for timestamp, row in events
        if mirror.mapped_stage and (
            row.get("to_stage") == mirror.mapped_stage
            or row.get("raw_to_stage") == mirror.raw_stage
        )
    ]
    if not matches:
        return None, None, None
    source = max(matches)
    if source > ensure_utc(mirror.last_synced_at):
        return source, None, "源动态时间晚于采集时刻，采纳时按确认时间生效。"
    if mirror.activity_sync_error:
        return source, None, "源动态待核，采纳时按确认时间生效。"
    if len(matches) != 1 or sum(timestamp >= source for timestamp, _ in events) != 1:
        return source, None, "源动态无法唯一确认本次流转，采纳时按确认时间生效。"
    if latest_local_at is not None and source < latest_local_at:
        return source, None, "源动态时间早于本地记录，采纳时按确认时间生效以保护时序。"
    return source, source, None


def _parse_activity_time(value: Any) -> datetime | None:
    try:
        return ensure_utc(datetime.fromisoformat(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def _signature(values: Any) -> str:
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def mirror_revision(mirror: ShenbingMirrorItem, *, local: Requirement | None = None) -> str:
    include_activity = not _already_completed(local, mirror)
    return _signature({
        **{
            field: getattr(mirror, field) for field in _SOURCE_FIELDS
            if field != "due_date"
        },
        "external_id": mirror.external_id,
        "raw_stage": mirror.raw_stage,
        "mapped_stage": mirror.mapped_stage,
        **({
            "stage_activity": mirror.raw_activity_json,
            "activity_sync_error": mirror.activity_sync_error,
            "last_synced_at": ensure_utc(mirror.last_synced_at),
        } if include_activity else {}),
        "stage_observation": mirror.stage_observation,
        "source_url": mirror.source_url,
        "sync_state": mirror.sync_state,
        "is_ignored": mirror.is_ignored,
    })


def _candidate_signature(
    mirror: ShenbingMirrorItem, *, include_estimation: bool,
    legacy_activity_pending: bool | None = None,
) -> str:
    values = _source_values(mirror)
    if include_estimation and values["difficulty"] is not None:
        values["estimation"] = mirror.estimation
    else:
        # Keep earlier field-only decisions valid when there is no difficulty conflict.
        del values["difficulty"]
    values.update(
        raw_stage=mirror.raw_stage, is_completed_or_archived=mirror.is_completed_or_archived,
        owner_source=mirror.owner_source, developer_count=mirror.developer_count,
    )
    if legacy_activity_pending is not None:
        values["activity_pending"] = legacy_activity_pending
    return _signature(values)


def _already_completed(req: Requirement | None, mirror: ShenbingMirrorItem) -> bool:
    return req is not None and req.current_stage == mirror.mapped_stage == "completed"


def decision_token(candidate: SyncMergeCandidate) -> str:
    req = candidate.requirement
    return _signature({
        "candidate": candidate.id,
        "candidate_updated_at": ensure_utc(candidate.updated_at),
        "candidate_status": candidate.status,
        "candidate_diff": candidate.diff_json,
        "mirror": mirror_revision(candidate.mirror, local=req),
        "local": [req.id, req.row_version] if req else None,
    })


def _stages_match(req: Requirement, mirror: ShenbingMirrorItem) -> bool:
    return (
        mirror.mapped_stage == req.current_stage
        or (mirror.mapped_stage == "uat_test" and req.current_stage == "uat_acceptance")
    )


def _stage_review_reason(
    mirror: ShenbingMirrorItem, req: Requirement | None = None,
) -> str | None:
    if mirror.mapped_stage is None:
        return "神兵阶段尚未映射，请先补齐映射。"
    if mirror.is_completed_or_archived and mirror.mapped_stage != "completed":
        return "神兵阶段与来源的完成或归档标记不一致。"
    if req and req.is_archived and mirror.sync_state == "active" and not _is_baseline(mirror):
        return "本地已归档，神兵仍处于活动状态。"
    return None


def candidate_stage_review_reason(candidate: SyncMergeCandidate) -> str | None:
    if candidate.candidate_type == "missing_from_source":
        return None
    return _stage_review_reason(
        candidate.mirror,
        candidate.requirement if candidate.candidate_type == "field_conflict" else None,
    )


def build_diff(db: Session, req: Requirement, mirror: ShenbingMirrorItem) -> list[dict[str, Any]]:
    local_owner = (
        {"account": req.owner.shenbing_account, "name": req.owner.name}
        if req.owner
        else {"account": None, "name": None}
    )
    local = {
        "current_stage": req.current_stage,
        "version_code": req.version.code if req.version else None,
        "owner": local_owner,
        "difficulty": req.difficulty,
        **{field: getattr(req, field) for field in PLAN_FIELDS},
    }
    warning = describe_plan_date_order_issue(*(getattr(mirror, field) for field in PLAN_FIELDS))
    stage_matches = _stages_match(req, mirror)
    diffs = []
    for field, value in _source_values(mirror).items():
        if (field in PLAN_FIELDS and warning) or (field == "current_stage" and stage_matches):
            continue
        local_value = local[field]
        if field != "owner" and value is None:
            continue
        if field == "owner":
            key = "account" if value["account"] else "name"
            if not value[key] or value[key] == local_value[key]:
                continue
        elif value == local_value:
            continue
        evidence, _, time_note = (None, None, None)
        if field == "current_stage" and mirror.raw_activity_json:
            evidence, _, time_note = _stage_evidence(mirror, latest_local_stage_time(db, req))
        raw_mirror_value = mirror.raw_stage if field == "current_stage" else None
        if field == "difficulty":
            raw_mirror_value = f"{value}（神兵估算 {mirror.estimation}，单位为人日）"
        diff = {
            "field": field,
            "label": FIELD_LABELS[field],
            "local_value": local_value,
            "mirror_value": value,
            "raw_mirror_value": raw_mirror_value,
            "activity_occurred_at": evidence.isoformat() if evidence else None,
            "activity_time_note": time_note,
            "local_schedule_override": field in PLAN_FIELDS and req.local_schedule_override,
        }
        diffs.append(diff)
    if _stage_review_reason(mirror, req):
        diffs.append({
            "field": "needs_manual_stage",
            "label": "来源阶段待核对",
            "local_value": req.current_stage,
            "mirror_value": mirror.mapped_stage,
            "raw_mirror_value": mirror.raw_stage,
            "local_schedule_override": False,
        })
    return cast(list[dict[str, Any]], json.loads(json.dumps(diffs, default=str)))


def reconcile_mirror_with_workbench(db: Session) -> None:
    """Recompute candidates without applying source fields to existing local requirements."""
    mirror_query = select(ShenbingMirrorItem).order_by(ShenbingMirrorItem.id).with_for_update()
    mirrors = list(db.scalars(mirror_query))
    reqs = list(db.scalars(select(Requirement).order_by(Requirement.id).with_for_update()))
    by_mirror = {r.shenbing_mirror_id: r for r in reqs if r.shenbing_mirror_id is not None}
    unlinked_by_external_id = {
        r.external_id: r
        for r in reqs
        if r.source_kind == "linked_shenbing" and r.shenbing_mirror_id is None
    }
    candidates = {
        (c.mirror_item_id, c.candidate_type): c for c in db.scalars(select(SyncMergeCandidate))
    }
    relevant: set[tuple[int, str]] = set()
    for mirror in mirrors:
        req = by_mirror.get(mirror.id) or unlinked_by_external_id.get(mirror.external_id)
        if req is not None and mirror.sync_state == "active":
            req.shenbing_mirror_id = mirror.id
            req.last_synced_at = mirror.last_synced_at
            if mirror.source_url:
                req.source_url = mirror.source_url
            _backfill_baseline_evidence(db, req, mirror)
        if mirror.is_ignored:
            continue
        diff: list[dict[str, Any]] = []
        if mirror.sync_state == "missing_from_latest":
            if req is None or req.is_archived or req.current_stage == "completed":
                continue
            kind = "missing_from_source"
            signature = _signature(kind)
        elif req is None:
            kind = "new_item"
            signature = _candidate_signature(mirror, include_estimation=True)
        else:
            diff = build_diff(db, req, mirror)
            include_estimation = any(row["field"] == "difficulty" for row in diff)
            signature = _candidate_signature(mirror, include_estimation=include_estimation)
            old_conflict = candidates.get((mirror.id, "field_conflict"))
            if old_conflict and old_conflict.suppressed_signature not in (None, signature):
                # rc1 included a dynamic bit. Only carry over a matching business observation.
                if old_conflict.status == "kept_local" and any(
                    old_conflict.suppressed_signature == _candidate_signature(
                        mirror, include_estimation=include_estimation, legacy_activity_pending=bit,
                    )
                    for bit in (False, True)
                ):
                    old_conflict.mirror_signature = old_conflict.suppressed_signature = signature
                else:
                    old_conflict.suppressed_signature = None
            if not diff:
                if (
                    old_conflict and old_conflict.status == "pending"
                    and all(row["field"] == "needs_manual_stage" for row in old_conflict.diff_json)
                ):
                    old_conflict.diff_json = []
                continue
            kind = "field_conflict"
        key = (mirror.id, kind)
        relevant.add(key)
        candidate = candidates.get(key)
        if candidate is None:
            candidate = SyncMergeCandidate(mirror_item_id=mirror.id, candidate_type=kind)
            db.add(candidate)
        candidate.requirement = req
        if candidate.suppressed_signature == signature and candidate.status == "kept_local":
            continue
        if (
            candidate.status == "pending"
            and candidate.mirror_signature == signature
            and candidate.suppressed_signature is None
            and candidate.diff_json == diff
        ):
            continue
        candidate.diff_json = diff
        candidate.mirror_signature = signature
        candidate.suppressed_signature = None
        candidate.status = "pending"
        candidate.resolved_at = None
        candidate.resolved_by_account_id = None
        candidate.resolved_note = ""

    for key, candidate in candidates.items():
        if key not in relevant and candidate.status == "pending":
            candidate.status = "archived"
            candidate.resolved_at = utcnow()
        if key not in relevant and key[1] == "missing_from_source":
            candidate.suppressed_signature = None
    db.flush()


def create_local_requirement(db: Session, draft: LocalRequirement) -> Requirement:
    validate_plan_dates(*(getattr(draft, field) for field in PLAN_FIELDS))
    codes = db.execute(
        select(Requirement.external_id, Requirement.local_code).where(
            or_(Requirement.external_id.like("LOC-%"), Requirement.local_code.is_not(None))
        )
    )
    used = {
        int(match[1])
        for row in codes
        for code in row
        if code and (match := re.fullmatch(r"LOC-(\d+)", code))
    }
    code = f"LOC-{max(used, default=0) + 1:04d}"
    now = utcnow()
    requirement = Requirement(
        **{
            field: getattr(draft, field)
            for field in (
                "title",
                "summary",
                "current_stage",
                "owner_id",
                "version_id",
                "difficulty",
                *PLAN_FIELDS,
            )
        },
        **{f"initial_{field}": getattr(draft, field) for field in PLAN_FIELDS},
        external_id=code,
        local_code=code,
        source_kind="local_only",
        stage_entered_at=now,
        local_schedule_override=any(getattr(draft, field) is not None for field in PLAN_FIELDS),
        difficulty_weight=DIFFICULTY_WEIGHTS.get(draft.difficulty) if draft.difficulty else None,
        xl_split_warning=draft.difficulty == "XL",
    )
    db.add(requirement)
    db.flush()
    db.add(
        RequirementStageEvent(
            requirement_id=requirement.id,
            to_stage=draft.current_stage,
            event_type="enter",
            source="manual",
            data_confidence="confirmed",
            occurred_at=now,
            observed_at=now,
            actor_id=draft.owner_id,
        )
    )
    return requirement


def _is_baseline(mirror: ShenbingMirrorItem) -> bool:
    return mirror.mapped_stage == "completed" or mirror.is_completed_or_archived


def _baseline_date(mirror: ShenbingMirrorItem, dynamic: datetime | None) -> datetime | None:
    done = ensure_utc(mirror.source_done_at) if mirror.source_done_at else None
    return dynamic or (done if done and done <= ensure_utc(mirror.last_synced_at) else None)


def _backfill_baseline_evidence(
    db: Session, req: Requirement, mirror: ShenbingMirrorItem,
) -> None:
    if req.current_stage != "completed" or mirror.mapped_stage != "completed":
        return
    _, dynamic, _ = _stage_evidence(mirror)
    if dynamic is None:
        return
    evidence_rows = list(db.scalars(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == req.id,
        RequirementStageEvent.event_type.in_(("baseline_import", "evidence_backfill")),
    )))
    if not any(
        event.event_type == "baseline_import"
        and event.source_observation in (None, mirror.stage_observation)
        for event in evidence_rows
    ):
        return
    if any(
        event.source_occurred_at and ensure_utc(event.source_occurred_at) == dynamic
        and (event.event_type == "evidence_backfill" or event.source_evidence == "activity")
        for event in evidence_rows
    ):
        return
    stamp = utcnow()
    db.add(RequirementStageEvent(
        requirement_id=req.id, from_stage=req.current_stage, to_stage=req.current_stage,
        event_type="evidence_backfill", source="shenbing_diff", data_confidence="confirmed",
        occurred_at=stamp, observed_at=stamp, source_occurred_at=dynamic,
        raw_stage=mirror.raw_stage, note="补采到已导入完成卡的历史动态。",
        source_evidence="activity", source_observation=mirror.stage_observation,
    ))


def change_requirement_version(
    db: Session, req: Requirement, version: Version | None, *, migrate_open_children: bool,
) -> None:
    version_id = version.id if version else None
    if req.version_id == version_id:
        return
    req.version = version
    req.version_id = version_id
    if migrate_open_children:
        for defect in db.scalars(select(Defect).where(
            Defect.requirement_id == req.id, Defect.status != "closed",
        )):
            defect.version = version
        for support in db.scalars(select(UatSupportItem).where(
            UatSupportItem.requirement_id == req.id,
            UatSupportItem.status.not_in(("resolved", "completed")),
        )):
            support.version = version


def _as_scraped(mirror: ShenbingMirrorItem) -> ScrapedRequirement:
    source, timestamp, _ = _stage_evidence(mirror)
    baseline_time = (
        _baseline_date(mirror, timestamp if mirror.mapped_stage == "completed" else None)
        if _is_baseline(mirror) else None
    )
    return ScrapedRequirement(
        external_id=mirror.external_id,
        **{field: getattr(mirror, field) for field in _SOURCE_FIELDS},
        stage=cast(StageName | None, mirror.mapped_stage),
        stage_raw=mirror.raw_stage,
        difficulty=map_estimation_to_difficulty(mirror.estimation),
        source_url=mirror.source_url,
        stage_entered_at=timestamp,
        source_occurred_at=baseline_time or source,
        actual_release_date=(
            business_today(baseline_time) if baseline_time else None
        ),
    )


def _same_link_baseline(
    db: Session, req: Requirement, mirror: ShenbingMirrorItem, source_time: datetime | None,
) -> bool:
    if not _is_baseline(mirror) or mirror.stage_observation is None:
        return False
    linked = db.scalar(select(RequirementStageEvent).where(
        RequirementStageEvent.requirement_id == req.id,
        RequirementStageEvent.event_type == "baseline_import",
        RequirementStageEvent.source_observation == mirror.stage_observation,
        RequirementStageEvent.from_stage == RequirementStageEvent.to_stage,
    ).order_by(RequirementStageEvent.id.desc()).limit(1))
    return linked is not None and (
        source_time is None or source_time <= ensure_utc(linked.observed_at)
    )


def _apply_fields(
    db: Session,
    req: Requirement,
    mirror: ShenbingMirrorItem,
    fields: Sequence[str],
    *,
    migrate_open_children: bool = True,
    treat_as_correction: bool = False,
    initial_link: bool = False,
) -> None:
    if fields and mirror.mapped_stage is None:
        raise MergeConflict("神兵阶段尚未映射，请先修正映射。")
    if not set(fields) <= FIELD_LABELS.keys():
        raise MergeConflict("包含不可合并的字段。")
    if set(fields).intersection(PLAN_FIELDS):
        validate_plan_dates(*(getattr(mirror, field) for field in PLAN_FIELDS))
    observed_fields = _source_values(mirror)
    fields = [
        field for field in fields
        if (any(observed_fields[field].values()) if field == "owner"
            else observed_fields[field] is not None)
    ]
    start_version = req.row_version
    now = utcnow()
    if set(fields).intersection(PLAN_FIELDS):
        validate_plan_dates(*(getattr(mirror if f in fields else req, f) for f in PLAN_FIELDS))
    for field in dict.fromkeys(fields):
        if field in PLAN_FIELDS:
            value = getattr(mirror, field)
            if value is not None and getattr(req, f"initial_{field}") is None:
                setattr(req, f"initial_{field}", value)
            setattr(req, field, value)
        elif field == "version_code":
            version = db.scalar(select(Version).where(Version.code == mirror.version_code))
            change_requirement_version(
                db, req, version or _resolve_or_create_version(db, _as_scraped(mirror), now),
                migrate_open_children=migrate_open_children,
            )
        elif field == "owner":
            req.owner = resolve_or_create_user(
                db,
                shenbing_account=mirror.owner_account,
                name=mirror.owner_name,
            )
        elif field == "difficulty":
            mapped = cast(DifficultyTier, observed_fields["difficulty"])
            req.difficulty = mapped
            req.difficulty_weight = DIFFICULTY_WEIGHTS[mapped]
            req.xl_split_warning = mapped == "XL"
        elif field == "current_stage" and mirror.mapped_stage:
            local_at = latest_local_stage_time(db, req)
            evidence, dynamic, _ = _stage_evidence(mirror)
            older = dynamic is not None and dynamic < local_at
            timestamp = None if older else dynamic
            fact = _baseline_date(mirror, dynamic)
            baseline = (initial_link and _is_baseline(mirror)) or (
                _same_link_baseline(db, req, mirror, fact)
            )
            baseline_time = fact if baseline else None
            correction = treat_as_correction or older
            try:
                apply_stage_transition(
                    db, req, mirror.mapped_stage,
                    source="shenbing_diff",
                    occurred_at=timestamp,
                    observed_at=now,
                    source_occurred_at=baseline_time or evidence,
                    baseline_import=baseline,
                    source_observation=mirror.stage_observation if baseline else None,
                    source_evidence=(
                        "activity" if dynamic else "completion_date"
                    ) if baseline_time else None,
                    treat_as_correction=correction,
                    data_confidence="confirmed",
                    raw_stage=mirror.raw_stage,
                )
            except InvalidStageTimeline as exc:
                raise MergeConflict(str(exc)) from exc
            if (baseline_time and mirror.mapped_stage == "completed"
                and req.actual_release_date is None):
                req.actual_release_date = business_today(baseline_time)
    if fields and req.row_version == start_version:
        req.row_version += 1


def link_shenbing(
    db: Session,
    req: Requirement,
    mirror: ShenbingMirrorItem,
    fields: Sequence[str] = (),
    *,
    migrate_open_children: bool = True,
    treat_as_correction: bool = False,
) -> Requirement:
    if req.shenbing_mirror_id == mirror.id and req.source_kind == "linked_shenbing":
        return req
    if req.source_kind != "local_only" or req.shenbing_mirror_id is not None:
        raise MergeConflict("只能关联尚未绑定的本地自建任务。")
    existing = db.scalar(
        select(Requirement.id).where(
            or_(
                Requirement.shenbing_mirror_id == mirror.id,
                Requirement.external_id == mirror.external_id,
            )
        )
    )
    if existing is not None or mirror.is_ignored or mirror.sync_state != "active":
        raise MergeConflict("该镜像已关联、已忽略或已不在来源列表中。")
    if mirror.stage_observation is None:
        mirror.stage_observation = uuid4().hex
    req.source_kind = "linked_shenbing"
    req.shenbing_mirror_id = mirror.id
    req.external_id = mirror.external_id
    initial_version = req.row_version
    initial_stage = req.current_stage
    _apply_fields(
        db, req, mirror, fields, migrate_open_children=migrate_open_children,
        treat_as_correction=treat_as_correction, initial_link=True,
    )
    if (
        mirror.mapped_stage is not None and _is_baseline(mirror)
        and req.current_stage == initial_stage
    ):
        _, dynamic, _ = _stage_evidence(mirror)
        fact = _baseline_date(mirror, dynamic)
        stamp = utcnow()
        db.add(RequirementStageEvent(
            requirement_id=req.id, from_stage=req.current_stage, to_stage=req.current_stage,
            event_type="baseline_import", source="shenbing_diff", data_confidence="confirmed",
            occurred_at=stamp, observed_at=stamp, source_occurred_at=fact,
            raw_stage=mirror.raw_stage, note="首次关联：来源已完成或归档。",
            source_observation=mirror.stage_observation,
            source_evidence=("activity" if dynamic else "completion_date") if fact else None,
        ))
        if fact and req.current_stage == "completed" and not req.actual_release_date:
            req.actual_release_date = business_today(fact)
    if req.row_version == initial_version:
        req.row_version += 1
    db.flush()
    return req


_ACTION_TYPES = {
    "import_as_new": {"new_item"},
    "link_existing": {"new_item"},
    "apply_mirror": {"field_conflict"},
    "keep_local": {"field_conflict", "missing_from_source"},
    "ignore": {"new_item"},
    "mark_released": {"missing_from_source"},
    "archive_local": {"missing_from_source"},
}


def resolve_candidate(
    db: Session,
    candidate: SyncMergeCandidate,
    action: str,
    *,
    account_id: int,
    target_requirement_id: int | None = None,
    fields: Sequence[str] | None = None,
    note: str = "",
    migrate_open_children: bool = True,
    treat_as_correction: bool = False,
) -> str | None:
    if candidate.status != "pending":
        raise MergeConflict("待确认项已变化，请刷新后重试。")
    if candidate.candidate_type not in _ACTION_TYPES.get(action, set()):
        raise MergeConflict("该操作与待确认项类型不匹配。")
    mirror = candidate.mirror
    req = candidate.requirement
    warning = None
    if action == "link_existing":
        target = db.get(Requirement, target_requirement_id) if target_requirement_id else None
        if target is None:
            raise MergeConflict("请选择一个现有本地任务。")
        link_shenbing(
            db, target, mirror, fields or (), migrate_open_children=migrate_open_children,
            treat_as_correction=treat_as_correction,
        )
        candidate.requirement = target
        candidate.status = "linked_existing"
    elif action == "import_as_new":
        if mirror.mapped_stage is None:
            raise MergeConflict("神兵阶段尚未映射，请先关联到本地任务或补齐映射。")
        if db.scalar(select(Requirement.id).where(Requirement.external_id == mirror.external_id)):
            raise MergeConflict("该神兵需求已在工作台中。")
        warning = describe_plan_date_order_issue(*(getattr(mirror, f) for f in PLAN_FIELDS))
        scraped = _as_scraped(mirror)
        if warning:
            scraped.planned_start_date = None
            scraped.planned_test_date = None
        sync_scraped_requirements(
            db,
            [scraped],
            synced_at=utcnow(),
            event_source="shenbing_diff",
            data_confidence="confirmed",
            baseline_import=_is_baseline(mirror),
            baseline_dynamic=_stage_evidence(mirror)[1] is not None,
            baseline_observation=mirror.stage_observation,
        )
        imported = db.scalars(
            select(Requirement).where(Requirement.external_id == mirror.external_id)
        ).one()
        imported.shenbing_mirror_id = mirror.id
        candidate.requirement = imported
        candidate.status = "applied"
    elif action == "keep_local":
        candidate.suppressed_signature = candidate.mirror_signature
        candidate.status = "kept_local"
    elif action == "ignore":
        mirror.is_ignored = True
        candidate.status = "ignored"
    elif req is None:
        raise MergeConflict("本地需求已不存在。")
    elif action == "apply_mirror":
        if mirror.mapped_stage is None:
            raise MergeConflict("神兵阶段尚未映射，请先修正映射。")
        if fields is None:
            warning = describe_plan_date_order_issue(*(getattr(mirror, f) for f in PLAN_FIELDS))
        elif set(fields).intersection(PLAN_FIELDS):
            validate_plan_dates(*(getattr(mirror, field) for field in PLAN_FIELDS))
        available = {
            row["field"] for row in build_diff(db, req, mirror) if row["field"] in FIELD_LABELS
        }
        selected = list(fields) if fields is not None else sorted(available)
        if not selected or not set(selected) <= available:
            raise MergeConflict("请选择当前仍有差异的字段。")
        _apply_fields(
            db, req, mirror, selected, migrate_open_children=migrate_open_children,
            treat_as_correction=treat_as_correction,
        )
        candidate.status = "applied"
    elif action == "mark_released":
        apply_stage_transition(db, req, "completed", source="manual", data_confidence="confirmed")
        candidate.status = "applied"
    elif action == "archive_local":
        req.is_archived = True
        req.row_version += 1
        candidate.status = "archived"
    candidate.resolved_note = note
    candidate.resolved_at = utcnow()
    candidate.resolved_by_account_id = account_id
    db.flush()
    return warning
