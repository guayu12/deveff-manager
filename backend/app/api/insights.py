from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.core.database import begin_immediate_if_sqlite, get_db
from app.core.security import require_manager_role
from app.schemas.insights import (
    CalibrationOverviewResponse,
    DevExQuarter,
    DevExSubmitRequest,
    DevExSubmitResponse,
    DevExSummaryResponse,
    InsightsMarkdownResponse,
    InsightsOverviewResponse,
    InsightsPeriod,
)
from app.services.insights_service import build_insights_overview, render_insights_markdown
from app.services.phase3_service import (
    build_calibration_overview,
    devex_summary,
    render_calibration_markdown,
    submit_devex,
)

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


def _calibration(
    response: Response,
    period: InsightsPeriod = "30d",
    start_date: date | None = None,
    end_date: date | None = None,
    version_id: int | None = None,
    include_closed_backlog: bool = False,
    user_id: int | None = None,
    db: Session = Depends(get_db),
) -> CalibrationOverviewResponse:
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return build_calibration_overview(
            db,
            period=period,
            start_date=start_date,
            end_date=end_date,
            version_id=version_id,
            include_closed_backlog=include_closed_backlog,
            user_id=user_id,
        )
    except OverflowError as exc:
        raise HTTPException(422, "查询参数超出支持范围。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/calibration", dependencies=[Depends(require_manager_role)])
def get_calibration(
    overview: CalibrationOverviewResponse = Depends(_calibration),
) -> CalibrationOverviewResponse:
    return overview


@router.get("/calibration/{user_id}/markdown", dependencies=[Depends(require_manager_role)])
def get_calibration_markdown(
    overview: CalibrationOverviewResponse = Depends(_calibration),
) -> InsightsMarkdownResponse:
    return render_calibration_markdown(overview)


@router.get("/devex")
def get_devex(
    quarter: DevExQuarter | None = None,
    db: Session = Depends(get_db),
) -> DevExSummaryResponse:
    return devex_summary(db, quarter)


@router.post("/devex", status_code=201)
def post_devex(
    payload: DevExSubmitRequest,
    db: Session = Depends(get_db),
) -> DevExSubmitResponse:
    with begin_immediate_if_sqlite(db):
        return submit_devex(db, payload)
