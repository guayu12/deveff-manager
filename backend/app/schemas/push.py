from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.time_utils import BUSINESS_TZ
from app.schemas import SyncRunResponse

ScopeId = Annotated[str, StringConstraints(min_length=1, max_length=64)]
ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=64)]

FailureCode = Literal[
    "SHENBING_AUTH_REQUIRED",
    "LIST_FETCH_FAILED",
    "EMPTY_LIST",
    "INCOMPLETE_LIST",
    "PROJECT_MISMATCH",
    "PROJECT_COLLISION",
    "DUPLICATE_ITEM",
    "INVALID_LIST_ROW",
    "ACTIVITY_OWNERSHIP_MISMATCH",
    "ACTIVITY_RESULTS_MISMATCH",
]


class PushInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PushContextRequest(PushInput):
    scope_id: ScopeId
    pending_key: Annotated[str, StringConstraints(max_length=64)] | None = None


class PushBatch(PushInput):
    due_at: datetime | None = None
    manual_id: UUID | None = None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.due_at is None) == (self.manual_id is None):
            raise ValueError("provide exactly one of due_at and manual_id")
        if self.due_at is not None and self.due_at.utcoffset() != timedelta(hours=8):
            raise ValueError("due_at must use Beijing time (+08:00)")
        return self

    @property
    def key(self) -> str:
        if self.due_at is not None:
            return scheduled_key(self.due_at)
        return f"manual/{self.manual_id}"


def scheduled_key(due_at: datetime) -> str:
    return f"scheduled/{due_at.astimezone(BUSINESS_TZ).isoformat()}"


class PushEnvelope(PushInput):
    scope_id: ScopeId
    base_rev: Annotated[int, Field(strict=True, ge=0, lt=2**63)]
    batch: PushBatch
    expected_account_id: Annotated[int, Field(strict=True, gt=0)] | None = None

    @model_validator(mode="after")
    def check_manual_account(self) -> Self:
        if (self.batch.manual_id is None) != (self.expected_account_id is None):
            raise ValueError("expected_account_id is required for manual batches only")
        return self


class ActivityPlanRequest(PushEnvelope):
    list_pages: list[dict[str, Any]]


class ActivityTarget(PushInput):
    external_id: ExternalId
    source_internal_id: ExternalId


class ActivityResult(ActivityTarget):
    pages: list[dict[str, Any]]
    error_code: Literal["ACTIVITY_FETCH_FAILED", "INCOMPLETE_ACTIVITY"] | None = None


class PushData(ActivityPlanRequest):
    activities: list[ActivityResult]


class PushFailure(PushEnvelope):
    error_code: FailureCode


FieldPaths = list[str]


class FieldKeys(BaseModel):
    list: FieldPaths
    activity: FieldPaths
    custom: dict[str, str] | None
    owner_primary_path: str | None


class ActivityPlanResponse(BaseModel):
    targets: list[ActivityTarget]
    activity_max_pages: int


class PushReceipt(SyncRunResponse):
    run_id: int
    finished_at: datetime
    replayed: bool = False


class IgnoredFailure(BaseModel):
    ignored: Literal[True] = True


class PushContext(BaseModel):
    account_id: int
    project_id: str
    include_completed: Literal[True] = True
    field_keys: FieldKeys
    base_rev: int
    due_at: datetime | None
    next_due_at: datetime
    receipt: PushReceipt | None
    pending_receipt: PushReceipt | None
    latest_run: PushReceipt | None
    last_success: PushReceipt | None
