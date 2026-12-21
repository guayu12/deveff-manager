from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import ViewerRole, require_manager_role
from app.models import CollaborationCredit, Defect, Deployment
from app.schemas.insights import (
    InsightsMarkdownResponse,
    InsightsOverviewResponse,
    InsightsPeriod,
)
from app.services.insights_service import build_insights_overview, render_insights_markdown

router = APIRouter(prefix="/insights", tags=["insights"])


def _overview(
    db: Session,
    period: InsightsPeriod,
    start_date: date | None,
    end_date: date | None,
    version_id: int | None,
    include_closed_backlog: bool,
) -> InsightsOverviewResponse:
    try:
        return build_insights_overview(
            db,
            period=period,
            start_date=start_date,
            end_date=end_date,
            version_id=version_id,
            include_closed_backlog=include_closed_backlog,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/overview", response_model=InsightsOverviewResponse)
def get_insights_overview(
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    db: Session = Depends(get_db),
) -> InsightsOverviewResponse:
    return _overview(db, period, start_date, end_date, version_id, include_closed_backlog)


@router.get("/overview/markdown", response_model=InsightsMarkdownResponse)
def get_insights_markdown(
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    db: Session = Depends(get_db),
) -> InsightsMarkdownResponse:
    overview = _overview(db, period, start_date, end_date, version_id, include_closed_backlog)
    f = overview.filters
    suffix = f"-v{f.version_id}" if f.version_id is not None else ""
    return InsightsMarkdownResponse(
        filename=f"view-b-review-{f.start_date}_{f.end_date}{suffix}.md",
        markdown=render_insights_markdown(overview),
    )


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
