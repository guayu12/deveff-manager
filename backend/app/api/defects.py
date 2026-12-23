from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import DefectSeverity, DefectStageFound
from app.core.security import get_manager_write_db
from app.core.time_utils import ensure_utc, utcnow
from app.models import Defect
from app.schemas import DefectResponse, DefectStatusPatchRequest

router = APIRouter(prefix="/defects", tags=["defects"])


@router.patch("/{defect_id}", response_model=DefectResponse)
def patch_defect_status(
    defect_id: int,
    payload: DefectStatusPatchRequest,
    db: Session = Depends(get_manager_write_db),
) -> DefectResponse:
    defect = db.scalar(
        select(Defect)
        .where(Defect.id == defect_id)
        .options(selectinload(Defect.reporter), selectinload(Defect.assignee))
    )
    if defect is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Defect {defect_id} not found",
        )
    defect.status = payload.status
    if payload.status in ("resolved", "closed"):
        defect.resolved_at = utcnow()
    else:
        defect.resolved_at = None
    db.commit()
    db.refresh(defect)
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
        status=payload.status,
        is_hotfix=defect.is_hotfix,
        created_at=ensure_utc(defect.created_at),
        resolved_at=ensure_utc(defect.resolved_at) if defect.resolved_at else None,
    )
