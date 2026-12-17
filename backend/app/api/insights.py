from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import ViewerRole, require_manager_role
from app.models import CollaborationCredit, Defect, Deployment

router = APIRouter(prefix="/insights", tags=["insights"])


@router.get("/calibration-guard")
def get_manager_calibration_guard(
    _role: ViewerRole = Depends(require_manager_role),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Manager-only View B preview stub confirming ethical & role guardrails."""
    credit_count = db.scalar(select(func.count(CollaborationCredit.id))) or 0
    prod_defects = (
        db.scalar(
            select(func.count(Defect.id)).where(
                Defect.stage_found.in_(("prod_7d", "prod_14d", "prod_30d"))
            )
        )
        or 0
    )
    deployments = db.scalar(select(func.count(Deployment.id))) or 0
    return {
        "view": "B",
        "access": "manager_only",
        "ethics_notice": (
            "个人四维校准底稿仅用于一对一上下文沟通与季度校准，严禁生成公开个人效能排行榜。"
        ),
        "phase_status": "Phase 2/3 roadmap preview",
        "signals_ready": {
            "collaboration_credits_recorded": int(credit_count),
            "prod_escaped_defects_recorded": int(prod_defects),
            "deployments_recorded": int(deployments),
        },
    }
