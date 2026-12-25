from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from app.core.constants import DEV_CAPACITY_RELEASED_STAGES, UNRELEASED_VERSION_STATUSES
from app.core.time_utils import business_today
from app.models import Requirement
from app.schemas import TestScheduleStatus


def effective_test_date(start: date | None, test: date | None) -> date | None:
    return test if test and (start is None or start <= test) else None


def _inclusive_days(start: date | None, end: date | None) -> int | None:
    return (end - start).days + 1 if start and end and start <= end else None


def evaluate_test_schedule(
    req: Requirement, *, today: date, returned_from_uat: bool = False,
) -> TestScheduleStatus:
    active = req.current_stage not in DEV_CAPACITY_RELEASED_STAGES
    start = req.planned_start_date
    planned = effective_test_date(start, req.planned_test_date)
    actual = business_today(req.actual_test_at) if req.actual_test_at is not None else None
    state = TestScheduleStatus(
        status="pending" if active and not returned_from_uat else "unrecorded",
        planned_date=planned,
        actual_test_at=req.actual_test_at,
        actual_date=actual,
        planned_days=_inclusive_days(start, planned),
        returned_from_uat=returned_from_uat,
    )
    if actual is not None:
        state.elapsed_days = _inclusive_days(start, actual)
        state.status = "recorded"
        if planned is not None:
            delta = (actual - planned).days
            result: Literal["early", "late", "on_time"] = (
                "early" if delta < 0 else "late" if delta > 0 else "on_time"
            )
            state.status = result
            state.days = abs(delta)
            if delta:
                state.segment_start = min(planned, actual) + timedelta(days=1)
                state.segment_end = max(planned, actual)
        return state

    if state.status == "pending" and not req.is_archived and (
        req.version is None or (
            req.version.status in UNRELEASED_VERSION_STATUSES
            and req.version.version_kind != "closed_backlog"
        )
    ):
        state.elapsed_days = _inclusive_days(start, today)
        if planned is not None and today >= planned:
            state.days = (today - planned).days
            state.status = "overdue" if state.days else "due"
            if state.days:
                state.segment_start = planned + timedelta(days=1)
                state.segment_end = today
    return state
