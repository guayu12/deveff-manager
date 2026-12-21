from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.playwright_collector import describe_selectors
from app.collector.sync_runner import execute_sync_run
from app.core.config import get_settings
from app.core.database import get_db
from app.core.redaction import sanitize_url
from app.models import SyncRun
from app.schemas import SelectorInfo, SyncRunResponse, SyncStatusResponse, SyncTriggerRequest

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/trigger", response_model=SyncRunResponse)
async def trigger_sync(
    payload: SyncTriggerRequest | None = None,
    db: Session = Depends(get_db),
) -> SyncRunResponse:
    # Safety default: NEVER default to `mock`!
    req = payload or SyncTriggerRequest(mode="playwright_mcp")
    try:
        run = await execute_sync_run(db, mode=req.mode, include_completed=req.include_completed)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    response = SyncRunResponse.model_validate(run)
    if req.mode == "playwright_mcp":
        response.selector = SelectorInfo.model_validate(describe_selectors(get_settings()))
    return response


@router.get("/status", response_model=SyncStatusResponse)
def get_sync_status(db: Session = Depends(get_db)) -> SyncStatusResponse:
    settings = get_settings()
    recent = list(
        db.scalars(select(SyncRun).order_by(SyncRun.started_at.desc(), SyncRun.id.desc()).limit(5))
    )
    latest = recent[0] if recent else None
    auth_required = bool(latest is not None and latest.status == "auth_required")
    auth_message = latest.error_message if auth_required and latest else None

    return SyncStatusResponse(
        selector=SelectorInfo.model_validate(describe_selectors(settings)),
        latest_run=SyncRunResponse.model_validate(latest) if latest else None,
        recent_runs=[SyncRunResponse.model_validate(r) for r in recent],
        auth_required=auth_required,
        auth_message=auth_message,
        mcp_mode=settings.mcp_mode,
        mcp_browser_provider=settings.mcp_browser_provider,
        mcp_launch_strategy=settings.mcp_launch_strategy,
        shenbing_list_url=sanitize_url(settings.shenbing_list_url),
        allow_mock_write=settings.effective_allow_mock_write,
    )
