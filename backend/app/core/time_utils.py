from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _load_business_tz() -> tzinfo:
    """Resolve Asia/Shanghai with safe UTC+8 fallback on Windows machines lacking tzdata."""
    try:
        return ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=8), name="Asia/Shanghai")


BUSINESS_TZ: tzinfo = _load_business_tz()


def utcnow() -> datetime:
    """Return timezone-aware UTC datetime."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or aware datetime to UTC (safe across SQLite & PostgreSQL)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def business_today(now: datetime | None = None) -> date:
    """Return current calendar date in business timezone (Asia/Shanghai)."""
    ref = ensure_utc(now or utcnow())
    return ref.astimezone(BUSINESS_TZ).date()


def business_date_range_to_utc(start_date: date, end_date: date) -> tuple[datetime, datetime]:
    """Convert inclusive business-timezone date range into half-open UTC [start, end_excl)."""
    local_start = datetime.combine(start_date, time.min, tzinfo=BUSINESS_TZ)
    local_end_excl = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=BUSINESS_TZ)
    return local_start.astimezone(UTC), local_end_excl.astimezone(UTC)


def compute_workdays_elapsed(start_dt: datetime, end_dt: datetime) -> float:
    """Compute elapsed Mon-Fri workdays between two timestamps in business timezone.

    Each calendar weekday (Mon-Fri) contributes up to 1.0 workday (24h). Weekends (Sat/Sun)
    contribute 0.0 so Friday-to-Monday transitions do not trigger false stall alerts.
    """
    start_local = ensure_utc(start_dt).astimezone(BUSINESS_TZ)
    end_local = ensure_utc(end_dt).astimezone(BUSINESS_TZ)
    if end_local <= start_local:
        return 0.0

    total_seconds = 0.0
    cursor = start_local
    while cursor < end_local:
        next_day_date = cursor.date() + timedelta(days=1)
        next_midnight = datetime.combine(next_day_date, time.min, tzinfo=BUSINESS_TZ)
        segment_end = min(end_local, next_midnight)
        if cursor.weekday() < 5:  # 0=Mon .. 4=Fri
            total_seconds += (segment_end - cursor).total_seconds()
        cursor = segment_end

    return total_seconds / 86400.0
