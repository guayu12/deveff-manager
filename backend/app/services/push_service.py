from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.time_utils import BUSINESS_TZ, ensure_utc
from app.models import ShenbingMirrorItem, SyncRun
from app.schemas.push import (
    ActivityResult,
    ActivityTarget,
    FailureCode,
    PushEnvelope,
    PushReceipt,
)
from app.services.mirror_merge_service import reconcile_mirror_with_workbench, upsert_mirror_ledger
from app.shenbing.parser import (
    ACTIVITY_FIELD_PATHS,
    _activity_timestamp,
    _get_nested_value,
    extract_items_from_xhr_payload,
    normalize_activity_logs,
)
from app.shenbing.push_config import PushConfig, project_list_row, project_paths
from app.shenbing.records import ScrapedRequirement

SLOTS = (time(9), time(13, 20), time(15, 30))
SOURCE_NUMBER = re.compile(r"#[0-9]{1,63}")
INTERNAL_NUMBER = re.compile(r"[0-9]{1,64}")


class InvalidBatch(ValueError):
    def __init__(self, code: FailureCode):
        super().__init__(code)
        self.code = code


def slots(now: datetime) -> tuple[datetime | None, datetime]:
    local_now = ensure_utc(now).astimezone(BUSINESS_TZ)
    today = local_now.date()
    due = None
    for slot in SLOTS:
        scheduled = datetime.combine(today, slot, tzinfo=BUSINESS_TZ)
        if scheduled > local_now:
            return due, scheduled
        due = scheduled
    return due, datetime.combine(today + timedelta(days=1), SLOTS[0], tzinfo=BUSINESS_TZ)


def project_revision(db: Session, project_id: str) -> int:
    return (
        db.scalar(
            select(func.max(SyncRun.id)).where(
                SyncRun.project_id == project_id,
                SyncRun.receipt_key.is_not(None),
            )
        )
        or 0
    )


def read_receipt(db: Session, config: PushConfig, key: str | None) -> SyncRun | None:
    if key is None:
        return None
    return db.scalar(
        select(SyncRun).where(
            SyncRun.project_id == config.project_id,
            SyncRun.scope_id == config.scope_id,
            SyncRun.receipt_key == key,
        )
    )


def recent_sync_runs(db: Session) -> tuple[SyncRun | None, SyncRun | None]:
    recent = select(SyncRun).order_by(SyncRun.id.desc()).limit(1)
    return db.scalar(recent), db.scalar(recent.where(SyncRun.status == "success"))


def to_receipt(run: SyncRun, *, replayed: bool = False) -> PushReceipt:
    return PushReceipt(
        run_id=run.id,
        status=run.status,
        started_at=run.started_at,
        finished_at=ensure_utc(run.finished_at),
        total_fetched=run.total_fetched,
        unmapped_count=run.unmapped_count,
        activity_failed_count=run.activity_failed_count,
        error_code=run.error_code,
        replayed=replayed,
    )


def is_stale(db: Session, config: PushConfig, request: PushEnvelope, now: datetime) -> bool:
    return request.base_rev != project_revision(db, config.project_id) or (
        request.batch.due_at is not None and request.batch.due_at != slots(now)[0]
    )


def page_rows(
    pages: list[dict[str, Any]],
    page_size: int,
    max_pages: int,
    *,
    allow_prefix: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    if not pages or len(pages) > max_pages:
        raise InvalidBatch("INCOMPLETE_LIST")
    total = pages[0].get("total")
    if type(total) is not int or total < 0:
        raise InvalidBatch("INCOMPLETE_LIST")
    expected = max(1, (total + page_size - 1) // page_size)
    if len(pages) > expected or (not allow_prefix and len(pages) != expected):
        raise InvalidBatch("INCOMPLETE_LIST")
    rows = []
    for index, page in enumerate(pages, 1):
        batch_rows = page.get("rows")
        if (
            set(page) != {"page", "page_size", "total", "rows"}
            or type(page["page"]) is not int
            or page["page"] != index
            or type(page["page_size"]) is not int
            or page["page_size"] != page_size
            or type(page["total"]) is not int
            or page["total"] != total
            or not isinstance(batch_rows, list)
            or len(batch_rows) != min(page_size, total - (index - 1) * page_size)
            or not all(isinstance(row, dict) for row in batch_rows)
        ):
            raise InvalidBatch("INCOMPLETE_LIST")
        rows.extend(batch_rows)
    return rows, len(pages) == expected


def parse_list(
    config: PushConfig,
    pages: list[dict[str, Any]],
) -> list[ScrapedRequirement]:
    rows, _ = page_rows(pages, config.list_page_size, config.list_max_pages)
    if not rows:
        raise InvalidBatch("EMPTY_LIST")
    projected = [project_list_row(row, config.field_keys) for row in rows]
    items, _, _ = extract_items_from_xhr_payload(
        projected,
        {**config.list_settings, "items_path": "", "external_id_prefix": "#"},
        config.stages,
        config.version_status,
    )
    if len(items) != len(rows) or any(
        not SOURCE_NUMBER.fullmatch(item.external_id)
        or not INTERNAL_NUMBER.fullmatch(item.source_internal_id or "")
        for item in items
    ):
        raise InvalidBatch("INVALID_LIST_ROW")
    if any(item.project_id != config.project_id for item in items):
        raise InvalidBatch("PROJECT_MISMATCH")
    if len({item.external_id for item in items}) != len(items) or len(
        {item.source_internal_id for item in items}
    ) != len(items):
        raise InvalidBatch("DUPLICATE_ITEM")
    return items


def plan_activities(
    db: Session,
    config: PushConfig,
    items: list[ScrapedRequirement],
) -> list[ActivityTarget]:
    rows = {
        row.external_id: row
        for row in db.scalars(
            select(ShenbingMirrorItem).where(
                or_(
                    ShenbingMirrorItem.project_id == config.project_id,
                    ShenbingMirrorItem.external_id.in_([item.external_id for item in items]),
                ),
            )
        )
    }
    pending: list[tuple[str, ActivityTarget]] = []
    for item in items:
        prior = rows.get(item.external_id)
        raw_stage = item.stage_raw or item.stage or ""
        if prior is not None and prior.project_id and prior.project_id != config.project_id:
            raise InvalidBatch("PROJECT_COLLISION")
        if item.source_internal_id is None:
            raise InvalidBatch("INVALID_LIST_ROW")
        same_observation = (
            prior is not None
            and prior.sync_state == "active"
            and prior.raw_stage == raw_stage
            and prior.mapped_stage == item.stage
            and prior.is_completed_or_archived == item.is_completed_or_archived
            and prior.source_internal_id == item.source_internal_id
            and (ensure_utc(prior.source_updated_at) if prior.source_updated_at else None)
            == item.source_updated_at
        )
        if (
            prior is not None
            and same_observation
            and (
                prior.activity_checked_at is not None
                and prior.activity_checked_stage == raw_stage
                or prior.activity_synced_at is not None
                and prior.activity_synced_stage == raw_stage
            )
            and prior.activity_sync_error is None
        ):
            continue
        retry_order = (prior.activity_sync_error or "") if prior and same_observation else ""
        pending.append(
            (
                retry_order,
                ActivityTarget(
                    external_id=item.external_id,
                    source_internal_id=item.source_internal_id,
                ),
            )
        )
    pending.sort(key=lambda pair: pair[0])
    return [target for _, target in pending[: config.activity_budget]]


def attach_activities(
    config: PushConfig,
    items: list[ScrapedRequirement],
    targets: list[ActivityTarget],
    results: list[ActivityResult],
    now: datetime,
) -> int:
    expected = {target.external_id: target.source_internal_id for target in targets}
    by_number = {result.external_id: result for result in results}
    if len(by_number) != len(results) or expected.keys() != by_number.keys():
        raise InvalidBatch("ACTIVITY_RESULTS_MISMATCH")
    activity_failed_count = 0
    for item in items:
        result = by_number.get(item.external_id)
        if result is None:
            continue
        if result.source_internal_id != item.source_internal_id:
            raise InvalidBatch("ACTIVITY_OWNERSHIP_MISMATCH")
        attach_activity(config, item, result, now)
        activity_failed_count += int(item.activity_sync_error is not None)
    return activity_failed_count


def attach_activity(
    config: PushConfig,
    item: ScrapedRequirement,
    result: ActivityResult,
    now: datetime,
) -> None:
    cfg = config.activity_settings
    for page in result.pages:
        rows = page.get("rows")
        if isinstance(rows, list) and any(
            isinstance(row, dict)
            and str(_get_nested_value(row, cfg["entity_id_field"])) != item.source_internal_id
            for row in rows
        ):
            raise InvalidBatch("ACTIVITY_OWNERSHIP_MISMATCH")
    if result.error_code:
        item.activity_sync_error = result.error_code
        return
    try:
        rows, complete = page_rows(
            result.pages,
            config.activity_page_size,
            config.activity_max_pages,
            allow_prefix=True,
        )
        trusted = [
            project_paths(row, config.field_keys.activity)
            for row in rows
            if _get_nested_value(row, cfg["log_type_field"]) in cfg["trusted_log_types"]
        ]
        events = normalize_activity_logs(trusted, cfg, config.stages)
    except ValueError:
        item.activity_sync_error = "INCOMPLETE_ACTIVITY"
        return

    latest = datetime.fromisoformat(events[0]["occurred_at"]) if events else None
    # Only a complete zero-transition scan or evidence of the observed stage advances the watermark.
    matched = (
        latest is not None
        and latest <= now
        and (
            events[0]["raw_to_stage"] == item.stage_raw.strip()
            or (item.stage is not None and events[0]["to_stage"] == item.stage)
        )
    )
    if not complete and matched:
        # A prefix can prove the current transition when it ends strictly after scanning its time.
        tail = _activity_timestamp(
            _get_nested_value(
                rows[-1],
                cfg.get("time_path", ACTIVITY_FIELD_PATHS["time_path"]),
            )
        )
        matched = tail is not None and latest is not None and tail < latest
    item.activity_logs = events
    if (complete and not events) or matched:
        item.activity_checked = True
    else:
        item.activity_sync_error = "ACTIVITY_STAGE_UNCONFIRMED"


def record_attempt(
    db: Session,
    config: PushConfig,
    request: PushEnvelope,
    account_id: int,
    now: datetime,
    code: FailureCode,
) -> SyncRun:
    run = SyncRun(
        project_id=config.project_id,
        scope_id=config.scope_id,
        batch_key=request.batch.key,
        account_id=account_id,
        status="empty" if code == "EMPTY_LIST" else "failed",
        started_at=now,
        finished_at=now,
        error_code=code,
    )
    db.add(run)
    db.commit()
    return run


def commit_batch(
    db: Session,
    config: PushConfig,
    request: PushEnvelope,
    account_id: int,
    items: list[ScrapedRequirement],
    activity_failed_count: int,
    now: datetime,
) -> SyncRun:
    unmapped = sum(item.stage is None for item in items)
    run = SyncRun(
        project_id=config.project_id,
        scope_id=config.scope_id,
        batch_key=request.batch.key,
        receipt_key=request.batch.key,
        account_id=account_id,
        status="partial" if unmapped else "success",
        started_at=now,
        finished_at=now,
        total_fetched=len(items),
        unmapped_count=unmapped,
        activity_failed_count=activity_failed_count,
    )
    db.add(run)
    db.flush()
    upsert_mirror_ledger(
        db,
        items,
        sync_run_id=run.id,
        synced_at=now,
        can_mark_missing=unmapped == 0,
        project_scope=config.project_id,
    )
    reconcile_mirror_with_workbench(db)
    db.commit()
    return run
