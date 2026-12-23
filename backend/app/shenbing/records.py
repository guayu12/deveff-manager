from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from app.core.constants import DifficultyTier, StageName


@dataclass(slots=True)
class ScrapedRequirement:
    external_id: str
    title: str
    stage: StageName | None
    summary: str = ""
    stage_raw: str = ""
    version_code: str | None = None
    version_name: str | None = None
    version_status: str | None = None
    version_planned_freeze_date: date | None = None
    version_planned_release_date: date | None = None
    owner_account: str | None = None
    owner_name: str | None = None
    owner_employee_id: str | None = None
    code_reviewer_account: str | None = None
    code_reviewer_name: str | None = None
    code_reviewer_employee_id: str | None = None
    cross_tester_account: str | None = None
    cross_tester_name: str | None = None
    cross_tester_employee_id: str | None = None
    planned_start_date: date | None = None
    planned_test_date: date | None = None
    actual_release_date: date | None = None
    difficulty: DifficultyTier | None = None
    is_blocked: bool = False
    blocker_reason: str | None = None
    blocker_next_action: str | None = None
    blocker_next_check_date: date | None = None
    source_url: str | None = None
    stage_entered_at: datetime | None = None
    source_occurred_at: datetime | None = None
    source_internal_id: str | None = None
    project_id: str | None = None
    priority: str | None = None
    estimation: str | None = None
    due_date: date | None = None
    is_completed_or_archived: bool = False
    raw_json: dict[str, Any] | None = None
    activity_logs: list[dict[str, Any]] | None = None
    activity_sync_error: str | None = None
    activity_checked: bool = False
    source_done_at: datetime | None = None
    source_updated_at: datetime | None = None
    owner_source: str | None = None
    developer_count: int | None = None
