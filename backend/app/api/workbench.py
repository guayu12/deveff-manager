from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.constants import StageName
from app.core.database import get_db
from app.schemas import (
    WorkbenchScheduleResponse,
    WorkbenchSummaryResponse,
    WorkbenchWorkloadResponse,
)
from app.services.schedule_service import build_workbench_schedule
from app.services.workload_service import build_workbench_summary, build_workbench_workload

router = APIRouter(prefix="/workbench", tags=["workbench"])


@router.get("/summary", response_model=WorkbenchSummaryResponse)
def get_workbench_summary(db: Session = Depends(get_db)) -> WorkbenchSummaryResponse:
    return build_workbench_summary(db)


@router.get("/workload", response_model=WorkbenchWorkloadResponse)
def get_workbench_workload(
    version_id: int | None = Query(default=None),
    stage: StageName | None = Query(default=None),
    alerts_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> WorkbenchWorkloadResponse:
    return build_workbench_workload(
        db,
        version_id=version_id,
        stage=stage,
        alerts_only=alerts_only,
    )


@router.get("/schedule", response_model=WorkbenchScheduleResponse)
def get_workbench_schedule(
    start_date: date | None = Query(default=None),
    weeks: int = Query(default=4, ge=2, le=4),
    version_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> WorkbenchScheduleResponse:
    return build_workbench_schedule(
        db, start_date=start_date, weeks=weeks, version_id=version_id
    )
