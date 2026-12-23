from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_account, get_manager_write_db, require_manager_role
from app.core.time_utils import utcnow
from app.models import Account
from app.schemas.push import (
    ActivityPlanRequest,
    ActivityPlanResponse,
    IgnoredFailure,
    PushContext,
    PushContextRequest,
    PushData,
    PushEnvelope,
    PushFailure,
    PushReceipt,
    scheduled_key,
)
from app.services.push_service import (
    InvalidBatch,
    attach_activities,
    commit_batch,
    is_stale,
    parse_list,
    plan_activities,
    project_revision,
    read_receipt,
    recent_sync_runs,
    record_attempt,
    slots,
    to_receipt,
)
from app.shenbing.push_config import PushConfig, PushConfigError, load_push_config

EXTENSION_ORIGIN = "chrome-extension://meimmnfcghmcbfgkjfapaakaaeekkcjg"
PUSH_PATHS = {
    "/api/v1/sync/push/context",
    "/api/v1/sync/push/activity-plan",
    "/api/v1/sync/push",
}

router = APIRouter(prefix="/sync/push", tags=["push"])


def extension_origin(request: Request) -> None:
    if request.headers.get("origin") != EXTENSION_ORIGIN:
        raise HTTPException(403, {"code": "PUSH_ORIGIN_DENIED"})


def require_push_json(request: Request) -> None:
    extension_origin(request)
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, {"code": "PUSH_JSON_REQUIRED"})


def push_config(request: Request) -> PushConfig:
    settings = request.app.state.settings
    path = settings.shenbing_selectors_file
    if path is not None and not path.is_absolute():
        path = settings.deveff_state_dir / path
    try:
        return load_push_config(path)
    except PushConfigError as exc:
        raise HTTPException(409, {"code": str(exc)}) from exc


def check_scope(config: PushConfig, scope_id: str) -> None:
    if config.scope_id != scope_id:
        raise HTTPException(422, {"code": "SCOPE_MISMATCH"})


def check_batch_account(payload: PushEnvelope, account: Account) -> None:
    if payload.expected_account_id is not None and payload.expected_account_id != account.id:
        raise HTTPException(409, {"code": "PUSH_ACCOUNT_CHANGED"})


@router.options("")
@router.options("/context")
@router.options("/activity-plan")
def preflight(request: Request) -> Response:
    extension_origin(request)
    headers = request.headers.get("access-control-request-headers", "")
    if request.headers.get("access-control-request-method") != "POST" or {
        header.strip().lower() for header in headers.split(",")
    } - {"", "content-type"}:
        raise HTTPException(403, {"code": "PUSH_PREFLIGHT_DENIED"})
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Content-Type",
        },
    )


@router.post("/context", dependencies=[Depends(require_push_json), Depends(require_manager_role)])
def context(
    payload: PushContextRequest,
    account: Account = Depends(get_current_account),
    config: PushConfig = Depends(push_config),
    db: Session = Depends(get_db),
) -> PushContext:
    check_scope(config, payload.scope_id)
    due, next_due = slots(utcnow())
    revision = project_revision(db, config.project_id)
    receipt = read_receipt(db, config, scheduled_key(due) if due else None)
    pending = read_receipt(db, config, payload.pending_key)
    latest, success = recent_sync_runs(db)
    return PushContext(
        account_id=account.id,
        project_id=config.project_id,
        field_keys=config.field_keys,
        base_rev=revision,
        due_at=due,
        next_due_at=next_due,
        receipt=to_receipt(receipt) if receipt else None,
        pending_receipt=to_receipt(pending) if pending else None,
        latest_run=to_receipt(latest) if latest else None,
        last_success=to_receipt(success) if success else None,
    )


@router.post(
    "/activity-plan",
    dependencies=[Depends(require_push_json), Depends(require_manager_role)],
)
def activity_plan(
    payload: ActivityPlanRequest,
    account: Account = Depends(get_current_account),
    config: PushConfig = Depends(push_config),
    db: Session = Depends(get_db),
) -> ActivityPlanResponse:
    check_batch_account(payload, account)
    check_scope(config, payload.scope_id)
    if is_stale(db, config, payload, utcnow()):
        raise HTTPException(409, {"code": "STALE_BATCH"})
    try:
        items = parse_list(config, payload.list_pages)
        targets = plan_activities(db, config, items)
    except InvalidBatch as exc:
        raise HTTPException(422, {"code": exc.code}) from exc
    return ActivityPlanResponse(targets=targets, activity_max_pages=config.activity_max_pages)


@router.post("", dependencies=[Depends(require_push_json), Depends(require_manager_role)])
def push(
    payload: PushData | PushFailure,
    account: Account = Depends(get_current_account),
    config: PushConfig = Depends(push_config),
    db: Session = Depends(get_manager_write_db),
) -> PushReceipt | IgnoredFailure:
    check_batch_account(payload, account)
    check_scope(config, payload.scope_id)
    now = utcnow()
    prior = read_receipt(db, config, payload.batch.key)
    failure = isinstance(payload, PushFailure)
    if prior is not None:
        if payload.batch.manual_id and prior.account_id != account.id:
            raise HTTPException(409, {"code": "PUSH_ACCOUNT_CHANGED"})
        return IgnoredFailure() if failure else to_receipt(prior, replayed=True)
    if is_stale(db, config, payload, now):
        if failure:
            return IgnoredFailure()
        raise HTTPException(409, {"code": "STALE_BATCH"})

    if isinstance(payload, PushFailure):
        return to_receipt(record_attempt(db, config, payload, account.id, now, payload.error_code))
    try:
        items = parse_list(config, payload.list_pages)
        targets = plan_activities(db, config, items)
        failed_count = attach_activities(config, items, targets, payload.activities, now)
    except InvalidBatch as exc:
        run = record_attempt(db, config, payload, account.id, now, exc.code)
        raise HTTPException(422, {"code": exc.code, "run_id": run.id}) from exc
    run = commit_batch(db, config, payload, account.id, items, failed_count, now)
    return to_receipt(run)
