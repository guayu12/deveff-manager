from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.time_utils import utcnow
from app.models import SyncRun
from app.schemas import SyncRunResponse, SyncStatusResponse
from app.schemas.push import scheduled_key
from app.services.push_service import recent_sync_runs, slots

router = APIRouter(prefix="/sync", tags=["sync"])


@router.get("/status")
def get_sync_status(request: Request, db: Session = Depends(get_db)) -> SyncStatusResponse:
    latest, success = recent_sync_runs(db)
    due, next_due = (
        slots(utcnow()) if request.app.state.settings.shenbing_selectors_file else (None, None)
    )
    received = due is not None and db.scalar(select(SyncRun.id).where(
        SyncRun.receipt_key == scheduled_key(due),
    ).limit(1)) is not None
    return SyncStatusResponse(
        latest_run=SyncRunResponse.model_validate(latest) if latest else None,
        last_success=SyncRunResponse.model_validate(success) if success else None,
        due_at=due, due_received=received, next_due_at=next_due,
    )
