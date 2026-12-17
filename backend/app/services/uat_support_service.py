from __future__ import annotations

from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import DefectSeverity, UatSupportCategory, UatSupportStatus
from app.core.time_utils import ensure_utc, utcnow
from app.models import CollaborationCredit, Requirement, UatSupportItem, UserIdentity, Version
from app.schemas import (
    UatSupportBrief,
    UatSupportCreateRequest,
    UatSupportListResponse,
    UatSupportPatchRequest,
    UatSupportResponse,
)
from app.services.quality_service import UAT_SUPPORT_RESOLVED_STATUSES, child_in_closed_backlog


def to_uat_support_brief(item: UatSupportItem) -> UatSupportBrief:
    return UatSupportBrief(
        id=item.id,
        title=item.title,
        category=cast(UatSupportCategory, item.category),
        status="resolved" if item.status in UAT_SUPPORT_RESOLVED_STATUSES else cast(
            UatSupportStatus, item.status,
        ),
        priority=cast(DefectSeverity, item.priority),
        version_id=item.version_id,
        version_code=item.version.code if item.version else None,
        requirement_id=item.requirement_id,
        requirement_code=item.requirement.external_id if item.requirement else None,
        estimated_hours=item.estimated_hours,
        planned_date=item.planned_date,
    )


def to_uat_support_response(item: UatSupportItem) -> UatSupportResponse:
    return UatSupportResponse(
        id=item.id,
        title=item.title,
        category=cast(UatSupportCategory, item.category),
        status="resolved" if item.status in UAT_SUPPORT_RESOLVED_STATUSES else cast(
            UatSupportStatus, item.status,
        ),
        priority=cast(DefectSeverity, item.priority),
        version_id=item.version_id,
        version_code=item.version.code if item.version else None,
        requirement_id=item.requirement_id,
        requirement_code=item.requirement.external_id if item.requirement else None,
        assignee_id=item.assignee_id,
        assignee_name=item.assignee.name if item.assignee else None,
        requester_name=item.requester_name,
        estimated_hours=item.estimated_hours,
        planned_date=item.planned_date,
        description=item.description,
        created_at=ensure_utc(item.created_at),
        updated_at=ensure_utc(item.updated_at),
        resolved_at=ensure_utc(item.resolved_at) if item.resolved_at else None,
    )


def _sync_uat_completion_credit(db: Session, item: UatSupportItem) -> None:
    """Award/reconcile traceable UAT support credit ONLY upon completion (`resolved`).

    - Never awards credit on initial creation before work is done.
    - Deduplicates by `(source_type='uat_support', source_ref_id=item.id)`.
    - Reconciles assignee/weight if modified while resolved, or marks `is_valid=False` if reopened.
    """
    existing = db.scalar(
        select(CollaborationCredit).where(
            CollaborationCredit.source_type == "uat_support",
            CollaborationCredit.source_ref_id == item.id,
        )
    )
    now = utcnow()
    if item.status == "resolved" and item.assignee_id is not None:
        weight = round(max(0.5, item.estimated_hours / 2.0), 2)
        if existing is None:
            db.add(
                CollaborationCredit(
                    user_id=item.assignee_id,
                    requirement_id=item.requirement_id,
                    credit_type="uat_support",
                    source_type="uat_support",
                    source_ref_id=item.id,
                    weight=weight,
                    is_valid=True,
                    description=f"UAT 测试支持已完成：{item.title}",
                    recorded_at=now,
                )
            )
        else:
            existing.user_id = item.assignee_id
            existing.requirement_id = item.requirement_id
            existing.weight = weight
            existing.is_valid = True
            existing.description = f"UAT 测试支持已完成：{item.title}"
            existing.recorded_at = now
    elif existing is not None:
        existing.is_valid = False


def list_uat_support_items(
    db: Session,
    *,
    version_id: int | None = None,
    assignee_id: int | None = None,
    status: str | None = None,
) -> UatSupportListResponse:
    base_query = (
        select(UatSupportItem)
        .options(
            selectinload(UatSupportItem.version),
            selectinload(UatSupportItem.requirement).selectinload(Requirement.version),
            selectinload(UatSupportItem.assignee),
        )
        .order_by(UatSupportItem.created_at.desc(), UatSupportItem.id.desc())
    )
    if version_id is not None:
        base_query = base_query.where(UatSupportItem.version_id == version_id)
    if assignee_id is not None:
        base_query = base_query.where(UatSupportItem.assignee_id == assignee_id)

    # Compute KPI counts across all statuses BEFORE applying optional status tab filter!
    requested_version = db.get(Version, version_id) if version_id is not None else None
    show_backlog = (
        requested_version is not None and requested_version.version_kind == "closed_backlog"
    )
    all_scoped_rows = [
        item for item in db.scalars(base_query)
        if show_backlog or not child_in_closed_backlog(item)
    ]
    visible_rows = (
        [r for r in all_scoped_rows if ("resolved" if r.status in UAT_SUPPORT_RESOLVED_STATUSES
                                       else r.status) == status]
        if status is not None
        else all_scoped_rows
    )

    return UatSupportListResponse(
        items=[to_uat_support_response(r) for r in visible_rows],
        open_count=sum(1 for r in all_scoped_rows if r.status == "open"),
        in_progress_count=sum(1 for r in all_scoped_rows if r.status == "in_progress"),
        resolved_count=sum(1 for r in all_scoped_rows if r.status in UAT_SUPPORT_RESOLVED_STATUSES),
        total_estimated_hours=round(sum(r.estimated_hours for r in all_scoped_rows), 1),
    )


def create_uat_support_item(
    db: Session,
    payload: UatSupportCreateRequest,
) -> UatSupportItem:
    version_id = payload.version_id
    if payload.requirement_id is not None:
        req = db.get(Requirement, payload.requirement_id)
        if req is None:
            raise ValueError(f"Requirement {payload.requirement_id} not found")
        if version_id is not None and req.version_id is not None and version_id != req.version_id:
            raise ValueError(
                f"Version {version_id} conflicts with requirement {req.external_id} "
                f"(belongs to version {req.version_id})."
            )
        if version_id is None:
            version_id = req.version_id

    if version_id is not None and db.get(Version, version_id) is None:
        raise ValueError(f"Version {version_id} not found")
    if payload.assignee_id is not None and db.get(UserIdentity, payload.assignee_id) is None:
        raise ValueError(f"Assignee {payload.assignee_id} not found")

    now = utcnow()
    item = UatSupportItem(
        title=payload.title.strip(),
        category=payload.category,
        priority=payload.priority,
        status="open",
        version_id=version_id,
        requirement_id=payload.requirement_id,
        assignee_id=payload.assignee_id,
        requester_name=payload.requester_name.strip(),
        estimated_hours=payload.estimated_hours,
        planned_date=payload.planned_date,
        description=payload.description.strip(),
        created_at=now,
        updated_at=now,
    )
    db.add(item)
    db.commit()

    loaded = db.scalar(
        select(UatSupportItem)
        .where(UatSupportItem.id == item.id)
        .options(
            selectinload(UatSupportItem.version),
            selectinload(UatSupportItem.requirement),
            selectinload(UatSupportItem.assignee),
        )
        .execution_options(populate_existing=True)
    )
    assert loaded is not None
    return loaded


def patch_uat_support_item(
    db: Session,
    item_id: int,
    payload: UatSupportPatchRequest,
) -> UatSupportItem | None:
    item = db.scalar(
        select(UatSupportItem)
        .where(UatSupportItem.id == item_id)
        .options(
            selectinload(UatSupportItem.version),
            selectinload(UatSupportItem.requirement),
            selectinload(UatSupportItem.assignee),
        )
    )
    if item is None:
        return None

    fields_set = payload.model_fields_set
    if payload.title is not None:
        item.title = payload.title.strip()
    if payload.category is not None:
        item.category = payload.category
    if payload.priority is not None:
        item.priority = payload.priority
    if "assignee_id" in fields_set:
        if payload.assignee_id is not None and db.get(UserIdentity, payload.assignee_id) is None:
            raise ValueError(f"Assignee {payload.assignee_id} not found")
        item.assignee_id = payload.assignee_id
    if payload.estimated_hours is not None:
        item.estimated_hours = payload.estimated_hours
    if "planned_date" in fields_set:
        item.planned_date = payload.planned_date
    if payload.description is not None:
        item.description = payload.description.strip()
    if payload.status is not None:
        item.status = payload.status
        item.resolved_at = utcnow() if payload.status == "resolved" else None

    item.updated_at = utcnow()
    _sync_uat_completion_credit(db, item)
    db.commit()

    # populate_existing=True prevents expire_on_commit=False from returning stale assignee_name!
    refreshed = db.scalar(
        select(UatSupportItem)
        .where(UatSupportItem.id == item_id)
        .options(
            selectinload(UatSupportItem.version),
            selectinload(UatSupportItem.requirement),
            selectinload(UatSupportItem.assignee),
        )
        .execution_options(populate_existing=True)
    )
    return refreshed
