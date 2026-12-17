from __future__ import annotations

import asyncio
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.base import AuthRequiredError, BaseShenbingCollector
from app.collector.mock_collector import (
    MockShenbingCollector,
    build_mock_initial_stage_histories,
    enrich_mock_history_and_quality,
)
from app.collector.playwright_collector import ActivityWatermark, PlaywrightShenbingCollector
from app.core.config import get_settings
from app.core.constants import TriggerableSyncMode
from app.core.database import begin_immediate_if_sqlite
from app.core.redaction import sanitize_log_text, sanitize_payload, sanitize_url
from app.core.time_utils import ensure_utc, utcnow
from app.models import Requirement, ShenbingMirrorItem, ShenbingRawSnapshot, SyncRun
from app.services.mirror_merge_service import (
    LocalRequirement,
    create_local_requirement,
    reconcile_mirror_with_workbench,
    upsert_mirror_ledger,
)
from app.services.stage_diff_service import sync_scraped_requirements

# Prevent overlapping collector sessions from racing on the same Chrome tab or SQLite DB
_SYNC_LOCK = asyncio.Lock()


def unwrap_auth_required(exc: BaseException) -> AuthRequiredError | None:
    """Recursively unwrap AuthRequiredError from Python 3.11+ / AnyIO ExceptionGroups."""
    if isinstance(exc, AuthRequiredError):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            found = unwrap_auth_required(sub)
            if found is not None:
                return found
    cause = getattr(exc, "__cause__", None)
    if isinstance(cause, BaseException):
        return unwrap_auth_required(cause)
    return None


def recover_stale_running_syncs(db: Session) -> int:
    """Mark any orphaned `running` sync_runs left by an abrupt process crash as failed."""
    stale = list(db.scalars(select(SyncRun).where(SyncRun.status == "running")))
    if not stale:
        return 0
    now = utcnow()
    for run in stale:
        run.status = "failed"
        run.error_code = "INTERRUPTED"
        run.error_message = "上次同步进程异常中断，已自动回收状态。"
        run.finished_at = now
    db.commit()
    return len(stale)


async def execute_sync_run(
    db: Session,
    *,
    mode: TriggerableSyncMode = "playwright_mcp",
    collector: BaseShenbingCollector | None = None,
    allow_mock: bool | None = None,
    include_completed: bool | None = None,
) -> SyncRun:
    """Serialize collection and persist mirror updates and review candidates."""
    settings = get_settings()
    if mode not in ("playwright_mcp", "mock"):
        raise ValueError(f"不支持的同步模式 {mode}。仅支持 Playwright MCP 与本地演示库。")

    mock_allowed = settings.effective_allow_mock_write if allow_mock is None else allow_mock
    if mode == "mock" and collector is None and not mock_allowed:
        raise PermissionError(
            "当前处于真实运行模式（ALLOW_MOCK_WRITE=false），已禁止向业务库写入 Mock 仿真数据。"
            "请使用隔离演示库（deveff.bat seed-mock / make seed-mock）"
            "或在测试环境中显式开启 ALLOW_MOCK_WRITE=true。"
        )

    if _SYNC_LOCK.locked():
        raise RuntimeError("已有同步任务正在执行，请等待当前同步完成后再试。")

    async with _SYNC_LOCK:
        started = utcnow()
        sync_run = SyncRun(
            mode=mode,
            status="running",
            started_at=started,
        )
        db.add(sync_run)
        db.commit()
        run_id = sync_run.id

        active_collector: BaseShenbingCollector
        if collector is not None:
            active_collector = collector
        elif mode == "playwright_mcp":
            activity_watermarks = {
                row.external_id: ActivityWatermark(
                    row.raw_stage, row.source_internal_id, row.activity_synced_stage,
                    row.activity_synced_at, row.activity_sync_error,
                    row.activity_checked_stage, row.activity_checked_at,
                    ensure_utc(row.source_updated_at) if row.source_updated_at else None,
                )
                for row in db.execute(select(
                    ShenbingMirrorItem.external_id, ShenbingMirrorItem.raw_stage,
                    ShenbingMirrorItem.source_internal_id, ShenbingMirrorItem.activity_synced_stage,
                    ShenbingMirrorItem.activity_synced_at, ShenbingMirrorItem.activity_sync_error,
                    ShenbingMirrorItem.activity_checked_stage,
                    ShenbingMirrorItem.activity_checked_at,
                    ShenbingMirrorItem.source_updated_at,
                ).where(ShenbingMirrorItem.sync_state == "active"))
            }
            db.rollback()  # Release the read transaction before waiting for Chrome.
            active_collector = PlaywrightShenbingCollector(
                settings, activity_watermarks=activity_watermarks,
                include_completed=include_completed,
            )
        else:
            active_collector = MockShenbingCollector(ref_now=started)

        try:
            result = await active_collector.collect()
            safe_url = sanitize_url(result.source_url)
            safe_payload = (
                sanitize_payload(result.raw_payload_json, preserve_text=True)
                if result.raw_payload_json is not None
                else None
            )
            safe_raw_text = (
                sanitize_log_text(result.raw_text)[:40000] if result.raw_text else None
            )

            with begin_immediate_if_sqlite(db):
                if safe_payload is not None or safe_raw_text is not None:
                    db.add(
                        ShenbingRawSnapshot(
                            sync_run_id=run_id,
                            capture_method=result.capture_method,
                            source_url=safe_url,
                            payload_json=safe_payload,
                            raw_text=safe_raw_text,
                            captured_at=utcnow(),
                        )
                    )

                stamp = utcnow()
                items = result.items
                if mode == "mock":
                    if collector is None and items:
                        local_items = [replace(items[0], stage="self_test"), *items[1:]]
                        # Use a fixture already in self_test for the phase discrepancy demo.
                        demo = next((item for item in items if item.stage == "self_test"), items[0])
                        local_items = items if demo.stage == "self_test" else local_items
                        histories = build_mock_initial_stage_histories(started)
                        if demo.stage != "self_test":
                            histories.pop(demo.external_id, None)
                        diff = sync_scraped_requirements(
                            db, local_items, synced_at=stamp, event_source="mock",
                            initial_histories_by_ext_id=histories,
                        )
                        enrich_mock_history_and_quality(db, ref_now=started)
                        if db.scalar(select(Requirement.id).where(
                            Requirement.local_code == "LOC-0001"
                        )) is None:
                            create_local_requirement(db, LocalRequirement(title="本地技术改进任务"))
                        items = [
                            replace(item, stage="uat_test", stage_raw="UAT测试中")
                            if item.external_id == demo.external_id else item for item in items
                        ] + [replace(
                            demo, external_id="SB-DEMO-NEW", title="神兵新增：部署验收核对",
                            stage="clarification", stage_raw="需求澄清",
                        )]
                    else:
                        diff = sync_scraped_requirements(
                            db, items, synced_at=stamp, event_source="mock",
                        )
                    upsert_mirror_ledger(
                        db, items, sync_run_id=run_id, synced_at=stamp,
                    )
                else:
                    diff = upsert_mirror_ledger(
                        db, items, sync_run_id=run_id, synced_at=stamp,
                        can_mark_missing=(
                            result.can_mark_missing and result.pagination_complete
                            and result.status == "success"
                        ),
                        project_scope=result.project_scope,
                    )
                reconcile_mirror_with_workbench(db)

                final_status = result.status
                if not result.items and final_status == "success":
                    final_status = "empty"

                sync_run.status = final_status
                sync_run.total_fetched = diff.total_fetched
                sync_run.created_count = diff.created_count
                sync_run.updated_count = diff.updated_count
                sync_run.reopen_detected_count = diff.reopen_detected_count
                sync_run.unmapped_count = len(result.unmapped_items)
                if result.note:
                    sync_run.error_message = sanitize_log_text(result.note)
                if final_status == "failed" and result.capture_method == "api_fetch":
                    sync_run.error_code = "LIST_FETCH_FAILED"
                sync_run.finished_at = utcnow()
                db.commit()

            db.refresh(sync_run)
            return sync_run

        except BaseException as exc:
            auth_exc = unwrap_auth_required(exc)
            db.rollback()
            failed_run = db.get(SyncRun, run_id)
            if auth_exc is not None:
                if failed_run is not None:
                    failed_run.status = "auth_required"
                    failed_run.error_code = auth_exc.error_code
                    failed_run.error_message = sanitize_log_text(str(auth_exc))
                    failed_run.finished_at = utcnow()
                    db.commit()
                    db.refresh(failed_run)
                    return failed_run
                raise auth_exc from exc

            if isinstance(exc, Exception) and failed_run is not None:
                failed_run.status = "failed"
                failed_run.error_code = type(exc).__name__
                failed_run.error_message = sanitize_log_text(str(exc))
                failed_run.finished_at = utcnow()
                db.commit()
                db.refresh(failed_run)
                return failed_run
            raise
