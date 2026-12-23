from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.constants import UatSupportStatus
from app.core.database import get_db
from app.core.security import get_manager_write_db
from app.schemas import (
    UatSupportCreateRequest,
    UatSupportListResponse,
    UatSupportPatchRequest,
    UatSupportResponse,
)
from app.services.uat_support_service import (
    create_uat_support_item,
    list_uat_support_items,
    patch_uat_support_item,
    to_uat_support_response,
)

router = APIRouter(prefix="/uat-support", tags=["uat-support"])


@router.get("", response_model=UatSupportListResponse)
def get_uat_support_items(
    version_id: int | None = Query(default=None),
    assignee_id: int | None = Query(default=None),
    item_status: UatSupportStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> UatSupportListResponse:
    return list_uat_support_items(
        db,
        version_id=version_id,
        assignee_id=assignee_id,
        status=item_status,
    )


@router.post("", response_model=UatSupportResponse, status_code=status.HTTP_201_CREATED)
def post_uat_support_item(
    payload: UatSupportCreateRequest,
    db: Session = Depends(get_manager_write_db),
) -> UatSupportResponse:
    try:
        item = create_uat_support_item(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return to_uat_support_response(item)


@router.patch("/{item_id}", response_model=UatSupportResponse)
def patch_uat_support(
    item_id: int,
    payload: UatSupportPatchRequest,
    db: Session = Depends(get_manager_write_db),
) -> UatSupportResponse:
    try:
        item = patch_uat_support_item(db, item_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"UAT support item {item_id} not found",
        )
    return to_uat_support_response(item)
